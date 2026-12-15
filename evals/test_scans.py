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


def test_mixed(durable, monkeypatch):
    calls = []

    async def stub(*args):
        calls.append(1)
        raw = transcript() if len(calls) == 1 else "<text><loc_1><loc_1><loc_2><loc_2>X</text>"
        return {"usage": {"total_tokens": 32},
                "choices": [{"message": {"content": raw}, "finish_reason": "stop"}]}

    monkeypatch.setattr("backend.workflows.vision.post", stub)
    mid = create(durable, "Mixed")
    doc = upload(durable, mid, mixed(), "source_pdf")
    assert len(calls) == 2
    assert sql("SELECT count(*) FROM ocr_calls JOIN upload_tickets USING(token) WHERE result=%s",
               (doc["head_version_id"],)) == [(2,)]
