"""Tests for 6B recovery signals: disposable backup set, heartbeat, revision lag, unknown proof."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from backend import backup, recovery_signals, restore, telemetry as tel, vault


def test_disposable_backup_set_emits_age_and_heartbeat(tmp_path: Path, monkeypatch):
    tel.metrics.reset()
    key_file = tmp_path / "backup.key"
    key_file.write_bytes(os.urandom(32))
    key_file.chmod(0o400)
    monkeypatch.setenv("LEDGER_BACKUP_KEY", str(key_file))
    hb_file = tmp_path / "verify.heartbeat.json"
    monkeypatch.setenv("LEDGER_VERIFY_HEARTBEAT", str(hb_file))

    cipher = vault.key("BACKUP")
    set_dir = tmp_path / "sets" / "set001"
    set_dir.mkdir(parents=True)
    raw_db = b"PGDMP-synthetic-empty-set"
    backup.write(set_dir, cipher, "database", raw_db)
    meta = dict(
        version=1, started=time.time() - 120.0, expires=time.time() + 86400,
        schema={}, images=[], head={"lineage": "l1", "revision": 5, "stamp": "s1"},
        database=backup.digest(raw_db), objects=[],
    )
    backup.write(set_dir, cipher, "pending", vault.encode(meta))
    os.replace(set_dir / "pending", set_dir / "complete")

    res = backup.monitor(tmp_path / "sets")
    assert res["verified"] == 1
    assert 115.0 <= res["age_s"] <= 135.0
    assert hb_file.is_file()

    sig = recovery_signals.read_signals(hb_file, witness_revision=8, local_revision=5)
    assert isinstance(sig["backup_age_s"], float)
    assert sig["heartbeat_age_s"] < 5.0
    assert sig["control_revision_lag"] == 3


def test_missing_proof_is_unknown_never_zero(tmp_path: Path):
    tel.metrics.reset()
    sig = recovery_signals.read_signals(tmp_path / "missing.json", witness_revision=None, local_revision=5)
    assert sig["backup_age_s"] == "unknown"
    assert sig["heartbeat_age_s"] == "unknown"
    assert sig["control_revision_lag"] == "unknown"
    snap = tel.metrics.snapshot()
    assert snap["states"]["ledger_backup_age_seconds"] == "unknown"
    assert snap["states"]["ledger_control_revision_lag"] == "unknown"
    assert "ledger_backup_age_seconds" not in snap["gauges"]


@pytest.mark.asyncio
async def test_clearance_failure_tracks_lag_and_counter(monkeypatch):
    tel.metrics.reset()
    monkeypatch.setattr(restore.ops, "one", lambda *_a: _ret({"restored_from": {"revision": 4, "stamp": "old"}}))
    monkeypatch.setattr(restore.vault, "latest", lambda: {"revision": 7, "stamp": "new"})
    with pytest.raises(ValueError, match="keep fenced"):
        await restore.clearance(object())
    assert tel.metrics.counter("ledger_recovery_clearance_failures_total") == 1.0
    assert tel.metrics.snapshot()["gauges"]["ledger_control_revision_lag"] == 3.0


async def _ret(val): return val
