"""Targeted redraft proposal models and provenance-based prior operation matcher."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.api.collaboration import relocate
from backend.core.dependencies import ImpactReport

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
            moved = relocate(src_clause, head_clauses) if src_clause else None
            if moved:
                by_anchor[moved.anchor.id].append(prov)
            else:
                ambiguous.append({**prov, "clause": src_clause})
    return by_anchor, ambiguous
