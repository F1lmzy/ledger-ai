"""Bridge trusted 5B terms into a single all-or-none 5C proposal set."""

from hashlib import sha256
from uuid import uuid5

from backend.core.decisions import latest_decisions
from backend.core.proposals import ProposalCitation, ProposalItem, build_proposal_preview

from .review import review_schedule


def _review(db, target, raw, terms, keys):
    mid = target.document.matter_id
    ledger = db.ledgers[mid]
    return review_schedule(
        raw, target, ledger, db.current(mid), terms,
        decisions=latest_decisions(db.reviews, ledger), changed=keys, isolated=bool(db.services.workflows),
    )


def _cells(pending, target):
    schedule = pending.schedule
    anchors = {c.anchor.id: c.anchor for c in target.clauses}
    traces = {t.key: t.evidence for t in schedule.settlement.calculation.input_traces}
    for cell in schedule.cells:
        anchor = anchors[cell.anchor_id]
        refs = {r.span_id: r for key in cell.input_keys for r in traces[key]}
        yield ProposalItem(
            item_id=uuid5(pending.group_id, str(anchor.id)),
            document_id=schedule.document_id, version_id=schedule.base_version_id,
            anchor_id=anchor.id, para_id=anchor.para_id, text_sha256=anchor.text_sha256,
            fact_key="exhibit_a", old_value="", proposed_value=cell.text, status="ready",
            revisit_reason=f"{cell.allocation_id}: {cell.role} · " + ", ".join(cell.calculation_steps),
            citations=[ProposalCitation(
                span_id=r.span_id, version_id=r.version_id, filename=r.filename,
                verbatim_quote=r.quote, formula_cell_ref=r.locator,
            ) for r in refs.values()],
        )


def schedule_set(db, target, raw, terms, keys):
    """Internal only: caller supplies trusted reviewed terms, never a request body."""
    mid = target.document.matter_id
    review = _review(db, target, raw, terms, keys)
    if not review.redline:
        raise ValueError("No actionable Exhibit A redline.")
    pending = review.pending
    ps = build_proposal_preview(db, mid, target.document.id, fact_keys=keys)
    ps.items = list(_cells(pending, target))
    ps.proposal_set_id = pending.group_id
    ps.request_hash = sha256(pending.group_id.bytes).hexdigest()
    ps.schedule_terms = terms
    ps.schedule_fingerprint = pending.dependency_fingerprint
    return ps


def compile_schedule(db, target, ps, items, before):
    review = _review(db, target, before, ps.schedule_terms, ps.impact.seed_fact_keys)
    pending = review.pending
    if (not review.redline or pending.group_id != ps.proposal_set_id
            or pending.dependency_fingerprint != ps.schedule_fingerprint
            or pending.schedule.base_version_id != ps.base_version_id
            or list(_cells(pending, target)) != items):
        raise ValueError("Exhibit A changed. Review the complete allocation again.")
    edits = [
        dict(anchor=str(i.anchor_id), fact=i.fact_key, candidate_id=str(i.item_id),
             original="", replacement=i.proposed_value, citations=[
                 dict(span_id=str(c.span_id), version=str(c.version_id),
                      filename=c.filename, verbatim_quote=c.verbatim_quote)
                 for c in i.citations
             ])
        for i in items
    ]
    from backend.core.word.links import link_comments
    from backend.core.word.oracle import accept_all, verify_roundtrip

    if db.services.workflows:
        import asyncio
        from backend.link_jobs import linked as attach

        edits[0]["schedule_tasks"] = pending.schedule.tasks
        return asyncio.run(attach(before, review.redline, target, items)), edits

    linked = link_comments(before, review.redline, ps.matter_id, target, items)
    report = verify_roundtrip(before, linked, expected_text=accept_all(review.redline))
    if not report.passed:
        raise ValueError("Exhibit A evidence links failed round-trip validation.")
    # A reconciled allocation can still lack purchaser notice addresses.
    edits[0]["schedule_tasks"] = pending.schedule.tasks
    return linked, edits
