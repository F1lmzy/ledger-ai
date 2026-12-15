from backend.core.decisions import ChosenEvidence
from backend.core.financing.review import review_schedule
from backend.core.word.oracle import accept_all
from backend.tests.test_effective_facts import _decision
from evals.financing import closing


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
    selected = select(next(d for d in docs if d.document.filename == "SAFE_Boreal_Angels.pdf"), "1000000")
    first = preview([selected])
    assert first.pending.group_id == preview([selected]).pending.group_id
    assert "1,950,000" in accept_all(first.redline)
    hits = [c.role for c in first.pending.schedule.cells if c.anchor_id in first.pending.affected_cells]
    # The selected source also supplies the converting holder's identity.
    assert sorted(hits) == sorted(["total"] * 3 + ["purchased"] * 2 + ["holder", "conversion", "principal"])
    assert "common_outstanding" in first.pending.unaffected_inputs
    facts = set(first.pending.impact.affected_facts)
    assert {"safe_price:safe-boreal-1", "safe_shares:safe-boreal-1", "cash_shares:cash-2"} <= facts
    affected = first.pending.impact.affected_clauses
    assert target.clauses[1].anchor.id in {c.anchor_id for c in affected}
    calculation = first.pending.schedule.settlement.calculation
    common = next(t for t in calculation.input_traces if t.key == "common_outstanding")
    assert [e.locator for e in common.evidence] == ["Summary!B6", "Summary!B2", "Summary!B3"]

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


import pytest


@pytest.mark.parametrize("durable", [False, True])
def test_trusted_schedule_selection_rebuilds_all_cells(monkeypatch, durable):
    import pytest
    from types import SimpleNamespace
    from backend.core.financing.queue import schedule_set
    from backend.core.proposals import ProposalSet
    from backend.core.selection import compile_selection

    data, target, ledger, docs, deal, key = closing()
    fact = next(f for f in ledger.facts if f.fact_key == key)
    issue = next(i for i in ledger.issues if i.fact_id == fact.id)
    span = next(d for d in docs if d.document.filename == "SAFE_Boreal_Angels.pdf").spans[0]
    chosen = ChosenEvidence(span_id=span.id, version_id=span.version_id, quote=span.text)
    decision = _decision(issue.id, fact.id, value="1000000", ev=[chosen])
    decision.fact_key = key
    db = SimpleNamespace(
        ledgers={ledger.matter_id: ledger}, docs={d.document.id: d.document for d in docs},
        current=lambda mid: docs, reviews=[dict(decision=decision.model_dump(mode="json"))],
        services=SimpleNamespace(workflows=durable), versions={},
        index={target.document.head_version_id: target},
    )
    staged = schedule_set(db, target, data, deal, [key])
    ps = ProposalSet.model_validate_json(staged.model_dump_json())
    votes = [dict(item=str(i.item_id), action="accept") for i in ps.items]
    with pytest.raises(ValueError, match="together"):
        compile_selection(db, None, ps, votes[:-1], data)
    monkeypatch.setenv("PUBLIC_URL", "https://example.test")
    result, edits = compile_selection(db, None, ps, votes, data)
    from backend.core.word.links import LINKS
    from backend.core.word.package import parse, unpack

    links = parse(unpack(result)[LINKS])
    assert len(links) == sum(len(i.citations) for i in ps.items)
    assert all(r.get("Target").startswith("https://example.test/?matter=") for r in links)
    assert "1,950,000" in accept_all(result) and len(edits) == len(votes)
    ps.schedule_fingerprint = "changed"
    with pytest.raises(ValueError, match="Exhibit A changed"):
        compile_selection(db, None, ps, votes, data)
