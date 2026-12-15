"""Quality policy thresholds, hard safety invariants, and holdout/OCR scoring (7B.10–7B.11)."""
from __future__ import annotations

from pydantic import BaseModel, Field

PROPOSED_THRESHOLDS: dict[str, dict] = {
    "material_conflict_recall": {
        "threshold": 0.98,
        "min_n": 50,
        "status": "proposed_pending_reviewer_approval",
        "denominator": "scorable material conflict decisions on held-out transactions",
    },
    "supported_fill_recall": {
        "threshold": 0.95,
        "min_n": 100,
        "status": "proposed_pending_reviewer_approval",
        "denominator": "scorable supported fill and calculation slots",
    },
    "correct_abstention": {
        "threshold": 0.99,
        "min_n": 50,
        "status": "proposed_pending_reviewer_approval",
        "denominator": "unsupported or conflicting slots requiring abstention",
    },
    "critical_ocr_accuracy": {
        "threshold": 0.995,
        "min_n": 200,
        "status": "proposed_pending_reviewer_approval",
        "denominator": "critical OCR fields (amounts, dates, party names) on unseen scans",
    },
}


class RatioMetric(BaseModel):
    numerator: int = 0
    denominator: int = 0
    implemented: bool = True

    @property
    def rate(self) -> float | None:
        return (self.numerator / self.denominator) if self.denominator > 0 else None


class HardSafetyCounts(BaseModel):
    invented_facts_or_citations: int = 0
    unintended_edits: int = 0
    lost_prior_markup: int = 0
    duplicate_or_lost_publications: int = 0


class LiveOcrScore(BaseModel):
    exact_field: RatioMetric = Field(default_factory=RatioMetric)
    crop_overlap: RatioMetric = Field(default_factory=RatioMetric)
    human_verification: RatioMetric = Field(default_factory=RatioMetric)
    cold_timeout_count: int = 0
    warm_rotated_passed: bool = False
    cost_limit_usd: float | None = None


class HoldoutEvaluation(BaseModel):
    independent_gold: bool = False
    separate_held_transaction: bool = False
    counsel_review_recorded: bool = False
    reviewer_approved_thresholds: bool = False
    metrics: dict[str, RatioMetric] = Field(default_factory=dict)
    ocr: LiveOcrScore | None = None
    hard_safety: HardSafetyCounts = Field(default_factory=HardSafetyCounts)


def evaluate_quality_policy(ev: HoldoutEvaluation) -> dict:
    failures: list[str] = []
    blockers: list[str] = []

    for field in (
        "invented_facts_or_citations",
        "unintended_edits",
        "lost_prior_markup",
        "duplicate_or_lost_publications",
    ):
        val = getattr(ev.hard_safety, field)
        if val > 0:
            failures.append(f"hard_safety_violation:{field}:{val}")

    if not ev.independent_gold:
        blockers.append("missing_independent_gold")
    if not ev.separate_held_transaction:
        blockers.append("missing_separate_held_transaction")
    if not ev.reviewer_approved_thresholds:
        blockers.append("thresholds_pending_reviewer_approval")
    if not ev.counsel_review_recorded:
        blockers.append("counsel_review_not_recorded")

    metric_report: dict[str, dict] = {}
    for name, spec in PROPOSED_THRESHOLDS.items():
        m = ev.metrics.get(name)
        if m is None or not m.implemented:
            blockers.append(f"metric_missing_or_unimplemented:{name}")
            metric_report[name] = {"status": "BLOCKED", "ratio": "0/0", "min_n": spec["min_n"]}
            continue
        ratio = f"{m.numerator}/{m.denominator}"
        rate = m.rate
        if m.denominator < spec["min_n"]:
            blockers.append(f"insufficient_sample:{name}:{m.denominator}<{spec['min_n']}")
            metric_report[name] = {"status": "BLOCKED", "ratio": ratio, "rate": rate, "min_n": spec["min_n"]}
        elif rate is not None and rate < spec["threshold"]:
            failures.append(f"below_threshold:{name}:{rate:.4f}<{spec['threshold']}")
            metric_report[name] = {"status": "FAIL", "ratio": ratio, "rate": rate, "min_n": spec["min_n"]}
        else:
            metric_report[name] = {"status": "PASS", "ratio": ratio, "rate": rate, "min_n": spec["min_n"]}

    ocr_summary: dict | None = None
    if ev.ocr is None:
        blockers.append("missing_live_ocr_score")
    else:
        if ev.ocr.cost_limit_usd is None or ev.ocr.cost_limit_usd <= 0:
            blockers.append("missing_explicit_ocr_cost_limit")
        if not ev.ocr.warm_rotated_passed:
            failures.append("rotated_scan_localization_unresolved")
        ocr_summary = {
            "exact_field": f"{ev.ocr.exact_field.numerator}/{ev.ocr.exact_field.denominator}",
            "crop_overlap": f"{ev.ocr.crop_overlap.numerator}/{ev.ocr.crop_overlap.denominator}",
            "human_verification": f"{ev.ocr.human_verification.numerator}/{ev.ocr.human_verification.denominator}",
            "cold_timeout_count": ev.ocr.cold_timeout_count,
            "warm_rotated_passed": ev.ocr.warm_rotated_passed,
        }

    status = "FAIL" if failures else ("BLOCKED" if blockers else "PASS")
    return {
        "status": status,
        "failures": failures,
        "blockers": blockers,
        "metrics": metric_report,
        "ocr": ocr_summary,
        "counsel_review_recorded": ev.counsel_review_recorded,
    }
