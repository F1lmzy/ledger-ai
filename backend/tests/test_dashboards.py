"""Validate shipped dashboards, Prometheus alert rules, and runbook anchor integrity."""

from __future__ import annotations

import json
import re
from pathlib import Path

from backend.alerts import evaluate

DASH_DIR = Path("infra/observability/dashboards")
ALERTS_YML = Path("infra/observability/alerts.yml")
RUNBOOK = Path("docs/observability-runbook.md")
FORBIDDEN_LABELS = ("tenant=", "org=", "user=", "principal=", "run_id=", "document_id=", "matter_id=", "object_id=")


def test_four_dashboard_views_valid_and_entity_free():
    expected = {"edge_storage.json", "workflow.json", "processing.json", "recovery.json"}
    found = {p.name for p in DASH_DIR.glob("*.json")}
    assert expected == found
    for path in sorted(DASH_DIR.glob("*.json")):
        data = json.loads(path.read_text())
        assert data["title"] and data["uid"] and len(data["panels"]) >= 4
        raw = path.read_text()
        for bad in FORBIDDEN_LABELS:
            assert bad not in raw, f"High-cardinality label {bad} in {path}"


def test_alert_rules_and_runbook_anchors_match():
    yml = ALERTS_YML.read_text()
    rb = RUNBOOK.read_text()
    anchors = set(re.findall(r"\{#([a-z0-9-]+)\}", rb))
    for bad in FORBIDDEN_LABELS:
        assert bad not in yml
    for alert in evaluate({
        "runtime": "temporal", "engine_awake": True, "outbox_age_s": 90,
        "stalled_job_s": 800, "temporal_pulse_age_s": 60,
        "backup_age_s": "unknown", "heartbeat_age_s": "unknown", "db_pool_timeouts": 1,
    }):
        anchor = alert.runbook.split("#", 1)[1]
        assert anchor in anchors, f"Missing runbook section #{anchor}"
        assert anchor in yml, f"Missing alert link #{anchor} in alerts.yml"
