"""Application-only evidence references on newly added Word comments."""

import os
from urllib.parse import urlsplit
from uuid import UUID, uuid5

from lxml import etree as ET

from .package import COMMENTS, REL, W, pack, parse, unpack

LINKS = "word/_rels/comments.xml.rels"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
TYPE = R[1:-1] + "/hyperlink"


def token(version, span):
    return uuid5(UUID(str(version)), "evidence:" + str(span))


def origin():
    raw = os.getenv("PUBLIC_URL", "").rstrip("/")
    url = urlsplit(raw)
    local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}
    if not (url.scheme == "https" or local) or not url.hostname:
        return None
    if url.username is not None or url.path or url.query or url.fragment:
        return None
    return raw


def link_comments(before, result, mid, target, items):
    """Match new notes by the batch compiler's paragraph and right-to-left order."""
    base = origin()
    if not base:
        return result
    parts = unpack(result)
    comments = parse(parts[COMMENTS])
    old = unpack(before)
    start = len(parse(old[COMMENTS])) if COMMENTS in old else 0
    rels = parse(parts[LINKS]) if LINKS in parts else ET.Element(
        REL + "Relationships", nsmap={None: REL[1:-1]}
    )
    used = {r.get("Id") for r in rels}
    order = {c.anchor.id: n for n, c in enumerate(target.clauses)}
    expected = sorted(items, key=lambda i: (
        order[i.anchor_id], -i.ranges[0].start if i.ranges else 0,
    ))
    for comment, item in zip(comments[start:], expected, strict=True):
        refs = item.citations
        text = "".join(comment.itertext())
        if not refs or any(ref.filename not in text for ref in refs):
            raise ValueError("Could not bind Word comment to its sources.")
        p = comment.find(W + "p")
        for ordinal, ref in enumerate(refs, 1):
            rid = "ledger" + str(len(rels))
            while rid in used:
                rid += "_"
            used.add(rid)
            key = token(ref.version_id, ref.span_id)
            ET.SubElement(rels, REL + "Relationship", Id=rid, Type=TYPE,
                          TargetMode="External", Target=f"{base}/?matter={mid}&evidence={key}")
            link = ET.SubElement(p, W + "hyperlink", {R + "id": rid})
            run = ET.SubElement(link, W + "r")
            ET.SubElement(run, W + "t").text = f" [Source {ordinal}]"
    return pack(result, {COMMENTS: comments, LINKS: rels})
