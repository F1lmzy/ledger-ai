"""Durable navigation and lifecycle routes shared by browser and recovery tests."""

import os
from uuid import UUID

from typing import Literal
from fastapi import HTTPException, Request, Header
from backend.access import actor, audit

from backend.core.storage.ledger import one
from backend.workflows.jobs import ACTIVE, terminal
from backend.workflows.policy import resolve
from backend.workflows.runner import connect
from packages.contracts import api as a
from packages.contracts.enums import EventType

from .collaboration import collaboration, fingerprint


def routes(app, store):
    collaboration(app, store)

    @app.get("/api/me")
    async def me(request: Request):
        who = actor()
        async with connect() as conn:
            policy = await resolve(conn, who.org)
        return dict(
            policy=policy,
            async_ingestion=os.getenv("ASYNC_INGESTION") == "1",
            native_editor=bool(store.services.editor_url and store.services.editor_secret
                               and store.services.api_url),
            local=os.getenv("LEDGER_ENV") == "local",
            name=who.display_name,
            principal=who.principal,
            organization=who.org,
            organizations=request.state.orgs,
            administrator=who.administrator,
        )

    @app.put("/api/admin/{mid}/assignments/{principal}")
    async def assignment(
        mid: UUID,
        principal: UUID,
        role: Literal["lead", "contributor", "viewer", "revoke"],
    ):
        who = actor()
        if not who.administrator:
            raise HTTPException(403)
        async with connect() as conn:
            if not await one(
                conn,
                """SELECT 1 FROM ownership o JOIN memberships m USING(org)
                JOIN memberships target USING(org) WHERE o.matter_id=%s AND o.org=%s
                AND m.principal=%s AND m.administrator AND target.principal=%s FOR SHARE""",
                mid,
                who.org,
                who.principal,
                principal,
            ):
                raise HTTPException(404)
            await conn.execute(
                "DELETE FROM assignments WHERE matter_id=%s AND principal=%s",
                (mid, principal),
            )
            if role != "revoke":
                await conn.execute(
                    "INSERT INTO assignments(matter_id,org,principal,role) VALUES (%s,%s,%s,%s)",
                    (mid, who.org, principal, role),
                )
            await audit(conn, "assignment." + role, principal, mid=mid)
        return {"role": role}

    @app.get("/api/matters")
    async def matters(q: str = ""):
        async with connect() as conn:
            return await (
                await conn.execute(
                    """SELECT m.id,name,w.updated_at,a.role,
                (SELECT count(*) FROM documents WHERE matter_id=m.id) AS documents,
                (SELECT count(*) FROM workflow_runs WHERE matter_id=m.id AND status IN ('QUEUED','RUNNING')) AS active
                FROM matters m JOIN workspaces w ON w.matter_id=m.id JOIN assignments a USING(matter_id)
                WHERE a.principal=%s AND a.org=%s AND strpos(lower(name),lower(%s))>0
                ORDER BY updated_at DESC""",
                    (actor().principal, actor().org, q),
                )
            ).fetchall()

    @app.get("/api/matters/{mid}/runs")
    async def runs(mid: UUID):
        async with connect() as conn:
            return await (
                await conn.execute(
                    """SELECT r.*,s.initiator,s.inputs->'versions'->(target_document_id::text) AS base_version
                FROM workflow_runs r JOIN run_snapshots s ON s.run_id=r.id
                WHERE matter_id=%s ORDER BY created_at DESC""",
                    (mid,),
                )
            ).fetchall()

    @app.get("/api/runs/{rid}/report")
    async def report(rid: UUID):
        async with connect() as conn:
            row = await one(conn, "SELECT * FROM run_snapshots WHERE run_id=%s", rid)
        if not row:
            raise HTTPException(404)
        if actor().role == "viewer":
            return {"checkpoint": row["checkpoint"], "run_id": rid}
        if actor().role != "lead" and not actor().write:
            return {
                k: row[k]
                for k in ("checkpoint", "run_id", "initiator", "dispatched_at")
            }
        if row["checkpoint"] and row["inputs"]["request"].get("instruction"):
            async with connect() as conn:
                advice = await one(
                    conn,
                    """SELECT result->>'answer' AS answer FROM inference_calls
                    WHERE run_id=%s AND result IS NOT NULL ORDER BY started DESC LIMIT 1""",
                    rid,
                )
                if advice:
                    row["advisory"] = advice["answer"]
        if row["result_ledger"]:
            row["result_ledger"] = a.MatterLedgerResponse.model_validate_json(
                row["result_ledger"]
            )
        return row

    @app.post("/api/runs/{rid}/cancel")
    async def cancel(rid: UUID):
        await terminal(
            rid, "CANCELLED", "Cancelled by counsel", EventType.PHASE_CHANGED
        )
        return await store.services.workflows.get_run_status(rid)

    @app.post("/api/runs/{rid}/retry")
    async def retry(rid: UUID, idempotency_key: UUID | None = Header(None)):
        previous = await report(rid)
        run = await store.services.workflows.get_run_status(rid)
        if run.status in ACTIVE or run.status == "COMPLETED":
            raise HTTPException(409, "Only failed or cancelled jobs can be retried")
        db = await store.workspace(mid=run.matter_id)
        return await store.services.workflows.enqueue(
            db,
            a.StartRunRequest(**previous["inputs"]["request"]),
            idempotency_key,
            retry_of=rid,
        )

    @app.get("/api/documents/{did}/history")
    async def history(did: UUID):
        db = await store.workspace(did=did)
        versions = []
        for v in db.versions.values():
            if v.document_id != did:
                continue
            info = v.model_dump(exclude={"metadata_json"})
            meta = v.metadata_json
            info["origin"] = (
                meta.get("branch")
                or meta.get("origin")
                or ("upload" if not v.parent_version_id else "agent")
            )
            info["decision"] = next(
                (r["action"] for r in db.reviews if r.get("branch_id") == str(v.id)),
                None,
            )
            if substitution := meta.get("source_substitution"):
                info["source_substitution"] = substitution
            versions.append(info)
        async with connect() as conn:
            editor = await one(
                conn,
                """SELECT status,updated_at,base FROM editor_sessions e
                JOIN document_versions v ON e.base=v.id WHERE v.document_id=%s
                ORDER BY updated_at DESC LIMIT 1""",
                did,
            )
        reviews = [r for r in db.reviews if r.get("document_id", str(did)) == str(did)]
        return dict(
            head=db.docs[did].head_version_id,
            versions=versions,
            reviews=reviews,
            editor=editor,
            dependencies=fingerprint(db, did),
        )
