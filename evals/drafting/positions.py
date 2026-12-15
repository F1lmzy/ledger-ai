"""Independent comparison of the original schedule with consent and SAFE."""

import re

from .schema import Decision, Evidence

CAP = "Helioform Technologies - Cap Table (May 13, 2026).xlsx"
BOARD = "Board Consent - May 13, 2026 (Option Grants).pdf"
SAFE = "SAFE - Foxglove Ventures, LLC.pdf"


def cell(address, amount):
    return Evidence(file=CAP, location="Summary!" + address, quote=str(amount))


def disputes(sheet, board, safe):
    for holder, address, file, page, pattern in [
        ("Mei Chen", "C9", BOARD, "p4", r"Mei Chen ([\d,]+)"),
        ("Sam Ruiz", "C8", BOARD, "p4", r"Sam Ruiz ([\d,]+)"),
        ("Foxglove Ventures, LLC", "G13", SAFE, "p1",
         r"payment by Foxglove Ventures, LLC .*? of \$([\d,]+)"),
    ]:
        text = safe if file == SAFE else board
        match, = list(re.finditer(pattern, text))
        scheduled = sheet[address].value
        instrument = int(match[1].replace(",", ""))
        if sheet["A" + address[1:]].value != holder:
            raise ValueError(f"Unexpected holder at {address}")
        if instrument != scheduled:
            yield Decision(
                key=("safe." if file == SAFE else "grant.") + holder,
                action="flag_conflict", material=True, subject=holder,
                disputed=[str(scheduled), str(instrument)],
                requires=[cell(address, scheduled),
                          Evidence(file=file, location=page, quote=match[0])],
            )
