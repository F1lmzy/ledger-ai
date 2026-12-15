"""Tests for quality policy, hard safety invariants, and holdout separation (7B.10–7B.11)."""
from __future__ import annotations

from evals.certify.quality_policy import (
    HardSafetyCounts,
    HoldoutEvaluation,
    LiveOcrScore,
    PROPOSED_THRESHOLDS,
    RatioMetric,
    evaluate_quality_policy,
)


def _passing_holdout() -> HoldoutEvaluation:
    return HoldoutEvaluation(
        independent_gold=True,
        separate_held_transaction=True,
        counsel_review_recorded=True,
        reviewer_approved_thresholds=True,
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
            cold_timeout_count=0,
            warm_rotated_passed=True,
            cost_limit_usd=5.0,
        ),
    )


def test_complete_approved_holdout_passes():
    assert all(v["status"] == "proposed_pending_reviewer_approval" for v in PROPOSED_THRESHOLDS.values())
    res = evaluate_quality_policy(_passing_holdout())
    assert res["status"] == "PASS"
    assert res["ocr"]["exact_field"] == "200/200"
    assert res["ocr"]["crop_overlap"] == "198/200"
    assert res["ocr"]["human_verification"] == "200/200"


def test_missing_gold_unimplemented_metric_and_small_sample_are_blocked():
    ev = HoldoutEvaluation(
        metrics={
            "material_conflict_recall": RatioMetric(numerator=3, denominator=3),
            "supported_fill_recall": RatioMetric(numerator=0, denominator=0, implemented=False),
        }
    )
    res = evaluate_quality_policy(ev)
    assert res["status"] == "BLOCKED"
    assert "missing_independent_gold" in res["blockers"]
    assert "missing_separate_held_transaction" in res["blockers"]
    assert "thresholds_pending_reviewer_approval" in res["blockers"]
    assert "counsel_review_not_recorded" in res["blockers"]
    assert "insufficient_sample:material_conflict_recall:3<50" in res["blockers"]
    assert "metric_missing_or_unimplemented:supported_fill_recall" in res["blockers"]


def test_hard_safety_and_rotated_ocr_failures_fail_closed():
    ev = _passing_holdout().model_copy(
        update={
            "hard_safety": HardSafetyCounts(invented_facts_or_citations=1, lost_prior_markup=1),
            "ocr": LiveOcrScore(
                exact_field=RatioMetric(numerator=0, denominator=4),
                crop_overlap=RatioMetric(numerator=0, denominator=4),
                human_verification=RatioMetric(numerator=1, denominator=1),
                cold_timeout_count=2,
                warm_rotated_passed=False,
                cost_limit_usd=2.0,
            ),
        }
    )
    res = evaluate_quality_policy(ev)
    assert res["status"] == "FAIL"
    assert "hard_safety_violation:invented_facts_or_citations:1" in res["failures"]
    assert "hard_safety_violation:lost_prior_markup:1" in res["failures"]
    assert "rotated_scan_localization_unresolved" in res["failures"]
