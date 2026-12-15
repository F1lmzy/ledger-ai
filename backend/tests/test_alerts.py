"""Tests for alert thresholds, wake-interval accounting, Temporal-only pulse, and real webhook recovery."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from backend.alerts import Notifier, evaluate


def test_dispatch_delay_accounts_for_ten_minute_wake_and_twelve_minute_stall():
    base = {"runtime": "cloudflare", "backup_age_s": 3600, "heartbeat_age_s": 300}
    # Sleeping engine within 10m wake + 60s window must not alert.
    assert evaluate({**base, "engine_awake": False, "outbox_age_s": 420}) == []
    # Active engine over 60s alerts.
    names = [a.name for a in evaluate({**base, "engine_awake": True, "outbox_age_s": 65})]
    assert names == ["ActiveDispatchDelay"]
    # Sleeping engine beyond 10m + 60s alerts.
    names_sleep = [a.name for a in evaluate({**base, "engine_awake": False, "outbox_age_s": 665})]
    assert names_sleep == ["ActiveDispatchDelay"]
    # 12 minutes without progress alerts.
    stalled = [a.name for a in evaluate({**base, "stalled_job_s": 725})]
    assert stalled == ["WorkflowNoProgress"]


def test_pulse_rule_applies_only_to_temporal_and_backup_alerts_before_24h():
    # Cloudflare path never fires Temporal pulse alert.
    cf = evaluate({"runtime": "cloudflare", "temporal_pulse_age_s": 999, "backup_age_s": 100, "heartbeat_age_s": 10})
    assert all(a.name != "TemporalPulseMissing" for a in cf)
    # Temporal path fires after 45s.
    tp = evaluate({"runtime": "temporal", "temporal_pulse_age_s": 50, "backup_age_s": 100, "heartbeat_age_s": 10})
    assert [a.name for a in tp] == ["TemporalPulseMissing"]
    # Backup warns at 18h, critical at 22h (before 24h), and alerts when unknown.
    warn = evaluate({"runtime": "cloudflare", "backup_age_s": 19 * 3600, "heartbeat_age_s": 60})
    assert [(a.name, a.severity) for a in warn] == [("BackupAgeApproachingRPO", "warning")]
    crit = evaluate({"runtime": "cloudflare", "backup_age_s": 22 * 3600 + 60, "heartbeat_age_s": 60})
    assert [(a.name, a.severity) for a in crit] == [("BackupAgeApproachingRPO", "critical")]
    unk = evaluate({"runtime": "cloudflare", "backup_age_s": "unknown", "heartbeat_age_s": "unknown"})
    assert [a.name for a in unk] == ["BackupProofMissing"]


def test_real_webhook_notification_and_recovery_with_runbook_link():
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            received.append(json.loads(raw))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/alerts"
        notifier = Notifier()
        firing = evaluate({"runtime": "cloudflare", "engine_awake": True, "outbox_age_s": 75,
                           "backup_age_s": 100, "heartbeat_age_s": 10})
        notifier.sync(url, firing)
        healthy = evaluate({"runtime": "cloudflare", "engine_awake": True, "outbox_age_s": 1,
                            "backup_age_s": 100, "heartbeat_age_s": 10})
        notifier.sync(url, healthy)
    finally:
        srv.shutdown()
        t.join(timeout=2)

    assert len(received) == 2
    assert received[0]["name"] == "ActiveDispatchDelay"
    assert received[0]["status"] == "firing"
    assert received[0]["runbook"] == "docs/observability-runbook.md#active-dispatch-delay"
    assert received[1]["name"] == "ActiveDispatchDelay"
    assert received[1]["status"] == "resolved"
    assert received[1]["runbook"] == "docs/observability-runbook.md#active-dispatch-delay"
