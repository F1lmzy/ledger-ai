"""Tests for DB reserve/connect/tx timing, pool saturation vs cold wake, and aggregate PG stats."""

from __future__ import annotations

import asyncio
import pytest
from psycopg import errors as pg_errors

from backend import db_metrics, telemetry as tel
from backend.workflows import runner


@pytest.mark.asyncio
async def test_pool_saturation_differs_from_cold_engine_wake():
    tel.metrics.reset()
    cap = runner.Capacity(limit=2, timeout=0.08)
    held = asyncio.Event()
    entered = asyncio.Event()
    holders = 0

    async def hold():
        nonlocal holders
        async with cap.reserve():
            holders += 1
            if holders == 2:
                entered.set()
            await held.wait()

    t1, t2 = asyncio.create_task(hold()), asyncio.create_task(hold())
    await entered.wait()
    assert tel.metrics.snapshot()["gauges"]['ledger_db_pool_headroom{backend="postgres"}'] == 0.0

    with pytest.raises(TimeoutError):
        async with cap.reserve():
            pass
    held.set()
    await asyncio.gather(t1, t2)

    assert cap.timeouts == 1
    assert tel.metrics.counter("ledger_db_pool_timeouts_total", backend="postgres") == 1.0
    wait_hist = tel.metrics.snapshot()["histograms"]['ledger_db_reserve_wait_ms{backend="postgres",outcome="timeout"}']
    assert wait_hist["max"] >= 70.0
    assert db_metrics.classify_bottleneck(
        pool_wait_ms=wait_hist["max"], pool_timeouts=cap.timeouts, boot_changed=False, first_byte_ms=90.0
    ) == "db_pool_saturation"
    assert db_metrics.classify_bottleneck(
        pool_wait_ms=1.2, pool_timeouts=0, boot_changed=True, first_byte_ms=2400.0
    ) == "cold_engine_wake"


@pytest.mark.asyncio
async def test_connect_times_stages_and_counts_serialization_conflict(monkeypatch):
    tel.metrics.reset()

    class FakeConn:
        async def __aenter__(self): return self
        async def __aexit__(self, *_a): return False

    async def fake_connect(*_a, **_kw):
        return FakeConn()

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setattr(runner.AsyncConnection, "connect", fake_connect)

    with pytest.raises(pg_errors.SerializationFailure):
        async with runner.connect():
            raise pg_errors.SerializationFailure("conflict")

    snap = tel.metrics.snapshot()
    assert 'ledger_db_connect_ms{backend="postgres",outcome="ok"}' in snap["histograms"]
    assert 'ledger_db_tx_ms{backend="postgres",outcome="conflict"}' in snap["histograms"]
    assert tel.metrics.counter("ledger_db_conflicts_total", backend="postgres", reason="serialization") == 1.0


@pytest.mark.asyncio
async def test_pg_stats_aggregate_only_without_query_text():
    tel.metrics.reset()
    seen_sql = []

    class Cur:
        def __init__(self, rows): self.rows = rows
        async def fetchone(self): return self.rows[0]
        async def fetchall(self): return self.rows

    class FakeConn:
        async def execute(self, sql):
            seen_sql.append(sql)
            if "pg_stat_database" in sql:
                return Cur([(7, 1000, 2, 0, 1, 10, 990)])
            return Cur([("active", 1), ("idle", 6)])

    stats = await db_metrics.collect_pg_stats(FakeConn())
    assert stats["backends"] == 7
    assert stats["cache_hit_ratio"] == 0.99
    assert all("query" not in sql.lower() for sql in seen_sql)
