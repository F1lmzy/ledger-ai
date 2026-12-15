"""Read Word directly. No planner anchors, intended text or edit reports."""

from dataclasses import dataclass
from io import BytesIO
from zipfile import ZipFile

from lxml import etree as xml

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
AGENT = "ledger-ai"
REVISIONS = {W + "ins", W + "del"}


@dataclass
class Paragraph:
    accepted: str
    rejected: str
    before_agent: str
    prior: list[bytes]
    notes: list[tuple[int, int, str]]  # accepted coordinates
    below: str | None
    headers: tuple[str, ...]


def runs(p):
    for node in p.iter():
        if node.tag in (W + "t", W + "delText"):
            yield node, node.text or ""
        elif node.tag in (W + "tab", W + "br"):
            yield node, "\t" if node.tag == W + "tab" else "\n"
        elif node.tag in (W + "commentRangeStart", W + "commentRangeEnd"):
            yield node, ""


def header_row(p):
    cell = p.getparent()
    if cell is None or cell.tag != W + "tc":
        return None, ()
    row = cell.getparent()
    prev = row.getprevious()
    if prev is None or prev.tag != W + "tr":
        return None, ()
    i = row.findall(W + "tc").index(cell)
    headers = tuple("".join(t.text or "" for t in c.iter(W + "t"))
                    for c in prev.findall(W + "tc"))
    return (headers[i] if i < len(headers) else None), headers


def project(p, comments):
    accepted = rejected = baseline = ""
    starts, notes = {}, []
    for node, value in runs(p):
        cid = node.get(W + "id")
        if node.tag == W + "commentRangeStart":
            starts[cid] = len(accepted)
        elif node.tag == W + "commentRangeEnd" and cid in starts and cid in comments:
            notes.append((starts[cid], len(accepted), comments[cid]))

        changes = [n for n in node.iterancestors() if n.tag in REVISIONS]
        if not any(n.tag == W + "del" for n in changes):
            accepted += value
        if not any(n.tag == W + "ins" for n in changes):
            rejected += value
        if all((n.tag == W + "del") == (n.get(W + "author") == AGENT) for n in changes):
            baseline += value

    prior = [xml.tostring(n, method="c14n", exclusive=True)
             for n in p.iter() if n.tag in REVISIONS and n.get(W + "author") != AGENT]
    return Paragraph(accepted, rejected, baseline, prior, notes, *header_row(p))


def read_word(data):
    comments = {}
    with ZipFile(BytesIO(data)) as doc:
        if "word/comments.xml" in doc.namelist():
            for note in xml.fromstring(doc.read("word/comments.xml")):
                if note.get(W + "author") == AGENT:
                    comments[note.get(W + "id")] = "\n".join(
                        "".join(value for _, value in runs(p)) for p in note.iter(W + "p")
                    )
        root = xml.fromstring(doc.read("word/document.xml"))
    return [project(p, comments) for p in root.iter(W + "p")]
