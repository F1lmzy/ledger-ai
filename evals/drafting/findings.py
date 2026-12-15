"""Resolve manuscript citations and holder issues without planner row identifiers."""

import re

from .mapping import Reading
from .schema import Evidence

CONFLICTS = {"ROW_RECONCILIATION_MISMATCH", "CROSS_DOCUMENT_CONFLICT"}


def normalize(text):
    return " ".join(text.casefold().split())


def contains(text, phrase):
    return bool(re.search(rf"(?<!\w){re.escape(normalize(phrase))}(?!\w)", normalize(text)))


def cited(ref, notes):
    # A correct amount in a different role or at another location is not support.
    address = location = re.escape(ref.location)
    if re.fullmatch(r"p\d+", ref.location):
        address = rf"p\. {ref.location[1:]}"
        location = rf"p\.{ref.location[1:]} · [^:\n]+"
    pattern = rf"(?<!\w){re.escape(ref.file)} · {location}(?: =[^“\n]+)?: “(.+?)”(?: \[|$)"
    source_line = rf"^Source: {re.escape(ref.file)} \({address}\) — “(.+)”$"
    # A source excerpt can end just before the closing quote of a defined term.
    required = ref.quote.rstrip('”"') or ref.quote
    for note in notes:
        quotes = re.findall(pattern, note, re.MULTILINE)
        quotes.extend(re.findall(source_line, note, re.MULTILINE))
        for quote in quotes:
            if contains(quote, required):
                return True
    return False


def resolve(link, lookup):
    meta = link["metadata_json"]
    detail = lookup(meta["version_id"], link["span_id"])
    span = detail["span"]
    loc = span["locator"]
    if loc["kind"] == "xlsx":
        address = f"{loc['sheet']}!{loc['cell_ref']}"
    elif loc["kind"] == "pdf":
        address = f"p{loc['page']}"
    else:
        return None
    return Evidence(file=detail["filename"], location=address, quote=span["text"])


def finding(subject, ledger, lookup):
    matches = [
        i for i in ledger["issues"]
        if i["issue_type"] in CONFLICTS and i["severity"] == "BLOCKING"
        and i["state"] == "OPEN" and re.search(rf"(?<!\w){re.escape(subject)}(?!\w)",
                                              i["description"], re.I)
    ]
    if not matches:
        return Reading()
    if len(matches) > 1:
        return Reading(error="ambiguous_issue")
    issue = matches[0]
    links = []
    for link in ledger["evidence_links"]:
        if issue["fact_id"] and link["fact_id"] == issue["fact_id"]:
            if ref := resolve(link, lookup):
                links.append(ref)
    return Reading(issue["description"], links=tuple(links))
