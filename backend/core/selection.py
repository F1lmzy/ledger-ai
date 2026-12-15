"""Validate one accepted set against the unmodified target and evidence snapshot."""

from collections import defaultdict

from backend.core.financing.graph import pricing_edges
from backend.core.word.anchors import cascade


def group(key):
    edges = pricing_edges({"safe:instrument", "lead_cash"})
    if key in edges or key.startswith(("safe:", "cash:", "cap:", "position:", "safe_", "cash_")):
        return "financing"
    if key in {"exhibit_a", "new_plan_reserve"}:
        return "financing"
    return key


def selected(ps, events):
    actions = {event["item"]: event["action"] for event in events}
    accepted = {key for key, action in actions.items() if action == "accept"}
    items = [i for i in ps.items if str(i.item_id) in accepted]
    if not items or len(items) != len(accepted):
        raise ValueError("Missing or ambiguous accepted operations.")
    if any(group(i.fact_key) == "financing" for i in items):
        missing = [
            i.fact_key for i in ps.items
            if group(i.fact_key) == "financing" and str(i.item_id) not in accepted
        ]
        if missing or "exhibit_a" in ps.impact.affected_facts:
            raise ValueError("Review financing together, including Exhibit A: " + ", ".join(missing))
    return items


def validate_base(target, ps, items):
    doc = target.document
    if doc.id != ps.document_id or doc.head_version_id != ps.base_version_id:
        raise ValueError("Target changed.")
    rows = [(c.anchor, None, c.accepted_text) for c in target.clauses]
    clauses = {c.anchor.id: c for c in target.clauses}
    spans = defaultdict(list)
    for item in items:
        clause = clauses.get(item.anchor_id)
        if not clause or item.document_id != doc.id or item.version_id != ps.base_version_id:
            raise ValueError("Missing target anchor or wrong base.")
        if clause.has_prior_revisions or item.status != "ready":
            raise ValueError("Blocked or protected change; use branch review.")
        if item.text_sha256 != clause.anchor.text_sha256 or len(item.ranges) != 1:
            raise ValueError("Rebuild this proposal against the current paragraph.")
        change = item.ranges[0]
        text = clause.accepted_text
        left, right = change.start, change.end
        if not 0 <= left < right <= len(text) or text[left:right] != change.old_text:
            raise ValueError("Original text no longer matches.")
        if cascade(rows, clause.anchor, text, (left, right)):
            raise ValueError("Review dependent definitions and references together.")
        spans[item.anchor_id].append((left, right, change.proposed_text))

    projected = []
    for anchor, _, text in rows:
        boundary = len(text)
        for start, end, replacement in sorted(spans[anchor.id], reverse=True):
            if end > boundary:
                raise ValueError("Overlapping changes in paragraph " + anchor.para_id)
            text = text[:start] + replacement + text[end:]
            boundary = start
        projected.append(text)
    return "\n".join(projected)
