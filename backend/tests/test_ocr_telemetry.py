"""Tests for OCR cold/warm latency vs 55s limit, billing, and non-human crosscheck states."""

from __future__ import annotations

from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from backend import telemetry as tel
from backend.workflows import crosscheck, scan_journal
from backend.workflows.policy import Policy


@pytest.mark.asyncio
async def test_ocr_tracks_cold_vs_warm_latency_and_55s_limit(monkeypatch):
    tel.metrics.reset()
    scan_journal._warm_hosts.clear()
    monkeypatch.setenv("DURABLE_OCR_REMOTE_HOST", "ocr.example.test")
    monkeypatch.setenv("DURABLE_OCR_REMOTE_REVISION", "r1")
    monkeypatch.setenv("DURABLE_OCR_REMOTE_KEY", "test-key")
    monkeypatch.setenv("DURABLE_OCR_REMOTE_MICROS_PER_TOKEN", "3")
    policy = Policy(org="Alder", text="offline", ocr="remote", model="m", revision=1)

    class Conn:
        async def execute(self, *_a, **_kw): return None

    @asynccontextmanager
    async def fake_connect():
        yield Conn()

    monkeypatch.setattr(scan_journal, "connect", fake_connect)
    monkeypatch.setattr(scan_journal, "one", lambda _c, sql, *_a: _ret(
        None if "request_id" in sql else {"attempts": 0, "micros": 0, "elapsed": 0}
    ))

    async def fake_dispatch(_p, _png, _auth):
        return "<doclang>ok</doclang>", 1000

    # Cold page (first call to host) vs warm page (second call to host).
    await scan_journal.transcribe(uuid4(), policy, "a" * 64, b"png", lambda _c: _ret(policy), dispatch=fake_dispatch)
    await scan_journal.transcribe(uuid4(), policy, "b" * 64, b"png", lambda _c: _ret(policy), dispatch=fake_dispatch)

    snap = tel.metrics.snapshot()
    assert 'ledger_ocr_page_latency_ms{warmth="cold",work_kind="ocr_page"}' in snap["histograms"]
    assert 'ledger_ocr_page_latency_ms{warmth="warm",work_kind="ocr_page"}' in snap["histograms"]
    assert 'ledger_ocr_http_limit_ratio{warmth="cold"}' in snap["gauges"]
    assert tel.metrics.counter("ledger_inference_billable_attempts_total", work_kind="ocr_page") == 2.0
    assert tel.metrics.counter("ledger_inference_settled_micros_total", work_kind="ocr_page") == 6000.0


@pytest.mark.asyncio
async def test_crosscheck_match_never_labeled_human_confirmed(monkeypatch):
    tel.metrics.reset()
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "test-key")
    policy = Policy(org="Alder", text="offline", ocr="remote", model="m", revision=1)

    async def fake_send(_ep, _key, _body):
        return {"usage": {"total_tokens": 120}, "choices": [{"finish_reason": "stop", "message": {"content": "$5,000,000"}}]}

    res = await crosscheck.verify_crop(
        policy, crosscheck.PNG_MAGIC + b"123", "$5,000,000", lambda: _ret(policy), send=fake_send
    )
    assert res["status"] == "match"
    assert tel.metrics.counter("ledger_reading_states_total", reading_state="crosscheck_match") == 1.0
    assert tel.metrics.counter("ledger_reading_states_total", reading_state="confirmed") == 0.0
    assert tel.metrics.counter("ledger_inference_billable_attempts_total", work_kind="crop_crosscheck") == 1.0


async def _ret(val):
    return val
