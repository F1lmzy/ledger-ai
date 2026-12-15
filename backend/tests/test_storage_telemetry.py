"""Tests for blob transfer bytes, R2 retries, checksum mismatches, and collector safety."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from backend import telemetry as tel
from backend.core.storage.blobs import LocalBlobStore, R2BlobStore


@pytest.mark.asyncio
async def test_local_blob_upload_download_checksum_and_collector_failure(tmp_path: Path):
    tel.metrics.reset()
    tel.clear_sinks()
    tel.add_sink(lambda _rec: (_ for _ in ()).throw(RuntimeError("collector down")))
    store = LocalBlobStore(tmp_path)
    payload = b"synthetic-legal-draft-bytes"
    ref = await store.put_bytes(payload, content_type="application/octet-stream")
    assert await store.get_bytes(ref.sha256) == payload
    assert tel.metrics.counter("ledger_storage_bytes_total", backend="local", op="storage.put") == len(payload)
    assert tel.metrics.counter("ledger_storage_bytes_total", backend="local", op="storage.get") == len(payload)

    # Corrupt stored bytes to prove checksum failure is measured.
    (tmp_path / ref.sha256).write_bytes(b"corrupted-bytes")
    with pytest.raises(ValueError, match="checksum"):
        await store.get_bytes(ref.sha256)
    assert tel.metrics.counter("ledger_storage_checksum_failures_total") == 1.0
    assert tel.metrics.counter("ledger_op_total", backend="local", op="storage.get", outcome="checksum_mismatch") == 1.0
    tel.clear_sinks()


def test_r2_write_tracks_412_idempotent_retry_and_dependency_error():
    tel.metrics.reset()
    raw = b"synthetic-r2-bytes"
    key = sha256(raw).hexdigest()

    class FakeBody:
        def read(self):
            return raw

    class FakeClient:
        def __init__(self, code):
            self.code = code

        def put_object(self, **_kw):
            raise ClientError({"ResponseMetadata": {"HTTPStatusCode": self.code}}, "PutObject")

        def get_object(self, **_kw):
            return {"Body": FakeBody()}

    R2BlobStore("cand-bucket", FakeClient(412)).write(key, raw, "application/octet-stream")
    assert tel.metrics.counter("ledger_storage_retries_total", backend="r2", outcome="ok") == 1.0

    with pytest.raises(ClientError):
        R2BlobStore("cand-bucket", FakeClient(503)).write(key, raw, "application/octet-stream")
    assert tel.metrics.counter("ledger_storage_retries_total", backend="r2", outcome="dependency_error") == 1.0
