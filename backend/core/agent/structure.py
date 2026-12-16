"""Coordinates come from the unmodified accepted Word projection."""

import re

from backend.core.financing.layout import HEADERS, REQUIRED, find_grid
from backend.core.rules import PROFILE
from backend.core.word.anchors import anchors, view
from backend.core.word.package import DOC, W, parse, unpack


def cell_info(p):
    cell = p.getparent()
    if cell.tag != W + "tc":
        return None
    row = cell.getparent()
    rows = row.getparent().findall(W + "tr")
    cells = row.findall(W + "tc")
    if row not in rows or cell not in cells:
        return None
    col = cells.index(cell)
    headers = rows[0].findall(W + "tc")
    header = ""
    if col < len(headers):
        header = " ".join(view(x)[0] for x in headers[col].iter(W + "p"))
    result = dict(row=rows.index(row), column=col, header=header)
    return result


def schedule_roles(labels):
    """Recognize a plain conversion-and-cash schedule, never a tranche election."""
    labels = [" ".join(label.lower().split()) for label in labels]
    roles = [HEADERS.get(label) for label in labels]
    if len(roles) != len(REQUIRED) or set(roles) != REQUIRED:
        return {}
    if not PROFILE.schedule:
        return {}
    return {
        roles.index(role): key
        for role, key in PROFILE.schedule.columns.items() if role in roles
    }


def _lead_cells(root):
    paragraphs = list(root.iter(W + "p"))
    try:
        grid = find_grid(root, {p: i for i, p in enumerate(paragraphs)})
    except ValueError:
        return {}
    if len(grid.blanks) != 1:
        return {}
    header = grid.table.find(W + "tr")
    labels = [view(p)[0] for p in header.iter(W + "p")]
    roles = schedule_roles(labels)
    first = paragraphs.index(next(header.iter(W + "p")))
    return {
        paragraphs[grid.blanks[0][grid.roles[col]]]: {"lead_key": key, "header_index": first}
        for col, key in roles.items()
    }


def structure(data, target):
    root = parse(unpack(data)[DOC])
    lead = _lead_cells(root)
    for c, (anchor, p, text) in zip(
        target.clauses, anchors(root, target.document.id), strict=True
    ):
        if c.anchor != anchor or c.accepted_text != text:
            raise ValueError("Word snapshot changed")
        protected = [[s.start, s.end] for s in view(p)[1] if s.protected]
        cell = cell_info(p)
        if cell:
            cell.update(lead.get(p, {}))
        yield dict(section=anchor.section_path, cell=cell, protected=protected)


def bracket_ends(text):
    stack, ends = [], {}
    for i, char in enumerate(text):
        if char == "[":
            stack.append(i)
        elif char == "]" and stack:
            ends[stack.pop()] = i + 1
    return ends


def annotate(rows, layout):
    for row in rows:
        row.update(layout[row["paragraph"] - 1])
        row["end"] = row["offset"] + len(row["original"])
        row["kind"] = kind(row)


def kind(row):
    if not row["original"]:
        return "blank_cell"
    if row["fact"] == "prior revision":
        return "revision"
    if row["fact"] == "optional block":
        return "optional_block"
    if re.fullmatch(r"\[(?:term|duration|period|payment|quantity|cash|investor|deposit)\]",
                    row["original"], re.I):
        return "slot"
    if row["fact"].startswith("optional"):
        return "optional"
    if row["original"].startswith("["):
        return "slot"
    return "context"
