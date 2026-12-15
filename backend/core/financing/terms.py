"""Separate reviewed legal terms from the current numeric evidence."""

from decimal import Decimal, InvalidOperation

from .binding import CurrentSources
from .models import (
    CashCommitment, ConvertibleInstrument, FinancingInputs, HolderIdentity,
    PositionConflict, PricingScalar,
)


def discover(sources: CurrentSources):
    """Inventory only. No inference of approval, SAFE family, date or rounding."""
    facts = sources.effective

    def raw(key):
        fact = facts.get(key)
        return fact.effective_value if fact and sources.references(fact) else None

    def term(key, unit="currency"):
        return PricingScalar(key=key, unit=unit, currency="USD" if unit == "currency" else None)

    security = raw("security") or ""
    cash, instruments = [], []
    for key in facts:
        prefix, _, name = key.partition(":")
        if key == "lead_cash" or prefix == "cash":
            holder = raw("lead") if key == "lead_cash" else name
            cash.append(CashCommitment(
                commitment_id=key, is_lead=key == "lead_cash",
                holder=HolderIdentity(canonical_name=holder or ""),
                security_class=security, committed_amount=term(key),
            ))
        if prefix in {"safe", "note", "convertible"}:
            instruments.append(ConvertibleInstrument(
                instrument_id=key, instrument_family=f"unconfirmed_{prefix}",
                holder=HolderIdentity(canonical_name=name),
                principal=term(key), valuation_cap=term("cap:" + name),
            ))
    return FinancingInputs(
        matter_id=sources.matter_id, deal_name=raw("company") or "Unconfirmed issuer",
        security_class=security, committed_cash=cash, convertibles=instruments,
        common_outstanding=term("common_outstanding", "shares"),
        options_outstanding=term("options_outstanding", "shares"),
        plan_reserve=term("plan_reserve", "shares"),
        post_money_valuation=term("post_money"),
        target_pool_percent=term("pool_percent", "percent"),
        max_additional_cash=term("additional_limit"),
    )


def _position(fact):
    holder, _, suffix = fact.fact_key.removeprefix("position:").rpartition(":")
    name, _, security = holder.rpartition(":")
    result = PositionConflict(holder_name=name or holder or suffix, security_type=security)
    for opt in fact.alternatives:
        try:
            amount = Decimal(opt.value or "")
        except InvalidOperation:
            continue
        if not amount.is_finite():
            continue
        if opt.filename.lower().endswith(".xlsx"):
            result.schedule_amount, result.schedule_span_id = amount, opt.span_id
        else:
            result.record_amount, result.record_span_id = amount, opt.span_id
    return result


def current_terms(sources: CurrentSources, reviewed: FinancingInputs | None = None):
    deal = reviewed.model_copy(deep=True) if reviewed else discover(sources)
    if deal.matter_id not in (None, sources.matter_id):
        raise ValueError("Foreign financing terms")
    deal.matter_id = sources.matter_id
    for scalar in deal.all_scalars():
        sources.bind(scalar)

    covered = {c.principal.key for c in deal.convertibles}
    covered.update(c.committed_amount.key for c in deal.committed_cash)
    for key, fact in sources.effective.items():
        if key.startswith("position:"):
            # A selected value is not proof of a corrected holder-level schedule.
            deal.position_conflicts.append(_position(fact))
        if (key.startswith(("safe:", "note:", "convertible:", "cash:")) or key == "lead_cash"):
            if key not in covered:
                raise ValueError(f"Review unmapped financing input: {key}")
    return deal
