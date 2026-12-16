"""Evidence extraction for preferred financings. All observations retain original quotes."""

import re
from collections import defaultdict
from decimal import Decimal

from backend.core.evidence.claims import number
from backend.core.rules import PROFILE

from . import Claim


def money(s):
    return str(number(s.lower().strip("$")))


def patterns(span, text, rules):
    for key, regex in rules.items():
        for match in regex.finditer(text):
            value = match[1]
            if not value:
                continue
            if key in PROFILE.normalize_title:
                value = value.title()
            if value.startswith("$"):
                value = money(value)
            elif re.fullmatch(r"[\d,]+", value):
                value = value.replace(",", "")
            yield Claim(key, value, span.id, quote=match[0])
            if count_key := PROFILE.board_counts.get(key):
                from backend.core.evidence.claims import board_count

                seats = board_count(value)
                if seats:
                    yield Claim(count_key, str(seats), span.id, (span.id,), match[0])


def instrument_claims(span, text, rule):
    holder = rule.holder.search(text)
    if not holder or not holder[1]:
        return
    if rule.principal and holder[2]:
        yield Claim(rule.principal + holder[1], money(holder[2]), span.id, quote=holder[0])
    for prefix, regex in rule.amounts.items():
        amount = regex.search(text)
        if amount and amount[1]:
            yield Claim(prefix + holder[1], money(amount[1]), span.id, quote=amount[0])


def extract(item):
    name = item.document.filename
    if item.document.role == "source_xlsx":
        if PROFILE.workbook:
            yield from workbook(item.spans)
        return
    sample = name + " " + " ".join(s.text[:200] for s in item.spans[:2])
    rules = next((r.patterns for r in PROFILE.documents if r.matches(name, sample)), {})
    instruments = [r for r in PROFILE.instruments if r.matches(name, sample)]
    for span in item.spans:
        if span.kind in ("docx_comment", "docx_revision"):
            continue
        text = " ".join(span.text.split())
        yield from patterns(span, text, rules)
        for rule in instruments:
            yield from instrument_claims(span, text, rule)


def workbook(spans):
    sheets = defaultdict(dict)
    for span in spans:
        sheets[span.locator.sheet][span.locator.cell_ref] = span
    for cells in sheets.values():
        headers = {s.text.casefold(): ref for ref, s in cells.items()}
        rule = PROFILE.workbook
        if not rule or not {rule.holder, *rule.required} <= headers.keys():
            continue
        for title, key in rule.columns.items():
            if title not in headers:
                continue
            col = headers[title].rstrip("0123456789")
            for ref, s in cells.items():
                if ref.rstrip("0123456789") != col:
                    continue
                row = ref[len(col) :]
                holder = cells.get(headers[rule.holder].rstrip("0123456789") + row)
                if not holder:
                    continue
                prefix = rule.per_holder.get(title)
                if prefix and not s.locator.formula and s.text.isdigit():
                    yield Claim(prefix + holder.text, s.text, s.id, quote=s.text)
                if holder.text.casefold() in rule.totals:
                    yield from sum_claim(cells, col, s, key)


def sum_claim(cells, col, total, key):
    """Only promote simple independently reconciled totals, not arbitrary cached numbers."""
    m = re.fullmatch(
        rf"=SUM\({col}(\d+):{col}(\d+)\)", total.locator.formula or "", re.I
    )
    if not m or int(m[2]) - int(m[1]) > 10000:
        return
    args = [cells.get(f"{col}{i}") for i in range(int(m[1]), int(m[2]) + 1)]
    inputs = [s for s in args if s and re.fullmatch(r"\d+(?:\.\d+)?", s.text)]
    if not re.fullmatch(r"\d+(?:\.\d+)?", total.text):
        return
    if not inputs or sum(Decimal(s.text) for s in inputs) != Decimal(total.text):
        return
    yield Claim(key, total.text, total.id, tuple(s.id for s in inputs), total.text)
