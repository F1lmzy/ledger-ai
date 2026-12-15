"""Verify CI workflow lanes, sparse checkout isolation, and 6A/6B gates (7B.2)."""
from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/phase3.yml"


def _load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _steps_text(job: dict) -> str:
    return "\n".join(str(s.get("run", "")) for s in job["steps"])


def test_shared_jobs_exclude_private_room_and_include_synthetic_resources():
    wf = _load()
    for name in ("change", "integration"):
        checkout = wf["jobs"][name]["steps"][0]
        sparse = checkout["with"]["sparse-checkout"].split()
        for required in ("backend", "packages", "migrations", "infra", "frontend", "evals", "docs"):
            assert required in sparse, f"{name} missing {required}"
        assert "AGENT-DEV-DOCS" not in sparse


def test_change_lane_covers_4a_to_7b_frontend_and_browser():
    wf = _load()
    body = _steps_text(wf["jobs"]["change"])
    for token in (
        "evals/drafting",
        "evals.drafting --out",
        "test_decisions.py",
        "test_financing_review.py",
        "test_approval_pdf.py",
        "test_telemetry_canaries.py",
        "npm run build",
        "instruction.spec.ts",
        "reading.spec.ts",
        "workbook.spec.ts",
    ):
        assert token in body, f"Missing {token} in change job"


def test_integration_lane_requires_real_6a_probe_and_6b_rehearsal():
    wf = _load()
    body = _steps_text(wf["jobs"]["integration"])
    assert "make processor-image" in body
    assert "python -m backend.probe" in body
    assert "make test-phase3" in body
    assert "make test-recovery6b" in body
    assert "evals.scan_check" in body
    assert "evals.financing" in body
    assert "PROCESSOR_DISABLED" not in body
