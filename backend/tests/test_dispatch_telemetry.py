"""Tests for dispatch attempts vs logical runs/effects, repeat delivery, and business outcomes."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend import telemetry as tel
from backend.workflows import jobs


@pytest.mark.asyncio
async def test_repeat_checkpoint_and_lost_ack_yield_one_committed_effect(monkeypatch):
    tel.metrics.reset()
    rid = uuid4()
    state = {"status": "RUNNING", "checkpoint": 0, "commits": 0}

    class FakeConn:
        async def execute(self, *_a, **_kw): return None

    @asynccontextmanager
    async def fake_connect():
        yield FakeConn()

    async def fake_one(_conn, _sql, *_args):
        return {"status": state["status"], "checkpoint": state["checkpoint"], "inputs": {"request": {"mode": "audit_only"}}}

    async def fake_audit(*_a, **_kw): return None
    async def fake_event(*_a, **_kw): return None
    async def fake_barrier(*_a, **_kw): return None

    class FakeDB:
        mid = uuid4()
        docs = {}
        events = {rid: []}
        def prepare(self): return (b"{}", {})
        async def commit(self, *_a):
            state["commits"] += 1
            state["status"] = "COMPLETED"
            state["checkpoint"] = 1

    did = uuid4()
    FakeDB.docs[did] = SimpleNamespace(head_version_id=uuid4())
    run = SimpleNamespace(id=rid, target_document_id=did, progress_json={}, current_phase="")
    db = FakeDB()
    db.emit = lambda *_a: None

    monkeypatch.setattr(jobs, "connect", fake_connect)
    monkeypatch.setattr(jobs, "one", fake_one)
    monkeypatch.setattr(jobs.access, "audit", fake_audit)
    monkeypatch.setattr(jobs, "event", fake_event)
    monkeypatch.setattr(jobs, "barrier", fake_barrier)

    # First delivery commits; simulate lost ack by redelivering checkpoint 0.
    assert await jobs.finish(db, run, 0, None) is True
    assert await jobs.finish(db, run, 0, None) is True
    assert state["commits"] == 1
    assert tel.metrics.counter("ledger_dispatch_committed_effects_total", checkpoint="0") == 1.0
    assert 'ledger_db_checkpoint_ms{backend="postgres",checkpoint="0"}' in tel.metrics.snapshot()["histograms"]


@pytest.mark.asyncio
async def test_revoked_grant_and_stale_evidence_are_business_outcomes_not_infra_errors(monkeypatch):
    tel.metrics.reset()
    rid = uuid4()
    terminals = []

    async def fake_terminal(r, status, msg, kind):
        terminals.append((r, status, msg))
        return True

    monkeypatch.setattr(jobs, "terminal", fake_terminal)

    async def revoked(*_a):
        raise HTTPException(404)

    monkeypatch.setattr(jobs, "_advance", revoked)
    assert await jobs.advance(rid, 0) is True
    assert tel.metrics.counter("ledger_dispatch_attempts_total", checkpoint="0") == 1.0
    assert tel.metrics.counter("ledger_op_total", op="dispatch.terminal", outcome="business_denied",
                               checkpoint="0", reason="revoked_grant") == 1.0
    assert tel.metrics.counter("ledger_op_total", op="dispatch.checkpoint", outcome="internal_error",
                               checkpoint="0", reason="other") == 0.0

    async def stale(*_a):
        raise jobs.Denied()

    monkeypatch.setattr(jobs, "_advance", stale)
    assert await jobs.advance(rid, 1) is True
    assert tel.metrics.counter("ledger_op_total", op="dispatch.terminal", outcome="business_denied",
                               checkpoint="1", reason="stale_evidence") == 1.0
    assert len(terminals) == 2


@pytest.mark.asyncio
async def test_terminal_retry_exhaustion_counts_dependency_failure(monkeypatch):
    tel.metrics.reset()
    rid = uuid4()

    async def fake_claim(*_a):
        return {"status": "RUNNING", "checkpoint": 0, "correlation": uuid4()}

    async def fake_terminal(*_a):
        return True

    monkeypatch.setattr(jobs, "claim", fake_claim)
    monkeypatch.setattr(jobs, "terminal", fake_terminal)
    assert await jobs.advance(rid, -1) is True
    assert tel.metrics.counter("ledger_dispatch_terminal_failures_total", checkpoint="terminal") == 1.0
    assert tel.metrics.counter("ledger_op_total", op="dispatch.terminal", outcome="dependency_error",
                               checkpoint="terminal", reason="retry") == 1.0
