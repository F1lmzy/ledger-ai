"""Only a staged durable PDF registration can authorize raster disclosure."""

import json
import tempfile
from contextvars import ContextVar
from pathlib import Path

from fastapi import HTTPException

from backend.access import actor, check
from backend.core.storage.ledger import one
from backend.processing import capacity, execute
from backend.raster import receive
from backend.workflows.budget import Exhausted, UnknownCost
from backend.workflows.gateway import Denied
from backend.workflows.policy import resolve
from backend.workflows.runner import connect
from backend.workflows.scan_journal import transcribe
from backend.workflows.vision import LiveUnavailable, settings

registration = ContextVar("registration", default=None)


async def prepare(doc, data, destination, *, index_root=None):
    ticket = registration.get()
    if not ticket or not doc.filename.lower().endswith(".pdf"):
        return False
    token = ticket["token"]

    async def authorize(conn):
        await check(conn, doc.matter_id, lock=True)
        policy = await resolve(conn, actor().org)
        if policy.revision != ticket["ocr_revision"] and policy.ocr != "replay":
            raise HTTPException(409, "OCR permission changed. Stage a new upload.")
        if not await one(
            conn, """SELECT token FROM upload_tickets
            WHERE token=%s AND grant_id=%s AND matter_id=%s AND digest=%s
            AND expires>clock_timestamp() AND result IS NULL FOR SHARE""",
            token, actor().grant_id, doc.matter_id, doc.original_blob_sha256,
        ):
            raise HTTPException(409, "Upload no longer active")
        return policy

    async with connect() as conn:
        policy = await authorize(conn)
    if policy.ocr == "replay":
        return False
    action = "index_or_render" if index_root is not None else "render"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        try:
            async with capacity.reserve():
                await execute(root, doc, data, action)
        except TimeoutError:
            raise HTTPException(503, "Processor busy") from None
        if index_root is not None and (root / "report").exists() and (root / "report").read_bytes() == b"index":
            (root / "result").replace(index_root / "result")
            for blob in root.glob("blob-*"):
                blob.replace(index_root / blob.name)
            return True
        try:
            images = receive(root, doc, data)
        except (ValueError, OSError):
            raise HTTPException(422, "Invalid scan output") from None

    results = {}
    for image, png in images.values():
        try:
            _, revision, _, _ = settings(policy.ocr)
            raw = await transcribe(token, policy, image.digest, png, authorize)
            results[image.digest] = {"raw": raw, "revision": revision}
        except Exhausted:
            results[image.digest] = {"error": "budget"}
        except (LiveUnavailable, TimeoutError, UnknownCost):
            results[image.digest] = {"error": "unavailable"}
        except (Denied, PermissionError):
            raise HTTPException(409, "OCR permission changed") from None
    destination.write_bytes(json.dumps(results, ensure_ascii=False).encode())
    return False
