"""Independent mathematical identity verification for financing calculations."""

from __future__ import annotations

from decimal import Decimal, localcontext

from pydantic import BaseModel, ConfigDict

from .calculator import CALC_PREC, CalculationResult
from .models import FinancingInputs

IDENTITY_TOL = Decimal("1e-24")


class IdentityCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    passed: bool
    lhs: Decimal
    rhs: Decimal
    difference: Decimal


def _check(name: str, lhs: Decimal, rhs: Decimal) -> IdentityCheck:
    diff = abs(lhs - rhs)
    return IdentityCheck(
        name=name, passed=diff <= IDENTITY_TOL, lhs=lhs, rhs=rhs, difference=diff
    )


def verify_identities(
    inputs: FinancingInputs, res: CalculationResult
) -> list[IdentityCheck]:
    """Independently check ownership, share-sum, cash total, valuation and pool size."""
    if res.status != "OK" or res.post_closing_fd is None or res.cash_share_price is None:
        return []
    with localcontext() as ctx:
        ctx.prec = CALC_PREC
        common = inputs.common_outstanding.value
        options = inputs.options_outstanding.value
        post = inputs.post_money_valuation.value
        pool_pct = inputs.target_pool_percent.value
        fd = res.post_closing_fd
        price = res.cash_share_price
        alloc_shares = sum((a.exact_shares for a in res.allocations), Decimal("0"))
        total_shares = common + options + res.target_available_pool + alloc_shares
        ownership = (common + options + res.target_available_pool) / fd + sum(
            (a.ownership_fraction for a in res.allocations), Decimal("0")
        )
        cash_total = sum(
            (a.exact_shares * a.price_per_share for a in res.allocations if a.kind == "cash"),
            Decimal("0"),
        )
        return [
            _check("ownership_sum", ownership, Decimal("1")),
            _check("share_sum", total_shares, fd),
            _check("cash_total", cash_total, res.committed_cash_total),
            _check("post_money_valuation", fd * price, post),
            _check("pool_fraction", res.target_available_pool / fd, pool_pct / Decimal("100")),
            _check("pool_reserve_balance", options + res.target_available_pool, res.new_plan_reserve),
        ]
