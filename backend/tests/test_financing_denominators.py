from decimal import Decimal

import pytest

from backend.core.financing.calculator import calculate_financing
from backend.core.financing.examples import build_solstice_inputs


@pytest.mark.parametrize("with_safe,code", [
    (True, "ZERO_SAFE_CAPITALIZATION"), (False, "ZERO_FD_CAPITALIZATION")
])
def test_no_pricing_with_zero_capitalization(with_safe, code):
    deal = build_solstice_inputs()
    if not with_safe:
        deal.convertibles.clear()
    for s in (deal.common_outstanding, deal.plan_reserve, deal.options_outstanding):
        s.value = Decimal(0)
    result = calculate_financing(deal)
    assert result.status == "BLOCKED"
    assert code in result.math_errors


def test_ownership_denominators():
    deal = build_solstice_inputs()
    deal.target_pool_percent.value = Decimal(80)
    assert "ZERO_OR_NEGATIVE_FD_DENOMINATOR" in calculate_financing(deal).math_errors
    safe = deal.convertibles[0]
    safe.principal.value = safe.valuation_cap.value
    assert "ZERO_OR_NEGATIVE_SAFE_DENOMINATOR" in calculate_financing(deal).math_errors


def test_allocation_lineage_uses_actual_keys():
    deal = build_solstice_inputs()
    deal.common_outstanding.key = "founder_total"
    for allocation in calculate_financing(deal).allocations:
        assert "founder_total" in allocation.input_keys
        assert "common_outstanding" not in allocation.input_keys
