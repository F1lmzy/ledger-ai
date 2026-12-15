"""Conservative single-party cash binding. A matching scalar alone is insufficient."""

import re
from decimal import Decimal

from packages.contracts.tools import CitationRef

NAME = r"[A-Z][\w&'-]*(?: [A-Z][\w&'-]*){0,6}"
MONEY = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
CASH = re.compile(rf"({NAME}) (?i:cash commitment|investment|subscription amount): *\$({MONEY})\.?")
PARTY = re.compile(rf"(?i:subscriber|purchaser): *({NAME})\.?")
PAYOR = re.compile(
    rf"(?:At settlement )?({NAME}) (?i:subscribes for|shall wire|shall pay|will invest) +\$$"
)


def unique(agent, pattern):
    matches = {}
    for span in agent.research.spans.values():
        for line in span.text.splitlines():
            if m := pattern.fullmatch(line.strip()):
                matches[m.groups()] = CitationRef(span_id=span.id, verbatim_quote=m[0])
    if len(matches) == 1:
        return next(iter(matches.items()))


PRICE = re.compile(rf"(?i:unit price|price per unit): *\$({MONEY})\.?(?: No fees deducted\.)?")


def allocation(agent, text, match):
    if not re.fullmatch(r"issue", text[:match.start()].strip(), re.I):
        return
    if not re.fullmatch(r"units to (?:the )?subscriber\.?", text[match.end():].strip(), re.I):
        return
    payment = unique(agent, CASH)
    price = unique(agent, PRICE)
    party = unique(agent, PARTY)
    if not (payment and price and party and payment[0][0] == party[0][0]):
        return
    if len({ref.span_id for _, ref in (payment, price, party)}) != 1:
        return
    amount, cost = (Decimal(x.replace(",", "")) for x in (payment[0][1], price[0][0]))
    if not (0 < amount < 10**16 and 0 < cost < 10**16) or amount % cost:
        return
    return f"{amount / cost:,.0f}", [payment[1], price[1], party[1]]


def payment_slot(agent, text, token, offset):
    if not re.fullmatch(r"\[(?:_*|cash|payment|deposit|amount|investment|price)\]", token, re.I):
        return
    after = text[offset + len(token):].strip()
    if not re.fullmatch(r"(?:in (?:preferred |common )?(?:shares|units))?\.?", after, re.I):
        return
    return cash(agent, text[:offset].strip())


def binding_for(agent, text, match):
    before = text[:match.start()].strip()
    after = text[match.end():].strip()
    if not re.fullmatch(r"\[[\w -]{0,40}\]", match[0]):
        return
    if re.fullmatch(r"\[(?:_*|quantity|count|number|units)\]", match[0], re.I):
        if result := allocation(agent, text, match):
            return "subscription_units", result
    if re.fullmatch(r"(?i:subscriber|purchaser):", before) and after in ("", "."):
        if not re.fullmatch(r"\[(?:_*|party|investor|name|purchaser|subscriber)\]", match[0], re.I):
            return
        if party := unique(agent, PARTY):
            return "subscriber", (party[0][0], [party[1]])
    if payment := payment_slot(agent, text, match[0], match.start()):
        return "subscription_cash", payment


def duration(agent, text, token):
    """Copy a unique, whole labelled period. Never infer a date or election."""
    if text.count(token) != 1 or not re.fullmatch(r"\[(?:term|duration|period|_+)\]", token, re.I):
        return
    before, after = text.split(token)
    if after.strip() not in ("", ".") or not re.fullmatch(
        r"[A-Za-z][A-Za-z -]{1,55}(?:period|term|window):\s*", before, re.I
    ):
        return
    label = before.strip()
    pattern = re.compile(
        re.escape(label) + r" *(\d{1,4} (?:business )?(?:days?|months?|years?))\.?", re.I
    )
    if match := unique(agent, pattern):
        return match[0][0], [match[1]]


def independent_cash(agent, q, ref):
    """A PDF page may contain both an undisputed payment and a disputed window."""
    if not CASH.fullmatch(ref.verbatim_quote) or len(q.citations) != 1:
        return False
    text = agent.scope[q.anchor_id].accepted_text
    if text.count(q.expected_substring) != 1:
        return False
    if cash(agent, text.split(q.expected_substring)[0]) != (q.replacement_text, [ref]):
        return False
    disputed = {i.fact_id for i in agent.ledger.issues if i.fact_id}
    keys = {f.id: f.fact_key for f in agent.ledger.facts}
    links = [link for link in agent.ledger.evidence_links
             if link.span_id == ref.span_id and link.fact_id in disputed]
    return bool(links) and all(
        keys.get(link.fact_id) == "additional_closing_days"
        and re.fullmatch(r"\d+[ -]days?", link.metadata_json.get("quote") or "", re.I)
        for link in links
    )


def cash(agent, before):
    binding = unique(agent, CASH)
    if not binding:
        return
    (name, value), ref = binding
    if m := PAYOR.fullmatch(before.strip()):
        if m[1] == name:
            return value, [ref]
    elif re.fullmatch(r"funds payable by (?:the )?subscriber: *\$", before, re.I):
        party = unique(agent, PARTY)
        if party and party[0] == (name,):
            return value, [ref, party[1]]
