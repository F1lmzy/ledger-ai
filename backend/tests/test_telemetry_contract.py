"""Contract tests for bounded operational telemetry and collector isolation."""

from __future__ import annotations

from uuid import uuid4

from backend import telemetry as tel


def test_correlation_accepts_uuid_only():
    uid = uuid4()
    assert tel.valid_correlation(uid) == str(uid)
    assert tel.valid_correlation(str(uid).upper()) == str(uid)
    assert tel.valid_correlation("not-a-uuid") is None
    assert tel.valid_correlation("CF_Authorization=secret") is None


def test_collector_failure_never_interrupts_caller():
    tel.metrics.reset()
    tel.clear_sinks()

    def broken(_record):
        raise RuntimeError("collector down")

    tel.add_sink(broken)
    with tel.timer("storage.put", backend="r2") as st:
        st["fields"]["bytes"] = 512
        published = True

    assert published is True
    assert tel.metrics.counter("ledger_op_total", op="storage.put", outcome="ok", backend="r2") == 1.0
    tel.clear_sinks()


def test_unknown_gauge_state_distinct_from_zero():
    tel.metrics.reset()
    tel.metrics.gauge("ledger_backup_age_seconds", None)
    snap = tel.metrics.snapshot()
    assert snap["states"]["ledger_backup_age_seconds"] == "unknown"
    assert "ledger_backup_age_seconds" not in snap["gauges"]
    tel.metrics.gauge("ledger_backup_age_seconds", 0.0)
    assert tel.metrics.snapshot()["states"]["ledger_backup_age_seconds"] == "known"
    assert tel.metrics.snapshot()["gauges"]["ledger_backup_age_seconds"] == 0.0
