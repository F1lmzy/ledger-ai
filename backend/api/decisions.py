"""Validate issue resolutions against current state, evidence and concurrency."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException

from backend.core.decisions import (
    ChosenEvidence,
    Decision,
    evidence_fingerprint,
    latest_decisions,
    stable_decision_id,
)
from packages.contracts.enums import IssueState

from .state import now


def selectable_evidence(db, ledger, fact_id: UUID) -> dict[UUID, dict]:
    durable = bool(getattr(db.services.workflows, "persistent", False))
    spans = {}
    for item in db.current(ledger.matter_id):
        if item.document.role.startswith("export_"):
            continue
        is_target = item.document.role.startswith("target_")
        for span in item.spans:
            ok = not durable or not getattr(span.locator, "crop_blob_sha256", None) or span.verified_against_image
            spans[span.id] = (span, item.document, is_target, ok)
    options = {}
    for link in ledger.evidence_links:
        if link.fact_id != fact_id or link.relationship not in ("SUPPORTS", "CONTRADICTS"):
            continue
        if not (entry := spans.get(link.span_id)):
            continue
        span, doc, is_target, ok = entry
        val = link.metadata_json.get("value")
        quote = link.metadata_json.get("quote") or span.text[:200]
        options[span.id] = dict(
            evidence=ChosenEvidence(
                span_id=span.id, version_id=span.version_id,
                quote=quote, value=None if val is None else str(val),
            ),
            document_id=doc.id, filename=doc.filename,
            relationship=link.relationship.value, is_target=is_target, eligible=ok,
        )
    return options


def _validate_choice(db, ledger, issue, body):
    if body.state == IssueState.OPEN:
        raise HTTPException(422, "Cannot resolve an issue back to OPEN")
    if not (reason := body.resolution_note.strip()):
        raise HTTPException(422, "Resolution note is required")
    has_val, has_spans = body.selected_value not in (None, ""), bool(body.evidence_span_ids)
    if body.state in (IssueState.DEFERRED, IssueState.DISMISSED):
        if has_val or has_spans or body.authorize_assumption:
            raise HTTPException(422, "Defer or dismiss cannot carry selected evidence or an assumption")
        return "none", None, [], reason
    if body.authorize_assumption:
        if not has_val or has_spans:
            raise HTTPException(422, "Explicit assumption requires a value and no evidence spans")
        return "assumption", str(body.selected_value).strip(), [], reason
    if not has_val and not has_spans:
        return "none", None, [], reason
    if not issue.fact_id:
        raise HTTPException(422, "Issue has no linked fact for evidence selection")
    options = {k: v for k, v in selectable_evidence(db, ledger, issue.fact_id).items() if v["eligible"]}
    if has_spans:
        chosen = []
        for sid in dict.fromkeys(body.evidence_span_ids):
            if sid not in options:
                raise HTTPException(422, "Selected evidence is unavailable or ineligible")
            chosen.append(options[sid]["evidence"])
        vals = {c.value for c in chosen}
        if len(vals) != 1 or None in vals:
            raise HTTPException(422, "Chosen evidence spans must agree on one value")
        selected = next(iter(vals))
        if has_val and str(body.selected_value) != selected:
            raise HTTPException(422, "Selected value does not match chosen evidence")
    else:
        selected = str(body.selected_value)
        chosen = [v["evidence"] for v in options.values() if v["evidence"].value == selected]
        if not chosen:
            raise HTTPException(422, "Selected value has no supporting evidence; authorize an explicit assumption")
    return "evidence", selected, chosen, reason


def resolve_issue(db, ledger, issue, body, *, principal: str, display_name: str) -> tuple[Decision, bool]:
    if "reading" in issue.resolution_json:
        raise HTTPException(409, "Review this reading against the source image.")
    authority, selected, chosen, reason = _validate_choice(db, ledger, issue, body)
    fp = evidence_fingerprint(db, ledger.matter_id)
    current = latest_decisions(db.reviews, ledger).get(issue.id)
    span_ids = sorted(c.span_id for c in chosen)
    same = current is not None and (
        current.state, current.authority, current.selected_value,
        sorted(c.span_id for c in current.evidence), current.reason, current.principal,
    ) == (body.state, authority, selected, span_ids, reason, principal)
    if (
        same
        and body.dependency_fingerprint in (None, current.dependency_fingerprint)
        and body.expected_decision_id in (None, current.decision_id, current.supersedes)
        and (body.expected_state in (None, current.state) or body.expected_decision_id == current.supersedes)
    ):
        return current, False
    if body.dependency_fingerprint is not None and body.dependency_fingerprint != fp:
        raise HTTPException(409, "Evidence changed since issue was loaded.")
    if body.expected_state is not None and issue.state != body.expected_state:
        raise HTTPException(409, "Issue state changed concurrently.")
    if body.expected_decision_id is not None:
        if current is None or current.decision_id != body.expected_decision_id:
            raise HTTPException(409, "Stale decision reference; reload before deciding.")
    elif current is not None and issue.state in (IssueState.RESOLVED, IssueState.DISMISSED):
        raise HTTPException(409, "Issue already decided; supply expected_decision_id to supersede.")
    fact_key = next((f.fact_key for f in ledger.facts if f.id == issue.fact_id), None)
    supersedes = current.decision_id if current else None
    did = stable_decision_id(
        issue.id, state=body.state, authority=authority, selected_value=selected,
        evidence_span_ids=span_ids, reason=reason, principal=principal,
        supersedes=supersedes, dependency_fingerprint=fp,
    )
    return Decision(
        decision_id=did, issue_id=issue.id, fact_id=issue.fact_id, fact_key=fact_key,
        state=body.state, authority=authority, selected_value=selected, evidence=chosen,
        reason=reason, principal=principal, resolved_by=display_name,
        supersedes=supersedes, dependency_fingerprint=fp, decided_at=now(),
    ), True
