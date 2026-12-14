"""Durable navigation and lifecycle routes shared by browser and recovery tests."""

from uuid import UUID

from fastapi import HTTPException

from backend.core.storage.ledger import one
from backend.workflows.jobs import ACTIVE, terminal
from backend.workflows.runner import connect
from packages.contracts import api as a
from packages.contracts.enums import EventType

from .collaboration import collaboration, fingerprint


def routes(app, store):
    collaboration(app, store)

    @app.get("/api/matters")
    async def matters():
        async with await connect() as conn:
            return await (
                await conn.execute("""SELECT m.id,name,w.updated_at,
                (SELECT count(*) FROM documents WHERE matter_id=m.id) AS documents,
                (SELECT count(*) FROM workflow_runs WHERE matter_id=m.id AND status IN ('QUEUED','RUNNING')) AS active
                FROM matters m JOIN workspaces w ON w.matter_id=m.id ORDER BY updated_at DESC""")
            ).fetchall()

    @app.get("/api/matters/{mid}/runs")
    async def runs(mid: UUID):
        async with await connect() as conn:
            return await (
                await conn.execute(
                    """SELECT r.*,s.inputs->'versions'->(target_document_id::text) AS base_version
                FROM workflow_runs r JOIN run_snapshots s ON s.run_id=r.id
                WHERE matter_id=%s ORDER BY created_at DESC""",
                    (mid,),
                )
            ).fetchall()

    @app.get("/api/runs/{rid}/report")
    async def report(rid: UUID):
        async with await connect() as conn:
            row = await one(conn, "SELECT * FROM run_snapshots WHERE run_id=%s", rid)
        if not row:
            raise HTTPException(404)
        if row["result_ledger"]:
            row["result_ledger"] = a.MatterLedgerResponse.model_validate_json(
                row["result_ledger"]
            )
        return row

    @app.post("/api/runs/{rid}/cancel")
    async def cancel(rid: UUID):
        await report(rid)
        await terminal(
            rid, "CANCELLED", "Cancelled by counsel", EventType.PHASE_CHANGED
        )
        return await store.services.workflows.get_run_status(rid)

    @app.post("/api/runs/{rid}/retry")
    async def retry(rid: UUID):
        previous = await report(rid)
        run = await store.services.workflows.get_run_status(rid)
        if run.status in ACTIVE or run.status == "COMPLETED":
            raise HTTPException(409, "Only failed or cancelled jobs can be retried")
        db = await store.workspace(mid=run.matter_id)
        return await store.services.workflows.enqueue(
            db, a.StartRunRequest(**previous["inputs"]["request"])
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
            versions.append(info)
        async with await connect() as conn:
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
