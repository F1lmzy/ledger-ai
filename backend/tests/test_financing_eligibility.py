"""Tests for instrument eligibility checks and swapped-holder conflict blocking."""

from decimal import Decimal
from uuid import uuid4

from backend.core.financing.eligibility import (
    detect_position_conflicts,
    evaluate_eligibility,
)
from backend.core.financing.examples import build_solstice_inputs
from backend.core.ledger.rows import Position


def test_solstice_supported_safe_is_eligible():
    report = evaluate_eligibility(build_solstice_inputs())
    assert report.eligible_for_definitive
    assert report.eligible_for_scenario
    assert not report.blockers
    assert report.instrument_statuses["safe-boreal-1"].eligible


def test_unsupported_instrument_stops_both_definitive_and_scenario():
    report = evaluate_eligibility(build_solstice_inputs(include_unsupported=True))
    assert not report.eligible_for_definitive
    assert not report.eligible_for_scenario
    assert any(b.code == "UNSUPPORTED_INSTRUMENT" and b.target == "note-cinder-1" for b in report.blockers)
    assert "common_outstanding" in report.preserved_verified_facts
    assert report.preserved_verified_facts["post_money"].value == Decimal("32500000")


def test_requires_principal_price_basis_approvals_and_share_definitions():
    deal = build_solstice_inputs()
    conv = deal.convertibles[0]
    conv.principal.state = "conflicting"
    conv.principal.value = None
    conv.price_basis = "unspecified"
    conv.approvals_complete = False
    conv.share_definition_complete = False
    report = evaluate_eligibility(deal)
    codes = set(report.instrument_statuses["safe-boreal-1"].blocker_codes)
    assert {"CONFLICTING_PRINCIPAL", "UNSPECIFIED_PRICE_BASIS", "MISSING_APPROVALS", "MISSING_SHARE_DEFINITION"} <= codes
    assert not report.eligible_for_definitive


def test_swapped_holders_with_equal_aggregates_block_without_erasing_verified_facts():
    schedule = [
        Position("Sam Ruiz", "options", Decimal("15000"), uuid4()),
        Position("Mei Chen", "options", Decimal("25000"), uuid4()),
    ]
    records = [
        Position("Sam Ruiz", "options", Decimal("25000"), uuid4()),
        Position("Mei Chen", "options", Decimal("15000"), uuid4()),
    ]
    conflicts = detect_position_conflicts(schedule, records)
    assert len(conflicts) == 2
    assert all(c.aggregate_equal for c in conflicts)

    deal = build_solstice_inputs()
    deal.position_conflicts = conflicts
    report = evaluate_eligibility(deal)
    assert not report.eligible_for_definitive
    assert any(b.code == "ROW_RECONCILIATION_CONFLICT" for b in report.blockers)
    # Unrelated verified facts remain preserved intact.
    assert report.preserved_verified_facts["common_outstanding"].value == Decimal("7500000")
    assert report.preserved_verified_facts["cash:Northstar Ventures LP"].value == Decimal("4875000")
