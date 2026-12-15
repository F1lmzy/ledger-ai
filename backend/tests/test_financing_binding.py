from uuid import uuid4

from backend.core.financing.binding import CurrentSources
from backend.core.financing.examples import build_solstice_inputs
from backend.core.ledger import build_ledger
from backend.tests.test_dependencies import _xlsx_item
from backend.tests.test_effective_facts import _doc


def test_exact_cell_formula_and_dependencies_or_missing():
    mid = uuid4()
    book = _xlsx_item(mid)
    ledger = build_ledger(mid, [book])
    scalar = build_solstice_inputs().common_outstanding
    CurrentSources(ledger, [book]).bind(scalar)
    assert scalar.value == 3000000
    total, source = scalar.evidence
    assert total.locator == "Cap!B4" and total.formula == "=B3+1000000"
    assert source.locator == "Cap!B3" and source.quote == "2000000"

    book.spans.pop(1)
    CurrentSources(ledger, [book]).bind(scalar)
    assert scalar.state == "missing" and scalar.value is None and not scalar.evidence


def test_mismatched_source_quote_never_confirms_a_number():
    mid = uuid4()
    source = _doc(mid, "Memo.pdf", "Amount 100", "post_money", "200", "Amount 200")
    ledger = build_ledger(mid, [source])
    term = build_solstice_inputs().post_money_valuation
    CurrentSources(ledger, [source]).bind(term)
    assert term.state == "missing" and term.value is None
