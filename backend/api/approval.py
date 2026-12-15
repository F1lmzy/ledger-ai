"""Durable only: immutable snapshots, serialized against workspace publication."""
from contextlib import asynccontextmanager
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from backend.access import actor, audit, check
from backend.core.approval import Status, assess, binding, digest, status
from backend.core.storage.ledger import one
from backend.workflows.runner import connect
from .persistence import Stale


class Preview(BaseModel):
    fingerprint: str
    disposition: Literal["accept_all_inline_revisions"]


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
        row = await one(conn, """SELECT recovery_epoch FROM workspaces
                WHERE matter_id=%s AND revision=%s FOR UPDATE""", db.mid, db.revision)
        if not row:
            raise Stale()
        blockers = assess(db, doc)
        if lead and blockers:
            raise HTTPException(409, "Resolve the release checklist first")
        pin = binding(db, doc)
        if row["recovery_epoch"]:
            pin["recovery_epoch"] = str(row["recovery_epoch"])
        yield conn, db, doc, pin, blockers


async def selected(conn, did, fingerprint, body):
    row = await one(conn, """SELECT pdf, digest FROM distribution_previews
        WHERE id=%s AND document_id=%s AND fingerprint=%s AND digest=%s""",
        body.preview, did, fingerprint, body.digest)
    if not row or sha256(row["pdf"]).hexdigest() != body.digest:
        raise Stale()
    return row["pdf"]


def pdf_response(data, preview, name):
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{name}-{preview}.pdf"',
        "Cache-Control": "private, no-store",
        "X-Preview": str(preview),
        "X-SHA256": sha256(data).hexdigest(),
    })


def routes(app, store):
    @app.post("/api/documents/{did}/distribution-preview")
    async def preview(did: UUID, body: Preview):
        from backend.processing import distribution

        async with current(store, did, lead=True) as (_, db, doc, pin, _):
            if body.fingerprint != digest(pin):
                raise Stale()
            version = db.versions[doc.head_version_id]
        raw = await db.read(version)
        if sha256(raw).hexdigest() != version.blob_sha256:
            raise Stale()
        try:
            data = await distribution(doc, raw)
        except HTTPException as error:
            raise HTTPException(422, "Cannot verify a clean PDF. Use plain ASCII Word paragraphs "
                                "without tables, fields, hidden text or complex formatting.") from error
        async with current(store, did, lead=True) as (conn, _, doc, refreshed, _):
            if refreshed != pin:
                raise Stale()
            await conn.execute("""INSERT INTO distribution_previews
                (id,document_id,version_id,fingerprint,binding,digest,pdf)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (uuid4(), did, version.id, body.fingerprint, Jsonb(pin), sha256(data).hexdigest(), data))
            row = await one(conn, """SELECT id,pdf FROM distribution_previews
                WHERE document_id=%s AND fingerprint=%s""", did, body.fingerprint)
            return pdf_response(row["pdf"], row["id"], "preview-not-approved")

    @app.get("/api/documents/{did}/approved/{preview_id}")
    async def download_approved(did: UUID, preview_id: UUID):
        async with current(store, did) as (conn, _, _, pin, blockers):
            row = await one(conn, """SELECT digest FROM distribution_approvals
                JOIN distribution_previews ON preview_id=id
                WHERE preview_id=%s AND document_id=%s""", preview_id, did)
            if not row or blockers:
                raise HTTPException(409, "No current approval for this PDF")
            selection = Selection(preview=preview_id, digest=row["digest"])
            data = await selected(conn, did, digest(pin), selection)
            return pdf_response(data, preview_id, "approved")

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
