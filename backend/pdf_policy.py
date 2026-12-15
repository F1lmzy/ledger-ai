"""Supported PDF subset: inspect reachable objects without executing actions."""

from io import BytesIO
from urllib.parse import urlsplit

from pypdf import PdfReader
from pypdf.generic import IndirectObject, StreamObject

FORBIDDEN = {
    "/JS", "/JavaScript", "/AA", "/OpenAction", "/XFA", "/EmbeddedFiles",
    "/EF", "/RichMediaContent", "/Collection", "/AF", "/Sound", "/Movie",
}
ACTIVE = {
    "/JavaScript", "/Launch", "/GoToR", "/GoToE", "/SubmitForm", "/ResetForm",
    "/ImportData", "/Rendition", "/Movie", "/Sound", "/Named", "/Hide",
    "/SetOCGState", "/Trans", "/GoTo3DView", "/RichMediaExecute", "/Thread",
}
UNSUPPORTED = {"/FileAttachment", "/RichMedia", "/Movie", "/Sound", "/Screen", "/3D"}


def name(node, key):
    # DictionaryObject.__getitem__ resolves indirect names; .get() does not.
    return str(node[key]) if key in node else ""


def check_object(node):
    if FORBIDDEN.intersection(node) or name(node, "/Subtype") in UNSUPPORTED:
        raise ValueError("Active PDF content")
    if isinstance(node, StreamObject) and "/F" in node:
        raise ValueError("External PDF stream")
    kind = name(node, "/Type")
    action = name(node, "/S")
    if "/A" in node and isinstance(node["/A"], dict) and "/S" in node["/A"]:
        if name(node["/A"], "/S") not in {"/URI", "/GoTo"}:
            raise ValueError("Unsupported PDF action")
    if action in {"/URI", "/GoTo"} and "/Next" in node:
        raise ValueError("Chained PDF actions")
    if kind in {"/EmbeddedFile", "/Filespec"} or action in ACTIVE:
        raise ValueError("Unsupported PDF action")
    if kind == "/Action" and action not in {"/URI", "/GoTo"}:
        raise ValueError("Unknown PDF action")
    if action == "/URI":
        uri = str(node["/URI"])
        url = urlsplit(uri)
        if any(ord(c) <= 32 for c in uri) or "\\" in uri:
            raise ValueError("Invalid PDF link")
        if not (url.scheme == "mailto" or (
            url.scheme in {"http", "https"} and url.hostname and not url.username
        )):
            raise ValueError("Unsupported link scheme")


def validate_pdf(data):
    reader = PdfReader(BytesIO(data), strict=True)
    if reader.is_encrypted:
        raise ValueError("Encrypted PDF")
    pending = [reader.trailer]
    seen = set()
    for _ in range(500_000):
        if not pending:
            return
        node = pending.pop()
        if isinstance(node, IndirectObject):
            key = node.idnum, node.generation
            if key in seen:
                continue
            seen.add(key)
            pending.append(node.get_object())
        elif isinstance(node, dict):
            check_object(node)
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    raise ValueError("PDF object budget exceeded")
