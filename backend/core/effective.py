"""Non-mutating effective fact overlay derived from raw ledger facts and decisions."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.core.decisions import AuthorityKind, Decision
from packages.contracts.enums import FactStatus, IssueState

EffectiveStatus = Literal[
    "verified", "calculated", "selected_evidence", "explicit_assumption",
    "conflicting", "missing", "invalid_decision",
]


class EvidenceOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str | None = None
    span_id: UUID
    version_id: UUID
    document_id: UUID
    filename: str
    quote: str
    relationship: str
    is_target: bool = False
    eligible: bool = True


class EffectiveFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact_id: UUID
    fact_key: str
    raw_status: FactStatus
    effective_status: EffectiveStatus
    effective_value: str | None = None
    alternatives: list[EvidenceOption] = Field(default_factory=list)
    supporting_evidence: list[EvidenceOption] = Field(default_factory=list)
    dependency_span_ids: list[UUID] = Field(default_factory=list)
    decision_id: UUID | None = None
    authority: AuthorityKind = "none"
    blocked_reason: str | None = None


def _active_spans(documents, *, enforce_verified: bool = False):
    spans = {}
    for item in documents:
        if item.document.role.startswith("export_"):
            continue
        is_target = item.document.role.startswith("target_")
        for span in item.spans:
            ok = (
                not enforce_verified
                or not getattr(span.locator, "crop_blob_sha256", None)
                or span.verified_against_image
            )
            spans[span.id] = (span, item.document, is_target, ok)
    return spans


def derive_effective_facts(
    ledger,
    documents,
    decisions: list[Decision] | dict[UUID, Decision] = (),
    *,
    enforce_verified: bool = False,
) -> dict[str, EffectiveFact]:
    spans = _active_spans(documents, enforce_verified=enforce_verified)
    links_by_fact = defaultdict(list)
    for link in ledger.evidence_links:
        links_by_fact[link.fact_id].append(link)
    dec_list = list(decisions.values()) if isinstance(decisions, dict) else list(decisions)
    dec_by_fact = {d.fact_id: d for d in dec_list if d.fact_id}
    result: dict[str, EffectiveFact] = {}
    for fact in ledger.facts:
        alts, deps = [], []
        for link in links_by_fact[fact.id]:
            if link.relationship == "DEPENDS_ON":
                if link.span_id not in deps:
                    deps.append(link.span_id)
                continue
            if link.relationship not in ("SUPPORTS", "CONTRADICTS") or link.span_id not in spans:
                continue
            span, doc, is_target, ok = spans[link.span_id]
            val = link.metadata_json.get("value")
            alts.append(EvidenceOption(
                value=None if val is None else str(val), span_id=span.id, version_id=span.version_id,
                document_id=doc.id, filename=doc.filename, quote=link.metadata_json.get("quote") or span.text[:200],
                relationship=link.relationship.value, is_target=is_target, eligible=ok,
            ))
        result[fact.fact_key] = _resolve_one(fact, alts, deps, dec_by_fact.get(fact.id))
    return result


def _ef(fact, status, value, alts, deps, *, support=(), dec=None, authority="none", reason=None):
    return EffectiveFact(
        fact_id=fact.id, fact_key=fact.fact_key, raw_status=fact.status,
        effective_status=status, effective_value=value, alternatives=alts,
        supporting_evidence=list(support), dependency_span_ids=deps,
        decision_id=dec.decision_id if dec else None, authority=authority, blocked_reason=reason,
    )


def _resolve_one(fact, alts: list[EvidenceOption], deps: list[UUID], dec: Decision | None) -> EffectiveFact:
    by_span = {o.span_id: o for o in alts}
    if dec is not None:
        if dec.state != IssueState.RESOLVED or dec.authority == "none":
            if dec.state == IssueState.RESOLVED and dec.legacy and dec.selected_value is not None:
                vals = {o.value for o in alts if o.eligible}
                reason = "selected_value_absent" if dec.selected_value not in vals else "legacy_missing_evidence"
                return _ef(fact, "invalid_decision", None, alts, deps, dec=dec, reason=reason)
            reason = "closed_without_authority" if dec.state == IssueState.RESOLVED else "conflicting_unselected"
            return _unselected(fact, alts, deps, dec, reason)
        if dec.authority == "assumption":
            return _ef(fact, "explicit_assumption", dec.selected_value, alts, deps, dec=dec, authority="assumption")
        if not dec.evidence:
            return _ef(fact, "invalid_decision", None, alts, deps, dec=dec, authority=dec.authority, reason="selected_value_absent")
        chosen: list[EvidenceOption] = []
        for ev in dec.evidence:
            opt = by_span.get(ev.span_id)
            if not opt or not opt.eligible or (ev.version_id and opt.version_id != ev.version_id):
                return _ef(fact, "invalid_decision", None, alts, deps, dec=dec, authority=dec.authority, reason="source_withdrawn")
            if opt.value != dec.selected_value:
                return _ef(fact, "invalid_decision", None, alts, deps, dec=dec, authority=dec.authority, reason="selected_value_absent")
            chosen.append(opt.model_copy(update={"quote": ev.quote or opt.quote}))
        return _ef(fact, "selected_evidence", dec.selected_value, alts, deps, support=chosen, dec=dec, authority="evidence")
    return _unselected(fact, alts, deps, None, "conflicting_unselected" if fact.status == FactStatus.CONFLICTING else None)


def _unselected(fact, alts, deps, dec, reason) -> EffectiveFact:
    if fact.status in (FactStatus.VERIFIED, FactStatus.CALCULATED) and fact.normalized_value is not None:
        support = [o for o in alts if o.eligible and o.relationship == "SUPPORTS"]
        return _ef(fact, fact.status.value, str(fact.normalized_value), alts, deps, support=support, dec=dec)
    status: EffectiveStatus = "conflicting" if fact.status == FactStatus.CONFLICTING else "missing"
    return _ef(fact, status, None, alts, deps, dec=dec, reason=reason)
