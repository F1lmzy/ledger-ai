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


def binding_for(agent, text, match):
    before = text[:match.start()].strip()
    after = text[match.end():].strip()
    if not re.fullmatch(r"\[[\w -]{0,40}\]", match[0]):
        return
    if result := allocation(agent, text, match):
        return "subscription_units", result
    if re.fullmatch(r"(?i:subscriber|purchaser):", before) and after in ("", "."):
        if party := unique(agent, PARTY):
            return "subscriber", (party[0][0], [party[1]])
    if re.fullmatch(r"(?:in (?:preferred |common )?(?:shares|units))?\.?", after, re.I):
        if payment := cash(agent, before):
            return "subscription_cash", payment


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
