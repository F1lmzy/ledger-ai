"""Run in the trusted runtime, never in the document image itself."""

import asyncio
import json
import tempfile
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from docx import Document

from backend.processing import execute, output
from packages.contracts import DocumentRecord


async def probe():
    stream = BytesIO()
    Document().save(stream)
    data = stream.getvalue()
    a, b = uuid4().hex, uuid4().hex

    async def run(own, peer, marker):
        doc = DocumentRecord(
            id=uuid4(), matter_id=uuid4(), head_version_id=uuid4(),
            role="target_docx", filename="probe.docx", created_at=datetime.now(timezone.utc),
            original_blob_sha256=sha256(data).hexdigest(),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "operation").write_text("\n".join([own, peer, marker]))
            await execute(root, doc, data, "probe")
            return json.loads(output(root / "result", 1024))

    with tempfile.NamedTemporaryFile() as marker:
        async with asyncio.TaskGroup() as pair:
            first = pair.create_task(run(a, b, marker.name))
            second = pair.create_task(run(b, a, marker.name))
        left, right = first.result(), second.result()
    if max(left["start"], right["start"]) >= min(left["end"], right["end"]):
        raise RuntimeError("No probe overlap")
    return [left, right]


_valid_until = 0.0
_evidence = None
_lock = asyncio.Lock()


async def ready():
    """Avoid spawning two containers on every orchestrator poll."""
    from time import monotonic
    from fastapi import HTTPException

    global _valid_until, _evidence
    async with _lock:
        if monotonic() < _valid_until:
            return _evidence
        try:
            async with asyncio.timeout(30):
                _evidence = await probe()
        except Exception:
            raise HTTPException(503, "Document isolation unavailable") from None
        _valid_until = monotonic() + 300
        return _evidence


if __name__ == "__main__":
    print(json.dumps(asyncio.run(probe())))
