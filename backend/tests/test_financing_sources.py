import pytest

from backend.core.financing.calculator import calculate_financing
from backend.core.financing.examples import build_solstice_inputs


@pytest.mark.parametrize("attribute,value,code", [
    ("unit", "shares", "INVALID_UNIT"),
    ("evidence", [], "MISSING_SOURCE"),
    ("key", "common_outstanding", "INVALID_IDENTIFIER"),
    ("state", "selected_evidence", "MISSING_DECISION"),
])
def test_unsafe_principal_sources(attribute, value, code):
    deal = build_solstice_inputs()
    safe = deal.convertibles[0]
    assert safe.valuation_cap.evidence[0].quote == "10000000"
    setattr(safe.principal, attribute, value)
    result = calculate_financing(deal)
    assert result.status == "BLOCKED"
    assert code in {b.code for b in result.eligibility.blockers}


def test_assumption_is_only_illustrative_and_conflict_cannot_select_itself():
    deal = build_solstice_inputs()
    principal = deal.convertibles[0].principal
    principal.state = "explicit_assumption"
    blocked = calculate_financing(deal)
    assert blocked.status == "BLOCKED"
    assert principal.key not in blocked.eligibility.preserved_verified_facts
    assert calculate_financing(deal, mode="scenario_illustration").status == "OK"

    principal.state = "conflicting"
    assert calculate_financing(deal, mode="scenario_illustration").status == "BLOCKED"
