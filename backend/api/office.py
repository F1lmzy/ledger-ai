from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import jwt
from fastapi import Header, HTTPException
from starlette.concurrency import run_in_threadpool

from packages.contracts import api as a

from .state import require


def office_routes(app, db):
    svc = db.services

    def source(did, vid):
        doc = require(db.docs, did)
        version = require(db.versions, vid or doc.head_version_id)
        if version.document_id != did:
            raise HTTPException(404)
        return doc, version

    @app.post("/api/documents/{did}/exports")
    async def export(
        did: UUID, body: a.ExportDocumentRequest
    ) -> a.ExportDocumentResponse:
        doc, v = source(did, body.version_id)
        fmt = body.target_format
        extension = doc.filename.rsplit(".", 1)[-1].lower()
        if (extension, fmt) not in [("docx", "pdf"), ("xlsx", "pdf"), ("pdf", "docx")]:
            raise HTTPException(422, "Unsupported conversion")
        if not svc.conversion:
            raise HTTPException(503, "Conversion engine unavailable")
        raw = await db.read(v)
        data, report = await run_in_threadpool(
            svc.conversion.convert, raw, source_filename=doc.filename, target_format=fmt
        )
        if (
            not data
            or report.source_blob_sha256 != v.blob_sha256
            or report.output_blob_sha256 != sha256(data).hexdigest()
        ):
            raise HTTPException(502, "Invalid conversion report")
        name = doc.filename.rsplit(".", 1)[0] + "." + fmt
        mime = (
            "application/pdf"
            if fmt == "pdf"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        item, result = await db.save(doc.matter_id, name, "export_" + fmt, mime, data)
        result.metadata_json["conversion_report"] = report.model_dump(mode="json")
        return a.ExportDocumentResponse(
            export_document_id=item.document.id,
            blob_sha256=result.blob_sha256,
            download_url=await db.url(result),
            target_format=fmt,
            conversion_report=report,
        )

    @app.post("/api/editor/config")
    async def config(body: a.EditorConfigRequest) -> a.EditorConfigResponse:
        doc, v = source(body.document_id, body.version_id)
        if not all((svc.editor_url, svc.editor_secret, svc.api_url)):
            raise HTTPException(503, "Editor unavailable")
        if body.mode == "edit" and not doc.role.startswith("target_"):
            raise HTTPException(403)
        key = uuid4().hex
        db.editor_sessions[key] = (v, body.mode)
        ext = doc.filename.rsplit(".", 1)[-1].lower()
        settings = {
            "documentType": {"docx": "word", "xlsx": "cell", "pdf": "pdf"}.get(
                ext, "word"
            ),
            "document": {
                "fileType": ext,
                "title": doc.filename,
                "key": key,
                "url": await db.url(v),
                "permissions": {"edit": body.mode == "edit"},
            },
            "editorConfig": {
                "mode": body.mode,
                "callbackUrl": svc.api_url + "/api/editor/callback",
                "user": {"id": body.user_id, "name": body.user_name},
            },
        }
        return a.EditorConfigResponse(
            document_server_url=svc.editor_url,
            config=settings,
            token=jwt.encode(settings, svc.editor_secret, algorithm="HS256"),
        )

    @app.post("/api/editor/callback")
    async def callback(
        body: a.EditorCallbackRequest, authorization: str = Header("")
    ) -> a.EditorCallbackResponse:
        if not svc.editor_secret:
            raise HTTPException(503)
        try:
            signed = jwt.decode(
                body.token or authorization.removeprefix("Bearer "),
                svc.editor_secret,
                algorithms=["HS256"],
            )
        except jwt.InvalidTokenError:
            raise HTTPException(401, "Invalid signature")
        payload = signed.get("payload", signed)
        if any(payload.get(k) != getattr(body, k) for k in ("key", "status", "url")):
            raise HTTPException(403)
        parent, mode = require(db.editor_sessions, body.key)
        if body.status not in (2, 6):
            return a.EditorCallbackResponse()
        url = urlsplit(body.url or "")
        trusted = urlsplit(svc.editor_url)
        if (
            mode != "edit"
            or url.scheme not in ("https", "http")
            or (url.scheme, url.netloc) != (trusted.scheme, trusted.netloc)
        ):
            raise HTTPException(403)
        if not svc.fetch_editor:
            raise HTTPException(503)
        doc = db.docs[parent.document_id]
        data = await svc.fetch_editor(body.url)
        await db.save(
            doc.matter_id, doc.filename, doc.role, doc.mime_type, data, parent
        )
        if body.status == 2:
            db.editor_sessions.pop(body.key, None)
        return a.EditorCallbackResponse()
