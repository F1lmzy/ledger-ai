"""Consume 6B verification heartbeat and control revision lag. Missing proof = unknown."""

from __future__ import annotations

import json
import time
from pathlib import Path

from backend import telemetry as tel


def read_signals(
    heartbeat_path: Path | str | None = None,
    *,
    witness_revision: int | None = None,
    local_revision: int | None = None,
    now: float | None = None,
) -> dict[str, object]:
    ts = time.time() if now is None else now
    backup_age_s: float | str = "unknown"
    heartbeat_age_s: float | str = "unknown"
    verified_sets: int | str = "unknown"

    if heartbeat_path and Path(heartbeat_path).is_file():
        try:
            data = json.loads(Path(heartbeat_path).read_text())
            v_at = float(data["verified_at"])
            age = float(data["age_s"])
            if v_at <= ts + 60 and age >= 0:
                heartbeat_age_s = round(max(0.0, ts - v_at), 2)
                backup_age_s = round(age + max(0.0, ts - v_at), 2)
                verified_sets = int(data["verified"])
        except (ValueError, KeyError, TypeError, OSError):
            pass

    if isinstance(backup_age_s, float):
        tel.metrics.gauge("ledger_backup_age_seconds", backup_age_s)
        tel.metrics.gauge("ledger_backup_verify_heartbeat_age_s", float(heartbeat_age_s))
        tel.metrics.gauge("ledger_backup_verified_sets", int(verified_sets))
    else:
        tel.metrics.gauge("ledger_backup_age_seconds", None)
        tel.metrics.gauge("ledger_backup_verify_heartbeat_age_s", None)
        tel.metrics.gauge("ledger_backup_verified_sets", None)

    control_lag: int | str = "unknown"
    if isinstance(witness_revision, int) and isinstance(local_revision, int):
        control_lag = max(0, witness_revision - local_revision)
        tel.metrics.gauge("ledger_control_revision_lag", control_lag)
    else:
        tel.metrics.gauge("ledger_control_revision_lag", None)

    return {
        "backup_age_s": backup_age_s,
        "heartbeat_age_s": heartbeat_age_s,
        "verified_sets": verified_sets,
        "control_revision_lag": control_lag,
    }
