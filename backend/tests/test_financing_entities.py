"""Tests for entity identity matching and Solstice typed fixture builder."""

from decimal import Decimal
from uuid import uuid4

from backend.core.financing.entities import match_holder_identity
from backend.core.financing.examples import build_solstice_inputs


def test_ambiguous_entity_requires_deliberate_decision():
    known = ["Alderline Capital LP", "Alderline Capital Fund II LP", "Boreal Angels LLC"]
    exact = match_holder_identity("Boreal Angels LLC", known)
    assert exact.match_state == "exact" and exact.is_resolved

    amb = match_holder_identity("Alderline Capital", known)
    assert amb.match_state == "ambiguous" and not amb.is_resolved
    assert set(amb.candidate_names) == {
        "Alderline Capital LP",
        "Alderline Capital Fund II LP",
    }

    did = uuid4()
    decided = match_holder_identity(
        "Alderline Capital", known, {"alderline capital": ("Alderline Capital LP", did)}
    )
    assert decided.match_state == "resolved_decision" and decided.is_resolved
    assert decided.canonical_name == "Alderline Capital LP" and decided.decision_id == did


def test_solstice_typed_builder_separates_buckets():
    deal = build_solstice_inputs()
    assert deal.committed_cash_total() == Decimal("6500000")
    assert deal.max_additional_cash.value == Decimal("1500000")
    assert deal.converted_principal_total() == Decimal("1000000")
    stopped = build_solstice_inputs(include_unsupported=True)
    assert len(stopped.convertibles) == 2
