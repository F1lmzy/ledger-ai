"""Reconcile intervals before the compiler sees a single operation."""

from itertools import combinations, groupby

from backend.core.word.anchors import cascade
from backend.core.word.batch import EmptyCell

from .processor import review


def bounds(item):
    q, _, row = item
    start = row["offset"]
    return start, start + max(1, len(q.expected_substring))


def conflict_set(group):
    conflicts = set()
    for a, b in combinations(group, 2):
        left, right = bounds(a)
        start, end = bounds(b)
        if left < end and start < right:
            conflicts.update((id(a), id(b)))
    return conflicts


def reconcile(plan):
    notes = [x for x in plan.pending if x[2] is None]
    edits = [x for x in plan.pending if x[2] is not None]
    plan.pending = notes
    group_key = lambda x: (x[2]["paragraph"], str(x[0].anchor_id))
    sort_key = lambda x: (x[2]["paragraph"], str(x[0].anchor_id), x[2]["offset"])
    for _, items in groupby(sorted(edits, key=sort_key), group_key):
        unique = {}
        for item in items:
            q, _, row = item
            signature = (*bounds(item), q.replacement_text)
            if signature in unique:
                row["disposition"] = "DUPLICATE"
            else:
                unique[signature] = item
        conflicts = conflict_set(unique.values())
        for item in unique.values():
            q, _, row = item
            if id(item) not in conflicts:
                plan.pending.append(item)
            elif isinstance(q, EmptyCell):
                row["disposition"] = "CONFLICT_REQUIRES_COUNSEL"
                plan.rejected.append(dict(anchor=str(q.anchor_id), code="OVERLAP"))
            else:
                review(plan, row, "OVERLAP")


def impacts(target, clause, left, right):
    rows = [(c.anchor, None, c.accepted_text) for c in target.clauses]
    return cascade(rows, clause.anchor, clause.accepted_text, (left, right))
