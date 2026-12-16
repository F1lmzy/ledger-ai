import asyncio
import os
from datetime import timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import (
    Depends,
    BackgroundTasks,
    FastAPI,
    Header,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import StreamingResponse

from packages.contracts import api as a
from packages.contracts import domain as d
from packages.contracts import enums as e

from .office import office_routes
from .state import Services, State, now, require
from .workbook import workbook_routes


def create_app(services=None, *, state=None):
    from contextlib import asynccontextmanager

    if state is None and services is None:
        from .preview import ingest_preview

        services = Services(ingest=ingest_preview)
    store = state or State(services)
    svc = store.services
    durable = bool(getattr(svc.workflows, "persistent", False))
    if durable:
        from .persistence import Repository

        store = Repository(svc)

    @asynccontextmanager
    async def lifespan(app):
        async def fenced_dispatch():
            if os.getenv("EXPECTED_PROJECT"):
                from backend.workflows.server import health

                await health()
            await svc.workflows.dispatch_pending()

        dispatcher = asyncio.create_task(fenced_dispatch()) if durable else None
        try:
            yield
        finally:
            if dispatcher:
                dispatcher.cancel()
                await asyncio.gather(dispatcher, return_exceptions=True)

    from backend import access, admission

    app = FastAPI(
        title="Ledger AI",
        lifespan=lifespan,
        dependencies=[Depends(access.authorize), Depends(admission.admit)] if durable else [],
    )
    if durable:
        app.add_middleware(access.Boundary)
        from fastapi.exceptions import RequestValidationError
        from fastapi.responses import JSONResponse

        @app.exception_handler(RequestValidationError)
        async def invalid(request, error):
            return JSONResponse({"detail": "Invalid request parameters"}, 422)

        from .workspace import routes

        routes(app, store)
        from . import readings

        readings.routes(app, store)
        from . import approval

        approval.routes(app, store)
        if os.getenv("ASYNC_INGESTION") == "1":
            from . import ingestions

            ingestions.routes(app, store)
    elif svc.agent_factory and not svc.workflows:
        from .collaboration import offline_terms

        offline_terms(app, store)
    app.state.db = store
    office_routes(app, store)
    workbook_routes(app, store)
    from .proposals import proposal_routes

    proposal_routes(app, store)
    from .llm import llm_routes

    llm_routes(app, store)
    from .source_control import source_control_routes

    source_control_routes(app, store)

    @app.post("/api/matters")
    async def create(body: a.CreateMatterRequest) -> a.MatterResponse:
        expected = body.metadata_json.get("expected_sources", [])
        if not isinstance(expected, list) or not all(
            isinstance(s, str) for s in expected
        ):
            raise HTTPException(422, "expected_sources must be a list of filenames")
        matter = d.Matter(id=uuid4(), created_at=now(), **body.model_dump())
        if durable:
            await store.create(matter)
        else:
            store.matters[matter.id] = matter
            store.refresh(matter.id)
        return a.MatterResponse(matter=matter)

    @app.post("/api/matters/{mid}/upload-url")
    async def upload_url(
        mid: UUID, body: a.PresignedUploadRequest, request: Request
    ) -> a.PresignedUploadResponse:
        if not durable:
            require(store.matters, mid)
        token = uuid4()
        key = f"matters/{mid}/uploads/{token}"
        expires = now() + timedelta(minutes=15)
        if durable:
            from backend.processing import validate_spec

            validate_spec(body)
            url = f"/api/uploads/{token}"
            uri = f"r2://{svc.bucket}/{key}" if svc.bucket else f"file://{key}"
            await store.issue(token, mid, uri, expires, body)
        else:
            if svc.blobs and svc.bucket:
                url = await svc.blobs.presign_put(key, content_type=body.content_type)
                uri = f"r2://{svc.bucket}/{key}"
            else:
                url = str(request.url_for("put_upload", token=token))
                uri = f"file://{key}"
            store.uploads[token] = (mid, uri, expires, body)
        return a.PresignedUploadResponse(
            upload_url=url,
            object_key=key,
            storage_uri=uri,
            expires_at=expires,
            required_headers={"Content-Type": body.content_type},
        )

    @app.put("/api/uploads/{token}")
    async def put_upload(token: UUID, request: Request):
        if durable:
            ticket, spec = await store.ticket(token)
            uri, expires = ticket["uri"], ticket["expires"]
        else:
            _, uri, expires, spec = require(store.uploads, token)
        if expires < now() or (not durable and not uri.startswith("file:")):
            raise HTTPException(403)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > min(spec.byte_size, 100 * 1024 * 1024):
                raise HTTPException(413)
            data.extend(chunk)
        if durable:
            if (
                len(data) != spec.byte_size
                or request.headers.get("content-type") != spec.content_type
                or sha256(data).hexdigest() != spec.sha256
            ):
                raise HTTPException(422, "Upload size, type or digest mismatch")
            enqueue = (
                os.getenv("ASYNC_INGESTION") == "1"
                and request.headers.get("prefer") == "respond-async"
            )
            await store.stage(token, bytes(data), enqueue=enqueue)
            if enqueue:
                return JSONResponse({"token": str(token)}, status_code=202)
        else:
            store.staged[token] = bytes(data)
        return Response(status_code=204)

    @app.post("/api/matters/{mid}/documents")
    async def register(
        mid: UUID, body: a.RegisterUploadedDocumentRequest
    ) -> a.UploadDocumentResponse:
        try:
            token = UUID(body.storage_uri.rsplit("/", 1)[-1])
        except ValueError:
            raise HTTPException(422, "Invalid upload token")
        if durable:
            issued, spec = await store.ticket(token)
            if issued["ingest_state"] is not None:
                raise HTTPException(409, "Use ingestion status for queued uploads")
            owner, uri, expires = issued["matter_id"], issued["uri"], issued["expires"]
        else:
            owner, uri, expires, spec = require(store.uploads, token)
        if owner != mid or body.storage_uri != uri or expires < now():
            raise HTTPException(403)
        if body.role.startswith("export_") or (
            spec.filename,
            spec.role,
            spec.byte_size,
        ) != (body.filename, body.role, body.byte_size):
            raise HTTPException(422, "Upload metadata mismatch")
        if durable:
            if body.mime_type != spec.content_type or issued["digest"] != body.sha256:
                raise HTTPException(422, "Upload not staged or metadata mismatch")
            # PUT checked the ticket and size; get_bytes verifies the stored digest.
            data = await svc.blobs.get_bytes(body.sha256)
            return await store.register(mid, issued, body, data)
        if uri.startswith("r2:"):
            if not svc.fetch_upload:
                raise HTTPException(503, "Staging reader not configured")
            data = await svc.fetch_upload(uri)
        else:
            data = require(store.staged, token)
        if (
            len(data) != body.byte_size
            or sha256(data).hexdigest() != body.sha256
            or spec.sha256 not in (None, body.sha256)
        ):
            raise HTTPException(422, "Upload integrity mismatch")
        db = store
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
        db = await store.workspace(vid=vid)
        v = require(db.versions, vid)
        disposition = "attachment"
        if v.op_batch_id and v.op_batch_id.startswith("review-export:"):
            disposition += f'; filename="{db.docs[v.document_id].filename}"'
        from backend.processing import released

        data = await released(db, v) if store.services.workflows else await db.read(v)
        return Response(
            data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": disposition},
        )

    @app.get("/api/matters/{mid}/inventory")
    async def inventory(mid: UUID) -> a.MatterInventoryResponse:
        db = await store.workspace(mid=mid)
        ledger = require(db.ledgers, mid)
        return a.MatterInventoryResponse(
            matter=db.matters[mid],
            documents=[x for x in db.docs.values() if x.matter_id == mid],
            family_deltas=ledger.family_deltas,
            missing_sources=[
                i.description for i in ledger.issues if i.issue_type == "SOURCE_MISSING"
            ],
        )

    @app.get("/api/matters/{mid}/financing-preview")
    async def financing_preview(mid: UUID):
        from backend.core.financing.preview import matter_preview

        db = await store.workspace(mid=mid, heads=True)
        require(db.ledgers, mid)
        return matter_preview(db, mid).model_dump(mode="json")

    @app.get("/api/matters/{mid}/closing-issues")
    async def closing_issues(mid: UUID):
        from backend.core.ledger.report import report

        db = await store.workspace(mid=mid, heads=True)
        require(db.matters, mid)
        return Response(
            report(db, mid),
            media_type="text/markdown",
            headers={
                "Content-Disposition": "attachment; filename=Closing_Issues_List.md"
            },
        )

    @app.get("/api/matters/{mid}/ledger")
    async def ledger(mid: UUID) -> a.MatterLedgerResponse:
        db = await store.workspace(mid=mid)
        return require(db.ledgers, mid)

    @app.post("/api/issues/{iid}/resolve")
    async def resolve(iid: UUID, body: a.ResolveIssueRequest) -> a.ResolveIssueResponse:
        from .decisions import resolve_issue

        db = await store.workspace(iid=iid, heads=True)
        for ledger in db.ledgers.values():
            for issue in ledger.issues:
                if issue.id != iid:
                    continue
                who = access.actor() if durable else None
                principal = str(who.principal) if who else body.resolved_by
                display = who.display_name if who else body.resolved_by
                decision, changed = resolve_issue(
                    db, ledger, issue, body, principal=principal, display_name=display
                )
                dec_dump = decision.model_dump(mode="json")
                if not changed:
                    return a.ResolveIssueResponse(issue=issue, decision=dec_dump)
                payload = body.model_dump(mode="json")
                payload["resolved_by"] = display
                payload["selected_value"] = decision.selected_value
                payload["decision"] = dec_dump
                issue.resolution_json = payload
                issue.state = decision.state
                issue.updated_at = decision.decided_at
                review = {"issue": issue.model_dump(mode="json"), "decision": dec_dump}
                if who:
                    review["actor"] = principal
                db.reviews.append(review)
                await db.flush()
                return a.ResolveIssueResponse(issue=issue, decision=dec_dump)
        raise HTTPException(404)

    @app.get("/api/documents/{did}/versions/{v}/review")
    async def review(did: UUID, v: str) -> a.DocumentReviewResponse:
        db = await store.workspace(did=did)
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
        if durable:
            db = await store.workspace(vid=version.id)
        item = db.index[version.id]
        ledger = db.ledgers[item.document.matter_id]
        clauses = []
        review_links = version.metadata_json.get("review_links", {})
        for clause in item.clauses:
            inherited = review_links.get(str(clause.anchor.id), {}).get("issues", [])
            linked = [
                i.id for i in ledger.issues
                if i.anchor_id == clause.anchor.id or (inherited and str(i.id) in inherited)
            ]
            ids = list(dict.fromkeys([*clause.linked_issue_ids, *linked]))
            clauses.append(clause.model_copy(update={"linked_issue_ids": ids}))
        from .review import approved_fills

        dependencies = None
        if item.document.role == "target_docx" and (durable or (svc.agent_factory and not svc.workflows)):
            from .collaboration import fingerprint

            dependencies = fingerprint(db, did)
        return a.DocumentReviewResponse(
            approved_fill_anchors=approved_fills(db, version),
            edit_dependencies=dependencies,
            document=item.document,
            version=version,
            clauses=clauses,
            download_url=await db.url(version),
        )

    @app.get("/api/sources/{vid}/spans/{sid}")
    async def span(vid: UUID, sid: UUID, quote: str = "") -> a.SpanDetailResponse:
        db = await store.workspace(vid=vid)
        item = require(db.index, vid)
        for s in item.spans:
            if s.id == sid:
                if quote:
                    from backend.core.evidence import _location, align_quote

                    offsets = align_quote(s.text, quote)
                    if not offsets:
                        raise HTTPException(422, "Quotation not found")
                    loc = _location(s, *offsets)["locator"]
                    s = d.SourceSpan.model_validate({**s.model_dump(), "locator": loc})
                crop = getattr(s.locator, "crop_blob_sha256", None)
                crop_url = None
                if crop and durable:
                    crop_url = f"/api/sources/{vid}/spans/{sid}/crop"
                elif crop and svc.blobs:
                    crop_url = await svc.blobs.presign_get(crop)
                return a.SpanDetailResponse(
                    span=s,
                    crop_image_url=crop_url,
                    document_id=item.document.id,
                    filename=item.document.filename,
                    source_download_url=await db.url(db.versions[vid]),
                )
        raise HTTPException(404)

    @app.get("/api/sources/{vid}/spans/{sid}/crop")
    async def crop_image(vid: UUID, sid: UUID):
        db = await store.workspace(vid=vid)
        for item in require(db.index, vid).spans:
            if item.id == sid and (
                digest := getattr(item.locator, "crop_blob_sha256", None)
            ):
                return Response(
                    await svc.blobs.get_bytes(digest), media_type="image/png"
                )
        raise HTTPException(404)

    @app.post("/api/matters/{mid}/runs")
    async def start(
        mid: UUID,
        body: a.StartRunRequest,
        tasks: BackgroundTasks,
        policy_revision: int | None = None,
        idempotency_key: UUID | None = Header(None),
    ) -> a.RunResponse:
        db = await store.workspace(mid=mid)
        doc = require(db.docs, body.target_document_id)
        if doc.matter_id != mid or not doc.role.startswith("target_"):
            raise HTTPException(422, "Invalid target")
        if (body.workbook or body.workbook_scope) and doc.role != "target_xlsx":
            raise HTTPException(422, "Workbook input requires an Excel target")
        if (
            durable
            and doc.role == "target_xlsx"
            and body.mode != "audit_only"
            and not (body.workbook or body.workbook_scope)
        ):
            raise HTTPException(
                422,
                "Excel drafts support audit_only or an explicit draft_only workbook input",
            )
        if durable:
            run = await svc.workflows.enqueue(
                db, body, idempotency_key, expected_revision=policy_revision
            )
        elif svc.workflows:
            run = await svc.workflows.start_drafting_run(
                matter_id=mid,
                **body.model_dump(exclude={"instruction", "workbook", "workbook_scope"}),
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
            try:
                return await svc.workflows.get_run_status(rid)
            except KeyError:
                raise HTTPException(404)
        return require(store.runs, rid)

    @app.get("/api/runs/{rid}")
    async def run_status(rid: UUID) -> a.RunResponse:
        return a.RunResponse(run=await status(rid))

    @app.get("/api/runs/{rid}/events")
    async def events(rid: UUID, last_event_id: int = Header(0, ge=0)):
        await status(rid)

        async def stream():
            from backend import telemetry as tel
            import time as _time

            cursor = last_event_id
            loop = asyncio.get_running_loop()
            started, sent_events, sent_bytes, disconnected = _time.monotonic(), 0, 0, False
            try:
                while True:
                    if durable and not await access.still_assigned():
                        return
                    checked_at = loop.time()
                    run = await status(rid)
                    batch = (
                        await svc.events_after(run.workflow_id, cursor)
                        if svc.events_after
                        else store.events[rid]
                    )
                    for event in batch:
                        if durable and loop.time() - checked_at >= 0.25:
                            if not await access.still_assigned():
                                return
                            checked_at = loop.time()
                        if event.id > cursor and event.workflow_id == run.workflow_id:
                            cursor = event.id
                            frame = f"id: {cursor}\nevent: {event.event_type.value}\ndata: {event.model_dump_json()}\n\n"
                            sent_events += 1
                            sent_bytes += len(frame.encode())
                            yield frame
                    if run.status in (
                        e.RunStatus.COMPLETED,
                        e.RunStatus.FAILED,
                        e.RunStatus.CANCELLED,
                    ):
                        return
                    await asyncio.sleep(0.25)
            except asyncio.CancelledError:
                disconnected = True
                raise
            finally:
                tel.emit(
                    "http.sse",
                    "client_error" if disconnected else "ok",
                    duration_ms=(_time.monotonic() - started) * 1000.0,
                    correlation=access.correlation.get(),
                    fields={"events": sent_events, "bytes": sent_bytes, "disconnect": disconnected},
                    route="events",
                    status_class="disconnect" if disconnected else "2xx",
                )

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
