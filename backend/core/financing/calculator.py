"""Exact Decimal preferred-financing pricing, intermediate traces and identities."""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.core.decisions import AuthorityKind

from .eligibility import EligibilityReport, evaluate_eligibility
from .models import EvidenceRef, FinancingInputs

CALC_PREC = 50


class InputTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    value: Decimal
    unit: str
    currency: str | None = None
    authority: AuthorityKind = "none"
    decision_id: UUID | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)


class CalculationStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    expression: str
    inputs: dict[str, str]
    exact_value: Decimal


class ExactAllocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allocation_id: str
    kind: Literal["cash", "convertible"]
    holder_name: str
    security_class: str
    cash_amount: Decimal = Decimal("0")
    converted_principal: Decimal = Decimal("0")
    price_per_share: Decimal
    exact_shares: Decimal
    ownership_fraction: Decimal
    input_keys: list[str] = Field(default_factory=list)


class CalculationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["definitive", "scenario_illustration"]
    status: Literal["OK", "BLOCKED"]
    eligibility: EligibilityReport
    math_errors: list[str] = Field(default_factory=list)
    committed_cash_total: Decimal | None = None
    converted_principal_total: Decimal | None = None
    safe_dilution_fraction: Decimal | None = None
    safe_company_capitalization: Decimal | None = None
    residual_ownership_fraction: Decimal | None = None
    post_closing_fd: Decimal | None = None
    cash_share_price: Decimal | None = None
    target_available_pool: Decimal | None = None
    existing_unallocated_pool: Decimal | None = None
    pool_increase: Decimal | None = None
    new_plan_reserve: Decimal | None = None
    allocations: list[ExactAllocation] = Field(default_factory=list)
    input_traces: list[InputTrace] = Field(default_factory=list)
    steps: list[CalculationStep] = Field(default_factory=list)


def calculate_financing(
    inputs: FinancingInputs, *, mode: Literal["definitive", "scenario_illustration"] = "definitive"
) -> CalculationResult:
    """Compute exact unrounded Decimal prices and allocations with full trace."""
    elig = evaluate_eligibility(inputs)
    traces = [
        InputTrace(key=s.key, value=s.value, unit=s.unit, currency=s.currency, authority=s.authority, decision_id=s.decision_id, evidence=s.evidence)
        for s in inputs.all_scalars() if s.is_resolved
    ]
    if not (elig.eligible_for_definitive if mode == "definitive" else elig.eligible_for_scenario):
        return CalculationResult(mode=mode, status="BLOCKED", eligibility=elig, input_traces=traces)

    steps, errors = [], []

    def step(name: str, expr: str, args: dict[str, Decimal], val: Decimal) -> Decimal:
        steps.append(CalculationStep(name=name, expression=expr, inputs={k: str(v) for k, v in args.items()}, exact_value=val))
        return val

    def blocked():
        return CalculationResult(mode=mode, status="BLOCKED", eligibility=elig, math_errors=errors, input_traces=traces, steps=steps)

    with localcontext() as ctx:
        ctx.prec = CALC_PREC
        common, options, reserve = inputs.common_outstanding.value, inputs.options_outstanding.value, inputs.plan_reserve.value
        post, pool_pct = inputs.post_money_valuation.value, inputs.target_pool_percent.value
        if post <= 0 or common < 0 or options < 0 or reserve < 0 or pool_pct < 0 or pool_pct >= 100:
            errors.append("INVALID_CORE_INPUT")
        if reserve < options:
            errors.append("RESERVE_BELOW_OPTIONS")

        if errors:
            return blocked()
        if inputs.convertibles and common + reserve == 0:
            errors.append("ZERO_SAFE_CAPITALIZATION")
            return blocked()

        committed = step("committed_cash_total", "sum(committed_cash)", {c.commitment_id: c.committed_amount.value for c in inputs.committed_cash}, inputs.committed_cash_total())
        principal_tot = inputs.converted_principal_total()
        safe_dil, safe_denom = Decimal("0"), common + reserve
        safe_prices, safe_shares = {}, {}
        if inputs.convertibles:
            safe_dil = step("safe_dilution_fraction", "sum(principal / cap)", {c.instrument_id: c.principal.value / c.valuation_cap.value for c in inputs.convertibles}, sum((c.principal.value / c.valuation_cap.value for c in inputs.convertibles), Decimal("0")))
            if safe_dil >= 1:
                errors.append("ZERO_OR_NEGATIVE_SAFE_DENOMINATOR")
                return blocked()
            safe_denom = step("safe_company_capitalization", "(common + reserve) / (1 - safe_dilution)", {"common": common, "reserve": reserve, "safe_dilution": safe_dil}, (common + reserve) / (Decimal("1") - safe_dil))
            for conv in inputs.convertibles:
                p_val, cap_val = conv.principal.value, conv.valuation_cap.value
                sp = step(f"safe_price:{conv.instrument_id}", "cap / safe_company_capitalization", {"cap": cap_val, "safe_denom": safe_denom}, cap_val / safe_denom)
                safe_prices[conv.instrument_id] = sp
                safe_shares[conv.instrument_id] = step(f"safe_shares:{conv.instrument_id}", "principal / safe_price", {"principal": p_val, "safe_price": sp}, p_val / sp)

        pool_frac = pool_pct / Decimal("100")
        cash_frac = committed / post if post > 0 else Decimal("1")
        residual = step("residual_ownership_fraction", "1 - pool_fraction - committed_cash / post_money", {"pool_fraction": pool_frac, "cash_fraction": cash_frac}, Decimal("1") - pool_frac - cash_frac)
        if residual <= 0:
            errors.append("ZERO_OR_NEGATIVE_FD_DENOMINATOR")
        if errors:
            return blocked()

        pre_new = common + options + sum(safe_shares.values(), Decimal("0"))
        if pre_new == 0:
            errors.append("ZERO_FD_CAPITALIZATION")
            return blocked()
        fd = step("post_closing_fd", "(common + options + safe_shares) / residual_fraction", {"pre_new": pre_new, "residual": residual}, pre_new / residual)
        price = step("cash_share_price", "post_money / post_closing_fd", {"post_money": post, "fd": fd}, post / fd)
        if any(sp > price for sp in safe_prices.values()):
            errors.append("CAP_EXCEEDS_ROUND_PRICE")
        target_pool = step("target_available_pool", "post_closing_fd * pool_fraction", {"fd": fd, "pool_fraction": pool_frac}, fd * pool_frac)
        existing_unalloc = reserve - options
        if target_pool < existing_unalloc:
            errors.append("POOL_REDUCTION_REQUIRED")
        if errors:
            return blocked()

        pool_inc = step("pool_increase", "target_available_pool - existing_unallocated", {"target_pool": target_pool, "existing_unallocated": existing_unalloc}, target_pool - existing_unalloc)
        new_reserve = step("new_plan_reserve", "plan_reserve + pool_increase", {"reserve": reserve, "pool_increase": pool_inc}, reserve + pool_inc)

        base_keys = [
            inputs.common_outstanding.key, inputs.options_outstanding.key, inputs.plan_reserve.key,
            inputs.post_money_valuation.key, inputs.target_pool_percent.key,
        ]
        safe_keys = [k for c in inputs.convertibles for k in (c.principal.key, c.valuation_cap.key)]
        cash_keys = [c.committed_amount.key for c in inputs.committed_cash]
        allocs = [
            ExactAllocation(
                allocation_id=f"cash:{c.commitment_id}", kind="cash", holder_name=c.holder.canonical_name,
                security_class=c.security_class, cash_amount=c.committed_amount.value, price_per_share=price,
                exact_shares=(sh := step(f"cash_shares:{c.commitment_id}", "committed_cash / cash_share_price", {"cash": c.committed_amount.value, "price": price}, c.committed_amount.value / price)),
                ownership_fraction=sh / fd, input_keys=list(dict.fromkeys(base_keys + safe_keys + cash_keys)),
            )
            for c in inputs.committed_cash
        ] + [
            ExactAllocation(
                allocation_id=f"convertible:{conv.instrument_id}", kind="convertible", holder_name=conv.holder.canonical_name,
                security_class=conv.security_class, converted_principal=conv.principal.value,
                price_per_share=safe_prices[conv.instrument_id], exact_shares=safe_shares[conv.instrument_id],
                ownership_fraction=safe_shares[conv.instrument_id] / fd,
                input_keys=list(dict.fromkeys([inputs.common_outstanding.key, inputs.plan_reserve.key] + safe_keys)),
            )
            for conv in inputs.convertibles
        ]

    return CalculationResult(
        mode=mode, status="OK", eligibility=elig, committed_cash_total=committed, converted_principal_total=principal_tot,
        safe_dilution_fraction=safe_dil, safe_company_capitalization=safe_denom, residual_ownership_fraction=residual,
        post_closing_fd=fd, cash_share_price=price, target_available_pool=target_pool, existing_unallocated_pool=existing_unalloc,
        pool_increase=pool_inc, new_plan_reserve=new_reserve, allocations=allocs, input_traces=traces, steps=steps,
    )
