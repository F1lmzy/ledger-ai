"""Targeted redraft proposal models and provenance-based prior operation matcher."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from backend.core.agent.plan import SLOT, key_for
from backend.core.decisions import evidence_fingerprint, latest_decisions
from backend.core.dependencies import ImpactReport, compute_impact
from backend.core.effective import EffectiveFact, derive_effective_facts
from backend.core.financing.models import FinancingInputs

DAYS_RE = re.compile(r"\b(?:(?:ninety|sixty|thirty|one hundred(?: and)? twenty)\s*\(\d+\)|\d+)\s*-?\s*days?\b", re.I)
HUMAN_ORIGINS = {"counsel", "onlyoffice", "promote", "reconcile"}


class ProposedRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: int
    end: int
    old_text: str
    proposed_text: str
    prefix_ctx: str = ""
    suffix_ctx: str = ""


class ProposalCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    span_id: UUID
    version_id: UUID
    filename: str
    verbatim_quote: str
    formula_cell_ref: str | None = None
    citation_kind: str = "VERBATIM"
    url: str | None = None


class ProposalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: UUID
    document_id: UUID
    version_id: UUID
    anchor_id: UUID
    para_id: str
    section_path: str = ""
    text_sha256: str
    prev_para_sha256: str | None = None
    next_para_sha256: str | None = None
    fact_id: UUID | None = None
    fact_key: str
    decision_id: UUID | None = None
    old_value: str
    proposed_value: str | None = None
    ranges: list[ProposedRange] = Field(default_factory=list)
    citations: list[ProposalCitation] = Field(default_factory=list)
    status: Literal["ready", "branch_review", "conflict", "blocked"]
    blocked_reasons: list[str] = Field(default_factory=list)
    revisit_reason: str | None = None
    prior_operation_provenance: dict | None = None
    branch_guidance: str | None = None


class ProposalSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    schedule_terms: FinancingInputs | None = None
    schedule_fingerprint: str | None = None
    proposal_set_id: UUID
    matter_id: UUID
    document_id: UUID
    base_version_id: UUID
    issue_id: UUID | None = None
    decision_ids: list[UUID] = Field(default_factory=list)
    evidence_versions: dict[str, str] = Field(default_factory=dict)
    dependency_fingerprint: str
    request_hash: str
    status: Literal["PENDING", "READY", "STALE", "FAILED"] = "READY"
    items: list[ProposalItem] = Field(default_factory=list)
    impact: ImpactReport
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)
    created_at: datetime


def _chain(db, head_id: UUID):
    out, cur = [], head_id
    while cur and cur in db.versions:
        v = db.versions[cur]
        out.append(v)
        cur = v.parent_version_id
    return list(reversed(out))


def prior_operations(db, document_id: UUID, head_version_id: UUID):
    """Match prior agent operations by version provenance, not author text alone."""
    head_item = db.index.get(head_version_id)
    head_clauses = head_item.clauses if head_item else []
    by_anchor: dict[UUID, list[dict]] = defaultdict(list)
    ambiguous: list[dict] = []
    chain = _chain(db, head_version_id)
    for idx, v in enumerate(chain):
        meta = v.metadata_json or {}
        if meta.get("origin") in HUMAN_ORIGINS or meta.get("branch") or not v.parent_version_id:
            continue
        entries = [
            *({"kind": "edit", **e} for e in meta.get("edits", []) if isinstance(e, dict)),
            *({"kind": "open_item", **o} for o in meta.get("open_items", []) if isinstance(o, dict)),
        ]
        for op in entries:
            raw_aid = op.get("anchor")
            if not raw_aid:
                continue
            cur_id = str(raw_aid)
            for step in chain[idx:]:
                cur_id = (step.metadata_json or {}).get("anchor_updates", {}).get(cur_id, cur_id)
            target_id = UUID(cur_id)
            prov = dict(
                version_id=str(v.id), op_batch_id=v.op_batch_id, kind=op["kind"],
                fact=op.get("fact") or op.get("missing_fact_key") or "",
                original=op.get("original", ""), replacement=op.get("replacement"),
                candidate_id=op.get("candidate_id"), source_anchor=str(raw_aid),
            )
            if any(c.anchor.id == target_id for c in head_clauses):
                by_anchor[target_id].append(prov)
                continue
            src_item = db.index.get(v.id) or db.index.get(v.parent_version_id)
            src_clause = next(
                (c for c in (src_item.clauses if src_item else ()) if str(c.anchor.id) == str(raw_aid)),
                None,
            )
            from backend.api.collaboration import relocate

            moved = relocate(src_clause, head_clauses) if src_clause else None
            if moved:
                by_anchor[moved.anchor.id].append(prov)
            else:
                ambiguous.append({**prov, "clause": src_clause})
    return by_anchor, ambiguous


def _format_val(key: str, raw: str) -> str:
    if key in ("common_outstanding", "options_outstanding", "plan_reserve", "lead_cash"):
        val = f"{Decimal(raw):,.0f}"
        return "$" + val if key == "lead_cash" else val
    return raw


def _citations(ef: EffectiveFact) -> list[ProposalCitation]:
    return [
        ProposalCitation(
            span_id=o.span_id, version_id=o.version_id, filename=o.filename,
            verbatim_quote=o.quote, url=f"/api/sources/{o.version_id}/spans/{o.span_id}",
        )
        for o in ef.supporting_evidence
    ]


def _find_range(text: str, fact_key: str, prior_ops: list[dict]):
    for m in SLOT.finditer(text):
        if key_for(text, m) == fact_key:
            return m.start(), m.end(), m[0], None
    for op in reversed(prior_ops):
        if op["kind"] == "edit" and op.get("fact") == fact_key and op.get("replacement"):
            old = str(op["replacement"])
            hits = [m.start() for m in re.finditer(re.escape(old), text)]
            return (hits[0], hits[0] + len(old), old, op) if len(hits) == 1 else ("AMBIGUOUS" if hits else None, None, old, op)
    if fact_key == "additional_closing_days":
        hits = list(DAYS_RE.finditer(text))
        return (hits[0].start(), hits[0].end(), hits[0][0], None) if len(hits) == 1 else ("AMBIGUOUS" if hits else None, None, hits[0][0] if hits else "", None)
    return None, None, "", None


def _mk_range(text: str, start: int, end: int, old: str, proposed: str) -> ProposedRange:
    return ProposedRange(
        start=start, end=end, old_text=old, proposed_text=proposed,
        prefix_ctx=text[max(0, start - 40):start], suffix_ctx=text[end:end + 40],
    )


def _targets(impact, document_id, clauses, effective, prior_map):
    """One candidate per slot, not just the first hit per paragraph."""
    for hit in impact.affected_clauses:
        if hit.document_id != document_id or hit.anchor_id not in clauses:
            continue
        clause = clauses[hit.anchor_id]
        text = clause.accepted_text
        slots = [(key_for(text, m), m) for m in SLOT.finditer(text)]
        keys = hit.via_facts or [""]
        for key in keys:
            matches = [m for k, m in slots if k == key]
            if matches:
                for n, m in enumerate(matches):
                    yield clause, key, (m.start(), m.end(), m[0], None), n
            elif key in effective or len(keys) == 1 or key == "exhibit_a":
                yield clause, key, _find_range(text, key, prior_map.get(hit.anchor_id, [])), 0


def build_proposal_preview(
    db, matter_id: UUID, document_id: UUID, *,
    issue_id: UUID | None = None, fact_keys: list[str] | tuple[str, ...] = (), decisions=None,
) -> ProposalSet:
    ledger = db.ledgers[matter_id]
    docs = [x for x in db.current(matter_id) if not x.document.role.startswith("export_")]
    base_vid = db.docs[document_id].head_version_id
    clauses = {c.anchor.id: c for c in db.index[base_vid].clauses}
    decs = latest_decisions(db.reviews, ledger) if decisions is None else decisions
    dec_list = list(decs.values()) if isinstance(decs, dict) else list(decs)
    durable = bool(getattr(db.services.workflows, "persistent", False))
    effective = derive_effective_facts(ledger, docs, dec_list, enforce_verified=durable)
    impact = compute_impact(ledger, docs, issue_id=issue_id, fact_keys=fact_keys, decisions=dec_list)
    prior_map, ambiguous_ops = prior_operations(db, document_id, base_vid)
    items: list[ProposalItem] = []
    affected_set = set(impact.affected_facts)

    for clause, fk, match, occurrence in _targets(impact, document_id, clauses, effective, prior_map):
        ef = effective.get(fk)
        ops = prior_map.get(clause.anchor.id, [])
        proposed = _format_val(fk, ef.effective_value) if ef and ef.effective_value is not None else None
        proposed_text = f"{proposed} days" if fk == "additional_closing_days" and proposed and not proposed.lower().endswith("days") else proposed
        start, end, old_val, matched_op = match
        old_val = old_val or clause.accepted_text[:120]
        reasons, ranges = [], []
        if ef is None or proposed_text is None:
            status = "blocked"
            reasons = [ef.blocked_reason.upper() if ef and ef.blocked_reason else "MISSING_EVIDENCE"]
        elif start == "AMBIGUOUS":
            status, reasons = "conflict", ["AMBIGUOUS_RELOCATION"]
        elif clause.has_prior_revisions:
            status, reasons = "branch_review", ["PROTECTED_REVISION"]
            if isinstance(start, int):
                ranges = [_mk_range(clause.accepted_text, start, end, old_val, proposed_text)]
        elif not isinstance(start, int):
            status, reasons = "conflict", ["AMBIGUOUS_RELOCATION"]
        else:
            if old_val == proposed_text:
                continue
            status, ranges = "ready", [_mk_range(clause.accepted_text, start, end, old_val, proposed_text)]
        open_prov = next((o for o in ops if o["kind"] == "open_item"), None)
        revisit = "missing_term_now_supported" if open_prov and status in ("ready", "branch_review") else ("decision_updated" if matched_op else None)
        guidance = "Prior counsel revision detected. Preserve counsel's revision; review selected evidence in a review branch or explicit reconciliation." if status == "branch_review" else None
        items.append(ProposalItem(
            item_id=uuid5(base_vid, f"item:v1:{clause.anchor.id}:{fk}:{old_val}:{proposed_text}:{status}" + (f":{occurrence}" if occurrence else "")),
            document_id=document_id, version_id=base_vid, anchor_id=clause.anchor.id,
            para_id=clause.anchor.para_id, section_path=clause.anchor.section_path, text_sha256=clause.anchor.text_sha256,
            prev_para_sha256=clause.anchor.context.prev_para_sha256, next_para_sha256=clause.anchor.context.next_para_sha256,
            fact_id=ef.fact_id if ef else None, fact_key=fk, decision_id=ef.decision_id if ef else None,
            old_value=old_val, proposed_value=proposed_text, ranges=ranges,
            citations=_citations(ef) if ef else [], status=status, blocked_reasons=reasons,
            revisit_reason=revisit, prior_operation_provenance=matched_op or open_prov, branch_guidance=guidance,
        ))

    for amb in ambiguous_ops:
        if amb["fact"] and amb["fact"] not in affected_set:
            continue
        fk, src = amb["fact"] or "unknown", amb.get("clause")
        ef = effective.get(fk)
        aid = src.anchor.id if src else UUID(amb["source_anchor"])
        items.append(ProposalItem(
            item_id=uuid5(base_vid, f"ambiguous:v1:{aid}:{fk}"), document_id=document_id, version_id=base_vid,
            anchor_id=aid, para_id=src.anchor.para_id if src else "unknown",
            section_path=src.anchor.section_path if src else "", text_sha256=src.anchor.text_sha256 if src else "0" * 64,
            fact_id=ef.fact_id if ef else None, fact_key=fk, decision_id=ef.decision_id if ef else None,
            old_value=amb.get("replacement") or amb.get("original") or "", proposed_value=ef.effective_value if ef else None,
            citations=_citations(ef) if ef else [], status="conflict", blocked_reasons=["AMBIGUOUS_RELOCATION"],
            prior_operation_provenance={k: v for k, v in amb.items() if k != "clause"},
        ))

    dec_ids = sorted({d.decision_id for d in dec_list if not affected_set or d.fact_key in affected_set or d.issue_id == issue_id})
    dep_fp = sha256(json.dumps({
        "evidence": evidence_fingerprint(db, matter_id), "impact": impact.dependency_fingerprint,
        "decisions": [str(x) for x in dec_ids],
    }, sort_keys=True).encode()).hexdigest()
    req_hash = sha256(json.dumps({
        "document_id": str(document_id), "issue_id": str(issue_id) if issue_id else None, "fact_keys": sorted(fact_keys),
    }, sort_keys=True).encode()).hexdigest()
    return ProposalSet(
        proposal_set_id=uuid5(base_vid, f"proposal:v1:{matter_id}:{document_id}:{dep_fp}:{req_hash}"),
        matter_id=matter_id, document_id=document_id, base_version_id=base_vid, issue_id=issue_id,
        decision_ids=dec_ids, evidence_versions={str(d.document.id): str(d.document.head_version_id) for d in docs},
        dependency_fingerprint=dep_fp, request_hash=req_hash, items=items, impact=impact, created_at=datetime.now(UTC),
    )
