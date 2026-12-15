from uuid import uuid4

import pytest

from backend.core.financing.binding import CurrentSources
from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.settlement import settle
from backend.core.financing.terms import current_terms
from backend.core.ledger import build_ledger
from backend.tests.test_effective_facts import _doc


def test_inventory_does_not_infer_legal_terms_or_fill_missing_data():
    mid = uuid4()
    docs = [
        _doc(mid, k + ".pdf", v, k, v, v) for k, v in [
            ("lead", "A Fund"), ("lead_cash", "500"), ("additional_limit", "200"),
            ("safe:Party", "100"), ("pool_percent", "15%"),
        ]
    ]
    sources = CurrentSources(build_ledger(mid, docs), docs)
    deal = current_terms(sources)
    assert deal.committed_cash_total() == 500 and deal.max_additional_cash.value == 200
    assert deal.converted_principal_total() == 100 and deal.target_pool_percent.value == 15
    assert not deal.rounding_policy and not deal.capitalization_date
    result = settle(deal)
    assert result.status == "BLOCKED"
    assert "UNSUPPORTED_INSTRUMENT" in {b.code for b in result.calculation.eligibility.blockers}
    with pytest.raises(ValueError, match="unmapped"):
        current_terms(sources, build_solstice_inputs())
