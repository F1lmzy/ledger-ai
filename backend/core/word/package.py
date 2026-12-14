"""OPC package operations. Only serialize parts that actually change."""

from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
PARA_ID = "{http://schemas.microsoft.com/office/word/2010/wordml}paraId"
DOC = "word/document.xml"
COMMENTS = "word/comments.xml"
RELS = "word/_rels/document.xml.rels"
TYPES = "[Content_Types].xml"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
COMMENT_REL = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
)
COMMENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
)
REVISIONS = {
    W + name for name in ("ins", "del", "moveFrom", "moveTo", "rPrChange", "pPrChange")
}
SPECIAL = {
    W + "tab": "\t",
    W + "br": "\n",
    W + "cr": "\n",
    W + "noBreakHyphen": "‑",
    W + "softHyphen": "\xad",
}


def digest(data):
    return sha256(data).hexdigest()


def parse(data):
    root = ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD not supported in OOXML")
    return root


def unpack(data):
    with ZipFile(BytesIO(data)) as z:
        if len(set(z.namelist())) != len(z.namelist()):
            raise ValueError("Duplicate package member")
        return {name: z.read(name) for name in z.namelist()}


def pack(data, changes):
    buf = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(buf, "w", ZIP_DEFLATED) as out:
        out.comment = src.comment
        for name in src.namelist():
            if name not in changes:
                out.writestr(src.getinfo(name), src.read(name))
        for name, root in changes.items():
            out.writestr(
                name,
                ET.tostring(
                    root, encoding="UTF-8", xml_declaration=True, standalone=True
                ),
            )
    return buf.getvalue()


def next_id(*roots):
    ids = (n.get(W + "id", "") for root in roots for n in root.iter())
    return max((int(i) for i in ids if i.isdecimal()), default=-1) + 1


def comment_parts(parts, changes):
    if COMMENTS in parts:
        comments = parse(parts[COMMENTS])
    else:
        comments = ET.Element(W + "comments", nsmap={"w": W[1:-1]})
    changes[COMMENTS] = comments

    rels = (
        parse(parts[RELS])
        if RELS in parts
        else ET.Element(REL + "Relationships", nsmap={None: REL[1:-1]})
    )
    existing = [r for r in rels if r.get("Type") == COMMENT_REL]
    if existing and existing[0].get("Target") not in (
        "comments.xml",
        "/word/comments.xml",
    ):
        raise ValueError("Nonstandard comments relationship")
    if not existing:
        ids = {r.get("Id") for r in rels}
        rid = next(f"rId{i}" for i in range(1, len(ids) + 2) if f"rId{i}" not in ids)
        ET.SubElement(
            rels, REL + "Relationship", Id=rid, Type=COMMENT_REL, Target="comments.xml"
        )
        changes[RELS] = rels

    types = parse(parts[TYPES])
    if not any(t.get("PartName") == "/" + COMMENTS for t in types):
        ET.SubElement(
            types, CT + "Override", PartName="/" + COMMENTS, ContentType=COMMENT_TYPE
        )
        changes[TYPES] = types
    return comments
