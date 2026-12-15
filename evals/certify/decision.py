"""Three-profile release decision engine and CLI (7B.13)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from evals.certify.manifest import EvidenceManifest, validate_manifest
from evals.certify.ops_gates import (
    HostedEquivalenceEvidence,
    OperationalGateEvidence,
    evaluate_hosted_equivalence,
    evaluate_operational_gates,
)
from evals.certify.quality_policy import HoldoutEvaluation, evaluate_quality_policy

PROFILES: dict[str, dict] = {
    "pearson_package": {
        "mandatory": ("public_drafting", "private_helioform_drafting", "saved_artifacts_regression", "pearson_clean_checkout"),
        "disabled": ("hosted_cutover", "live_remote_llm", "live_remote_ocr", "native_editor_hosted"),
        "requires_hosted_equiv": False, "requires_ops": False, "requires_holdout": False,
    },
    "supervised_synthetic_pilot": {
        "mandatory": (
            "public_drafting", "durable_phase3", "durable_excel", "scan_simulated",
            "financing_solstice", "proposal_review_and_approval", "local_recovery_6b",
            "observability_7a_local", "hosted_6a_overlap_probe", "hosted_4role_signed_in_checks",
        ),
        "disabled": ("native_editor", "live_remote_ocr", "live_remote_llm", "client_data_ingestion"),
        "requires_hosted_equiv": False, "requires_ops": True, "requires_holdout": False,
    },
    "confidential_client_data": {
        "mandatory": (
            "public_drafting", "durable_phase3", "durable_excel", "scan_simulated",
            "financing_solstice", "proposal_review_and_approval", "private_regressions",
            "observability_7a_local", "hosted_6a_overlap_probe", "hosted_4role_signed_in_checks",
        ),
        "disabled": ("native_editor",),
        "requires_hosted_equiv": True, "requires_ops": True, "requires_holdout": True,
    },
}

STOP_CONDITIONS = (
    "Any invented fact/citation, unintended edit, lost prior markup, or duplicate/lost publication.",
    "Any cross-tenant read/write or grant-revocation bypass.",
    "ActiveDispatchDelay > 60s (awake) or DbPoolSaturation headroom == 0 on warm engine.",
    "Backup verification heartbeat missing (>4500s) or backup age > 22h.",
)


def evaluate_profiles(
    manifest: EvidenceManifest,
    hosted: HostedEquivalenceEvidence,
    ops: OperationalGateEvidence,
    holdout: HoldoutEvaluation,
    *,
    max_age_hours: float = 24.0,
) -> dict:
    base_errors = validate_manifest(manifest, max_age_hours=max_age_hours)
    by_id = {c.check_id: c for c in manifest.checks}
    hosted_res = evaluate_hosted_equivalence(hosted)
    ops_res = evaluate_operational_gates(ops)
    qual_res = evaluate_quality_policy(holdout)

    decisions: dict[str, dict] = {}
    for name, spec in PROFILES.items():
        failures: list[str] = []
        blockers: list[str] = []
        if base_errors:
            failures.extend(base_errors)
        evidence_map: dict[str, str] = {}
        for req in spec["mandatory"]:
            chk = by_id.get(req)
            if chk is None:
                evidence_map[req] = "BLOCKED"
                blockers.append(f"missing_check:{req}")
            else:
                evidence_map[req] = chk.outcome
                if chk.outcome in ("FAIL", "ERROR"):
                    failures.append(f"failed_check:{req}:{chk.outcome}")
                elif chk.outcome != "PASS":
                    blockers.append(f"blocked_check:{req}:{chk.outcome}")
        if spec["requires_hosted_equiv"]:
            failures.extend(hosted_res["failures"])
            blockers.extend(hosted_res["blockers"])
        if spec["requires_ops"]:
            failures.extend(ops_res["failures"])
            blockers.extend(ops_res["blockers"])
        if spec["requires_holdout"]:
            failures.extend(qual_res["failures"])
            blockers.extend(qual_res["blockers"])
        status = "FAIL" if failures else ("BLOCKED" if blockers else "PASS")
        decisions[name] = {
            "decision": status,
            "mandatory": evidence_map,
            "disabled_capabilities": sorted(set(spec["disabled"]) | set(ops_res["disabled_capabilities"])),
            "failures": sorted(set(failures)),
            "blockers": sorted(set(blockers)),
        }
    return {
        "schema_version": 1,
        "baseline_sha": manifest.baseline.git_sha,
        "candidate_sha": manifest.candidate.git_sha,
        "decisions": decisions,
        "hosted_equivalence": hosted_res,
        "operational_gates": ops_res,
        "quality_policy": qual_res,
        "stop_conditions": list(STOP_CONDITIONS),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate 7B release decision from manifest bundle.")
    parser.add_argument("--bundle", required=True, type=Path, help="Input JSON bundle path")
    parser.add_argument("--out", type=Path, help="Optional output decision JSON path (outside git)")
    args = parser.parse_args(argv)
    raw = json.loads(args.bundle.read_text())
    report = evaluate_profiles(
        EvidenceManifest.model_validate(raw["manifest"]),
        HostedEquivalenceEvidence.model_validate(raw["hosted"]),
        OperationalGateEvidence.model_validate(raw["ops"]),
        HoldoutEvaluation.model_validate(raw["holdout"]),
    )
    rendered = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered)
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
