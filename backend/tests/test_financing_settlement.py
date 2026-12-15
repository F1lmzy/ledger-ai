from decimal import Decimal

import pytest

from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.settlement import settle


def split():
    deal = build_solstice_inputs()
    # Constant total and price; both purchasers land exactly on a half share.
    deal.committed_cash[0].committed_amount.value += Decimal("1.25")
    deal.committed_cash[1].committed_amount.value -= Decimal("1.25")
    return deal


@pytest.mark.parametrize("mode,total,residual,first", [
    ("floor_whole", 3599999, "2.50", 1950000),
    ("half_up_whole", 3600001, "-2.50", 1950001),
    ("half_even_whole", 3600000, "0", 1950000),
    ("exact_unrounded", 3600000, "0", Decimal("1950000.5")),
])
def test_residuals_at_half_share(mode, total, residual, first):
    deal = split()
    deal.rounding_policy.share_rounding = mode
    result = settle(deal)
    assert result.total_shares == total
    assert result.share_residual == 3600000 - total
    assert result.cash_residual == Decimal(residual)
    assert result.rows[0].shares == first
    assert result.principal_residual == 0
    assert result.status == ("RECONCILED" if mode == "exact_unrounded" else "REVIEW")


def test_no_implied_rounding_or_operational_scenarios():
    deal = build_solstice_inputs()
    assert settle(deal).status == "RECONCILED"
    assert settle(deal, illustration=True).status == "ILLUSTRATION_ONLY"
    deal.rounding_policy.price_decimals = 2
    assert settle(deal).status == "REVIEW"
    deal.rounding_policy = None
    assert settle(deal).status == "BLOCKED"
    assert not settle(deal, illustration=True).rows


def test_principal_difference_not_counted_as_cash():
    deal = build_solstice_inputs()
    deal.convertibles[0].principal.value += 1
    result = settle(deal)
    assert result.status == "REVIEW"
    assert result.principal_residual > 0
    assert result.rows[-1].cash_residual == 0
