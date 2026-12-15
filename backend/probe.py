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
        left, right = await asyncio.gather(run(a, b, marker.name), run(b, a, marker.name))
    if max(left["start"], right["start"]) >= min(left["end"], right["end"]):
        raise RuntimeError("No probe overlap")
    return [left, right]


if __name__ == "__main__":
    print(json.dumps(asyncio.run(probe())))
