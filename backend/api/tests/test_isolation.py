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


def test_durable_agent_has_no_direct_engine():
    from types import SimpleNamespace
    from backend.app import make_agent_factory
    from backend.api.state import Services, State

    doc, _ = sample()
    db = State(Services(workflows=object()))
    db.docs[doc.id] = doc
    db.versions[doc.head_version_id] = SimpleNamespace(id=doc.head_version_id)
    db.index[doc.head_version_id] = SimpleNamespace(clauses=[])
    agent = make_agent_factory(object())(db, SimpleNamespace(target_document_id=doc.id))
    assert agent.commit.excel is agent.commit.word is agent.commit.attach_comment is None


def test_index_boundary():
    from backend.app import MemoryBlobStore

    doc, data = sample()
    item = asyncio.run(isolated_ingest(MemoryBlobStore())(doc, data))
    assert item.document.id == doc.id
    assert item.clauses[0].accepted_text == "Synthetic marker"


def test_index_refuses_unrelated_anchor_or_artifact(tmp_path):
    from fastapi import HTTPException
    from backend.app import MemoryBlobStore, make_ingest
    from backend.processing import checked_artifacts

    doc, data = sample()
    item = asyncio.run(make_ingest(MemoryBlobStore(), None, None)(doc, data))
    artifact = tmp_path / ("blob-" + "0" * 64)
    artifact.write_bytes(b"substitution")
    with pytest.raises(HTTPException, match="Artifact digest"):
        checked_artifacts(tmp_path, item, doc)
    artifact.unlink()
    item.clauses[0].anchor.document_id = uuid4()
    with pytest.raises(HTTPException, match="Document mismatch"):
        checked_artifacts(tmp_path, item, doc)


def test_cross_matter_and_modified_inputs(tmp_path):
    from backend.job import Job, Receipt, fingerprint

    doc, data = sample()
    (tmp_path / "input").write_bytes(data)
    job = Job.pin(tmp_path, doc, "index")
    wrong = job.model_copy(update={"matter": uuid4()})
    with pytest.raises(ValueError):
        job.accept(Receipt(job=wrong, digest=fingerprint(tmp_path)).model_dump_json(), tmp_path)
    (tmp_path / "result").write_bytes(b"correct")
    receipt = Receipt(job=job, digest=fingerprint(tmp_path)).model_dump_json()
    job.accept(receipt, tmp_path)
    (tmp_path / "result").write_bytes(b"substitution")
    with pytest.raises(ValueError):
        job.accept(receipt, tmp_path)
    (tmp_path / "input").write_bytes(b"changed")
    with pytest.raises(ValueError):
        job.validate_input(tmp_path, doc, "index")
