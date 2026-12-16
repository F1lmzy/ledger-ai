"""Reverse dependency graph over facts, formulas, clauses and exhibits."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.core.financing.graph import clause_references, pricing_edges
from backend.core.agent.plan import NOTE_KEYS, SLOT, key_for
from backend.core.rules import PROFILE

CELL_REF = re.compile(r"(?:(?:'([^']+)'|([A-Za-z0-9_]+))!)?\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?")
EXHIBIT_RE = re.compile(r"\b(Exhibit\s+[A-Z0-9]+|Schedule\s+[A-Z0-9.]+)\b", re.I)


class AffectedFormula(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: UUID
    version_id: UUID
    span_id: UUID
    sheet: str
    cell_ref: str
    formula: str
    cached_value: str | None = None
    via_facts: list[str] = Field(default_factory=list)


class AffectedClause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: UUID
    version_id: UUID
    anchor_id: UUID
    para_id: str
    section_path: str
    text_sha256: str
    prev_para_sha256: str | None = None
    next_para_sha256: str | None = None
    reasons: list[str] = Field(default_factory=list)
    via_facts: list[str] = Field(default_factory=list)
    is_exhibit: bool = False
    exhibit_label: str | None = None


class ImpactReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed_fact_keys: list[str] = Field(default_factory=list)
    affected_facts: list[str] = Field(default_factory=list)
    affected_formulas: list[AffectedFormula] = Field(default_factory=list)
    affected_clauses: list[AffectedClause] = Field(default_factory=list)
    affected_exhibits: list[AffectedClause] = Field(default_factory=list)
    cycles_detected: list[list[str]] = Field(default_factory=list)
    dependency_fingerprint: str = ""


def _formula_inputs(sheet: str, formula: str) -> set[tuple[str, str]]:
    refs: set[tuple[str, str]] = set()
    for m in CELL_REF.finditer(formula or ""):
        sh = m[1] or m[2] or sheet
        c1, r1, c2, r2 = m[3], int(m[4]), m[5], int(m[6]) if m[6] else None
        if c2 and r2 and c1 == c2 and 0 <= r2 - r1 <= 200:
            refs.update((sh, f"{c1}{r}") for r in range(r1, r2 + 1))
        else:
            refs.add((sh, f"{c1}{r1}"))
    return refs


def _traverse(seeds: list[str], edges: dict[str, set[str]]) -> tuple[list[str], list[list[str]]]:
    order, seen, cycles, stack, on_stack = [], set(), [], [], set()

    def dfs(node: str):
        seen.add(node); order.append(node); stack.append(node); on_stack.add(node)
        for nxt in sorted(edges.get(node, ())):
            if nxt in on_stack:
                cyc = stack[stack.index(nxt) :] + [nxt]
                if cyc not in cycles:
                    cycles.append(cyc)
            elif nxt not in seen:
                dfs(nxt)
        stack.pop(); on_stack.remove(node)

    for s in seeds:
        if s not in seen:
            dfs(s)
    return order, cycles


def _graph_facts_and_formulas(ledger, docs, seeds, extra_fact_edges):
    by_id = {f.id: f for f in ledger.facts}
    by_key = {f.fact_key: f for f in ledger.facts}
    span_doc = {s.id: (s, item.document) for item in docs for s in item.spans}
    fact_edges: dict[str, set[str]] = defaultdict(set)
    for src, targets in pricing_edges(by_key).items():
        fact_edges[src].update(targets)
    for src, targets in (extra_fact_edges or {}).items():
        fact_edges[src].update(targets)
    span_facts: dict[UUID, set[str]] = defaultdict(set)
    cell_spans: dict[tuple[UUID, str, str], UUID] = {}
    formula_rev: dict[tuple[UUID, str, str], set[tuple[UUID, str, str]]] = defaultdict(set)
    for item in docs:
        for s in item.spans:
            if s.locator.kind == "xlsx":
                ck = (item.document.id, s.locator.sheet, s.locator.cell_ref)
                cell_spans[ck] = s.id
                if s.locator.formula:
                    for sh, ref in _formula_inputs(s.locator.sheet, s.locator.formula):
                        formula_rev[(item.document.id, sh, ref)].add(ck)
    for link in ledger.evidence_links:
        if link.fact_id in by_id and link.relationship in ("SUPPORTS", "CONTRADICTS"):
            span_facts[link.span_id].add(by_id[link.fact_id].fact_key)
    for link in ledger.evidence_links:
        if link.fact_id in by_id and link.relationship == "DEPENDS_ON":
            dst = by_id[link.fact_id].fact_key
            for src in span_facts.get(link.span_id, ()):
                if src != dst:
                    fact_edges[src].add(dst)
    for src_cell, dst_cells in formula_rev.items():
        for dst_cell in dst_cells:
            for sf in span_facts.get(cell_spans.get(src_cell), ()):
                for df in span_facts.get(cell_spans.get(dst_cell), ()):
                    if sf != df:
                        fact_edges[sf].add(df)
    affected_facts, cycles = _traverse(seeds, fact_edges)
    affected_fids = {by_key[k].id for k in affected_facts if k in by_key}
    formula_hits: dict[UUID, set[str]] = defaultdict(set)
    queue = [
        (span_doc[l.span_id][1].id, span_doc[l.span_id][0].locator.sheet, span_doc[l.span_id][0].locator.cell_ref, by_id[l.fact_id].fact_key)
        for l in ledger.evidence_links
        if l.fact_id in affected_fids and l.span_id in span_doc and span_doc[l.span_id][0].locator.kind == "xlsx"
    ]
    seen_cells = set()
    while queue:
        did, sh, ref, via = queue.pop(0)
        if (did, sh, ref, via) in seen_cells:
            continue
        seen_cells.add((did, sh, ref, via))
        if (sid := cell_spans.get((did, sh, ref))) and span_doc[sid][0].locator.formula:
            formula_hits[sid].add(via)
        for nxt in formula_rev.get((did, sh, ref), ()):
            queue.append((*nxt, via))
    formulas = [
        AffectedFormula(
            document_id=span_doc[sid][1].id, version_id=span_doc[sid][0].version_id, span_id=sid,
            sheet=span_doc[sid][0].locator.sheet, cell_ref=span_doc[sid][0].locator.cell_ref,
            formula=span_doc[sid][0].locator.formula, cached_value=span_doc[sid][0].locator.cached_value,
            via_facts=sorted(vias),
        )
        for sid, vias in formula_hits.items()
    ]
    return affected_facts, affected_fids, formulas, cycles, span_doc


def _affected_clauses(ledger, docs, span_doc, affected_facts, affected_fids, issue_id) -> list[AffectedClause]:
    by_id = {f.id: f for f in ledger.facts}
    affected_set = set(affected_facts)
    affected_spans = {l.span_id for l in ledger.evidence_links if l.fact_id in affected_fids}
    used_paras: dict[tuple[UUID, str], set[str]] = defaultdict(set)
    for l in ledger.evidence_links:
        if l.fact_id in affected_fids and l.relationship == "USED_IN" and l.span_id in span_doc:
            s, doc = span_doc[l.span_id]
            if s.locator.kind == "docx":
                used_paras[(doc.id, s.locator.para_id)].add(by_id[l.fact_id].fact_key)
    linked_anchors: dict[UUID, set[str]] = defaultdict(set)
    for iss in ledger.issues:
        if iss.anchor_id and (iss.id == issue_id or iss.fact_id in affected_fids):
            linked_anchors[iss.anchor_id].add(by_id[iss.fact_id].fact_key if iss.fact_id in by_id else "issue")
    note_titles = {t for t, ks in NOTE_KEYS.items() if set(ks) & affected_set}
    clauses: list[AffectedClause] = []
    for item in docs:
        if item.document.role != "target_docx":
            continue
        for c in item.clauses:
            reasons, vias = [], set()
            if u := used_paras.get((item.document.id, c.anchor.para_id)):
                reasons.append("used_in"); vias.update(u)
            if la := linked_anchors.get(c.anchor.id):
                reasons.append("linked_issue"); vias.update(la)
            for m in SLOT.finditer(c.accepted_text):
                if (k := key_for(c.accepted_text, m)) and k in affected_set:
                    if "unresolved_slot" not in reasons:
                        reasons.append("unresolved_slot")
                    vias.add(k)
            window = PROFILE.closing_window
            if window and window.key in affected_set and window.pattern.search(c.accepted_text):
                reasons.append("prior_revision" if c.has_prior_revisions else "clause_reference")
                vias.add(window.key)
            if refs := set(clause_references(c.accepted_text, affected_set)):
                reasons.append("financing_reference")
                vias.update(refs)
            comment_blob = "\n".join(str(m.get("text", "")) for m in c.comments)
            if comment_blob and (
                (set(c.cited_span_ids) & affected_spans)
                or any(str(sid) in comment_blob for sid in affected_spans)
                or any(t + ":" in comment_blob for t in note_titles)
            ):
                reasons.append("open_comment")
            if not reasons:
                continue
            ex_m = EXHIBIT_RE.search(c.anchor.section_path) or EXHIBIT_RE.search(comment_blob)
            if not ex_m and "exhibit_a" in vias:
                ex_m = EXHIBIT_RE.match(c.accepted_text.strip())
            clauses.append(AffectedClause(
                document_id=item.document.id, version_id=item.document.head_version_id,
                anchor_id=c.anchor.id, para_id=c.anchor.para_id, section_path=c.anchor.section_path,
                text_sha256=c.anchor.text_sha256,
                prev_para_sha256=c.anchor.context.prev_para_sha256,
                next_para_sha256=c.anchor.context.next_para_sha256,
                reasons=list(dict.fromkeys(reasons)), via_facts=sorted(vias),
                is_exhibit=bool(ex_m), exhibit_label=ex_m[1] if ex_m else None,
            ))
    return clauses


def compute_impact(
    ledger, documents, *, issue_id: UUID | None = None,
    fact_keys: list[str] | tuple[str, ...] = (), extra_fact_edges=None, decisions=(),
) -> ImpactReport:
    docs = [d for d in documents if not d.document.role.startswith("export_")]
    by_id = {f.id: f for f in ledger.facts}
    seeds = list(dict.fromkeys(fact_keys))
    seed_issue = next((i for i in ledger.issues if i.id == issue_id), None) if issue_id else None
    if seed_issue and seed_issue.fact_id in by_id and by_id[seed_issue.fact_id].fact_key not in seeds:
        seeds.append(by_id[seed_issue.fact_id].fact_key)
    affected_facts, affected_fids, formulas, cycles, span_doc = _graph_facts_and_formulas(
        ledger, docs, seeds, extra_fact_edges
    )
    clauses = _affected_clauses(ledger, docs, span_doc, affected_facts, affected_fids, issue_id)
    fp_data = dict(
        versions={str(d.document.id): str(d.document.head_version_id) for d in docs},
        decisions=sorted(str(d.decision_id) for d in (decisions.values() if isinstance(decisions, dict) else decisions)),
        facts=sorted(affected_facts),
        clauses=sorted((str(c.anchor_id), c.text_sha256) for c in clauses),
        formulas=sorted((str(f.span_id), f.formula) for f in formulas),
    )
    return ImpactReport(
        seed_fact_keys=seeds, affected_facts=affected_facts, affected_formulas=formulas,
        affected_clauses=clauses, affected_exhibits=[c for c in clauses if c.is_exhibit],
        cycles_detected=cycles, dependency_fingerprint=sha256(json.dumps(fp_data, sort_keys=True).encode()).hexdigest(),
    )
