"""Bind gold to the input first. Check every gap between permitted replacements."""

import re
from collections import defaultdict
from dataclasses import dataclass

from .schema import Evidence


@dataclass
class Reading:
    value: str = ""
    notes: tuple[str, ...] = ()
    error: str = ""
    links: tuple[Evidence, ...] = ()


def locate(slot, paragraphs):
    for i, p in enumerate(paragraphs):
        if not slot.original:
            if slot.row_header and slot.row_header not in p.headers:
                continue
            if p.below == slot.anchor and not p.accepted:
                yield i, 0, 0
        elif slot.anchor in p.accepted:
            for m in re.finditer(re.escape(slot.after + slot.original), p.accepted):
                yield i, m.end() - len(slot.original), m.end()


def bind(case, original, readings):
    ranges = defaultdict(dict)
    for d in case.decisions:
        for slot in d.slots:
            hits = list(locate(slot, original))
            if len(hits) != 1:
                readings[slot] = Reading(error="ambiguous" if hits else "missing_anchor")
                continue
            i, start, end = hits[0]
            if (start, end) in ranges[i]:
                raise ValueError("duplicate physical slot")
            ranges[i][start, end] = slot

    for i, p in enumerate(original):
        for blank in case.other_blanks:
            for hit in re.finditer(re.escape(blank), p.accepted):
                ranges[i].setdefault(hit.span(), None)
        if not p.accepted and p.below in case.other_columns:
            ranges[i].setdefault((0, 0), None)
    return ranges


def align(before, after, ranges, readings):
    cursor, pattern, slots = 0, [], []
    for (start, end), slot in sorted(ranges.items()):
        if start < cursor:
            raise ValueError("overlapping gold ranges")
        pattern.extend([re.escape(before[cursor:start]), "(.*?)"])
        slots.append(slot)
        cursor = end
    pattern.append(re.escape(before[cursor:]))
    expression = "".join(pattern)
    match = re.fullmatch(expression, after.accepted, re.S)
    # Delimiters can recur in inserted text. Do not guess between possible splits.
    last = match
    if match and len(slots) > 1:
        last = re.fullmatch(expression.replace("(.*?)", "(.*)"), after.accepted, re.S)

    for group, slot in enumerate(slots, 1):
        if slot is None:
            continue
        if match is None:
            readings[slot] = Reading(error="context_changed")
            continue
        a, b = match.span(group)
        if last.span(group) != (a, b):
            readings[slot] = Reading(error="ambiguous_range")
            continue
        if match[group] == slot.original:
            notes = tuple(s for lo, hi, s in after.notes if lo <= a and hi >= b)
        else:
            # A broad open-item comment must not supply evidence for a nearby edit.
            notes = tuple(s for lo, hi, s in after.notes if (lo, hi) == (a, b))
        readings[slot] = Reading(match[group], notes)
    return match is not None


def observe(case, original, output):
    readings, changes = {}, []
    ranges = bind(case, original, readings)
    if len(original) != len(output):
        return {s: Reading(error="structure") for d in case.decisions for s in d.slots}, ["structure"]

    for i, (before, after) in enumerate(zip(original, output)):
        if before.rejected != after.rejected or before.accepted != after.before_agent:
            changes.append(f"reject:p{i+1}")
        if before.prior != after.prior:
            changes.append(f"prior:p{i+1}")
        if not align(before.accepted, after, ranges[i], readings):
            changes.append(f"outside:p{i+1}")
        for passage in case.forbidden:
            if before.accepted.count(passage) != after.accepted.count(passage):
                changes.append(f"protected:p{i+1}")
    return readings, changes
