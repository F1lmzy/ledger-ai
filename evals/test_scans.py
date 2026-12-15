"""Run only with a disposable migrated database seeded with infra/local.sql."""

import os

import pytest
from fastapi.testclient import TestClient

from backend.core.ingest.tests.test_scans import mixed, transcript
from evals.phase3 import create, sql, upload

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Needs PostgreSQL")


def client(user="partner"):
    from backend.app import create_integrated_app

    return TestClient(create_integrated_app(), headers={"x-local-user": user, "x-organization": "Alder"})


@pytest.fixture
def durable(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    for name, value in dict(LEDGER_ENV="local", BLOB_ROOT=str(tmp_path), EVAL_MODE="offline",
                            USE_DURABLE_WORKFLOWS="1", STORAGE_MODE="local").items():
        monkeypatch.setenv(name, value)
    for suffix in ("KEY", "REVISION", "MICROS_PER_TOKEN"):
        monkeypatch.setenv("DURABLE_OCR_PRIVATE_" + suffix, "1")
    sql("UPDATE organizations SET ocr_provider='private' WHERE org='Alder'")
    try:
        yield client()
    finally:
        sql("UPDATE organizations SET ocr_provider='offline' WHERE org='Alder'")


@pytest.fixture
def simulated(monkeypatch):
    calls = []

    async def stub(*args):
        calls.append(1)
        raw = transcript() if len(calls) == 1 else "<text><loc_1><loc_1><loc_2><loc_2>X</text>"
        return {"usage": {"total_tokens": 32},
                "choices": [{"message": {"content": raw}, "finish_reason": "stop"}]}

    monkeypatch.setattr("backend.workflows.vision.post", stub)
    return calls


def test_mixed(durable, simulated):
    calls = simulated
    mid = create(durable, "Mixed")
    doc = upload(durable, mid, mixed(), "source_pdf")
    assert len(calls) == 2
    assert sql("SELECT count(*) FROM ocr_calls JOIN upload_tickets USING(token) WHERE result=%s",
               (doc["head_version_id"],)) == [(2,)]


def test_review(durable, simulated):
    from evals.phase3 import assign
    from backend.api.persistence import decode

    mid = create(durable, "Review")
    vid = upload(durable, mid, mixed(), "source_pdf")["head_version_id"]
    item = decode(sql("SELECT projection FROM version_indexes WHERE version_id=%s", (vid,))[0][0])
    span = next(s for s in item.spans if s.text == "$18,250")
    path = f"/api/sources/{vid}/spans/{span.id}"
    url = path + "/reading"

    def pending():
        ledger = durable.get(f"/api/matters/{mid}/ledger").json()
        return [i for i in ledger["issues"] if i["resolution_json"].get("reading") == str(span.id)]

    finding, = pending()
    bypass = durable.post(f"/api/issues/{finding['id']}/resolve", json={"resolution_note": "skip"})
    assert bypass.status_code == 409
    viewer = client("viewer")
    assign(durable, mid, viewer.get("/api/me").json()["principal"], "viewer")
    status = viewer.get(url, params={"quote": span.text}).json()
    assert not status["writable"] and status["quote"] == "matched"
    decision = dict(action="confirmed", fingerprint=status["fingerprint"])
    assert viewer.post(url, json=decision).status_code == 403
    saved = durable.post(url, json=decision).raise_for_status().json()
    assert not pending()
    assert saved["actor"] == durable.get("/api/me").json()["principal"]
    assert client().get(path).json()["span"]["verified_against_image"]
    assert durable.post(url, json=decision).status_code == 409
    decision.update(action="disputed", previous=saved["at"], correction="$18,520")
    durable.post(url, json=decision).raise_for_status()
    assert client().get(url).json()["correction"] == "$18,520"
    assert "disputed" in pending()[0]["description"]
    original = client().get(path).json()["span"]
    assert original["text"] == span.text and not original["verified_against_image"]


def test_resume_and_offline(durable, simulated, monkeypatch):
    import asyncio
    from concurrent.futures import CancelledError
    from hashlib import sha256
    from backend import scans

    mid = create(durable, "Interrupted")
    base = f"/api/matters/{mid}"
    data = mixed()
    meta = dict(filename="example.pdf", role="source_pdf",
                sha256=sha256(data).hexdigest(), byte_size=len(data))
    ticket = durable.post(base + "/upload-url", json=meta).raise_for_status().json()
    durable.put(ticket["upload_url"], headers=ticket["required_headers"],
                content=data).raise_for_status()
    meta["storage_uri"] = ticket["storage_uri"]
    original = scans.transcribe

    async def interrupted(*args):
        if simulated:
            raise asyncio.CancelledError
        return await original(*args)

    with monkeypatch.context() as patch:
        patch.setattr(scans, "transcribe", interrupted)
        with pytest.raises(CancelledError):
            durable.post(base + "/documents", json=meta)
    assert len(simulated) == 1
    assert durable.get(base + "/inventory").json()["documents"] == []
    client().post(base + "/documents", json=meta).raise_for_status()
    assert len(simulated) == 2
    assert len(durable.get(base + "/inventory").json()["documents"]) == 1

    sql("UPDATE organizations SET ocr_provider='offline' WHERE org='Alder'")
    upload(durable, mid, data, "source_pdf")
    warnings = durable.get(base + "/inventory").json()["missing_sources"]
    assert any("p.2: OCR unavailable (ReplayMiss)" in w for w in warnings)
    assert len(simulated) == 2
