"""Append-only counsel readings in the workspace revision transaction."""

import asyncio
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend import access, telemetry as tel
from backend.access import actor, check
from backend.core.readings import binding, latest, latest_crosscheck, project, reading
from backend.core.storage.ledger import one
from backend.workflows import crosscheck
from backend.workflows.gateway import Denied
from backend.workflows.policy import resolve
from backend.workflows.runner import connect
from backend.workflows.vision import LiveUnavailable
from .ingestions import internal
from .state import now, require


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    action: Literal["confirmed", "disputed"]
    correction: str | None = Field(default=None, max_length=1000)
    previous: str | None = None


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")


def locate(db, vid, sid):
    item = require(db.index, vid)
    for span in item.spans:
        if span.id == sid and binding(item, span):
            return item, span
    raise HTTPException(404)


def routes(app, store):
    path = "/api/sources/{vid}/spans/{sid}/reading"

    @app.get(path)
    async def inspect_reading(vid: UUID, sid: UUID, quote: str | None = None):
        db = await store.workspace(vid=vid)
        item, span = locate(db, vid, sid)
        active = db.docs[item.document.id].head_version_id == vid
        view = reading(item, span, latest(db.reviews), quote, latest_crosscheck(db.reviews))
        state = view.get("status", "pending")
        if state in ("pending", "disputed", "confirmed"):
            tel.metrics.inc("ledger_reading_states_total", reading_state=state)
        return dict(**view, writable=active and actor().role in ("contributor", "lead"))

    @app.post(path)
    async def review_reading(vid: UUID, sid: UUID, body: Decision):
        db = await store.workspace(vid=vid, heads=True)
        item, span = locate(db, vid, sid)
        status = reading(item, span, latest(db.reviews))
        if (
            db.docs[item.document.id].head_version_id != vid
            or status["fingerprint"] != body.fingerprint
            or status["at"] != body.previous
        ):
            raise HTTPException(409, "Evidence changed. Inspect the image again.")
        if body.action == "confirmed" and body.correction:
            raise HTTPException(422, "Dispute a reading to supply a correction.")
        db.reviews.append(dict(
            document_id=str(item.document.id), reading=binding(item, span),
            actor=str(actor().principal), at=now().isoformat(),
            action=body.action, correction=body.correction,
        ))
        decisions = latest(db.reviews)
        checks = latest_crosscheck(db.reviews)
        project(item, decisions, checks)
        await asyncio.to_thread(db.refresh, db.mid)
        await db.flush()
        tel.metrics.inc("ledger_reading_states_total", reading_state=body.action)
        tel.emit("reading.state", "ok", reading_state=body.action)
        return dict(**reading(item, span, decisions, checks=checks), writable=True)

    @app.post(path + "/crosscheck")
    async def crosscheck_reading(vid: UUID, sid: UUID, body: CheckRequest):
        db = await store.workspace(vid=vid, heads=True)
        if actor().role not in ("contributor", "lead"):
            raise HTTPException(403)
        item, span = locate(db, vid, sid)
        pin = binding(item, span)
        status = reading(item, span, latest(db.reviews))
        if db.docs[item.document.id].head_version_id != vid or status["fingerprint"] != body.fingerprint:
            raise HTTPException(409, "Evidence changed. Inspect the image again.")

        async def authorize():
            async with connect() as conn:
                await check(conn, db.mid)
                return await resolve(conn, actor().org)

        policy = await authorize()
        try:
            _, model, revision, _ = crosscheck.settings(policy.ocr)
        except Denied:
            raise HTTPException(403, "OCR cross-check is disabled for this organization.") from None
        except LiveUnavailable:
            raise HTTPException(503, "OCR cross-check is unavailable.") from None

        checks = latest_crosscheck(db.reviews)
        cached = checks.get(str(span.id))
        if cached and cached.get("crosscheck") == pin and cached.get("model") == model and cached.get("revision") == revision:
            return dict(**reading(item, span, latest(db.reviews), checks=checks), writable=True)

        png = await store.services.blobs.get_bytes(span.locator.crop_blob_sha256)
        try:
            result = await crosscheck.verify_crop(policy, png, span.text, authorize)
        except Denied:
            raise HTTPException(409, "OCR permission changed.") from None
        except LiveUnavailable:
            raise HTTPException(503, "OCR cross-check is unavailable.") from None

        db = await store.workspace(vid=vid, heads=True)
        item, span = locate(db, vid, sid)
        if db.docs[item.document.id].head_version_id != vid or binding(item, span) != pin:
            raise HTTPException(409, "Evidence changed. Inspect the image again.")
        db.reviews.append(dict(
            document_id=str(item.document.id), crosscheck=pin,
            actor=str(actor().principal), at=now().isoformat(), **result,
        ))
        decisions = latest(db.reviews)
        checks = latest_crosscheck(db.reviews)
        project(item, decisions, checks)
        await asyncio.to_thread(db.refresh, db.mid)
        await db.flush()
        return dict(**reading(item, span, decisions, checks=checks), writable=True)

    async def sweep(mid: UUID, limit: int, actor_label: str | None = None):
        async def authorize():
            async with connect() as conn:
                await check(conn, mid)
                return await resolve(conn, actor().org)

        policy = await authorize()
        try:
            _, model, revision, _ = crosscheck.settings(policy.ocr)
        except Denied:
            raise HTTPException(403, "OCR cross-check is disabled for this organization.") from None
        except LiveUnavailable:
            raise HTTPException(503, "OCR cross-check is unavailable.") from None

        db = await store.workspace(mid=mid, heads=True)
        decisions = latest(db.reviews)
        checks = latest_crosscheck(db.reviews)
        pending = []
        for doc in db.docs.values():
            if doc.matter_id != mid or doc.role.startswith("export_"):
                continue
            item = db.index.get(doc.head_version_id)
            if not item:
                continue
            for span in item.spans:
                pin = binding(item, span)
                if not pin:
                    continue
                prior = decisions.get(str(span.id), {})
                if prior.get("reading") == pin and prior.get("action") in ("confirmed", "disputed"):
                    continue
                cached = checks.get(str(span.id))
                if cached and cached.get("crosscheck") == pin and cached.get("model") == model and cached.get("revision") == revision:
                    continue
                pending.append((item, span, pin))

        batch = pending[:limit]
        remaining_after = max(0, len(pending) - len(batch))
        if not batch:
            return dict(checked=0, matched=0, mismatched=0, failed=0, remaining=0, model=model)

        sem = asyncio.Semaphore(6)

        async def fetch_crop(entry):
            item, span, pin = entry
            async with sem:
                png = await store.services.blobs.get_bytes(span.locator.crop_blob_sha256)
                return str(span.id), str(item.document.id), pin, span.text, png

        fetched = await asyncio.gather(*(fetch_crop(e) for e in batch), return_exceptions=True)
        crops = [c for c in fetched if not isinstance(c, Exception)]
        fetch_failed = len(fetched) - len(crops)

        verified, verify_failed = await crosscheck.verify_crops(policy, crops, authorize)
        failed = fetch_failed + verify_failed
        matched = sum(1 for _, _, _, r in verified if r["status"] == "match")
        mismatched = len(verified) - matched

        if verified:
            ts = now().isoformat()
            who = actor_label or str(actor().principal)
            async with store._publishing.setdefault(mid, asyncio.Lock()):
                db = await store.workspace(mid=mid, heads=True)
                existing = latest_crosscheck(db.reviews)
                for _, doc_id, pin, res in verified:
                    sid = pin["span"]
                    if existing.get(sid, {}).get("crosscheck") != pin or existing.get(sid, {}).get("model") != model or existing.get(sid, {}).get("revision") != revision:
                        db.reviews.append(dict(
                            document_id=doc_id, crosscheck=pin, actor=who, at=ts, **res,
                        ))
                dec2 = latest(db.reviews)
                chk2 = latest_crosscheck(db.reviews)
                for item in db.index.values():
                    project(item, dec2, chk2)
                await asyncio.to_thread(db.refresh, mid)
                await db.flush()

        return dict(
            checked=len(verified),
            matched=matched,
            mismatched=mismatched,
            failed=failed,
            remaining=remaining_after,
            model=model,
        )

    @app.post("/api/matters/{mid}/crosscheck")
    async def crosscheck_matter(mid: UUID, limit: int = Query(default=40, ge=1, le=100)):
        if actor().role not in ("contributor", "lead"):
            raise HTTPException(403)
        return await sweep(mid, limit)

    @app.post("/_internal/matters/{mid}/crosscheck", dependencies=[Depends(internal)])
    async def internal_crosscheck_matter(mid: UUID, limit: int = Query(default=40, ge=1, le=100)):
        async with connect() as conn:
            row = await one(
                conn,
                "SELECT grant_id FROM assignments WHERE matter_id=%s AND role='lead' ORDER BY grant_id LIMIT 1",
                mid,
            )
            if not row:
                raise HTTPException(404)
            await access.delegated(conn, row["grant_id"], mid, "crosscheck")
        return await sweep(mid, limit, actor_label="system:crosscheck")
