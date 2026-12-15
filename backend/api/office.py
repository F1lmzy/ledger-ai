from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
from fastapi import Header, HTTPException
from starlette.concurrency import run_in_threadpool

from backend.core.storage.ledger import one
from backend.workflows.runner import connect
from packages.contracts import api as a

from .persistence import Stale
from .state import require


async def fetch_save(origin, url):
    if not url.path.startswith("/cache/") or "\\" in url.path:
        raise HTTPException(403)
    target = origin.rstrip("/") + url.path + "?" + url.query
    async with httpx.AsyncClient(
        timeout=60, follow_redirects=False, trust_env=False
    ) as client:
        async with client.stream("GET", target) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > 100 * 1024 * 1024:
                    raise HTTPException(413)
                data.extend(chunk)
            return bytes(data)


async def session(key, status=None):
    async with connect() as conn:
        if status is not None:
            await conn.execute(
                """UPDATE editor_sessions SET status=%s,updated_at=now()
                WHERE key=%s AND status<>2""",
                (status, key),
            )
        row = await one(conn, "SELECT * FROM editor_sessions WHERE key=%s", key)
    if not row:
        raise HTTPException(404)
    return row


def office_routes(app, store):
    svc = store.services
    durable = getattr(svc.workflows, "persistent", False)

    def source(db, did, vid):
        doc = require(db.docs, did)
        version = require(db.versions, vid or doc.head_version_id)
        if version.document_id != did:
            raise HTTPException(404)
        return doc, version

    @app.post("/api/documents/{did}/exports")
    async def export(
        did: UUID, body: a.ExportDocumentRequest
    ) -> a.ExportDocumentResponse:
        db = await store.workspace(did=did)
        doc, v = source(db, did, body.version_id)
        fmt = body.target_format
        extension = doc.filename.rsplit(".", 1)[-1].lower()
        if (extension, fmt) not in [("docx", "pdf"), ("xlsx", "pdf"), ("pdf", "docx")]:
            raise HTTPException(422, "Unsupported conversion")
        if not svc.conversion:
            raise HTTPException(503, "Conversion engine unavailable")
        key = f"export:{v.id}:{fmt}"
        previous = next((x for x in db.versions.values() if x.op_batch_id == key), None)
        if previous:
            return a.ExportDocumentResponse(
                export_document_id=previous.document_id,
                blob_sha256=previous.blob_sha256,
                download_url=await db.url(previous),
                target_format=fmt,
                conversion_report=previous.metadata_json["conversion_report"],
            )
        raw = await db.read(v)
        if durable:
            from backend.processing import convert

            data, report = await convert(doc, raw, fmt)
        else:
            data, report = await run_in_threadpool(
                svc.conversion.convert,
                raw,
                source_filename=doc.filename,
                target_format=fmt,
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
        result.metadata_json["source_version"] = str(v.id)
        result.op_batch_id = key
        result.metadata_json["origin"] = "export"
        await db.flush()
        return a.ExportDocumentResponse(
            export_document_id=item.document.id,
            blob_sha256=result.blob_sha256,
            download_url=await db.url(result),
            target_format=fmt,
            conversion_report=report,
        )

    @app.post("/api/editor/config")
    async def config(body: a.EditorConfigRequest) -> a.EditorConfigResponse:
        db = await store.workspace(did=body.document_id)
        doc, v = source(db, body.document_id, body.version_id)
        if not all((svc.editor_url, svc.editor_secret, svc.api_url)):
            raise HTTPException(503, "Editor unavailable")
        if body.mode == "edit" and not doc.role.startswith("target_"):
            raise HTTPException(403)
        key = v.id.hex + "-" + uuid4().hex
        url = await db.url(v)
        if durable:
            async with connect() as conn:
                await conn.execute(
                    "INSERT INTO editor_sessions(key,base,mode,author) VALUES (%s,%s,%s,%s)",
                    (key, v.id, body.mode, body.user_name),
                )
            if url.startswith("/"):
                url = svc.api_url + url
        else:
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
                "url": url,
                "permissions": {"edit": body.mode == "edit"},
            },
            "editorConfig": {
                "mode": body.mode,
                "callbackUrl": svc.api_url + "/api/editor/callback",
                "customization": {"forcesave": True},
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
        if durable:
            saved = await session(body.key)
            if saved["status"] == 2:
                return a.EditorCallbackResponse()
            db = await store.workspace(vid=saved["base"])
            parent, mode = db.versions[saved["base"]], saved["mode"]
        else:
            db = store
            parent, mode = require(db.editor_sessions, body.key)
        if body.status not in (2, 6):
            if durable:
                await session(body.key, body.status)
            return a.EditorCallbackResponse()
        url = urlsplit(body.url or "")
        trusted = [
            urlsplit(origin)
            for origin in (svc.editor_url, svc.editor_internal)
            if origin
        ]
        if (
            mode != "edit"
            or url.scheme not in ("https", "http")
            or not any(
                (url.scheme, url.netloc) == (t.scheme, t.netloc) for t in trusted
            )
        ):
            raise HTTPException(403)
        if svc.fetch_editor:
            data = await svc.fetch_editor(body.url)
        elif svc.editor_internal:
            data = await fetch_save(svc.editor_internal, url)
        else:
            raise HTTPException(503)
        key = f"office:{body.key}:{sha256(data).hexdigest()}"
        for attempt in range(4):
            if any(v.op_batch_id == key for v in db.versions.values()):
                break
            doc = db.docs[parent.document_id]
            _, branch = await db.save(
                doc.matter_id, doc.filename, doc.role, doc.mime_type, data, parent
            )
            branch.op_batch_id = key
            branch.metadata_json.update(
                session=body.key,
                status=body.status,
                author=saved["author"] if durable else "Counsel",
            )
            try:
                await db.flush()
                break
            except Stale:
                db = await store.workspace(vid=parent.id)
        else:
            raise Stale()
        if durable:
            await session(body.key, body.status)
        elif body.status == 2:
            db.editor_sessions.pop(body.key, None)
        return a.EditorCallbackResponse()
