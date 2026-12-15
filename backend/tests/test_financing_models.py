"""Tests for typed financing inputs and cash/ceiling/principal separation."""

from datetime import date
from decimal import Decimal

from backend.core.financing.models import (
    CashCommitment,
    ConvertibleInstrument,
    EvidenceRef,
    FinancingInputs,
    HolderIdentity,
    PricingScalar,
)


def _scalar(key, val, unit, *, currency=None, state="verified", authority="evidence"):
    return PricingScalar(
        key=key, value=Decimal(val) if val is not None else None, unit=unit,
        currency=currency, as_of=date(2026, 9, 30), authority=authority, state=state,
        evidence=[EvidenceRef(filename="source.pdf", locator="p.1", quote=str(val))],
    )


def test_separates_committed_cash_max_additional_and_converted_principal():
    inputs = FinancingInputs(
        deal_name="Solstice Robotics", currency="USD", capitalization_date=date(2026, 9, 30),
        security_class="Series A Preferred Stock",
        common_outstanding=_scalar("common_outstanding", "7500000", "shares"),
        options_outstanding=_scalar("options_outstanding", "600000", "shares"),
        plan_reserve=_scalar("plan_reserve", "1500000", "shares"),
        post_money_valuation=_scalar("post_money", "32500000", "currency", currency="USD"),
        target_pool_percent=_scalar("pool_percent", "10", "percent"),
        committed_cash=[
            CashCommitment(
                commitment_id="cash-1", holder=HolderIdentity(canonical_name="Northstar Ventures LP"),
                security_class="Series A Preferred Stock",
                committed_amount=_scalar("cash:Northstar", "4875000", "currency", currency="USD"), is_lead=True,
            ),
            CashCommitment(
                commitment_id="cash-2", holder=HolderIdentity(canonical_name="Redwood Seed Fund II, L.P."),
                security_class="Series A Preferred Stock",
                committed_amount=_scalar("cash:Redwood", "1625000", "currency", currency="USD"),
            ),
        ],
        max_additional_cash=_scalar("max_additional_cash", "1500000", "currency", currency="USD"),
        convertibles=[
            ConvertibleInstrument(
                instrument_id="safe-1", holder=HolderIdentity(canonical_name="Boreal Angels LLC"),
                instrument_family="post_money_valuation_cap_safe", security_class="Series A-1 Preferred Stock",
                principal=_scalar("safe:Boreal", "1000000", "currency", currency="USD"),
                valuation_cap=_scalar("cap:Boreal", "10000000", "currency", currency="USD"),
                price_basis="post_money_cap_pre_financing_pool",
                approvals_complete=True, share_definition_complete=True,
            )
        ],
    )
    assert inputs.committed_cash_total() == Decimal("6500000")
    assert inputs.max_additional_cash.value == Decimal("1500000")
    assert inputs.converted_principal_total() == Decimal("1000000")


def test_independent_unresolved_states():
    conflicting = PricingScalar(
        key="safe:Foxglove", value=None, unit="currency", currency="USD",
        state="conflicting", unresolved_reason="250000 vs 300000",
    )
    missing = PricingScalar(key="post_money", value=None, unit="currency", currency="USD", state="missing")
    assumption = PricingScalar(
        key="pool_percent", value=Decimal("10"), unit="percent",
        authority="assumption", state="explicit_assumption",
    )
    assert not conflicting.is_resolved and conflicting.state == "conflicting"
    assert not missing.is_resolved and missing.state == "missing"
    assert assumption.is_resolved and assumption.authority == "assumption"
