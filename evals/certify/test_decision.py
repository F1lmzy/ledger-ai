"""Tests for the three-profile release decision engine (7B.13)."""
from __future__ import annotations

from datetime import datetime, timezone

from evals.certify.decision import evaluate_profiles
from evals.certify.manifest import BuildIdentity, CheckEvidence, EvidenceManifest
from evals.certify.ops_gates import HostedEquivalenceEvidence, OperationalGateEvidence, REQUIRED_MIGRATIONS
from evals.certify.quality_policy import HoldoutEvaluation, LiveOcrScore, RatioMetric


def _green_checks(sha: str, tree: str, ids: tuple[str, ...]) -> list[CheckEvidence]:
    now = datetime.now(timezone.utc).isoformat()
    return [
        CheckEvidence(
            check_id=cid, git_sha=sha, git_tree=tree, evaluator_revision="ev1",
            test_mode="offline", timestamp=now, outcome="PASS", artifact_hashes={},
        )
        for cid in ids
    ]


def _base_manifest(check_ids: tuple[str, ...]) -> EvidenceManifest:
    sha, tree = "2" * 40, "b" * 40
    return EvidenceManifest(
        baseline=BuildIdentity(role="baseline", git_sha="4" * 40, git_tree="a" * 40, config_profile="serving_phase3"),
        candidate=BuildIdentity(
            role="candidate", git_sha=sha, git_tree=tree, config_profile="integrated_7b",
            migrations={"010_recovery.sql": "m10"}, runtime_grants_sha256="g1",
            evaluator_revisions={"evals/certify": "ev1"},
        ),
        checks=_green_checks(sha, tree, check_ids),
    )


def test_green_public_suite_with_missing_hosted_restore_cannot_authorize_client_use():
    all_public = (
        "public_drafting", "private_helioform_drafting", "saved_artifacts_regression",
        "pearson_clean_checkout", "durable_phase3", "durable_excel", "scan_simulated",
        "financing_solstice", "proposal_review_and_approval", "local_recovery_6b",
        "observability_7a_local", "hosted_6a_overlap_probe", "hosted_4role_signed_in_checks",
        "private_regressions",
    )
    manifest = _base_manifest(all_public)
    hosted = HostedEquivalenceEvidence(
        source_mode="hosted_candidate", signed_in_role_checks=True, cf_version_and_image_pinned=True,
        migrations_applied=[f"{m}_sql" for m in REQUIRED_MIGRATIONS],
        r2_round_trip=True, grant_denials=True, repeat_delivery_single_pub=True,
        rollback_verified=True, probe_6a_hosted_overlap=True,
        restore_6b_independent_host=False, restore_6b_separate_bucket=False, witness_clearance=False,
    )
    ops = OperationalGateEvidence(
        latency_within_envelope=True, saturation_and_fairness_verified=True,
        backup_age_and_alerts_verified=True, incident_and_rollback_runbook_ready=True,
        named_operator="Named SRE", native_editor_enabled=False,
    )
    holdout = HoldoutEvaluation(
        independent_gold=True, separate_held_transaction=True,
        counsel_review_recorded=True, reviewer_approved_thresholds=True,
        metrics={
            "material_conflict_recall": RatioMetric(numerator=50, denominator=50),
            "supported_fill_recall": RatioMetric(numerator=96, denominator=100),
            "correct_abstention": RatioMetric(numerator=50, denominator=50),
            "critical_ocr_accuracy": RatioMetric(numerator=200, denominator=200),
        },
        ocr=LiveOcrScore(
            exact_field=RatioMetric(numerator=200, denominator=200),
            crop_overlap=RatioMetric(numerator=198, denominator=200),
            human_verification=RatioMetric(numerator=200, denominator=200),
            warm_rotated_passed=True, cost_limit_usd=5.0,
        ),
    )
    res = evaluate_profiles(manifest, hosted, ops, holdout)
    assert res["decisions"]["pearson_package"]["decision"] == "PASS"
    assert res["decisions"]["supervised_synthetic_pilot"]["decision"] == "PASS"
    client = res["decisions"]["confidential_client_data"]
    assert client["decision"] == "BLOCKED"
    assert "missing_hosted:restore_6b_independent_host" in client["blockers"]
    assert "missing_hosted:restore_6b_separate_bucket" in client["blockers"]
    assert "missing_hosted:witness_clearance" in client["blockers"]
