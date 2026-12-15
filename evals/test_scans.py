"""Run only with a disposable migrated database seeded with infra/local.sql."""

import os

import pytest
from fastapi.testclient import TestClient

from backend.core.ingest.tests.test_scans import mixed, transcript
from evals.phase3 import create, sql, upload

pytestmark = pytest.mark.skipif(
    not os.getenv("SCAN_CHECK_DB") or os.getenv("SCAN_CHECK_DB") != os.getenv("TEST_DATABASE_URL"),
    reason="Use python -m evals.scan_check with its disposable local organization",
)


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


def test_word_crop_restart(durable, simulated):
    import subprocess
    import sys
    from hashlib import sha256

    from backend.api.persistence import decode
    from backend.core.evidence import CitationGate
    from evals.citations import draft
    from packages.contracts import CitationRef

    mid = create(durable, "Word")
    vid = upload(durable, mid, mixed(), "source_pdf")["head_version_id"]
    item = decode(sql("SELECT projection FROM version_indexes WHERE version_id=%s", (vid,))[0][0])
    span = next(s for s in item.spans if s.text == "$18,250")
    url = f"/api/sources/{vid}/spans/{span.id}/reading"
    status = durable.get(url).raise_for_status().json()
    body = dict(action="confirmed", fingerprint=status["fingerprint"])
    durable.post(url, json=body).raise_for_status()
    ref = CitationRef(span_id=span.id, verbatim_quote=span.text)
    original, engine, proposal = draft(span.text, [ref])
    assert CitationGate().verify_redline_citations(proposal, {span.id: span}).allowed
    result, decision = engine.apply_redline(original, proposal)
    assert decision.allowed
    # Child receives the Word bytes and version hint, not the span or the quote.
    program = "from evals.test_scans import open_comment; open_comment()"
    png = subprocess.check_output([sys.executable, "-c", program, vid], input=result)
    assert sha256(png).hexdigest() == span.locator.crop_blob_sha256


def open_comment():
    import re
    import sys
    from evals.drafting.word import read_word

    note = read_word(sys.stdin.buffer.read())[0].notes[0][2]
    sid, quote = re.search(r"([0-9a-f-]{36}) : (.+)$", note).groups()
    api = client()
    path = f"/api/sources/{sys.argv[1]}/spans/{sid}"
    detail = api.get(path, params={"quote": quote}).raise_for_status().json()
    assert detail["span"]["verified_against_image"]
    crop = api.get(detail["crop_image_url"]).raise_for_status()
    assert crop.headers["content-type"] == "image/png"
    sys.stdout.buffer.write(crop.content)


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


def test_crosscheck(durable, simulated, monkeypatch):
    from backend.api.persistence import decode
    from evals.phase3 import assign

    mid = create(durable, "CrossCheck")
    vid = upload(durable, mid, mixed(), "source_pdf")["head_version_id"]
    item = decode(sql("SELECT projection FROM version_indexes WHERE version_id=%s", (vid,))[0][0])
    span = next(s for s in item.spans if s.text == "$18,250")
    path = f"/api/sources/{vid}/spans/{span.id}"
    url = path + "/reading"
    status = durable.get(url).raise_for_status().json()
    assert status["crosscheck"] is None

    viewer = client("viewer")
    assign(durable, mid, viewer.get("/api/me").json()["principal"], "viewer")
    assert viewer.post(url + "/crosscheck", json={"fingerprint": status["fingerprint"]}).status_code == 403

    calls = []

    async def stub(*args):
        calls.append(1)
        return {"usage": {"total_tokens": 88},
                "choices": [{"message": {"content": "$18,520"}, "finish_reason": "stop"}]}

    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "1")
    monkeypatch.setattr("backend.workflows.crosscheck.post", stub)
    checked = durable.post(url + "/crosscheck", json={"fingerprint": status["fingerprint"]}).raise_for_status().json()
    assert checked["crosscheck"]["status"] == "mismatch" and checked["crosscheck"]["text"] == "$18,520"
    assert checked["human"] == "pending" and not client().get(path).json()["span"]["verified_against_image"]

    again = client().post(url + "/crosscheck", json={"fingerprint": status["fingerprint"]}).raise_for_status().json()
    assert again["crosscheck"] == checked["crosscheck"] and len(calls) == 1
    assert client().get(url).raise_for_status().json()["crosscheck"] == checked["crosscheck"]

    sql("UPDATE organizations SET ocr_provider='offline' WHERE org='Alder'")
    assert durable.post(url + "/crosscheck", json={"fingerprint": status["fingerprint"]}).status_code == 403
