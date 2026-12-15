from datetime import UTC, datetime
from uuid import uuid4

from backend.core.decisions import ChosenEvidence
from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.review import review_schedule
from backend.core.ledger import IndexedDocument, build_ledger
from backend.core.word.oracle import accept_all
from backend.tests.test_effective_facts import _decision, _doc
from backend.tests.test_financing_layout import snapshot, template
from packages.contracts.api import ClauseReviewItem
from packages.contracts.domain import DocumentRecord


def closing():
    mid = uuid4()
    deal = build_solstice_inputs()
    doc, _ = template()
    doc.add_paragraph("The price per share is $[__].")
    data, item = snapshot(doc)
    target = IndexedDocument(DocumentRecord(
        id=item.document.id, head_version_id=item.document.head_version_id,
        matter_id=mid, filename="SPA.docx", role="target_docx",
        original_blob_sha256="0" * 64, created_at=datetime.now(UTC),
    ), clauses=[ClauseReviewItem(
        anchor=c.anchor, accepted_text=c.accepted_text, rejected_text=c.accepted_text
    ) for c in item.clauses])
    docs = [target]
    for s in deal.all_scalars():
        value = str(s.value)
        quote = f"{s.key} = {value}"
        docs.append(_doc(mid, s.key + ".pdf", quote, s.key, value, quote))
    key = deal.convertibles[0].principal.key
    docs.append(_doc(mid, "Second.pdf", "Updated 1100000", key, "1100000", "Updated 1100000"))
    return data, target, build_ledger(mid, docs), docs, deal, key


def test_decision_reprices_pending_group_without_modifying_the_agreement():
    data, target, ledger, docs, deal, key = closing()
    original = target.document.head_version_id
    fact = next(f for f in ledger.facts if f.fact_key == key)
    issue = next(i for i in ledger.issues if i.fact_id == fact.id)

    def preview(decisions):
        return review_schedule(data, target, ledger, docs, deal, decisions=decisions, changed=[key])

    def select(doc, value):
        span = doc.spans[0]
        chosen = ChosenEvidence(span_id=span.id, version_id=span.version_id, quote=span.text)
        decision = _decision(issue.id, fact.id, value=value, ev=[chosen])
        decision.fact_key = key
        return decision

    assert not preview([]).redline
    selected = select(next(d for d in docs if d.document.filename == key + ".pdf"), "1000000")
    first = preview([selected])
    assert first.pending.group_id == preview([selected]).pending.group_id
    assert "1,950,000" in accept_all(first.redline)
    hits = [c.role for c in first.pending.schedule.cells if c.anchor_id in first.pending.affected_cells]
    # The selected source also supplies the converting holder's identity.
    assert sorted(hits) == sorted(["total"] * 3 + ["purchased"] * 2 + ["holder", "conversion", "principal"])
    assert "common_outstanding" in first.pending.unaffected_inputs
    affected = first.pending.impact.affected_clauses
    assert target.clauses[-1].anchor.id in {c.anchor_id for c in affected}

    from backend.app import project_word_clauses
    source = selected.evidence[0]
    clauses = project_word_clauses(target.document, first.redline, known_span_ids={source.span_id})
    assert sum(source.span_id in c.cited_span_ids for c in clauses) == len(hits)
    link = f"/api/sources/{source.version_id}/spans/{source.span_id}"
    assert any(link in note["text"] for c in clauses for note in c.comments)

    revised = preview([select(docs[-1], "1100000")])
    assert revised.pending.group_id != first.pending.group_id
    assert revised.redline is None and revised.pending.schedule.settlement.status == "REVIEW"
    calc = revised.pending.schedule.settlement.calculation
    assert calc.cash_share_price != first.pending.schedule.settlement.calculation.cash_share_price
    assert calc.allocations[-1].converted_principal == 1100000
    assert calc.committed_cash_total == 6500000
    assert fact.normalized_value is None and deal.convertibles[0].principal.value == 1000000
    assert target.document.head_version_id == original
    assert "1,950,000" not in accept_all(data) and "$[__]" in accept_all(data)
