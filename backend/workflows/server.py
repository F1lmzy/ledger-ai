"""Infrastructure routes wrap the application ASGI app."""

import asyncio
import hmac
import os
import time
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from backend.core.storage import EditConflict, LocalBlobStore, blob_store
from backend.core.storage.blobs import digest, staging
from backend.core.storage.ledger import one

from .runner import connect, load, connections
from backend.access import validate_environment
from backend.workflows.jobs import advance

validate_environment()

app = load(os.environ["API_APP"]) if os.getenv("API_APP") else FastAPI()
store = blob_store()
_boot = uuid4().hex


@app.exception_handler(EditConflict)
async def conflict(request, error):
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.get("/_live")
async def live():
    return {"ok": True}


@app.get("/_internal/metrics")
async def internal_metrics(request: Request, format: str = "prom"):
    from backend import telemetry as tel

    token = os.getenv("STEP_TOKEN")
    if os.getenv("LEDGER_ENV") != "local":
        if not token or not hmac.compare_digest(
            request.headers.get("authorization", ""), "Bearer " + token
        ):
            raise HTTPException(403)
    if format == "json":
        return JSONResponse(tel.metrics.snapshot())
    return Response(tel.metrics.prometheus(), media_type="text/plain; version=0.0.4")


@app.get("/_health")
async def health():
    async with connect() as db:
        from backend.catalog import capabilities, COLUMNS

        rows = await (await db.execute(COLUMNS)).fetchall()
        if not all(capabilities({row["capability"] for row in rows}).values()):
            raise HTTPException(503, "Incomplete database upgrade")
        if os.getenv("EXPECTED_PROJECT"):
            clauses = [
                """SELECT 1 WHERE has_table_privilege('distribution_approvals','DELETE')
                OR has_any_column_privilege('distribution_approvals','UPDATE')
                OR NOT has_table_privilege('distribution_approvals','INSERT')"""
            ]
            if os.getenv("ALLOW_REMOTE_POLICY") != "1":
                clauses.insert(
                    0,
                    "SELECT 1 FROM organizations WHERE provider <> 'offline' OR ocr_provider <> 'offline'",
                )
            unsafe = await db.execute(" UNION ALL ".join(clauses))
            if await unsafe.fetchone():
                raise HTTPException(503, "Unsafe rehearsal policy or privileges")
    if isinstance(store, LocalBlobStore):
        store.root.mkdir(parents=True, exist_ok=True)
        if not os.access(store.root, os.R_OK | os.W_OK):
            raise HTTPException(503, "Blob storage unavailable")
    else:
        await store.exists("0" * 64)
    from backend.processing import capacity
    from backend.probe import ready

    challenge = None
    if os.getenv("USE_DURABLE_WORKFLOWS") == "1":
        challenge = await ready()

    return {
        "boot": _boot if os.getenv("EXPECTED_PROJECT") else None,
        "isolation": challenge if os.getenv("EXPECTED_PROJECT") else None,
        "processing": capacity.active,
        "processing_peak": capacity.peak,
        "connections": connections.active,
        "peak": connections.peak,
        "ok": True,
        "database": "ready",
        "storage": type(store).__name__,
        "durable": os.getenv("USE_DURABLE_WORKFLOWS") == "1",
        "editor_callback": bool(
            os.getenv("EDITOR_API_URL") and os.getenv("ONLYOFFICE_INTERNAL_URL")
        ),
    }


@app.post("/_internal/step/{run_id}/{index}")
async def execute(request: Request, run_id: UUID, index: int):
    token = os.getenv("STEP_TOKEN")
    if not token or not hmac.compare_digest(
        request.headers.get("authorization", ""), "Bearer " + token
    ):
        raise HTTPException(403)
    async with connect() as conn:
        if index not in (-1, 0, 1) or not await one(
            conn,
            """SELECT 1 FROM run_snapshots JOIN workflow_runs ON run_id=id
            WHERE id=%s AND matter_id=%s AND generation=%s""",
            run_id,
            UUID(request.headers["x-matter"]),
            int(request.headers["x-generation"]),
        ):
            raise HTTPException(404)
    from backend import telemetry as tel

    cp = "terminal" if index == -1 else (str(index) if index in (0, 1) else "other")
    tel.emit("dispatch.deliver", "ok", correlation=request.headers.get("x-request-id"), checkpoint=cp)
    return {"done": await advance(run_id, index)}


@app.api_route("/_blobs/{key:path}", methods=["GET", "PUT"])
async def transfer(request: Request, key: str, exp: int, sig: str):
    if (
        os.getenv("USE_DURABLE_WORKFLOWS") == "1"
        or not isinstance(store, LocalBlobStore)
        or exp <= time.time()
    ):
        raise HTTPException(403)
    put = request.method == "PUT"
    mime = request.headers.get("content-type", "") if put else ""
    expected = store.signature(request.method, key, mime, exp)
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(403)
    try:
        if put:
            await asyncio.to_thread(
                store.write, staging(key), await request.body(), mime
            )
            return Response(status_code=204)
        return Response(
            await store.get_bytes(digest(key)), media_type="application/octet-stream"
        )
    except FileNotFoundError:
        raise HTTPException(404)
    except ValueError:
        raise HTTPException(409)
