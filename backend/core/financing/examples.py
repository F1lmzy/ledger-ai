"""Independently calculated fictional financing fixtures (non-Helioform)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

SOLSTICE_WORKSHEET = {
    "deal_name": "Solstice Robotics, Inc. — Series A",
    "currency": "USD",
    "capitalization_date": date(2026, 9, 30),
    "security_class": "Series A Preferred Stock",
    "rounding_policy": "floor_whole",
    "sources": {
        "common_outstanding": ("Cap_Table.xlsx", "Summary!B6", Decimal("7500000")),
        "options_outstanding": ("Cap_Table.xlsx", "Summary!C6", Decimal("600000")),
        "plan_reserve": ("2025_Equity_Incentive_Plan.pdf", "p.1", Decimal("1500000")),
        "post_money": ("Series_A_Term_Sheet.pdf", "p.1", Decimal("32500000")),
        "pool_percent": ("Series_A_Term_Sheet.pdf", "p.1", Decimal("10")),
        "max_additional_cash": ("Series_A_Term_Sheet.pdf", "p.1", Decimal("1500000")),
    },
    "cash_purchasers": [
        {
            "holder": "Northstar Ventures LP",
            "source": ("Commitment_Northstar.pdf", "p.1"),
            "committed_cash": Decimal("4875000"),
            "security_class": "Series A Preferred Stock",
            "is_lead": True,
        },
        {
            "holder": "Redwood Seed Fund II, L.P.",
            "source": ("Commitment_Redwood.pdf", "p.1"),
            "committed_cash": Decimal("1625000"),
            "security_class": "Series A Preferred Stock",
            "is_lead": False,
        },
    ],
    "convertibles": [
        {
            "instrument_id": "safe-boreal-1",
            "holder": "Boreal Angels LLC",
            "instrument_family": "post_money_valuation_cap_safe",
            "security_class": "Series A-1 Preferred Stock",
            "source": ("SAFE_Boreal_Angels.pdf", "p.1"),
            "principal": Decimal("1000000"),
            "valuation_cap": Decimal("10000000"),
            "price_basis": "post_money_cap_pre_financing_pool",
            "approvals_complete": True,
            "share_definition_complete": True,
        }
    ],
    "expected": {
        "committed_cash_total": Decimal("6500000"),
        "safe_dilution": Decimal("0.10"),
        "safe_denominator": Decimal("10000000"),
        "safe_price": Decimal("1.00"),
        "safe_shares": Decimal("1000000"),
        "residual_fraction": Decimal("0.70"),
        "post_closing_fd": Decimal("13000000"),
        "cash_share_price": Decimal("2.50"),
        "cash_shares": {
            "Northstar Ventures LP": Decimal("1950000"),
            "Redwood Seed Fund II, L.P.": Decimal("650000"),
        },
        "target_available_pool": Decimal("1300000"),
        "existing_unallocated_pool": Decimal("900000"),
        "pool_increase": Decimal("400000"),
        "new_plan_reserve": Decimal("1900000"),
        "cash_residual_total": Decimal("0"),
        "share_residual_total": Decimal("0"),
    },
}

UNSUPPORTED_NOTE_EXAMPLE = {
    "instrument_id": "note-cinder-1",
    "holder": "Cinder Credit Partners LLC",
    "instrument_family": "convertible_note",
    "security_class": "Series A-2 Preferred Stock",
    "source": ("Convertible_Note_Cinder.pdf", "p.1"),
    "principal": Decimal("500000"),
    "valuation_cap": None,
    "discount_rate": Decimal("0.20"),
    "has_mfn": True,
    "has_accrued_interest": True,
    "price_basis": "other",
    "approvals_complete": True,
    "share_definition_complete": True,
    "expected_blocker_code": "UNSUPPORTED_INSTRUMENT",
}


def build_solstice_inputs(*, include_unsupported: bool = False):
    """Build typed FinancingInputs for Solstice Robotics (with optional unsupported note)."""
    from .models import (
        CashCommitment,
        ConvertibleInstrument,
        EvidenceRef,
        FinancingInputs,
        HolderIdentity,
        PricingScalar,
        RoundingPolicy,
    )

    ws = SOLSTICE_WORKSHEET
    cap_date = ws["capitalization_date"]
    cur = ws["currency"]

    def sc(key, unit, *, currency=None):
        fn, loc, val = ws["sources"][key]
        return PricingScalar(
            key=key, value=val, unit=unit, currency=currency, as_of=cap_date,
            authority="evidence", state="verified",
            evidence=[EvidenceRef(filename=fn, locator=loc, quote=str(val), value=str(val))],
        )

    cash = [
        CashCommitment(
            commitment_id=f"cash-{i}",
            holder=HolderIdentity(canonical_name=p["holder"], raw_name=p["holder"]),
            security_class=p["security_class"],
            committed_amount=PricingScalar(
                key=f"cash:{p['holder']}", value=p["committed_cash"], unit="currency",
                currency=cur, as_of=cap_date, security_class=p["security_class"],
                authority="evidence", state="verified",
                evidence=[EvidenceRef(filename=p["source"][0], locator=p["source"][1], quote=str(p["committed_cash"]), value=str(p["committed_cash"]))],
            ),
            is_lead=p["is_lead"],
        )
        for i, p in enumerate(ws["cash_purchasers"], 1)
    ]
    convs = []
    for c in ws["convertibles"]:
        ev = [EvidenceRef(filename=c["source"][0], locator=c["source"][1], quote=str(c["principal"]), value=str(c["principal"]))]
        cap = str(c["valuation_cap"])
        cap_ev = [EvidenceRef(filename=c["source"][0], locator=c["source"][1], quote=cap, value=cap)]
        convs.append(
            ConvertibleInstrument(
                instrument_id=c["instrument_id"],
                holder=HolderIdentity(canonical_name=c["holder"], raw_name=c["holder"]),
                instrument_family=c["instrument_family"],
                security_class=c["security_class"],
                principal=PricingScalar(key=f"safe:{c['holder']}", value=c["principal"], unit="currency", currency=cur, as_of=cap_date, authority="evidence", state="verified", evidence=ev),
                valuation_cap=PricingScalar(key=f"cap:{c['holder']}", value=c["valuation_cap"], unit="currency", currency=cur, as_of=cap_date, authority="evidence", state="verified", evidence=cap_ev),
                price_basis=c["price_basis"], approvals_complete=c["approvals_complete"],
                share_definition_complete=c["share_definition_complete"], evidence=ev,
            )
        )
    if include_unsupported:
        n = UNSUPPORTED_NOTE_EXAMPLE
        nev = [EvidenceRef(filename=n["source"][0], locator=n["source"][1], quote=str(n["principal"]), value=str(n["principal"]))]
        convs.append(
            ConvertibleInstrument(
                instrument_id=n["instrument_id"],
                holder=HolderIdentity(canonical_name=n["holder"], raw_name=n["holder"]),
                instrument_family=n["instrument_family"], security_class=n["security_class"],
                principal=PricingScalar(key=f"note:{n['holder']}", value=n["principal"], unit="currency", currency=cur, as_of=cap_date, authority="evidence", state="verified", evidence=nev),
                discount_rate=n["discount_rate"], has_mfn=n["has_mfn"], has_accrued_interest=n["has_accrued_interest"],
                price_basis=n["price_basis"], approvals_complete=True, share_definition_complete=True, evidence=nev,
            )
        )
    return FinancingInputs(
        deal_name=ws["deal_name"], currency=cur, capitalization_date=cap_date,
        security_class=ws["security_class"],
        common_outstanding=sc("common_outstanding", "shares"),
        options_outstanding=sc("options_outstanding", "shares"),
        plan_reserve=sc("plan_reserve", "shares"),
        post_money_valuation=sc("post_money", "currency", currency=cur),
        target_pool_percent=sc("pool_percent", "percent"),
        committed_cash=cash,
        max_additional_cash=sc("max_additional_cash", "currency", currency=cur),
        convertibles=convs,
        rounding_policy=RoundingPolicy(share_rounding=ws["rounding_policy"]),
    )
