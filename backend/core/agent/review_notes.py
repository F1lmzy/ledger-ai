"""One review thread per paragraph; never combine tracked edits or distinct cells."""
from collections import defaultdict

from backend.core.word.batch import EMPTY_CELL_NOTE
from packages.contracts.tools import FlagOpenItemInput


def flag_unresolved_cells(plan, layout, batches):
    """A silent model must not suppress review of an assigned, empty schedule cell."""
    if not layout:
        return
    handled = {q.anchor_id for q, _, _ in plan.pending}
    assigned = {i for batch in batches for i in batch["indices"]}
    for i in sorted(assigned):
        clause = plan.target.clauses[i]
        cell = layout[i].get("cell")
        if clause.accepted_text or not cell or clause.anchor.id in handled:
            continue
        header = " ".join(cell.get("header", "").split())
        if not header or not cell.get("row") or plan._previously_reviewed(clause):
            continue
        if any(c["author"] == "ledger-ai" for c in clause.comments):
            continue
        note = FlagOpenItemInput(
            anchor_id=clause.anchor.id, expected_substring=EMPTY_CELL_NOTE,
            missing_fact_key=header,
            explanation="Confirm the entry or mark this cell not applicable",
            requested_doc="Approved purchaser or conversion schedule",
        )
        plan.pending.append((note, plan.agent.comment(note), None))


def _combined(plan, text, items):
    first = items[0][0]
    labels, requests, lines, refs = {}, {}, {}, {}
    for note, message, _ in items:
        labels[note.missing_fact_key] = None
        requests[note.requested_doc] = None
        for ref in plan.note_refs.get(id(note), []):
            refs[(ref.span_id, ref.verbatim_quote)] = ref
        # Inventory notes contain source quotations and their own document requests.
        if message.startswith("Agent Open Item · "):
            detail = message.removeprefix("Agent Open Item · ")
        elif message.startswith("Agent Open Item: "):
            label = note.missing_fact_key.replace("_", " ")
            detail = f"{label}: {note.explanation}\nRequest: {note.requested_doc}"
        else:
            detail = message
        lines[detail.strip()] = None

    summary = "\n".join(f"• {line}" for line in lines)
    merged = first.model_copy(update={
        "expected_substring": text or first.expected_substring,
        "missing_fact_key": "; ".join(labels),
        "explanation": summary,
        "requested_doc": "; ".join(requests),
    })
    plan.note_refs[id(merged)] = list(refs.values())
    return merged, "Agent Open Item · Review together\n" + summary, None


def consolidate_notes(plan):
    groups = defaultdict(list)
    other = []
    for item in plan.pending:
        proposal, _, row = item
        if row is None and isinstance(proposal, FlagOpenItemInput):
            groups[proposal.anchor_id].append(item)
        else:
            other.append(item)

    if not any(len(items) > 1 for items in groups.values()):
        return
    texts = {c.anchor.id: c.accepted_text for c in plan.target.clauses}
    notes = [
        items[0] if len(items) == 1 else _combined(plan, texts[anchor], items)
        for anchor, items in groups.items()
    ]
    plan.pending = notes + other
