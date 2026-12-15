"""Coordinates come from the unmodified accepted Word projection."""

import re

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
    if row is not rows[0] and len(cells) == len(headers):
        result["ordinary"] = (
            len(rows) == 2 and all(len(list(c.iter(W + "p"))) == 1 for c in headers + cells)
            and not any(view(x)[0] for x in row.iter(W + "p"))
        )
    return result


def schedule_roles(labels):
    """Recognize a plain conversion-and-cash schedule, never a tranche election."""
    labels = [" ".join(label.lower().split()) for label in labels]
    if len(labels) != 6 or any(re.search(r"tranche|\[|non.sign", s) for s in labels):
        return {}
    roles = {}
    for n, label in enumerate(labels):
        if re.fullmatch(r"name(?: and address)? of (?:purchaser|investor)", label):
            roles[n] = "lead"
        elif re.fullmatch(r"(?:total )?cash purchase price \(\$\)", label):
            roles[n] = "lead_cash"
    if sorted(roles.values()) != ["lead", "lead_cash"]:
        return {}
    if "total shares" not in labels or not any("convertible" in s for s in labels):
        return {}
    return roles


def structure(data, target):
    root = parse(unpack(data)[DOC])
    for c, (anchor, p, text) in zip(
        target.clauses, anchors(root, target.document.id), strict=True
    ):
        if c.anchor != anchor or c.accepted_text != text:
            raise ValueError("Word snapshot changed")
        protected = [[s.start, s.end] for s in view(p)[1] if s.protected]
        yield dict(section=anchor.section_path, cell=cell_info(p), protected=protected)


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
