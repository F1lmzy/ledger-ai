from uuid import uuid4

from backend.core.dependencies import compute_impact
from backend.core.ledger import build_ledger
from backend.tests.test_dependencies import _docx_item
from backend.tests.test_effective_facts import _doc


def test_selected_principal_invalidates_both_prices_and_references_not_cash():
    mid = uuid4()
    sources = [
        _doc(mid, "Instrument.pdf", "100", "safe:Firm", "100", "100"),
        _doc(mid, "Commitment.pdf", "500", "cash:Fund", "500", "500"),
    ]
    target = _docx_item(mid, [
        (None, "Purchase price of $[__] per share."),
        (None, "The conversion price is [__]."),
        (None, "Purchasers listed in Exhibit A."),
        (None, "Governing law."),
        ("Heading1", "Exhibit A"),
    ])
    docs = [*sources, target]
    ledger = build_ledger(mid, docs)
    report = compute_impact(ledger, docs, fact_keys=["safe:Firm"])
    affected = set(report.affected_facts)
    assert {"cash_share_price", "cash_shares:cash:Fund", "safe_price:Firm",
            "safe_shares:Firm", "new_plan_reserve", "exhibit_a"} <= affected
    assert not affected.intersection({"cash:Fund", "common_outstanding", "lead_cash"})
    assert [c.anchor_id for c in report.affected_clauses] == [
        target.clauses[i].anchor.id for i in (0, 1, 2, 4)
    ]
    assert len(report.affected_exhibits) == 1
    assert not report.cycles_detected
    ceiling = compute_impact(ledger, docs, fact_keys=["additional_limit"])
    assert ceiling.affected_facts == ["additional_limit"]
