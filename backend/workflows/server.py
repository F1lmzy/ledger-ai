"""Infrastructure routes wrap the application ASGI app."""

import asyncio
import hmac
import os
import time
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from backend.core.storage import EditConflict, LocalBlobStore, blob_store
from backend.core.storage.blobs import digest, staging

from .runner import connect, load, step

app = load(os.environ["API_APP"]) if os.getenv("API_APP") else FastAPI()
store = blob_store()


@app.exception_handler(EditConflict)
async def conflict(request, error):
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.get("/_health")
async def health():
    async with await connect() as db:
        await db.execute("SELECT 1 FROM drafting_plans LIMIT 1")
    return {"ok": True}


@app.post("/_internal/step/{run_id}/{index}")
async def execute(request: Request, run_id: UUID, index: int):
    token = os.getenv("WORKFLOW_TOKEN")
    if not token or not hmac.compare_digest(
        request.headers.get("authorization", ""), "Bearer " + token
    ):
        raise HTTPException(403)
    return {"done": await step(str(run_id), index)}


@app.api_route("/_blobs/{key:path}", methods=["GET", "PUT"])
async def transfer(request: Request, key: str, exp: int, sig: str):
    if not isinstance(store, LocalBlobStore) or exp <= time.time():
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
