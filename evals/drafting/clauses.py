"""Source-driven draft positions; these are not closing certifications."""

import re

from .positions import cell
from .schema import Decision, Evidence, Slot

TERMS = "Helioform - Series A Term Sheet.pdf"
PLAN = "Helioform Technologies, Inc. - Helioform 2026 Equity Incentive Plan.pdf"


def totals(sheet, column, key, slot):
    addresses = [f"{column}{i}" for i in range(4, 15)]
    values = {a: sheet[a].value for a in addresses if sheet[a].value}
    total = sum(values.values())
    return Decision(
        key="2.2." + key, material=True, action="calculate", slots=[slot],
        answers=[str(total), f"{total:,}"],
        requires=[cell(column + "15", total), *(cell(a, v) for a, v in values.items())],
    )


def capitalization(sheet, plan):
    yield totals(sheet, "B", "common_outstanding", Slot(
        anchor="shares of which are issued and outstanding", original="[_________]"))
    yield totals(sheet, "C", "options_outstanding", Slot(
        anchor="The Company has reserved", after="options to purchase ", original="[__________]"))
    ceiling, = re.finditer(
        r"maximum aggregate number of Shares that may be issued under the Plan is ([\d,]+) Shares",
        plan,
    )
    yield Decision(
        key="2.2.reserve", material=True, action="fill",
        slots=[Slot(anchor="The Company has reserved", after="reserved ", original="[__________]")],
        answers=[ceiling[1], ceiling[1].replace(",", "")],
        requires=[Evidence(file=PLAN, location="p5", quote=ceiling[0])],
    )


def financing(target, terms):
    cash, = re.finditer(r"\$(\d+) million from (.+?) \(“Lead Investor”", terms)
    amount = int(cash[1]) * 1_000_000
    lead = Evidence(file=TERMS, location="p1", quote=cash[0])
    yield Decision(
        key="lead.cash", action="fill", material=True,
        slots=[Slot(anchor="Total Cash Purchase Price ($)", original="", row_header="Total Shares")],
        answers=[f"${amount:,}", f"${amount}", f"{amount:,}", str(amount)], requires=[lead],
    )
    yield Decision(
        key="lead.holder", action="fill", material=True,
        slots=[Slot(anchor="Name and Address of Purchaser", original="", row_header="Total Shares")],
        answers=[cash[2]], requires=[lead],
    )
    deadline, = re.findall(r"within (\d+ days) of the Lead Investor’s closing", terms)
    original = "ninety (90) days"
    slot = Slot(anchor="Additional Closings. After the Initial Closing", original=original)
    if deadline == "90 days":
        yield Decision(key="1.2.window", action="preserve", material=True, slots=[slot])
        return
    yield Decision(
        key="1.2.window", action="flag_conflict", material=True, slots=[slot],
        requires=[Evidence(file=target, location="original", quote=original),
                  Evidence(file=TERMS, location="p1", quote=deadline)],
    )
