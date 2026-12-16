"""Tests for async OCR DB-release, processor gzip/transient retries, and single-pass PDF indexing."""
import asyncio
import gzip
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from backend import processing, processor_http, sandbox
from backend.workflows import scan_journal
from packages.contracts import DocumentRecord
from packages.contracts.enums import DocumentRole


@pytest.mark.asyncio
async def test_processor_transient_500_maps_to_retryable_503(tmp_path, monkeypatch):
    doc = DocumentRecord(
        id=uuid4(),
        matter_id=uuid4(),
        head_version_id=uuid4(),
        original_blob_sha256="a" * 64,
        filename="sample.pdf",
        role=DocumentRole.SOURCE_PDF,
        mime_type="application/pdf",
        created_at=datetime.now(timezone.utc),
    )

    async def fail_500(_root):
        raise sandbox.ProcessorTransientError("Cloudflare processor status 500")

    monkeypatch.setattr(sandbox, "dispatch", fail_500)
    with pytest.raises(HTTPException) as exc:
        await processing.execute(tmp_path, doc, b"%PDF-1.7\n", "index")
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_processor_http_gzips_large_responses(monkeypatch):
    payload = b"x" * 64_000

    async def fake_child(_body):
        return payload

    monkeypatch.setattr(processor_http, "run_child", fake_child)
    transport = httpx.ASGITransport(app=processor_http.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://processor") as client:
        res = await client.post("/process", content=b"req", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") == "gzip"
    assert res.content == payload


@pytest.mark.asyncio
async def test_scan_journal_releases_db_connection_during_ocr_dispatch(monkeypatch):
    active_conns = 0
    in_dispatch_conns = None

    class FakeConn:
        async def execute(self, *_args, **_kwargs):
            return None

    @asynccontextmanager
    async def fake_connect():
        nonlocal active_conns
        active_conns += 1
        try:
            yield FakeConn()
        finally:
            active_conns -= 1

    async def fake_reserve(_conn, _token, _key, _rate):
        return None, 30.0

    async def fake_check(_conn):
        return policy

    async def fake_dispatch(_policy, _png, authorize):
        nonlocal in_dispatch_conns
        assert await authorize() == policy
        in_dispatch_conns = active_conns
        return "<doc/>", 100

    policy = type("P", (), {"org": "Alder", "revision": 1, "ocr": "remote"})()
    monkeypatch.setattr(scan_journal, "connect", fake_connect)
    monkeypatch.setattr(scan_journal, "reserve", fake_reserve)
    monkeypatch.setattr(scan_journal, "settings", lambda _m: ("ocr.example", "r1", "k", 10))

    raw = await scan_journal.transcribe(
        uuid4(), policy, "a" * 64, b"\x89PNG", fake_check, dispatch=fake_dispatch
    )
    assert raw == "<doc/>"
    assert in_dispatch_conns == 0
    assert active_conns == 0


def test_helioform_single_pass_index_or_render_both_paths(tmp_path, monkeypatch):
    import os
    base = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
    room = base / "Helioform Data Room" if (base / "Helioform Data Room").is_dir() else base
    zero_ocr = (room / "Series A Data Room/Offer Letter - Sam Ruiz.pdf").resolve()
    with_ocr = (room / "Helioform - Series A Term Sheet.pdf").resolve()
    if not zero_ocr.exists() or not with_ocr.exists():
        pytest.skip("Helioform fixtures missing")
    from backend import capabilities, processor
    from backend.job import Job

    monkeypatch.setattr(capabilities, "limits", lambda: None)

    # 1. Zero-OCR PDF indexes directly in a single processor call
    d1 = tmp_path / "zero"
    d1.mkdir()
    doc1 = DocumentRecord(
        id=uuid4(), matter_id=uuid4(), head_version_id=uuid4(),
        original_blob_sha256="0" * 64, filename=zero_ocr.name,
        role=DocumentRole.SOURCE_PDF, mime_type="application/pdf",
        created_at=datetime.now(timezone.utc),
    )
    (d1 / "document").write_text(doc1.model_dump_json())
    (d1 / "input").write_bytes(zero_ocr.read_bytes())
    job1 = Job.pin(d1, doc1, "index_or_render")
    (d1 / "job").write_text(job1.model_dump_json())
    monkeypatch.chdir(d1)
    processor.main("index_or_render")
    assert (d1 / "report").read_bytes() == b"index"
    raw = (d1 / "result").read_bytes()
    job1.accept((d1 / "receipt").read_bytes(), d1)
    assert len(gzip.compress(raw, 1)) < len(raw)

    # 2. OCR PDF returns rasters in the first pass without losing pages
    d2 = tmp_path / "ocr"
    d2.mkdir()
    doc2 = DocumentRecord(
        id=uuid4(), matter_id=uuid4(), head_version_id=uuid4(),
        original_blob_sha256="1" * 64, filename=with_ocr.name,
        role=DocumentRole.SOURCE_PDF, mime_type="application/pdf",
        created_at=datetime.now(timezone.utc),
    )
    (d2 / "document").write_text(doc2.model_dump_json())
    (d2 / "input").write_bytes(with_ocr.read_bytes())
    job2 = Job.pin(d2, doc2, "index_or_render")
    (d2 / "job").write_text(job2.model_dump_json())
    monkeypatch.chdir(d2)
    processor.main("index_or_render")
    assert (d2 / "report").read_bytes() == b"rasters"
    assert (d2 / "2").is_file()
    job2.accept((d2 / "receipt").read_bytes(), d2)
