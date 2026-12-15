"""Tests for Decimal pricing calculator, exact traces and independent identities."""

from decimal import Decimal

from backend.core.financing.calculator import calculate_financing
from backend.core.financing.examples import SOLSTICE_WORKSHEET, build_solstice_inputs


def test_solstice_reconciles_to_independent_worksheet():
    deal = build_solstice_inputs()
    res = calculate_financing(deal, mode="definitive")
    exp = SOLSTICE_WORKSHEET["expected"]
    assert res.status == "OK"
    assert res.committed_cash_total == exp["committed_cash_total"]
    assert res.safe_dilution_fraction == exp["safe_dilution"]
    assert res.safe_company_capitalization == exp["safe_denominator"]
    assert res.residual_ownership_fraction == exp["residual_fraction"]
    assert res.post_closing_fd == exp["post_closing_fd"]
    assert res.cash_share_price == exp["cash_share_price"]
    assert res.target_available_pool == exp["target_available_pool"]
    assert res.pool_increase == exp["pool_increase"]
    assert res.new_plan_reserve == exp["new_plan_reserve"]

    by_id = {a.allocation_id: a for a in res.allocations}
    assert by_id["cash:cash-1"].exact_shares == exp["cash_shares"]["Northstar Ventures LP"]
    assert by_id["cash:cash-2"].exact_shares == exp["cash_shares"]["Redwood Seed Fund II, L.P."]
    assert by_id["convertible:safe-boreal-1"].exact_shares == exp["safe_shares"]
    assert by_id["convertible:safe-boreal-1"].price_per_share == exp["safe_price"]
    assert {t.key for t in res.input_traces} >= {"common_outstanding", "post_money", "safe:Boreal Angels LLC"}
    assert any(s.name == "safe_company_capitalization" for s in res.steps)


def test_exact_intermediates_not_truncated_by_display_formatting():
    deal = build_solstice_inputs()
    # Change committed cash to create non-terminating Decimal share price & shares.
    deal.committed_cash[0].committed_amount.value = Decimal("5000000")
    deal.committed_cash[1].committed_amount.value = Decimal("1500000")
    deal.post_money_valuation.value = Decimal("30000000")
    res = calculate_financing(deal, mode="definitive")
    assert res.status == "OK"
    # Exact intermediate precision exceeds 2 or 6 display decimals.
    assert res.cash_share_price != res.cash_share_price.quantize(Decimal("0.01"))
    assert res.allocations[0].exact_shares != res.allocations[0].exact_shares.quantize(Decimal("1"))


def test_unsupported_instrument_blocked_from_calculation():
    res = calculate_financing(build_solstice_inputs(include_unsupported=True), mode="definitive")
    assert res.status == "BLOCKED"
    assert not res.allocations
