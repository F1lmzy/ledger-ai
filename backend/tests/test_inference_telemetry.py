"""Tests for replay vs advisory vs scoped Excel inference telemetry and billing."""

from __future__ import annotations

from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from backend import telemetry as tel
from backend.workflows import budget, journal
from backend.workflows.policy import Policy


def _fake_connect(rows):
    class Conn:
        async def execute(self, *_a, **_kw): return None

    @asynccontextmanager
    async def cm():
        yield Conn()
    return cm


@pytest.mark.asyncio
async def test_word_replay_is_distinct_from_billable_advisory(monkeypatch):
    tel.metrics.reset()
    policy = Policy(org="Alder", text="replay", ocr="replay", model="deepseek-chat", revision=1)
    monkeypatch.setattr(journal, "connect", _fake_connect([]))

    async def fake_one(_c, _sql, *_a):
        return {"checkpoint": 0, "plan": {}}

    monkeypatch.setattr(journal, "one", fake_one)
    out = await journal.word_section(uuid4(), policy, "section-1", lambda _c: _ret(policy), lambda _a: _ret({"ok": True}))
    assert out == {"ok": True}
    assert tel.metrics.counter("ledger_op_total", op="inference.call", outcome="ok", work_kind="word_replay") == 1.0
    assert tel.metrics.counter("ledger_inference_billable_attempts_total", work_kind="advisory") == 0.0
    assert tel.metrics.counter("ledger_inference_billable_attempts_total", work_kind="word_replay") == 0.0


@pytest.mark.asyncio
async def test_advisory_reports_reserved_vs_settled_micros_and_unknown_cost(monkeypatch):
    tel.metrics.reset()
    monkeypatch.setenv("ADVISORY_REMOTE_MICROS_PER_TOKEN", "20")
    policy = Policy(org="Alder", text="remote", ocr="replay", model="deepseek-chat", revision=1)

    state = {"last": None}
    monkeypatch.setattr(journal, "connect", _fake_connect([]))
    monkeypatch.setattr(budget, "one", lambda *_a: _ret({"attempts": 0, "tokens": 0, "micros": 0, "elapsed": 0}))
    monkeypatch.setattr(journal, "one", lambda *_a: _ret(state["last"]))

    async def fake_send(_p, _msgs):
        return {"choices": [{"message": {"content": "Verify cap table."}}], "usage": {"total_tokens": 50}}

    res = await journal.journal(uuid4(), policy, "Check escrow", lambda _c: _ret(policy), send=fake_send)
    assert res.tokens == 50
    assert tel.metrics.counter("ledger_inference_billable_attempts_total", work_kind="advisory") == 1.0
    assert tel.metrics.counter("ledger_inference_tokens_total", work_kind="advisory") == 50.0
    reserved = tel.metrics.counter("ledger_inference_reserved_micros_total", work_kind="advisory")
    settled = tel.metrics.counter("ledger_inference_settled_micros_total", work_kind="advisory")
    assert settled == 1000.0
    assert reserved > settled

    # Simulate abandoned prior attempt -> UnknownCost counted.
    state["last"] = {"attempt": 1, "result": None}
    with pytest.raises(budget.UnknownCost):
        await journal.journal(uuid4(), policy, "Check escrow", lambda _c: _ret(policy), send=fake_send)
    assert tel.metrics.counter("ledger_inference_unknown_cost_total", work_kind="advisory") == 1.0


def test_budget_exhaustion_metric():
    tel.metrics.reset()
    with pytest.raises(budget.Exhausted):
        budget.estimate("short", 10, {"attempts": 2, "elapsed": 0, "tokens": 0, "micros": 0})
    assert tel.metrics.counter("ledger_inference_budget_exhausted_total", work_kind="advisory") == 1.0


async def _ret(val):
    return val
