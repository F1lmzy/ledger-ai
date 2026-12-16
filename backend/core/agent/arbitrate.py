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


def rebase_plan(plan, current_target):
    """Rebase a drafted plan onto a newer HEAD published by a simultaneous session.

    Non-conflicting edits are remapped onto the new anchors and applied cleanly.
    Identical edits are deduplicated. Conflicting edits on an already-modified
    slot are preserved as structured SIMULTANEOUS_CONFLICT open items without
    overwriting the other session's tracked changes.
    """
    from backend.core.word.engine import locate
    from packages.contracts import tools as t

    if len(current_target.clauses) != len(plan.target.clauses):
        raise ValueError("Document structure changed while drafting; manual re-draft required.")

    old_to_idx = {c.anchor.id: i for i, c in enumerate(plan.target.clauses)}
    rebased = []
    stats = {"rebased": 0, "merged_identical": 0, "conflicts": 0}

    for q, message, row in plan.pending:
        idx = old_to_idx.get(q.anchor_id)
        if idx is None:
            continue
        new_clause = current_target.clauses[idx]
        new_anchor = new_clause.anchor.id

        if row is None:
            new_sub = q.expected_substring
            if new_sub not in new_clause.accepted_text:
                new_sub = new_clause.accepted_text or new_sub
            remapped = q.model_copy(update={"anchor_id": new_anchor, "expected_substring": new_sub})
            if id(q) in getattr(plan, "note_refs", {}):
                plan.note_refs[id(remapped)] = plan.note_refs[id(q)]
            rebased.append((remapped, message, None))
            continue

        if isinstance(q, EmptyCell):
            if not new_clause.accepted_text:
                remapped = EmptyCell(new_anchor, q.replacement_text, q.citations, q.context)
                row["anchor"] = str(new_anchor)
                rebased.append((remapped, message, row))
                stats["rebased"] += 1
            elif new_clause.accepted_text.strip() == q.replacement_text.strip():
                row["disposition"] = "MERGED_IDENTICAL"
                stats["merged_identical"] += 1
            else:
                row["disposition"] = "CONFLICT_REQUIRES_COUNSEL"
                row["anchor"] = str(new_anchor)
                plan.rejected.append(
                    dict(
                        anchor=str(new_anchor),
                        code="SIMULTANEOUS_CONFLICT",
                        proposed=q.replacement_text,
                        existing=new_clause.accepted_text[:120],
                    )
                )
                note = t.FlagOpenItemInput(
                    anchor_id=new_anchor,
                    expected_substring=new_clause.accepted_text,
                    missing_fact_key="simultaneous_conflict",
                    explanation=(
                        f"Simultaneous drafting conflict: another session populated this cell with "
                        f"“{new_clause.accepted_text[:80]}”, while this session proposed “{q.replacement_text}”."
                    ),
                    requested_doc="Counsel election between competing session drafts",
                )
                rebased.append((note, plan.agent.comment(note), None))
                stats["conflicts"] += 1
            continue

        positions = list(locate(new_clause.accepted_text, q))
        if len(positions) == 1:
            remapped = q.model_copy(update={"anchor_id": new_anchor})
            row["anchor"] = str(new_anchor)
            row["offset"] = positions[0]
            rebased.append((remapped, message, row))
            stats["rebased"] += 1
        elif q.replacement_text and q.replacement_text in new_clause.accepted_text:
            row["disposition"] = "MERGED_IDENTICAL"
            stats["merged_identical"] += 1
        else:
            row["disposition"] = "CONFLICT_REQUIRES_COUNSEL"
            row["anchor"] = str(new_anchor)
            plan.rejected.append(
                dict(
                    anchor=str(new_anchor),
                    code="SIMULTANEOUS_CONFLICT",
                    expected=q.expected_substring[:80],
                    proposed=q.replacement_text[:80],
                )
            )
            note = t.FlagOpenItemInput(
                anchor_id=new_anchor,
                expected_substring=new_clause.accepted_text or q.expected_substring,
                missing_fact_key="simultaneous_conflict",
                explanation=(
                    f"Simultaneous drafting conflict: another session already modified {q.expected_substring}. "
                    f"This session proposed “{q.replacement_text}”."
                ),
                requested_doc="Counsel election between competing session drafts",
            )
            rebased.append((note, plan.agent.comment(note), None))
            stats["conflicts"] += 1

    plan.pending = rebased
    plan.target = current_target
    return stats
