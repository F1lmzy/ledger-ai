"""Conservative single-party cash binding. A matching scalar alone is insufficient."""

import re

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
