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
