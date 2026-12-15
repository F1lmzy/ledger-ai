"""Apply a selected share policy, without silently adjusting any consideration."""

from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from typing import Literal

from pydantic import BaseModel, Field

from .calculator import CALC_PREC, CalculationResult, ExactAllocation, calculate_financing
from .identities import IdentityCheck, verify_identities
from .models import FinancingInputs, RoundingPolicy

ROUNDING = {
    "floor_whole": ROUND_FLOOR,
    "half_up_whole": ROUND_HALF_UP,
    "half_even_whole": ROUND_HALF_EVEN,
}


class SettlementRow(BaseModel):
    allocation: ExactAllocation
    shares: Decimal
    share_residual: Decimal
    cash_residual: Decimal
    principal_residual: Decimal


class Settlement(BaseModel):
    status: Literal["BLOCKED", "ILLUSTRATION_ONLY", "REVIEW", "RECONCILED"]
    calculation: CalculationResult
    policy: RoundingPolicy | None
    checks: list[IdentityCheck]
    review: list[str] = Field(default_factory=list)
    rows: list[SettlementRow] = Field(default_factory=list)
    total_shares: Decimal | None = None
    share_residual: Decimal | None = None
    cash_residual: Decimal | None = None
    principal_residual: Decimal | None = None


def _apply(a: ExactAllocation, policy: RoundingPolicy) -> SettlementRow:
    shares = a.exact_shares
    if policy.share_rounding != "exact_unrounded":
        shares = shares.to_integral_value(rounding=ROUNDING[policy.share_rounding])
    difference = a.cash_amount + a.converted_principal - shares * a.price_per_share
    return SettlementRow(
        allocation=a, shares=shares, share_residual=a.exact_shares - shares,
        cash_residual=difference if a.kind == "cash" else 0,
        principal_residual=difference if a.kind == "convertible" else 0,
    )


def settle(inputs: FinancingInputs, *, illustration=False) -> Settlement:
    mode = "scenario_illustration" if illustration else "definitive"
    result = calculate_financing(inputs, mode=mode)
    checks = verify_identities(inputs, result)
    policy = inputs.rounding_policy
    summary = Settlement(status="BLOCKED", calculation=result, policy=policy, checks=checks)
    if result.status != "OK":
        return summary
    summary.status = "ILLUSTRATION_ONLY" if illustration else "REVIEW"
    if not policy:
        summary.review.append("No fractional-share policy selected.")
        return summary
    if policy.price_decimals is not None:
        summary.review.append("Price rounding is unsupported; confirm exact prices.")

    # Multiply full solver outputs before testing equality. Even offsetting
    # differences between holders must not authorize an allocation.
    with localcontext() as ctx:
        ctx.prec = 2 * CALC_PREC + 10
        rows = [_apply(a, policy) for a in result.allocations]
        summary.rows = rows
        summary.total_shares = sum(r.shares for r in rows)
        summary.share_residual = sum(r.share_residual for r in rows)
        summary.cash_residual = sum(r.cash_residual for r in rows)
        summary.principal_residual = sum(r.principal_residual for r in rows)

    for r in rows:
        if r.share_residual or r.cash_residual or r.principal_residual:
            summary.review.append(f"Reconcile differences: {r.allocation.allocation_id}")
    if policy.share_rounding != "exact_unrounded" and result.new_plan_reserve % 1:
        summary.review.append("Confirm fractional plan reserve.")
    summary.review.extend(c.name for c in checks if not c.passed)
    if not illustration and checks and not summary.review:
        summary.status = "RECONCILED"
    return summary
