"""Unit tests for public drafting quality gate and regression fixtures (7B.4)."""
from __future__ import annotations

import pytest

from evals.certify.drafting_gate import run_drafting_gate, validate_drafting_report


def _case(name: str, m: tuple[int, int], i: tuple[int, int], status: str = "PASS", unscored=None, unexpected=None):
    return {
        "name": name,
        "status": status,
        "material_recall": {"numerator": m[0], "denominator": m[1], "rate": m[0] / m[1] if m[1] else None},
        "instance_coverage": {"numerator": i[0], "denominator": i[1], "rate": i[0] / i[1] if i[1] else None},
        "unscored": unscored or {},
        "unexpected_changes": unexpected or [],
    }


def test_matching_dev_baseline_passes():
    report = {
        "version": 1,
        "mode": "offline-replay",
        "cases": [_case("juniper", (3, 3), (2, 2)), _case("quarry", (4, 4), (3, 3))],
    }
    res = validate_drafting_report(report)
    assert res["status"] == "PASS" and res["exit_code"] == 0 and res["errors"] == []
    assert res["cases"]["juniper"]["matches_dev_baseline"] is True


def test_missing_or_empty_case_cannot_pass():
    missed = {"version": 1, "mode": "offline-replay", "cases": [_case("juniper", (3, 3), (2, 2))]}
    res_missed = validate_drafting_report(missed)
    assert res_missed["status"] == "ERROR" and res_missed["exit_code"] == 3
    assert "missing_case:quarry" in res_missed["errors"]

    empty_cases = {"version": 1, "mode": "offline-replay", "cases": []}
    res_empty = validate_drafting_report(empty_cases)
    assert res_empty["status"] == "ERROR" and "empty_cases" in res_empty["errors"]

    zero_den = {
        "version": 1,
        "mode": "offline-replay",
        "cases": [_case("juniper", (0, 0), (2, 2)), _case("quarry", (4, 4), (3, 3))],
    }
    res_zero = validate_drafting_report(zero_den)
    assert res_zero["status"] == "ERROR" and "empty_denominator:juniper" in res_zero["errors"]


def test_unscored_unexpected_and_blocked_exit_codes_respected():
    bad = {
        "version": 1,
        "mode": "offline-replay",
        "cases": [
            _case("juniper", (3, 3), (2, 2), unscored={"anchor_missing": 1}),
            _case("quarry", (4, 4), (3, 3), unexpected=[{"kind": "extra_edit"}]),
        ],
    }
    res = validate_drafting_report(bad)
    assert res["status"] == "QUALITY_FAIL" and res["exit_code"] == 1
    assert "unscored_observations:juniper:1" in res["errors"]
    assert "unexpected_changes:quarry:1" in res["errors"]

    blocked = {
        "version": 1,
        "mode": "offline-replay",
        "cases": [
            _case("juniper", (3, 3), (2, 2)),
            {"name": "quarry", "status": "BLOCKED", "reason": "No Calc"},
        ],
    }
    res_b = validate_drafting_report(blocked)
    assert res_b["status"] == "BLOCKED" and res_b["exit_code"] == 2


def test_refuses_stale_preexisting_output_dir(tmp_path):
    (tmp_path / "drafting.json").write_text("{}")
    with pytest.raises(ValueError, match="already contains"):
        run_drafting_gate(tmp_path)
