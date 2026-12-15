"""Alert evaluator and webhook notifier with firing/recovery state and runbook links."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import httpx

RUNBOOK = "docs/observability-runbook.md"
ACTIVE_DISPATCH_S = 60.0
CRON_WAKE_INTERVAL_S = 600.0
NO_PROGRESS_S = 720.0
TEMPORAL_PULSE_S = 45.0
BACKUP_WARN_S = 18 * 3600.0
BACKUP_CRIT_S = 22 * 3600.0
HEARTBEAT_MAX_S = 4500.0


@dataclass(frozen=True)
class Alert:
    name: str
    severity: str
    summary: str
    runbook: str
    status: str = "firing"


def evaluate(state: dict[str, object]) -> list[Alert]:
    alerts: list[Alert] = []
    runtime = str(state.get("runtime", "cloudflare"))
    engine_awake = bool(state.get("engine_awake", True))
    dispatch_s = float(state.get("outbox_age_s") or 0.0)
    limit_s = ACTIVE_DISPATCH_S if engine_awake else (CRON_WAKE_INTERVAL_S + ACTIVE_DISPATCH_S)
    if dispatch_s > limit_s:
        alerts.append(Alert(
            "ActiveDispatchDelay", "critical",
            f"Undispatched job age {dispatch_s:.1f}s exceeds {limit_s:.0f}s threshold",
            f"{RUNBOOK}#active-dispatch-delay",
        ))

    stalled_s = float(state.get("stalled_job_s") or 0.0)
    if stalled_s > NO_PROGRESS_S:
        alerts.append(Alert(
            "WorkflowNoProgress", "critical",
            f"Active run made no checkpoint progress for {stalled_s:.0f}s (>720s)",
            f"{RUNBOOK}#workflow-no-progress",
        ))

    if runtime == "temporal":
        pulse_age = state.get("temporal_pulse_age_s", "unknown")
        if pulse_age == "unknown" or float(pulse_age) > TEMPORAL_PULSE_S:
            alerts.append(Alert(
                "TemporalPulseMissing", "critical",
                f"Temporal worker pulse stale or unknown ({pulse_age})",
                f"{RUNBOOK}#temporal-pulse-missing",
            ))

    backup_age = state.get("backup_age_s", "unknown")
    hb_age = state.get("heartbeat_age_s", "unknown")
    if backup_age == "unknown" or hb_age == "unknown":
        alerts.append(Alert(
            "BackupProofMissing", "critical",
            "Verified backup age or verification heartbeat is unknown",
            f"{RUNBOOK}#backup-age-rpo",
        ))
    else:
        b_s, h_s = float(backup_age), float(hb_age)
        if b_s >= BACKUP_CRIT_S or h_s > HEARTBEAT_MAX_S:
            alerts.append(Alert(
                "BackupAgeApproachingRPO", "critical",
                f"Backup age {b_s:.0f}s (>=22h) or verify heartbeat {h_s:.0f}s stale",
                f"{RUNBOOK}#backup-age-rpo",
            ))
        elif b_s >= BACKUP_WARN_S:
            alerts.append(Alert(
                "BackupAgeApproachingRPO", "warning",
                f"Backup age {b_s:.0f}s reached 18h warning before 24h RPO",
                f"{RUNBOOK}#backup-age-rpo",
            ))

    if int(state.get("db_pool_timeouts") or 0) > 0 or (
        float(state.get("db_reserve_wait_ms") or 0.0) >= 50.0 and not bool(state.get("boot_changed", False))
    ):
        alerts.append(Alert(
            "DbPoolSaturation", "critical",
            "Database slot saturation detected while engine is warm",
            f"{RUNBOOK}#db-pool-saturation",
        ))
    return alerts


class Notifier:
    """Tracks active alerts and delivers real firing and recovery webhook notifications."""

    def __init__(self) -> None:
        self.active: dict[str, Alert] = {}

    def sync(self, webhook_url: str, current: list[Alert]) -> list[dict[str, object]]:
        sent: list[dict[str, object]] = []
        by_name = {a.name: a for a in current}
        events: list[Alert] = []
        for name, alert in by_name.items():
            if name not in self.active or self.active[name].severity != alert.severity:
                events.append(alert)
        for name, prev in list(self.active.items()):
            if name not in by_name:
                events.append(Alert(prev.name, prev.severity, f"Recovered: {prev.name}", prev.runbook, status="resolved"))
        self.active = by_name
        if not events:
            return sent
        with httpx.Client(timeout=5, trust_env=False) as client:
            for ev in events:
                payload = asdict(ev)
                client.post(webhook_url, json=payload).raise_for_status()
                sent.append(payload)
        return sent
