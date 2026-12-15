"""Durable only: immutable snapshots, serialized against workspace publication."""
from contextlib import asynccontextmanager
from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel

from backend.access import actor, audit, check
from backend.core.approval import Status, assess, binding, digest, status
from backend.core.storage.ledger import one
from backend.workflows.runner import connect
from .persistence import Stale


class Selection(BaseModel):
    preview: UUID
    digest: str


@asynccontextmanager
async def current(store, did, *, lead=False):
    db = await store.workspace(did=did, heads=True)
    doc = db.docs[did]
    if doc.role != "target_docx":
        raise HTTPException(422, "Distribution requires a Word target")
    async with connect() as conn:
        await check(conn, db.mid, lock=True)
        if lead and actor().role != "lead":
            raise HTTPException(403, "Lead authority required")
        if not await one(conn, """SELECT 1 FROM workspaces
                WHERE matter_id=%s AND revision=%s FOR UPDATE""", db.mid, db.revision):
            raise Stale()
        blockers = assess(db, doc)
        if lead and blockers:
            raise HTTPException(409, "Resolve the release checklist first")
        yield conn, db, doc, binding(db, doc), blockers


async def selected(conn, did, fingerprint, body):
    row = await one(conn, """SELECT pdf, digest FROM distribution_previews
        WHERE id=%s AND document_id=%s AND fingerprint=%s AND digest=%s""",
        body.preview, did, fingerprint, body.digest)
    if not row or sha256(row["pdf"]).hexdigest() != body.digest:
        raise Stale()
    return row["pdf"]


def routes(app, store):
    @app.get("/api/documents/{did}/readiness")
    async def checklist(did: UUID):
        async with current(store, did) as (conn, _, doc, pin, blockers):
            history = await (await conn.execute("""
                SELECT preview_id,principal,approved_at,version_id,digest,binding,fingerprint
                FROM distribution_approvals JOIN distribution_previews ON preview_id=id
                WHERE document_id=%s ORDER BY approved_at DESC""", (did,))).fetchall()
            key = digest(pin)
            for row in history:
                row["status"] = status(blockers, key, row.pop("fingerprint"))
            state = history[0]["status"] if history else status(blockers, key)
            return dict(version=doc.head_version_id, fingerprint=key, status=state,
                        lead=actor().role == "lead", blockers=blockers, history=history)

    @app.post("/api/documents/{did}/approve")
    async def approve(did: UUID, body: Selection):
        async with current(store, did, lead=True) as (conn, _, doc, pin, _):
            await selected(conn, did, digest(pin), body)
            receipt = await one(conn, """INSERT INTO distribution_approvals(preview_id,principal)
                VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING *""", body.preview, actor().principal)
            if not receipt:
                raise HTTPException(409, "Already approved")
            await audit(conn, "distribution.approve", body.preview)
            return dict(**receipt, digest=body.digest, version=doc.head_version_id, status=Status.APPROVED)
