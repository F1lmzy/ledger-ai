"""Hosted equivalence (6A/6B/6C) and operational readiness (7A) gates (7B.8–7B.9)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

REQUIRED_MIGRATIONS = tuple(f"{n:03d}" for n in range(1, 11))
EDITOR_CHECKS = ("session", "cache", "callback", "revocation", "licensing")


class HostedEquivalenceEvidence(BaseModel):
    source_mode: Literal["hosted_candidate", "local_simulation"] = "local_simulation"
    signed_in_role_checks: bool = False
    cf_version_and_image_pinned: bool = False
    migrations_applied: list[str] = Field(default_factory=list)
    r2_round_trip: bool = False
    grant_denials: bool = False
    repeat_delivery_single_pub: bool = False
    rollback_verified: bool = False
    probe_6a_hosted_overlap: bool = False
    restore_6b_independent_host: bool = False
    restore_6b_separate_bucket: bool = False
    witness_clearance: bool = False
    restore_6b_rpo_hours: float | None = None
    restore_6b_rto_minutes: float | None = None


class OperationalGateEvidence(BaseModel):
    latency_within_envelope: bool = False
    saturation_and_fairness_verified: bool = False
    backup_age_and_alerts_verified: bool = False
    incident_and_rollback_runbook_ready: bool = False
    named_operator: str = ""
    native_editor_enabled: bool = False
    native_editor_checks: dict[str, bool] = Field(default_factory=dict)
    optional_capabilities: dict[str, dict[str, bool]] = Field(default_factory=dict)


def evaluate_hosted_equivalence(ev: HostedEquivalenceEvidence) -> dict:
    if ev.source_mode != "hosted_candidate":
        return {
            "status": "BLOCKED",
            "blockers": ["local_simulation_cannot_satisfy_hosted_equivalence"],
            "failures": [],
        }
    blockers: list[str] = []
    failures: list[str] = []
    prefixes = {m[:3] for m in ev.migrations_applied}
    missing_migs = [m for m in REQUIRED_MIGRATIONS if m not in prefixes]
    if missing_migs:
        blockers.append(f"missing_migrations:{','.join(missing_migs)}")
    for field_name in (
        "signed_in_role_checks",
        "cf_version_and_image_pinned",
        "r2_round_trip",
        "grant_denials",
        "repeat_delivery_single_pub",
        "rollback_verified",
        "probe_6a_hosted_overlap",
        "restore_6b_independent_host",
        "restore_6b_separate_bucket",
        "witness_clearance",
    ):
        if not getattr(ev, field_name):
            blockers.append(f"missing_hosted:{field_name}")
    if ev.restore_6b_rpo_hours is None:
        blockers.append("missing_hosted:restore_6b_rpo_hours")
    elif ev.restore_6b_rpo_hours > 24.0:
        failures.append(f"rpo_exceeded:{ev.restore_6b_rpo_hours}h>24h")
    if ev.restore_6b_rto_minutes is None:
        blockers.append("missing_hosted:restore_6b_rto_minutes")
    elif ev.restore_6b_rto_minutes > 60.0:
        failures.append(f"rto_exceeded:{ev.restore_6b_rto_minutes}m>60m")
    status = "FAIL" if failures else ("BLOCKED" if blockers else "PASS")
    return {"status": status, "blockers": blockers, "failures": failures}


def evaluate_operational_gates(ev: OperationalGateEvidence) -> dict:
    blockers: list[str] = []
    failures: list[str] = []
    disabled: list[str] = []
    for key in (
        "latency_within_envelope",
        "saturation_and_fairness_verified",
        "backup_age_and_alerts_verified",
        "incident_and_rollback_runbook_ready",
    ):
        if not getattr(ev, key):
            blockers.append(f"ops_unverified:{key}")
    if not ev.named_operator.strip():
        blockers.append("missing_named_operator")
    if ev.native_editor_enabled:
        missing = [k for k in EDITOR_CHECKS if not ev.native_editor_checks.get(k)]
        if missing:
            failures.append(f"native_editor_enabled_without_checks:{','.join(missing)}")
    else:
        disabled.append("native_editor")
    for cap, state in sorted(ev.optional_capabilities.items()):
        enabled = bool(state.get("enabled", False))
        verified = bool(state.get("verified", False))
        if enabled and not verified:
            failures.append(f"unverified_optional_capability_enabled:{cap}")
        elif not enabled:
            disabled.append(cap)
    status = "FAIL" if failures else ("BLOCKED" if blockers else "PASS")
    return {
        "status": status,
        "blockers": blockers,
        "failures": failures,
        "disabled_capabilities": disabled,
    }
