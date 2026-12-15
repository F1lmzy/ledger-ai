import os
from datetime import timedelta
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
from fastapi import Header, HTTPException, Response
from starlette.concurrency import run_in_threadpool

from backend import access
from backend.core.storage.ledger import one
from backend.workflows.runner import connect
from packages.contracts import api as a

from .persistence import Stale
from .state import require, now


async def fetch_save(origin, url):
    if not url.path.startswith("/cache/") or "\\" in url.path:
        raise HTTPException(403)
    headers = {}
    if secret := os.getenv("OFFICE_FETCH_TOKEN"):
        headers["Authorization"] = "Bearer " + secret
    target = origin.rstrip("/") + url.path + "?" + url.query
    async with httpx.AsyncClient(
        timeout=60, follow_redirects=False, trust_env=False
    ) as client:
        async with client.stream("GET", target, headers=headers) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > 100 * 1024 * 1024:
                    raise HTTPException(413)
                data.extend(chunk)
            return bytes(data)


async def session(key, status=None):
    async with connect() as conn:
        row = await one(
            conn,
            """SELECT e.*,d.matter_id FROM editor_sessions e
            JOIN document_versions v ON e.base=v.id JOIN documents d ON v.document_id=d.id
            WHERE key=%s AND expires>now() FOR UPDATE OF e""",
            key,
        )
        if not row:
            raise HTTPException(404)
        await access.delegated(
            conn,
            row["grant_id"],
            row["matter_id"],
            "editor",
            row["mode"] == "edit",
            row["expires"],
        )
        if status is not None and row["status"] != 2:
            await conn.execute(
                """UPDATE editor_sessions SET status=%s,updated_at=now()
                WHERE key=%s""",
                (status, key),
            )
            await access.audit(conn, "editor.status", row["base"])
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
            from backend import telemetry as tel

            tel.metrics.inc("ledger_legal_gate_total", op="legal.export", gate="unsupported_format")
            tel.emit("legal.export", "unsupported", gate="unsupported_format")
            raise HTTPException(422, "Unsupported conversion")
        if not svc.conversion:
            raise HTTPException(503, "Conversion engine unavailable")
        key = f"review-export:{v.id}:{fmt}"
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

            pinned = doc.model_copy(update={"head_version_id": v.id})
            data, report = await convert(pinned, raw, fmt)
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
            from backend import telemetry as tel

            tel.metrics.inc("ledger_legal_gate_total", op="legal.export", gate="conversion_crash")
            tel.emit("legal.export", "dependency_error", gate="conversion_crash")
            raise HTTPException(502, "Invalid conversion report")
        name = f"review-draft-{v.id}.{fmt}"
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
        if durable:
            access.actor().write = body.mode == "edit"
            body.user_id = str(access.actor().principal)
            body.user_name = access.actor().display_name
        db = (
            await store.document(did=body.document_id, vid=body.version_id)
            if durable else await store.workspace(did=body.document_id)
        )
        doc, v = source(db, body.document_id, body.version_id)
        if not all((svc.editor_url, svc.editor_secret, svc.api_url)):
            raise HTTPException(503, "Editor unavailable")
        if body.mode == "edit" and not doc.role.startswith("target_"):
            raise HTTPException(403)
        key = v.id.hex + "-" + uuid4().hex
        if durable:
            expires = now() + timedelta(minutes=30)
            async with connect() as conn:
                await access.check(conn, db.mid, lock=True)
                await conn.execute(
                    """INSERT INTO editor_sessions(key,base,mode,author,grant_id,expires)
                    VALUES (%s,%s,%s,%s,%s,%s)""",
                    (
                        key,
                        v.id,
                        body.mode,
                        body.user_name,
                        access.actor().grant_id,
                        expires,
                    ),
                )
                await access.audit(conn, "editor.open", v.id)
            ticket = jwt.encode(
                dict(aud="source", key=key, exp=now() + timedelta(minutes=5)),
                svc.editor_secret,
                algorithm="HS256",
            )
            url = svc.api_url + "/api/editor/source?ticket=" + ticket
        else:
            db.editor_sessions[key] = (v, body.mode)
            url = await db.url(v)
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
            token=jwt.encode(
                {**settings, "exp": expires} if durable else settings,
                svc.editor_secret,
                algorithm="HS256",
            ),
        )

    @app.get("/api/editor/source")
    async def editor_source(ticket: str):
        if not durable or not svc.editor_secret:
            raise HTTPException(404)
        try:
            claims = jwt.decode(
                ticket,
                svc.editor_secret,
                algorithms=["HS256"],
                audience="source",
                options={"require": ["exp", "key"]},
            )
        except jwt.InvalidTokenError:
            raise HTTPException(401) from None
        saved = await session(claims["key"])
        if saved["status"] == 2:
            raise HTTPException(404)
        db = await store.document(vid=saved["base"])
        from backend.processing import released

        return Response(
            await released(db, db.versions[saved["base"]]),
            media_type="application/octet-stream",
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
        saving = body.status in (2, 6)
        if durable:
            saved = await session(body.key, None if saving else body.status)
            if not saving or saved["status"] == 2:
                return a.EditorCallbackResponse()
            db = await store.workspace(vid=saved["base"])
            parent, mode = db.versions[saved["base"]], saved["mode"]
        else:
            db = store
            parent, mode = require(db.editor_sessions, body.key)
            if not saving:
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
                if durable:
                    await session(body.key, body.status)
                break
            doc = db.docs[parent.document_id]
            _, branch = await db.save(
                doc.matter_id, doc.filename, doc.role, doc.mime_type, data, parent
            )
            if durable:
                db.editor_save = (body.key, body.status)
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
        if not durable and body.status == 2:
            db.editor_sessions.pop(body.key, None)
        return a.EditorCallbackResponse()
