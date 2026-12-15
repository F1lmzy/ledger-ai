import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from docx import Document

from backend.processing import isolated_ingest
from packages.contracts import DocumentRecord


def sample():
    stream = BytesIO()
    word = Document()
    word.add_paragraph("Synthetic marker")
    word.save(stream)
    data = stream.getvalue()
    return DocumentRecord(
        id=uuid4(), matter_id=uuid4(), head_version_id=uuid4(),
        filename="test.docx", role="target_docx",
        created_at=datetime.now(timezone.utc),
        original_blob_sha256=sha256(data).hexdigest(),
    ), data


def test_index_boundary():
    from backend.app import MemoryBlobStore

    doc, data = sample()
    item = asyncio.run(isolated_ingest(MemoryBlobStore())(doc, data))
    assert item.document == doc
    assert item.clauses[0].accepted_text == "Synthetic marker"
