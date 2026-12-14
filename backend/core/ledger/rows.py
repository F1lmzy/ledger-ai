"""Compare individual positions, never aggregate totals."""

import re
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from uuid import UUID


@dataclass(frozen=True)
class Position:
    holder_name: str
    security_type: str
    amount: Decimal
    span_id: UUID


def normalize(name):
    return " ".join(re.findall(r"\w+", name.casefold()))


def alias(name, candidates):
    name = normalize(name)
    if name in candidates:
        return name
    scores = sorted(
        (SequenceMatcher(None, name, other).ratio(), other) for other in candidates
    )
    if not scores or scores[-1][0] < 0.85:
        return name
    if len(scores) > 1 and scores[-1][0] - scores[-2][0] < 0.05:
        return name
    return scores[-1][1]


def reconcile_rows(schedule, records):
    """Yield unmatched pairs, including one-sided and duplicate rows."""
    names = {normalize(p.holder_name) for p in schedule}
    remaining = {}
    for p in records:
        key = alias(p.holder_name, names), normalize(p.security_type)
        remaining.setdefault(key, []).append(p)
    unmatched = []
    for p in schedule:
        key = normalize(p.holder_name), normalize(p.security_type)
        choices = remaining.get(key, [])
        match = next((r for r in choices if r.amount == p.amount), None)
        if match:
            choices.remove(match)
        else:
            unmatched.append((p, choices))
    for p, choices in unmatched:
        yield p, choices.pop(0) if choices else None
    for choices in remaining.values():
        for record in choices:
            yield None, record
