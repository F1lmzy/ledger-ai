"""Recognize one Exhibit A purchaser grid, never a tranche alternative."""

import re
from dataclasses import dataclass
from uuid import UUID

from backend.core.word.anchors import anchors, view
from backend.core.word.package import DOC, REVISIONS, W, parse, unpack

HEADERS = {
    "name of purchaser": "holder",
    "name and address of purchaser": "holder",
    "name of investor": "holder",
    "name and address of investor": "holder",
    "convertible shares": "conversion",
    "convertible principal": "principal",
    "shares for cash": "purchased",
    "invested in convertible securities ($)": "principal",
    "convertible security shares": "conversion",
    "total cash purchase price ($)": "cash",
    "cash purchase price ($)": "cash",
    "shares purchased by cash": "purchased",
    "total shares": "total",
    "notes": "notes",
}
REQUIRED = set(HEADERS.values()) - {"notes"}
UNSAFE = REVISIONS | {W + tag for tag in (
    "gridSpan", "hMerge", "vMerge", "gridBefore", "gridAfter", "sdt",
    "cellIns", "cellDel", "cellMerge", "tcPrChange", "trPrChange", "tblPrChange",
)}


@dataclass
class Grid:
    table: object
    roles: list[str]
    blanks: list[dict[str, UUID]]
    needs_address: bool


def _exhibit(table):
    schedule_title = False
    for sibling in table.itersiblings(preceding=True):
        if sibling.tag != W + "p":
            break
        title = " ".join(view(sibling)[0].lower().split())
        if not title:
            continue
        if title == "schedule of purchasers":
            schedule_title = True
            continue
        if schedule_title and not title.startswith("exhibit"):
            return True
        return re.fullmatch(r"exhibit a(?:\s*[—:–-]?\s*schedule of purchasers)?", title)
    return schedule_title


def _roles(row):
    labels = [" ".join(view(p)[0].casefold().split()) for p in row.iter(W + "p")]
    roles = [HEADERS.get(label) for label in labels]
    if None in roles or len(set(roles)) != len(roles) or not REQUIRED <= set(roles):
        return None
    return roles, any("address" in s for s in labels)


def _blank(cell):
    paras = cell.findall(W + "p")
    if len(paras) != 1 or len(cell) != 1 + len(cell.findall(W + "tcPr")):
        return False
    p = paras[0]
    if view(p)[0] or any(child.tag not in {W + "pPr", W + "r"} for child in p):
        return False
    return all(n.tag in {W + "rPr", W + "t"} for run in p.findall(W + "r") for n in run)


def locate_grid(data, target):
    root = parse(unpack(data)[DOC])
    ids = {}
    for (a, p, text), c in zip(anchors(root, target.document.id), target.clauses, strict=True):
        if c.anchor != a or c.accepted_text != text:
            raise ValueError("Word snapshot changed")
        ids[p] = a.id

    return find_grid(root, ids)


def find_grid(root, ids):
    candidates = []
    for table in root.find(W + "body").findall(W + "tbl"):
        header = table.find(W + "tr")
        if header is not None and _exhibit(table) and (match := _roles(header)):
            candidates.append((table, *match))
    if len(candidates) != 1:
        raise ValueError("Identify one unambiguous Exhibit A purchaser table.")
    table, roles, address = candidates[0]
    if any(n.tag in UNSAFE for n in table.iter()) or table.find(".//" + W + "tbl") is not None:
        raise ValueError("Review merged, nested or protected Exhibit A cells.")

    blanks = []
    for i, row in enumerate(table.findall(W + "tr")):
        cells = row.findall(W + "tc")
        if len(cells) != len(roles):
            raise ValueError("Review irregular Exhibit A row widths.")
        if not i:
            continue
        targets = {r: c for r, c in zip(roles, cells) if r in REQUIRED}
        if not all(_blank(cell) for cell in targets.values()):
            raise ValueError(f"Reconcile existing Exhibit A row {i + 1} before allocating.")
        blanks.append({r: ids[c.find(W + "p")] for r, c in targets.items()})
    return Grid(table, roles, blanks, address)
