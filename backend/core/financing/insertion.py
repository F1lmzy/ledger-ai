"""Separate structural proposal: review one tracked blank row before filling."""

from copy import deepcopy
from datetime import UTC, datetime

from lxml import etree as ET

from backend.core.word.oracle import accept_all, signature, verify_roundtrip
from backend.core.word.package import COMMENTS, DOC, W, next_id, pack, parse, unpack

from .layout import locate_grid
from .schedule import Candidate, Schedule
from .settlement import settle


def _verify(original, candidate, rid, expected):
    report = verify_roundtrip(original, candidate, expected_text=expected)
    if not report.passed:
        raise ValueError(f"Word projection failure: {report.mismatches}")
    root = parse(unpack(candidate)[DOC])
    marks = root.findall(f'.//{W}trPr/{W}ins[@{W}id="{rid}"]')
    if len(marks) != 1:
        raise ValueError("Ambiguous row insertion marker.")
    props = marks[0].getparent()
    added = props.getparent()
    added.remove(props)
    if signature(added) != signature(added.getprevious()):
        raise ValueError("Accepted row does not match the blank template.")
    added.getparent().remove(added)
    if signature(root) != signature(parse(unpack(original)[DOC])):
        raise ValueError("Rejecting the inserted row changes the original structure.")


def _insert(data, grid):
    table = grid.table
    rows = table.findall(W + "tr")
    blank = rows[-1]
    # Never clone field codes, IDs, merge state, bookmarks, notes or formatting
    # revisions. More complex tables require a human to extend the grid.
    allowed = {W + name for name in ("tr", "tc", "tcPr", "tcW", "p")}
    if not grid.blanks or table[-1] is not blank or any(
        node.tag not in allowed or (node.attrib and node.tag != W + "tcW")
        for node in blank.iter()
    ):
        raise ValueError("Need a plain trailing blank row without fields or IDs.")
    if any(n.tag in {W + "fldSimple", W + "fldChar", W + "instrText"} for n in table.iter()):
        raise ValueError("Review table formulas before adding a row.")

    parts = unpack(data)
    root = table.getroottree().getroot()
    comments = [parse(parts[COMMENTS])] if COMMENTS in parts else []
    rid = str(next_id(root, *comments))
    added = deepcopy(blank)
    props = ET.Element(W + "trPr")
    ET.SubElement(props, W + "ins", {
        W + "id": rid, W + "author": "ledger-ai",
        W + "date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    added.insert(0, props)
    table.append(added)
    candidate = pack(data, {DOC: root})
    texts = accept_all(data).split("\n")
    offset = list(root.iter(W + "p")).index(added.find(".//" + W + "p"))
    texts[offset:offset] = [""] * len(grid.roles)
    _verify(data, candidate, rid, "\n".join(texts))
    return candidate


def propose_row(data, target, deal):
    proposal = Schedule(
        document_id=target.document.id, base_version_id=target.document.head_version_id,
        settlement=settle(deal),
    )
    task = "Extend Exhibit A manually"
    try:
        if proposal.settlement.status != "RECONCILED":
            raise ValueError("Resolve allocation blockers first.")
        grid = locate_grid(data, target)
        missing = proposal.settlement.rows[len(grid.blanks):]
        if not missing:
            return Candidate(proposal)
        task += " for " + ", ".join(r.allocation.allocation_id for r in missing)
        if len(missing) != 1:
            raise ValueError(f"Add {len(missing)} blank purchaser rows.")
        redline = _insert(data, grid)
    except ValueError as exc:
        proposal.tasks.append(f"{task}: {exc}")
        return Candidate(proposal)
    proposal.tasks.append("Review the blank row and re-index the accepted template before filling.")
    return Candidate(proposal, redline)
