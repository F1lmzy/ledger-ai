"""Tests for 6A isolation telemetry: slots, wait, timeouts, cgroup limits, unknown proof."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend import probe, processing, sandbox, telemetry as tel
from packages.contracts import DocumentRecord


@pytest.mark.asyncio
async def test_isolation_admission_wait_slots_and_timeout():
    tel.metrics.reset()
    cap = processing.Capacity(limit=1)
    held = asyncio.Event()
    entered = asyncio.Event()

    async def hold():
        async with cap.reserve(timeout=1.0):
            entered.set()
            await held.wait()

    t = asyncio.create_task(hold())
    await entered.wait()
    assert tel.metrics.snapshot()["gauges"]['ledger_isolation_slots_available{backend="docker"}'] == 0.0
    with pytest.raises(TimeoutError):
        async with cap.reserve(timeout=0.06):
            pass
    held.set()
    await t
    assert tel.metrics.snapshot()["gauges"]['ledger_isolation_slots_available{backend="docker"}'] == 1.0
    assert tel.metrics.counter("ledger_isolation_timeouts_total", backend="docker", reason="pool_timeout") == 1.0


@pytest.mark.asyncio
async def test_isolation_execute_timeout_and_capability_failure(monkeypatch, tmp_path):
    tel.metrics.reset()
    data = b"synthetic-bytes"
    doc = DocumentRecord(
        id=uuid4(), matter_id=uuid4(), head_version_id=uuid4(),
        role="target_docx", filename="a.docx", created_at=datetime.now(timezone.utc),
        original_blob_sha256=sha256(data).hexdigest(),
    )

    async def timeout_dispatch(_root): raise TimeoutError()
    monkeypatch.setattr(sandbox, "dispatch", timeout_dispatch)
    with pytest.raises(HTTPException):
        await processing.execute(tmp_path, doc, data, "index")
    assert tel.metrics.counter("ledger_isolation_timeouts_total", backend="docker") == 1.0

    async def cap_fail(_root): raise OSError("cgroup denied")
    monkeypatch.setattr(sandbox, "dispatch", cap_fail)
    with pytest.raises(HTTPException):
        await processing.execute(tmp_path, doc, data, "index")
    assert tel.metrics.counter("ledger_isolation_capability_failures_total", backend="docker", reason="capability") == 1.0


@pytest.mark.asyncio
async def test_probe_records_cgroup_limits_and_marks_failure_unknown(monkeypatch):
    tel.metrics.reset()
    probe._valid_until = 0.0
    monkeypatch.setattr(probe, "probe", lambda: _ret([
        {"memory": 3221225472, "tasks": 64, "tmp": 1258291200, "cpu": 1.0, "start": 1.0, "end": 3.0},
        {"memory": 3221225472, "tasks": 64, "tmp": 1258291200, "cpu": 1.0, "start": 1.2, "end": 3.1},
    ]))
    rows = await probe.ready()
    assert len(rows) == 2
    gauges = tel.metrics.snapshot()["gauges"]
    assert gauges['ledger_isolation_cgroup_memory_bytes{backend="docker"}'] == 3221225472.0
    assert gauges['ledger_isolation_cgroup_tasks{backend="docker"}'] == 64.0
    assert gauges['ledger_isolation_tmp_bytes{backend="docker"}'] == 1258291200.0

    probe._valid_until = 0.0
    monkeypatch.setattr(probe, "probe", lambda: _raise(RuntimeError("no launcher")))
    with pytest.raises(HTTPException):
        await probe.ready()
    snap = tel.metrics.snapshot()
    assert snap["states"]["ledger_isolation_cgroup_memory_bytes"] == "unknown"
    assert 'ledger_isolation_cgroup_memory_bytes{backend="docker"}' not in snap["gauges"]


async def _ret(val): return val
async def _raise(err): raise err
