"""Tabular position extraction from indexed cells and consent schedules."""

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from .rows import Position


def schedule_rows(spans):
    sheets = defaultdict(lambda: defaultdict(dict))
    for span in spans:
        loc = span.locator
        if loc.kind != "xlsx":
            continue
        match = re.fullmatch(r"([A-Z]+)(\d+)", loc.cell_ref)
        if match:
            sheets[loc.sheet][int(match[2])][match[1]] = span
    for rows in sheets.values():
        yield from sheet_positions(rows)


def sheet_positions(rows):
    holder = None
    columns = {}
    for number in sorted(rows):
        cells = rows[number]
        labels = {s.text.strip().casefold(): col for col, s in cells.items()}
        header = next(
            (
                labels[n]
                for n in (
                    "holder",
                    "holder name",
                    "stockholder",
                    "shareholder",
                    "optionee",
                )
                if n in labels
            ),
            None,
        )
        if header:
            holder = header
            columns = {
                col: security
                for security, col in labels.items()
                if security
                in (
                    "common stock",
                    "options",
                    "preferred stock",
                    "safe purchase amount",
                )
            }
            security_col = labels.get("security type")
            amount_col = (
                labels.get("shares")
                or labels.get("amount")
                or labels.get("share count")
            )
            continue
        if holder not in cells or re.fullmatch(
            r"totals?", cells[holder].text.strip(), re.IGNORECASE
        ):
            continue
        amounts = columns.copy()
        if security_col in cells and amount_col:
            amounts[amount_col] = cells[security_col].text
        for col, security in amounts.items():
            if col not in cells:
                continue
            try:
                value = Decimal(re.sub(r"[$, ]", "", cells[col].text))
            except InvalidOperation:
                continue
            if value.is_finite() and value:
                yield Position(cells[holder].text, security, value, cells[col].id)


def consent_rows(spans):
    security = None
    for s in spans:
        for line in s.text.splitlines():
            if re.search(
                r"\b(?:iso shares|option grants|options granted)\b", line, re.IGNORECASE
            ):
                security = "options"
            elif re.search(
                r"\bcommon stock\b.*(?:price|shares)|\bshares of common stock\b|^\s*name\s+shares and price\b",
                line,
                re.IGNORECASE,
            ):
                security = "common stock"
            if not security:
                continue
            match = re.match(
                r"^\s*\|?\s*([\w.'’-]+(?:\s+[\w.'’-]+){1,4}?)\s+\|?\s*([\d,]+)(?=\s|\||$)",
                line,
            )
            if (
                match
                and match[1][0].isupper()
                and not re.search(r"\d", match[1])
                and match[2][0].isdigit()
            ):
                yield Position(
                    match[1], security, Decimal(match[2].replace(",", "")), s.id
                )
