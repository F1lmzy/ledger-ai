"""Versioned counsel decisions and lossless adaptation of legacy resolutions."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from packages.contracts.enums import IssueState

AuthorityKind = Literal["none", "evidence", "assumption"]


class ChosenEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    span_id: UUID
    version_id: UUID | None = None
    quote: str = ""
    value: str | None = None


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    decision_id: UUID
    issue_id: UUID
    fact_id: UUID | None = None
    fact_key: str | None = None
    state: IssueState
    authority: AuthorityKind = "none"
    selected_value: str | None = None
    evidence: list[ChosenEvidence] = Field(default_factory=list)
    reason: str = Field(..., min_length=1)
    principal: str = Field(..., min_length=1)
    resolved_by: str = "counsel"
    supersedes: UUID | None = None
    dependency_fingerprint: str = ""
    decided_at: datetime
    legacy: bool = False


def stable_decision_id(
    issue_id: UUID,
    *,
    state: IssueState,
    authority: AuthorityKind,
    selected_value: str | None,
    evidence_span_ids: list[UUID],
    reason: str,
    principal: str,
    supersedes: UUID | None,
    dependency_fingerprint: str,
) -> UUID:
    payload = [
        state.value, authority, selected_value,
        sorted(str(s) for s in evidence_span_ids),
        reason.strip(), principal,
        str(supersedes) if supersedes else None, dependency_fingerprint,
    ]
    return uuid5(issue_id, "decision:v1:" + json.dumps(payload, separators=(",", ":")))


def evidence_fingerprint(db, mid: UUID | None = None) -> str:
    """Stable hash of active document head versions and OCR reading decisions."""
    docs = [d for d in db.docs.values() if mid is None or d.matter_id == mid]
    versions = {
        str(d.id): str(d.head_version_id)
        for d in docs
        if not d.role.startswith("export_") and d.head_version_id is not None
    }
    readings = [
        {k: r.get(k) for k in ("reading", "action", "correction", "at")}
        for r in getattr(db, "reviews", ())
        if isinstance(r, dict) and "reading" in r
    ]
    return sha256(json.dumps({"versions": versions, "readings": readings}, sort_keys=True).encode()).hexdigest()


def _parse_time(value) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return datetime(1970, 1, 1, tzinfo=UTC)


def adapt_legacy_entry(entry: dict, index: int, *, fact_keys=None, supersedes=None) -> Decision | None:
    issue = entry.get("issue")
    if not isinstance(issue, dict) or "reading" in (res := issue.get("resolution_json") or {}):
        return None
    try:
        state = IssueState(res.get("state") or issue.get("state") or IssueState.RESOLVED.value)
    except ValueError:
        return None
    if state == IssueState.OPEN:
        return None
    iid = UUID(str(issue["id"]))
    fid = UUID(str(issue["fact_id"])) if issue.get("fact_id") else None
    raw_val = res.get("selected_value")
    selected = None if raw_val in (None, "") else str(raw_val)
    authority: AuthorityKind = (
        "assumption" if state == IssueState.RESOLVED and res.get("authorize_assumption") and selected else "none"
    )
    reason = str(res.get("resolution_note") or "Legacy resolution").strip() or "Legacy resolution"
    resolved_by = str(res.get("resolved_by") or "counsel")
    principal = str(entry.get("actor") or f"legacy:{resolved_by}")
    decided_at = _parse_time(issue.get("updated_at") or issue.get("created_at"))
    did = uuid5(iid, f"legacy:v1:{index}:{decided_at.isoformat()}:{state.value}:{authority}:{selected}:{reason}")
    return Decision(
        decision_id=did, issue_id=iid, fact_id=fid,
        fact_key=(fact_keys or {}).get(fid) if fid else None,
        state=state, authority=authority, selected_value=selected, evidence=[],
        reason=reason, principal=principal, resolved_by=resolved_by,
        supersedes=supersedes, dependency_fingerprint="", decided_at=decided_at, legacy=True,
    )


def load_decisions(reviews, ledger=None) -> list[Decision]:
    fact_keys = {f.id: f.fact_key for f in ledger.facts} if ledger else {}
    history: list[Decision] = []
    latest: dict[UUID, UUID] = {}
    for idx, entry in enumerate(reviews or ()):
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("decision"), dict):
            dec = Decision.model_validate(entry["decision"])
        elif "issue" in entry:
            issue = entry["issue"]
            iid = UUID(str(issue["id"])) if isinstance(issue, dict) and issue.get("id") else None
            dec = adapt_legacy_entry(entry, idx, fact_keys=fact_keys, supersedes=latest.get(iid) if iid else None)
        else:
            continue
        if dec:
            history.append(dec)
            latest[dec.issue_id] = dec.decision_id
    for idx, issue in enumerate(ledger.issues if ledger else ()):
        if issue.state != IssueState.OPEN and issue.id not in latest:
            if dec := adapt_legacy_entry({"issue": issue.model_dump(mode="json")}, len(history) + idx, fact_keys=fact_keys):
                history.append(dec)
                latest[dec.issue_id] = dec.decision_id
    return history


def latest_decisions(reviews, ledger=None) -> dict[UUID, Decision]:
    return {dec.issue_id: dec for dec in load_decisions(reviews, ledger)}
