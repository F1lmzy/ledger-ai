import pytest

from backend.workflows.budget import Exhausted, UnknownCost, estimate, price


@pytest.mark.parametrize("field,value", [
    ("attempts", 2), ("tokens", 9999), ("micros", 99999), ("elapsed", 60),
])
def test_reservation_counts_unresolved_usage(field, value):
    totals = dict(attempts=0, tokens=0, micros=0, elapsed=0)
    tokens, cost = estimate("abc", 2, totals)
    assert cost == tokens * 2
    totals[field] = value
    with pytest.raises(Exhausted):
        estimate("abc", 2, totals)


def test_no_implicit_free_remote(monkeypatch):
    monkeypatch.delenv("ADVISORY_REMOTE_MICROS_PER_TOKEN", raising=False)
    with pytest.raises(UnknownCost):
        price("remote")
    assert price("replay") == 0
