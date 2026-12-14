"""Evidence extraction for preferred financings. All observations retain original quotes."""

import re
from collections import defaultdict
from decimal import Decimal

from backend.core.evidence.claims import number

from . import Claim


def money(s):
    return str(number(s.lower().strip("$")))


TERMS = {
    "company": r"Company:\s*(.+?),\s+a(?:n)?\s+[\w ]+corporation",
    "jurisdiction": r"Company:\s*.+?,\s+an?\s+([\w ]+?) corporation",
    "security": r"Securities:\s*(Series [\w-]+ Preferred Stock)",
    "series": r"Securities:\s*Series ([\w-]+) Preferred Stock",
    "lead": r"\$[\d,.]+(?: million)? from (.+?)\s*\([“\"]Lead Investor",
    "lead_cash": r"(\$[\d,.]+(?: million)?) from .+?\s*\([“\"]Lead Investor",
    "additional_limit": r"Up to (\$[\d,.]+(?: million)?) from other investors",
    "post_money": r"(\$[\d,.]+(?: million)?) post-money valuation",
    "pool_percent": r"available option pool equal to ([\d.]+%) of the post-Closing fully-diluted capitalization",
    "conversion": r"(will convert, on a pre-money basis,.+?shadow series of Series [\w-]+ with a 1x liquidation preference)",
    "employee_frequency": r"Employees:\s*\d+-year (monthly) vesting with \d+-year cliff",
    "major_investor_threshold": r"Investors who purchase at least (\$[\d,.]+(?: million)?) in Series",
    "fees": r"(Company pays .+?reasonable legal fees\.)",
    "founder_vesting": r"Founders:\s*(.+?initial closing\.)",
    "observer": r"(The Lead Investor shall have the right to designate a Board observer[^.]*\.)",
    "no_shop": r"For (\d+ days), the Company will not solicit",
    "board": r"(One Preferred Director.+?not be affiliated with the Company or any Investor\.)",
}
CHARTER = {
    "authorized_common_current": r"([\d,]+) shares of capital stock all of which shall be designated .Common Stock.",
    "common_par": r"Common Stock. and have a par value of \$([\d.]+) per share",
}
PLAN = {
    "plan_name": r"([\w.-]+ \d{4} Equity Incentive) Plan",
    "plan_reserve": r"maximum aggregate number of Shares that may be issued under the Plan is ([\d,]+) Shares",
}


def patterns(span, rules):
    for key, regex in rules.items():
        for m in re.finditer(regex, " ".join(span.text.split()), re.I):
            value = m[1]
            if key == "plan_name":
                value = value.title()
            if value.startswith("$"):
                value = money(value)
            elif re.fullmatch(r"[\d,]+", value):
                value = value.replace(",", "")
            yield Claim(key, value, span.id, quote=m[0])
            if key == "board":
                from backend.core.evidence.claims import board_count

                seats = board_count(value)
                if seats:
                    yield Claim("board_size", str(seats), span.id, (span.id,), m[0])


def extract(item):
    name = item.document.filename
    if item.document.role == "source_xlsx":
        yield from workbook(item.spans)
        return
    sample = name + " " + " ".join(s.text[:200] for s in item.spans[:2])
    if re.search(r"term sheet|summary of terms", sample, re.I):
        rules = TERMS
    elif re.search(r"certificate of incorporation", name, re.I):
        rules = CHARTER
    elif re.search(r"equity incentive plan", name, re.I):
        rules = PLAN
    else:
        rules = {}
    for span in item.spans:
        if span.kind in ("docx_comment", "docx_revision"):
            continue
        yield from patterns(span, rules)
        if "option agreement" in name.lower():
            text = " ".join(span.text.split())
            grant = re.search(
                r"NOTICE OF STOCK OPTION GRANT ([A-Za-z. ’-]+?) \d", text, re.I
            )
            amount = re.search(r"Total Number of Shares:\s*([\d,]+)", text, re.I)
            if grant and amount:
                yield Claim(
                    "grant:" + grant[1],
                    amount[1].replace(",", ""),
                    span.id,
                    quote=amount[0],
                )
        if re.search(r"\bsafe\b", sample, re.I):
            text = " ".join(span.text.split())
            m = re.search(r"payment by (.+?) \(the .Investor.\) of (\$[\d,]+)", text)
            if m:
                yield Claim("safe:" + m[1], money(m[2]), span.id, quote=m[0])
                cap = re.search(r".Post-Money Valuation Cap. is (\$[\d,]+)", text)
                if cap:
                    yield Claim("cap:" + m[1], money(cap[1]), span.id, quote=cap[0])


def workbook(spans):
    sheets = defaultdict(dict)
    for span in spans:
        sheets[span.locator.sheet][span.locator.cell_ref] = span
    for cells in sheets.values():
        headers = {s.text.casefold(): ref for ref, s in cells.items()}
        if not {"holder", "common stock", "options"} <= headers.keys():
            continue
        for title, key in (
            ("common stock", "common_outstanding"),
            ("options", "options_outstanding"),
            ("safe purchase amount", "safe_schedule"),
            ("total", "common_plus_options"),
        ):
            if title not in headers:
                continue
            col = headers[title].rstrip("0123456789")
            for ref, s in cells.items():
                if ref.rstrip("0123456789") != col:
                    continue
                row = ref[len(col) :]
                holder = cells.get(headers["holder"].rstrip("0123456789") + row)
                if not holder:
                    continue
                if (
                    title == "safe purchase amount"
                    and not s.locator.formula
                    and s.text.isdigit()
                ):
                    yield Claim("safe:" + holder.text, s.text, s.id, quote=s.text)
                if holder.text.casefold() in ("total", "totals"):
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
