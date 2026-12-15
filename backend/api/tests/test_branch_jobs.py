import asyncio
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from backend.api.collaboration import Differences
from backend.api.state import Services, State
from backend.api.tests.test_isolation import sample
from backend.app import MemoryBlobStore
from backend.processing import isolated_ingest, request


def test_comparison():
    doc, data = sample()
    raw, _ = asyncio.run(request("compare", doc, data, candidate=data))
    diff = Differences.model_validate_json(raw)
    assert not diff.warnings and not diff.changes


def test_native_save_cannot_add_invalid_branch():
    doc, data = sample()
    state = State(Services(ingest=isolated_ingest(MemoryBlobStore())))
    state.docs[doc.id] = doc
    base = doc.head_version_id
    from types import SimpleNamespace

    parent = SimpleNamespace(id=base, document_id=doc.id, version_num=1)
    state.versions[base] = parent
    stream = BytesIO(data)
    with ZipFile(stream, "a") as archive:
        archive.writestr("word/vbaProject.bin", b"invalid")
    with pytest.raises(HTTPException):
        asyncio.run(state.save(
            doc.matter_id, doc.filename, doc.role, doc.mime_type, stream.getvalue(), parent
        ))
    assert state.docs[doc.id].head_version_id == base
    assert state.versions == {base: parent}
    assert not state.index and not state.data
