"""Verify independently calculated Solstice Robotics worksheet and unsupported stop fixture."""

from decimal import Decimal

from backend.core.financing.examples import SOLSTICE_WORKSHEET, UNSUPPORTED_NOTE_EXAMPLE


def test_solstice_worksheet_independent_identities():
    src = SOLSTICE_WORKSHEET["sources"]
    exp = SOLSTICE_WORKSHEET["expected"]
    common = src["common_outstanding"][2]
    options = src["options_outstanding"][2]
    reserve = src["plan_reserve"][2]
    post = src["post_money"][2]
    pool_pct = src["pool_percent"][2]
    safe = SOLSTICE_WORKSHEET["convertibles"][0]

    committed = sum(p["committed_cash"] for p in SOLSTICE_WORKSHEET["cash_purchasers"])
    assert committed == exp["committed_cash_total"]
    assert committed != committed + src["max_additional_cash"][2]

    dilution = safe["principal"] / safe["valuation_cap"]
    assert dilution == exp["safe_dilution"]
    safe_denom = (common + reserve) / (Decimal("1") - dilution)
    assert safe_denom == exp["safe_denominator"]
    safe_price = safe["valuation_cap"] / safe_denom
    assert safe_price == exp["safe_price"]
    safe_shares = safe["principal"] / safe_price
    assert safe_shares == exp["safe_shares"]

    residual = Decimal("1") - pool_pct / Decimal("100") - committed / post
    assert residual == exp["residual_fraction"]
    fd = (common + options + safe_shares) / residual
    assert fd == exp["post_closing_fd"]
    price = post / fd
    assert price == exp["cash_share_price"]
    assert safe_price <= price

    cash_shares = {
        p["holder"]: p["committed_cash"] / price
        for p in SOLSTICE_WORKSHEET["cash_purchasers"]
    }
    assert cash_shares == exp["cash_shares"]
    target_pool = fd * pool_pct / Decimal("100")
    assert target_pool == exp["target_available_pool"]
    assert target_pool - (reserve - options) == exp["pool_increase"]
    assert (
        common + options + target_pool + safe_shares + sum(cash_shares.values())
        == fd
    )
    assert fd * price == post


def test_unsupported_instrument_example_declares_stop_features():
    note = UNSUPPORTED_NOTE_EXAMPLE
    assert note["instrument_family"] != "post_money_valuation_cap_safe"
    assert note["discount_rate"] == Decimal("0.20")
    assert note["has_mfn"] and note["has_accrued_interest"]
    assert note["expected_blocker_code"] == "UNSUPPORTED_INSTRUMENT"
