"""Tests for independent financing ownership, cash and pool identity checks."""

from decimal import Decimal

from backend.core.financing.calculator import calculate_financing
from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.identities import verify_identities


def test_identities_pass_for_exact_and_non_terminating_deals():
    for post_money in (Decimal("32500000"), Decimal("30000000")):
        deal = build_solstice_inputs()
        deal.post_money_valuation.value = post_money
        res = calculate_financing(deal, mode="definitive")
        checks = verify_identities(deal, res)
        assert {c.name for c in checks} == {
            "ownership_sum", "share_sum", "cash_total",
            "post_money_valuation", "pool_fraction", "pool_reserve_balance",
        }
        assert all(c.passed for c in checks)


def test_identities_detect_truncated_display_rounding_error():
    deal = build_solstice_inputs()
    deal.post_money_valuation.value = Decimal("30000000")
    res = calculate_financing(deal, mode="definitive")
    # Simulate wrongly replacing exact price with display-formatted 2-decimal price.
    res.cash_share_price = res.cash_share_price.quantize(Decimal("0.01"))
    checks = {c.name: c for c in verify_identities(deal, res)}
    assert not checks["post_money_valuation"].passed
