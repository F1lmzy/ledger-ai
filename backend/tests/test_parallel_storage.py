import asyncio
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.api.state import Services, State
from backend.processing import store_artifacts
from packages.contracts.domain import BlobRef


@pytest.mark.asyncio
async def test_artifact_fanout_is_bounded_and_complete():
    done = []
    active = peak = 0

    async def put_bytes(raw):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        done.append(raw)
        active -= 1

    blobs = {i: bytes([i]) for i in range(17)}
    await store_artifacts(SimpleNamespace(put_bytes=put_bytes), blobs)
    assert peak == 4
    assert sorted(done) == list(blobs.values())


@pytest.mark.asyncio
async def test_storage_failure_propagates():
    store = SimpleNamespace(put_bytes=AsyncMock(side_effect=OSError))
    with pytest.raises(ExceptionGroup) as exc:
        await store_artifacts(store, {"a": b"one", "b": b"two"})
    assert all(isinstance(error, OSError) for error in exc.value.exceptions)


@pytest.mark.asyncio
async def test_verified_original_is_not_uploaded_again():
    store = SimpleNamespace(put_bytes=AsyncMock())
    db = State(Services(blobs=store))
    key = sha256(b"test").hexdigest()
    ref = BlobRef(sha256=key, byte_size=4, storage_uri="r2://example/" + key)
    args = (uuid4(), "out.pdf", "export_pdf", "application/pdf")
    with pytest.raises(HTTPException, match="mismatch"):
        await db.save(*args, b"fake", staged_ref=ref)
    await db.save(*args, b"test", staged_ref=ref)
    store.put_bytes.assert_not_awaited()
    assert db.refs == {key: ref}
