"""Tests for versioned decision model, JSON round-trip and legacy upgrade."""

from datetime import UTC, datetime
from uuid import uuid4

from backend.core.decisions import (
    ChosenEvidence,
    Decision,
    latest_decisions,
    load_decisions,
    stable_decision_id,
)
from packages.contracts.api import MatterLedgerResponse
from packages.contracts.domain import DealFact, LedgerIssue
from packages.contracts.enums import FactStatus, IssueSeverity, IssueState, IssueType


def test_decision_json_roundtrip_and_stable_identity():
    iid, fid, sid, vid, prev, actor_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), str(uuid4())
    fp = "a" * 64
    did = stable_decision_id(
        iid, state=IssueState.RESOLVED, authority="evidence", selected_value="120",
        evidence_span_ids=[sid], reason="Follow term sheet.", principal=actor_id,
        supersedes=prev, dependency_fingerprint=fp,
    )
    decision = Decision(
        decision_id=did, issue_id=iid, fact_id=fid, fact_key="additional_closing_days",
        state=IssueState.RESOLVED, authority="evidence", selected_value="120",
        evidence=[ChosenEvidence(span_id=sid, version_id=vid, quote="within 120 days", value="120")],
        reason="Follow term sheet.", principal=actor_id, resolved_by="Partner",
        supersedes=prev, dependency_fingerprint=fp, decided_at=datetime(2026, 12, 15, 6, 0, tzinfo=UTC),
    )
    restored = Decision.model_validate_json(decision.model_dump_json())
    assert restored == decision and restored.schema_version == 1 and restored.supersedes == prev
    assert restored.evidence[0].version_id == vid


def test_legacy_upgrade_preserves_history_without_inventing_evidence():
    mid, fid, iid, actor_id = uuid4(), uuid4(), uuid4(), str(uuid4())
    issue = LedgerIssue(
        id=iid, matter_id=mid, issue_type=IssueType.CROSS_DOCUMENT_CONFLICT,
        severity=IssueSeverity.BLOCKING, state=IssueState.RESOLVED, fact_id=fid,
        description="additional_closing_days: 90 vs 120",
        resolution_json={
            "state": "RESOLVED", "resolution_note": "Use 120 days per call",
            "selected_value": "120", "authorize_assumption": False, "resolved_by": "Partner",
        },
        updated_at=datetime(2026, 12, 14, 10, 0, tzinfo=UTC),
    )
    ledger = MatterLedgerResponse(
        matter_id=mid,
        facts=[DealFact(id=fid, matter_id=mid, fact_key="additional_closing_days",
                        status=FactStatus.CONFLICTING, metadata_json={"values": ["90", "120"]})],
        issues=[issue],
    )
    legacy_reviews = [
        {"actor": actor_id, "issue": {
            **issue.model_dump(mode="json"), "state": "DEFERRED",
            "resolution_json": {"state": "DEFERRED", "resolution_note": "Waiting", "resolved_by": "Partner"},
            "updated_at": "2026-12-13T10:00:00+00:00",
        }},
        {"actor": actor_id, "issue": issue.model_dump(mode="json")},
    ]
    first, second = load_decisions(legacy_reviews, ledger)
    assert first.legacy and second.legacy and first.state == IssueState.DEFERRED
    assert second.supersedes == first.decision_id and second.fact_key == "additional_closing_days"
    assert second.selected_value == "120" and second.evidence == [] and second.authority == "none"
    assert second.dependency_fingerprint == "" and second.principal == actor_id
    assert [d.decision_id for d in load_decisions(legacy_reviews, ledger)] == [first.decision_id, second.decision_id]
    fallback = latest_decisions([], ledger)[iid]
    assert fallback.legacy and fallback.evidence == [] and fallback.fact_key == "additional_closing_days"
