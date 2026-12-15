"""Coordinates come from the unmodified accepted Word projection."""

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
    return dict(row=rows.index(row), column=col, header=header)


def structure(data, target):
    root = parse(unpack(data)[DOC])
    for c, (anchor, p, text) in zip(
        target.clauses, anchors(root, target.document.id), strict=True
    ):
        if c.anchor != anchor or c.accepted_text != text:
            raise ValueError("Word snapshot changed")
        protected = [[s.start, s.end] for s in view(p)[1] if s.protected]
        yield dict(section=anchor.section_path, cell=cell_info(p), protected=protected)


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
    if row["fact"].startswith("optional"):
        return "optional"
    if row["original"].startswith("["):
        return "slot"
    return "context"
