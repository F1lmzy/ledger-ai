"""Tests for hosted equivalence and operational readiness gates (7B.8–7B.9)."""
from __future__ import annotations

from evals.certify.ops_gates import (
    HostedEquivalenceEvidence,
    OperationalGateEvidence,
    REQUIRED_MIGRATIONS,
    evaluate_hosted_equivalence,
    evaluate_operational_gates,
)


def _passing_hosted() -> HostedEquivalenceEvidence:
    return HostedEquivalenceEvidence(
        source_mode="hosted_candidate",
        signed_in_role_checks=True,
        cf_version_and_image_pinned=True,
        migrations_applied=[f"{m}_sql" for m in REQUIRED_MIGRATIONS],
        r2_round_trip=True,
        grant_denials=True,
        repeat_delivery_single_pub=True,
        rollback_verified=True,
        probe_6a_hosted_overlap=True,
        restore_6b_independent_host=True,
        restore_6b_separate_bucket=True,
        witness_clearance=True,
        restore_6b_rpo_hours=12.0,
        restore_6b_rto_minutes=25.0,
    )


def test_local_simulation_cannot_satisfy_hosted_equivalence():
    ev = _passing_hosted().model_copy(update={"source_mode": "local_simulation"})
    res = evaluate_hosted_equivalence(ev)
    assert res["status"] == "BLOCKED"
    assert "local_simulation_cannot_satisfy_hosted_equivalence" in res["blockers"]


def test_hosted_equivalence_enforces_migrations_restore_and_rpo_rto():
    assert evaluate_hosted_equivalence(_passing_hosted())["status"] == "PASS"

    no_010 = _passing_hosted().model_copy(update={"migrations_applied": [f"{n:03d}" for n in range(1, 10)]})
    res_m = evaluate_hosted_equivalence(no_010)
    assert res_m["status"] == "BLOCKED" and "missing_migrations:010,011" in res_m["blockers"]

    slow = _passing_hosted().model_copy(update={"restore_6b_rpo_hours": 26.0, "restore_6b_rto_minutes": 75.0})
    res_s = evaluate_hosted_equivalence(slow)
    assert res_s["status"] == "FAIL"
    assert any("rpo_exceeded" in f for f in res_s["failures"])
    assert any("rto_exceeded" in f for f in res_s["failures"])


def test_operational_gates_require_operator_and_disable_unverified_features():
    base = OperationalGateEvidence(
        latency_within_envelope=True,
        saturation_and_fairness_verified=True,
        backup_age_and_alerts_verified=True,
        incident_and_rollback_runbook_ready=True,
        named_operator="On-call SRE",
        native_editor_enabled=False,
        optional_capabilities={"live_ocr": {"enabled": False, "verified": False}},
    )
    ok = evaluate_operational_gates(base)
    assert ok["status"] == "PASS"
    assert ok["disabled_capabilities"] == ["native_editor", "live_ocr"]

    bad_ed = base.model_copy(update={"native_editor_enabled": True, "native_editor_checks": {"session": True}})
    res_ed = evaluate_operational_gates(bad_ed)
    assert res_ed["status"] == "FAIL"
    assert any("native_editor_enabled_without_checks" in f for f in res_ed["failures"])

    bad_opt = base.model_copy(update={"optional_capabilities": {"live_ocr": {"enabled": True, "verified": False}}})
    assert evaluate_operational_gates(bad_opt)["status"] == "FAIL"

    no_op = base.model_copy(update={"named_operator": ""})
    res_no = evaluate_operational_gates(no_op)
    assert res_no["status"] == "BLOCKED" and "missing_named_operator" in res_no["blockers"]
