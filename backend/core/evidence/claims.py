"""Conservative scalar entailment. This is not a legal interpretation engine."""

import re
from datetime import datetime
from decimal import Decimal

SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
NUM = {word: i for i, word in enumerate(SMALL)}
NUM.update(
    {
        w: i * 10
        for i, w in enumerate(
            "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2
        )
    }
)
SCALE = {"thousand": 1000, "million": 10**6, "billion": 10**9}
WORDS = "|".join([*NUM, "hundred", *SCALE])
AMOUNT = re.compile(
    rf"(?<![\w.,])(?P<currency>[$€£]|usd\b|eur\b|gbp\b)?\s*"
    rf"(?P<num>\d+(?:,\d{{3}})*(?:\.\d+)?(?:\s+(?:million|billion|thousand))?"
    rf"|(?:{WORDS})(?:[ -]+(?:and[ -]+)?(?:{WORDS}))*)"
    r"(?!\w)(?:[ -]*(?P<unit>%|per cent\b|percent\b|shares?\b|(?:business )?(?:days?|months?|years?)\b|dollars?\b))?",
    re.I,
)
DATE = re.compile(
    r"\b(?:[A-Za-z]{3,9} \d{1,2},? \d{4}|\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{4})\b"
)
SPACES = re.compile(r"\s+")


def clean(s):
    return SPACES.sub(" ", str(s)).strip().casefold()


def number(raw):
    words = raw.replace(",", "").replace("-", " ").split()
    total = part = Decimal(0)
    for w in words:
        if w in SCALE:
            total += part * SCALE[w]
            part = Decimal(0)
        elif w == "hundred":
            part *= 100
        elif w != "and":
            part += NUM[w] if w in NUM else Decimal(w)
    return total + part


def scalar(m):
    unit = (m["unit"] or "").rstrip("s")
    unit = {"percent": "%", "per cent": "%", "dollar": "$"}.get(unit, unit)
    cur = m["currency"]
    if cur:
        unit = {"usd": "$", "gbp": "£", "eur": "€"}.get(cur, cur)
    return number(m["num"]), unit


def parse_date(s):
    for fmt in ("%B %d %Y", "%b %d %Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s.replace(",", ""), fmt).date()
        except ValueError:
            pass


def role_ok(context, quote):
    # A matching number does not establish the legal purpose of a slot.
    roles = (
        (r"post.money|valuation", r"valuation|post.money"),
        (r"investment amount|lead investment", r"investment|lead investor"),
        (r"option pool", r"option pool"),
        (
            r"additional closings?|closing window",
            r"additional closings?|closing window|investor.s closing",
        ),
        (r"par value", r"par value"),
        (r"price per share|purchase price", r"price per share|purchase price"),
        (r"fee cap|not to exceed", r"fee cap|not to exceed|capped at"),
    )
    for slot, source in roles:
        if re.search(slot, context):
            return bool(re.search(source, quote))
    return True


def board_count(text):
    roles = re.findall(
        r"\bone (?:(?:preferred|mutual|independent|common) )?director\b", clean(text)
    )
    return (
        len(roles)
        if len(roles) >= 2
        and len(roles) == len(re.findall(r"\bdirector\b", clean(text)))
        else None
    )


def supports(value, evidence, context="", before="", after=""):
    """Evidence pairs are (exact verified quote, original span). No fuzzy names."""
    v = clean(value)
    if not v:
        return False
    context, before, after = map(clean, (context, before, after))
    if re.search(r"(?:made|effective) as of\s*$", before) and not DATE.fullmatch(v):
        return False
    for quote, source in evidence:
        q, raw = clean(quote), clean(source)
        start = raw.find(q)
        vicinity = raw[max(0, start - 65) : start + len(q) + 35]
        if re.search(r"\b(?:not|never|rejected|superseded)\s+(?:be\s+)?$", raw[:start]):
            continue
        if "board" in context and v.isdigit() and board_count(q) == int(v):
            return True
        if DATE.fullmatch(v):
            date = parse_date(v)
            if not date or not any(parse_date(d) == date for d in DATE.findall(q)):
                continue
            if re.search(r"as of|execut|agreement|effective|date", context):
                if not re.search(
                    r"(?:agreement|execution|effective) date|agreement (?:is )?(?:dated|made|executed)",
                    vicinity,
                ):
                    continue
                if "term sheet" in raw and not re.search(
                    r"purchase agreement|spa\b", vicinity
                ):
                    continue
            return True
        if (
            before.endswith("series")
            or re.search(r"series\s*\[", context)
            and len(v) <= 3
        ):
            if re.search(r"\bseries\s+" + re.escape(v) + r"(?![\w-])", q):
                return True
            continue
        claim = AMOUNT.fullmatch(v)
        if claim:
            num, unit = scalar(claim)
            if not unit and before.endswith(("$", "€", "£")):
                unit = before[-1]
            if not unit and (
                suffix := re.match(r"(%|days?|years?|months?|shares?)\b|%", after)
            ):
                unit = suffix[0].rstrip("s")
            if not role_ok(context if unit != "share" else "shares", vicinity):
                continue
            for m in AMOUNT.finditer(q):
                n, u = scalar(m)
                tail = raw[start + m.end() :]
                if m.end() == len(q) and re.match(
                    r"\s*(?:million|billion|thousand|%|percent)", tail
                ):
                    continue
                if n == num and (
                    unit == u
                    or (not u and unit == "share" and q == raw)
                    or (not unit and u == "share" and "share" in context)
                ):
                    return True
            continue
        # Copy a contiguous phrase only, never splice partial names or new prose.
        if not re.search(r"(?<!\w)" + re.escape(v) + r"(?![\w-])", q):
            continue
        if "lead purchaser" in context or "lead investor" in context:
            if not re.search(r"lead (?:investor|purchaser)", vicinity):
                continue
        if "company name" in context and not re.search(r"company|issuer", q):
            continue
        if v in {"inc", "llc", "corp", "ltd"}:
            continue
        return True
    return False
