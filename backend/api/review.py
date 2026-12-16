"""Assigned matter readers can inspect; never expose raw planner provenance."""

import asyncio
from types import SimpleNamespace
from typing import Literal
from uuid import UUID, uuid5

from fastapi import HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend import access
from backend.core.selection import compile_selection, group

from .state import now, require


class FillReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    anchor: UUID
    approved: bool


def approved_fills(db, version):
    approved = set(version.metadata_json.get("prior_fill_reviews", []))
    for event in db.reviews:
        if event.get("fill_version") != str(version.id):
            continue
        anchor = event["anchor"]
        if event["approved"]:
            approved.add(anchor)
        else:
            approved.discard(anchor)
    return sorted(approved)


def has_fill(clause, version):
    links = version.metadata_json.get("review_links", {}).get(str(clause.anchor.id), {})
    if links.get("fill"):
        return True
    for edit in version.metadata_json.get("edits", []):
        anchor = edit.get("result_anchor") or edit.get("anchor")
        if anchor == str(clause.anchor.id) and edit.get("citations"):
            return True
    return clause.has_agent_revisions and any(
        c.get("author") == "ledger-ai"
        and not c.get("text", "").startswith(("Agent Assumption", "Agent Open Item"))
        for c in clause.comments
    )


def card(item, versions):
    row = item.model_dump(exclude={"prior_operation_provenance", "citations"})
    row["group"] = group(item.fact_key)
    row["rationale"] = item.revisit_reason or item.branch_guidance or (
        f"Update {item.fact_key} from selected evidence" if item.decision_id
        else f"Check {item.fact_key} against the current ledger"
    )
    row["citations"] = [
        c.model_dump(include={"span_id", "version_id", "filename", "verbatim_quote"})
        for c in item.citations if c.version_id in versions
    ]
    return row


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    item: UUID
    action: Literal["accept", "reject", "request-alternative"]
    reason: str = Field(min_length=1, max_length=2000)


def history(db, pid):
    return [r for r in db.reviews if r.get("proposal") == str(pid)]


class Alternative(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1)
    item: UUID
    wording: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=2000)


def pending(ps, events):
    """Replay only replacements; do not transfer votes across candidate IDs."""
    items = {str(i.item_id): i for i in ps.items}
    for event in events:
        if event["action"] != "alternative":
            continue
        original = items.pop(event["item"])
        change = original.ranges[0].model_copy(update={"proposed_text": event["wording"]})
        items[event["successor"]] = original.model_copy(update={
            "item_id": UUID(event["successor"]), "proposed_value": change.proposed_text,
            "ranges": [change], "revisit_reason": event["reason"],
        })
    return ps.model_copy(update={"items": list(items.values())})


def current(db, ps, revision):
    from backend import telemetry as tel

    events = history(db, ps.proposal_set_id)
    if ps.stale or ps.status != "READY":
        tel.metrics.inc("ledger_legal_gate_total", op="legal.proposal", gate="stale_proposal")
        tel.emit("legal.proposal", "conflict", gate="stale_proposal")
        raise HTTPException(409, "Stale proposal. Rebuild against current sources and draft.")
    if len(events) != revision:
        tel.metrics.inc("ledger_legal_gate_total", op="legal.proposal", gate="stale_proposal")
        tel.emit("legal.proposal", "conflict", gate="stale_proposal")
        raise HTTPException(409, "Another reviewer changed this selection. Reload before deciding.")
    return events


class Apply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)


def receipt(db, pid):
    for version in db.versions.values():
        meta = version.metadata_json
        if meta.get("review_set") == str(pid):
            return dict(version=str(version.id), revision=len(meta["recommendations"]))


async def publish(db, ps, revision):
    prior = receipt(db, ps.proposal_set_id)
    if prior and prior["revision"] == revision:
        return prior
    events = current(db, ps, revision)
    run = SimpleNamespace(target_document_id=ps.document_id, workflow_id=f"review:{ps.proposal_set_id}")
    ps = pending(ps, events)
    before = await db.read(db.versions[ps.base_version_id])
    try:
        after, edits = await asyncio.to_thread(compile_selection, db, run, ps, events, before)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    current(db, ps, revision)
    metadata = dict(
        origin="review", review_set=str(ps.proposal_set_id),
        dependency_fingerprint=ps.dependency_fingerprint, recommendations=events, edits=edits,
    )
    if ps.schedule_terms:
        from backend.core.approval import calculation_inputs

        metadata["schedule_inputs"] = calculation_inputs(db, ps.matter_id)
    result = await db.publish(run, before, after, metadata)
    if not result.allowed:
        raise HTTPException(409, result.message)
    await db.flush()
    return receipt(db, ps.proposal_set_id)


def review_routes(app, load, durable, store):
    @app.post("/api/documents/{did}/versions/{vid}/fill-review")
    async def review_fill(did: UUID, vid: UUID, body: FillReview):
        """Acknowledge the displayed fills, never accept Word revisions or release a draft."""
        db = await store.workspace(did=did, extra=[vid])
        doc = require(db.docs, did)
        async with db.locks[doc.matter_id]:
            if doc.role != "target_docx" or db.docs[did].head_version_id != vid:
                raise HTTPException(409, "Review the current Word draft before approving.")
            version = db.versions[vid]
            clause = require({c.anchor.id: c for c in db.index[vid].clauses}, body.anchor)
            if not has_fill(clause, version):
                raise HTTPException(422, "This clause has no source fill.")
            if (str(body.anchor) in approved_fills(db, version)) != body.approved:
                db.reviews.append(dict(
                    document_id=str(did), fill_version=str(vid), anchor=str(body.anchor),
                    principal=str(access.actor().principal) if durable else "offline",
                    approved=body.approved, at=now().isoformat(),
                ))
                await db.flush()
            return dict(approved_fill_anchors=approved_fills(db, version))

    @app.get("/api/matters/{mid}/evidence/{key}")
    async def evidence(mid: UUID, key: UUID):
        from backend.core.word.links import token

        db = await store.workspace(mid=mid)
        for version in db.versions.values():
            if db.docs[version.document_id].matter_id != mid:
                continue
            meta = version.metadata_json or {}
            refs = [
                ref
                for group in ("edits", "open_items")
                for entry in meta.get(group, [])
                for ref in entry.get("citations", [])
            ]
            for row in meta.get("review_links", {}).values():
                for field in ("fill", "item"):
                    refs.extend(row.get(field, []))
            for ref in refs:
                if ref.get("version") and ref.get("span_id") and token(ref["version"], ref["span_id"]) == key:
                    return dict(version=ref["version"], span=ref["span_id"])
        raise HTTPException(404)


    @app.get("/api/proposals/{pid}/queue")
    async def queue(pid: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
        db, ps = await load(pid)
        role = access.actor().role if durable else "lead"
        ps = pending(ps, history(db, pid))
        rows = ps.items[offset:offset + limit]
        versions = {v.id for v in db.versions.values() if db.docs[v.document_id].matter_id == ps.matter_id}
        return dict(
            publication=receipt(db, pid), history=history(db, pid),
            base=ps.base_version_id, total=len(ps.items), stale=ps.stale_reasons,
            writable=role in ("contributor", "lead"), lead=role == "lead",
            items=[card(i, versions) for i in rows],
        )

    @app.post("/api/proposals/{pid}/recommend")
    async def recommend(pid: UUID, body: Recommendation):
        db, ps = await load(pid)
        ps = pending(ps, current(db, ps, body.revision))
        item = next((i for i in ps.items if i.item_id == body.item), None)
        if not item:
            raise HTTPException(404)
        if body.action == "accept" and item.status != "ready":
            raise HTTPException(409, item.branch_guidance or "Resolve proposal blockers first.")

        event = dict(
            proposal=str(pid), document_id=str(ps.document_id),
            principal=str(access.actor().principal) if durable else "offline",
            item=str(body.item), action=body.action, reason=body.reason,
            revision=body.revision + 1,
        )
        db.reviews.append(event)
        await db.flush()
        return event

    @app.post("/api/proposals/{pid}/apply")
    async def apply_selection(pid: UUID, body: Apply):
        db, ps = await load(pid)
        if durable and access.actor().role != "lead":
            raise HTTPException(403, "Only a lead can publish tracked changes.")
        # Durable workspaces are request-local; commit fences the entire snapshot
        # and rechecks the pinned assignment. Offline callers share one State.
        async with db.locks[ps.matter_id]:
            return await publish(db, ps, body.revision)

    @app.post("/api/proposals/{pid}/alternative")
    async def alternative(pid: UUID, body: Alternative):
        db, ps = await load(pid)
        events = current(db, ps, body.revision)
        ps = pending(ps, events)
        key = str(body.item)
        item = next((i for i in ps.items if str(i.item_id) == key), None)
        last = next((e for e in reversed(events) if e["item"] == key), None)
        if not item or item.status != "ready" or not last or last["action"] != "request-alternative":
            raise HTTPException(409, "Request an alternative on a ready change first.")
        if ps.schedule_terms:
            raise HTTPException(409, "Recompute the complete schedule instead.")
        if body.wording in (item.old_value, item.proposed_value):
            raise HTTPException(422, "Enter different wording.")

        event = dict(
            proposal=str(pid), document_id=str(ps.document_id),
            principal=str(access.actor().principal) if durable else "offline",
            action="alternative", item=key, revision=body.revision + 1,
            successor=str(uuid5(body.item, f"{body.revision}:{body.wording}")),
            wording=body.wording, reason=body.reason, previous=item.proposed_value,
        )
        candidate = pending(ps, [event])
        run = SimpleNamespace(target_document_id=ps.document_id)
        before = await db.read(db.versions[ps.base_version_id])
        trial = [dict(item=event["successor"], action="accept")]
        try:
            await asyncio.to_thread(compile_selection, db, run, candidate, trial, before)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        current(db, ps, body.revision)
        db.reviews.append(event)
        await db.flush()
        return event
