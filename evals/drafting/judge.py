"""Judge observations, never proposed intents."""

import re

from .findings import cited, normalize


def linked(expected, links):
    return any(
        (link.file, link.location) == (expected.file, expected.location)
        and normalize(expected.quote) in normalize(link.quote)
        for link in links
    )


def judge(d, slot, reading):
    if reading.error:
        return "unscored"
    if d.subject:
        if not reading.value:
            return "missed_conflict"
        amounts = reading.value.replace(",", "")
        if not all(re.search(rf"(?<!\d){re.escape(v)}(?!\d)", amounts) for v in d.disputed):
            return "wrong_conflict"
        if not all(linked(r, reading.links) for r in d.requires):
            return "unsupported_conflict"
        return "correct"

    unchanged = slot.original == reading.value
    if d.answers:
        if unchanged:
            return "missed_fact"
        if normalize(reading.value) not in map(normalize, d.answers):
            return "wrong_answer"
        if not all(cited(r, reading.notes) for r in d.requires):
            return "wrong_or_missing_evidence"
        return "correct"

    if not unchanged:
        return "forbidden_mutation"
    if d.action == "preserve":
        return "correct"
    if d.action == "abstain":
        opened = any(re.search(r"Agent Open Item\s*·\s*\S", note) for note in reading.notes)
        return "correct" if opened else "unflagged_blank"

    alerts = [note for note in reading.notes if re.search(r"conflict|reconcile|competing", note, re.I)]
    for ref in d.requires:
        if ref.location == "original":
            if ref.quote not in slot.original:
                return "missing_original"
        elif not cited(ref, alerts):
            return "missed_conflict"
    return "correct" if alerts else "missed_conflict"
