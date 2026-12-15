import asyncio

import pytest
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
    assert item.document.id == doc.id
    assert item.clauses[0].accepted_text == "Synthetic marker"


def test_cross_matter_and_modified_inputs(tmp_path):
    from backend.job import Job, Receipt

    doc, data = sample()
    (tmp_path / "input").write_bytes(data)
    job = Job.pin(tmp_path, doc, "index")
    wrong = job.model_copy(update={"matter": uuid4()})
    with pytest.raises(ValueError):
        job.accept(Receipt(job=wrong).model_dump_json())
    (tmp_path / "input").write_bytes(b"changed")
    with pytest.raises(ValueError):
        job.validate_input(tmp_path, doc, "index")
