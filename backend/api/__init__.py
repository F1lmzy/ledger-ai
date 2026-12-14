import asyncio
from datetime import timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from packages.contracts import api as a
from packages.contracts import domain as d
from packages.contracts import enums as e

from .office import office_routes
from .state import Services, State, now, require


def create_app(services=None, *, state=None):
    app = FastAPI(title="Ledger AI")
    if state is None and services is None:
        from .preview import ingest_preview

        services = Services(ingest=ingest_preview)
    db = state or State(services)
    app.state.db = db
    svc = db.services
    office_routes(app, db)

    @app.post("/api/matters")
    async def create(body: a.CreateMatterRequest) -> a.MatterResponse:
        expected = body.metadata_json.get("expected_sources", [])
        if not isinstance(expected, list) or not all(
            isinstance(s, str) for s in expected
        ):
            raise HTTPException(422, "expected_sources must be a list of filenames")
        matter = d.Matter(id=uuid4(), created_at=now(), **body.model_dump())
        db.matters[matter.id] = matter
        db.refresh(matter.id)
        return a.MatterResponse(matter=matter)

    @app.post("/api/matters/{mid}/upload-url")
    async def upload_url(
        mid: UUID, body: a.PresignedUploadRequest, request: Request
    ) -> a.PresignedUploadResponse:
        require(db.matters, mid)
        token = uuid4()
        key = f"matters/{mid}/uploads/{token}"
        expires = now() + timedelta(minutes=15)
        if svc.blobs and svc.bucket:
            url = await svc.blobs.presign_put(key, content_type=body.content_type)
            uri = f"r2://{svc.bucket}/{key}"
        else:
            url = str(request.url_for("put_upload", token=token))
            uri = f"file://{key}"
        db.uploads[token] = (mid, uri, expires, body)
        return a.PresignedUploadResponse(
            upload_url=url,
            object_key=key,
            storage_uri=uri,
            expires_at=expires,
            required_headers={"Content-Type": body.content_type},
        )

    @app.put("/api/uploads/{token}")
    async def put_upload(token: UUID, request: Request):
        _, uri, expires, spec = require(db.uploads, token)
        if expires < now() or not uri.startswith("file:"):
            raise HTTPException(403)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > min(spec.byte_size, 100 * 1024 * 1024):
                raise HTTPException(413)
            data.extend(chunk)
        db.staged[token] = bytes(data)
        return Response(status_code=204)

    @app.post("/api/matters/{mid}/documents")
    async def register(
        mid: UUID, body: a.RegisterUploadedDocumentRequest
    ) -> a.UploadDocumentResponse:
        try:
            token = UUID(body.storage_uri.rsplit("/", 1)[-1])
        except ValueError:
            raise HTTPException(422, "Invalid upload token")
        owner, uri, expires, spec = require(db.uploads, token)
        if owner != mid or body.storage_uri != uri or expires < now():
            raise HTTPException(403)
        if body.role.startswith("export_") or (
            spec.filename,
            spec.role,
            spec.byte_size,
        ) != (body.filename, body.role, body.byte_size):
            raise HTTPException(422, "Upload metadata mismatch")
        if uri.startswith("r2:"):
            if not svc.fetch_upload:
                raise HTTPException(503, "Staging reader not configured")
            data = await svc.fetch_upload(uri)
        else:
            data = require(db.staged, token)
        if (
            len(data) != body.byte_size
            or sha256(data).hexdigest() != body.sha256
            or spec.sha256 not in (None, body.sha256)
        ):
            raise HTTPException(422, "Upload integrity mismatch")
        require(db.uploads, token)
        ticket = db.uploads.pop(token)
        try:
            item, v = await db.save(mid, body.filename, body.role, body.mime_type, data)
        except Exception:
            db.uploads[token] = ticket
            raise
        db.staged.pop(token, None)
        return a.UploadDocumentResponse(
            document=item.document, version=v, spans_indexed=len(item.spans)
        )

    @app.get("/api/download/{vid}")
    async def download(vid: UUID):
        v = require(db.versions, vid)
        return Response(
            await db.read(v),
            media_type="application/octet-stream",
            headers={"Content-Disposition": "attachment"},
        )

    @app.get("/api/matters/{mid}/inventory")
    async def inventory(mid: UUID) -> a.MatterInventoryResponse:
        ledger = require(db.ledgers, mid)
        return a.MatterInventoryResponse(
            matter=db.matters[mid],
            documents=[x.document for x in db.current(mid)],
            family_deltas=ledger.family_deltas,
            missing_sources=[
                i.description for i in ledger.issues if i.issue_type == "SOURCE_MISSING"
            ],
        )

    @app.get("/api/matters/{mid}/closing-issues")
    async def closing_issues(mid: UUID):
        from backend.core.ledger.report import report
        require(db.matters, mid)
        return Response(report(db, mid), media_type="text/markdown",
                        headers={"Content-Disposition": "attachment; filename=Closing_Issues_List.md"})

    @app.get("/api/matters/{mid}/ledger")
    async def ledger(mid: UUID) -> a.MatterLedgerResponse:
        return require(db.ledgers, mid)

    @app.post("/api/issues/{iid}/resolve")
    async def resolve(iid: UUID, body: a.ResolveIssueRequest) -> a.ResolveIssueResponse:
        for ledger in db.ledgers.values():
            for issue in ledger.issues:
                if issue.id == iid:
                    issue.resolution_json = body.model_dump(mode="json")
                    issue.state = body.state
                    issue.updated_at = now()
                    return a.ResolveIssueResponse(issue=issue)
        raise HTTPException(404)

    @app.get("/api/documents/{did}/versions/{v}/review")
    async def review(did: UUID, v: str) -> a.DocumentReviewResponse:
        version = next(
            (
                x
                for x in db.versions.values()
                if x.document_id == did and v in (str(x.id), str(x.version_num))
            ),
            None,
        )
        if not version:
            raise HTTPException(404)
        item = db.index[version.id]
        ledger = db.ledgers[item.document.matter_id]
        clauses = []
        for clause in item.clauses:
            linked = [i.id for i in ledger.issues if i.anchor_id == clause.anchor.id]
            ids = list(dict.fromkeys([*clause.linked_issue_ids, *linked]))
            clauses.append(clause.model_copy(update={"linked_issue_ids": ids}))
        return a.DocumentReviewResponse(
            document=item.document,
            version=version,
            clauses=clauses,
            download_url=await db.url(version),
        )

    @app.get("/api/sources/{vid}/spans/{sid}")
    async def span(vid: UUID, sid: UUID, quote: str = "") -> a.SpanDetailResponse:
        item = require(db.index, vid)
        for s in item.spans:
            if s.id == sid:
                if quote:
                    from backend.core.evidence import align_quote, _location
                    offsets = align_quote(s.text, quote)
                    if not offsets:
                        raise HTTPException(422, "Quotation not found")
                    loc = _location(s,*offsets)["locator"]
                    s = d.SourceSpan.model_validate({**s.model_dump(), "locator":loc})
                crop = getattr(s.locator, "crop_blob_sha256", None)
                crop_url = (
                    await svc.blobs.presign_get(crop) if svc.blobs and crop else None
                )
                return a.SpanDetailResponse(
                    span=s,
                    crop_image_url=crop_url,
                    document_id=item.document.id,
                    filename=item.document.filename,
                    source_download_url=await db.url(db.versions[vid]),
                )
        raise HTTPException(404)

    @app.post("/api/matters/{mid}/runs")
    async def start(
        mid: UUID, body: a.StartRunRequest, tasks: BackgroundTasks
    ) -> a.RunResponse:
        doc = require(db.docs, body.target_document_id)
        if doc.matter_id != mid or not doc.role.startswith("target_"):
            raise HTTPException(422, "Invalid target")
        if svc.workflows:
            run = await svc.workflows.start_drafting_run(
                matter_id=mid, **body.model_dump()
            )
        else:
            if body.mode != "audit_only" and not svc.agent_factory:
                raise HTTPException(503, "Drafting engine not configured")
            run = d.WorkflowRun(
                id=uuid4(),
                workflow_id=str(uuid4()),
                matter_id=mid,
                target_document_id=doc.id,
                created_at=now(),
                updated_at=now(),
            )
            tasks.add_task(db.execute, run, body)
        db.runs[run.id] = run
        return a.RunResponse(run=run)

    async def status(rid):
        if svc.workflows:
            return await svc.workflows.get_run_status(rid)
        return require(db.runs, rid)

    @app.get("/api/runs/{rid}")
    async def run_status(rid: UUID) -> a.RunResponse:
        return a.RunResponse(run=await status(rid))

    @app.get("/api/runs/{rid}/events")
    async def events(rid: UUID, last_event_id: int = Header(0, ge=0)):
        await status(rid)

        async def stream():
            cursor = last_event_id
            while True:
                run = await status(rid)
                batch = (
                    await svc.events_after(run.workflow_id, cursor)
                    if svc.events_after
                    else db.events[rid]
                )
                for event in batch:
                    if event.id > cursor and event.workflow_id == run.workflow_id:
                        cursor = event.id
                        yield f"id: {cursor}\nevent: {event.event_type.value}\ndata: {event.model_dump_json()}\n\n"
                if run.status in (
                    e.RunStatus.COMPLETED,
                    e.RunStatus.FAILED,
                    e.RunStatus.CANCELLED,
                ):
                    return
                await asyncio.sleep(0.25)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
