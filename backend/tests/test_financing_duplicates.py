from uuid import uuid4

from backend.core.financing.entities import match_holder_identity
from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.settlement import settle


def test_normalized_collision_cannot_take_last_match():
    names = ["Nova, LP", "Nova LP"]
    assert not match_holder_identity("Nova LP", names).is_resolved
    selected = match_holder_identity("Nova LP", names, {"nova lp": (names[0], uuid4())})
    assert selected.canonical_name == names[0] and selected.is_resolved


def test_same_names_require_explicit_identity_and_retain_separate_allocations():
    deal = build_solstice_inputs()
    first, second = deal.committed_cash
    second.holder.canonical_name = first.holder.canonical_name
    assert settle(deal).status == "BLOCKED"
    for c in deal.committed_cash:
        c.holder.entity_id = str(uuid4())
        c.holder.decision_id = uuid4()
        c.holder.match_state = "resolved_decision"

    result = settle(deal)
    assert result.status == "RECONCILED"
    assert [r.shares for r in result.rows[:2]] == [1950000, 650000]
