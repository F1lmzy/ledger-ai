"""Validate packages in memory. Never extract member paths to disk."""

import posixpath
import stat
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from lxml import etree as ET

from backend.core.evidence import make_span
from packages.contracts import (
    DocxSpanLocator,
    ExtractionMode,
    SpanKind,
    XlsxSpanLocator,
)

MAX_BYTES = 100 * 1024**2
MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
MAIN = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}


def validate_upload(filename, data, mime_type=None):
    ext = filename.rpartition(".")[-1].lower()
    media_type, _, _ = (mime_type or "").partition(";")
    mime = media_type.strip().lower()
    if ext not in MIME or mime not in ("", "application/octet-stream", MIME[ext]):
        raise ValueError("Unsupported file type or MIME mismatch")
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Invalid upload size")
    magic = b"%PDF-" if ext == "pdf" else b"PK\x03\x04"
    if not data.startswith(magic):
        raise ValueError("File signature mismatch")
    return ext


def _check_members(files):
    if len(files) > 4096 or sum(i.file_size for i in files) > 256 * 1024**2:
        raise ValueError("Archive exceeds budget")
    seen = set()
    for i in files:
        name = i.orig_filename.casefold()
        unsafe = (
            name.startswith("/")
            or "\\" in name
            or ":" in name
            or "\0" in name
            or name.rstrip("/") != posixpath.normpath(name)
            or ".." in name.split("/")
            or name in seen
            or stat.S_ISLNK(i.external_attr >> 16)
        )
        if (
            unsafe
            or i.flag_bits & 1
            or i.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
        ):
            raise ValueError("Unsafe archive member")
        if i.file_size > 64 * 1024**2 or i.file_size > max(
            1024**2, 500 * i.compress_size
        ):
            raise ValueError("Excessive expansion")
        if name.endswith(("vbaproject.bin", ".exe")) or any(
            p in name for p in ("/activex/", "/embeddings/", "/externallinks/")
        ):
            raise ValueError("Active content")
        seen.add(name)


def read_package(data, ext):
    parts = {}
    parser = ET.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
    )
    try:
        with ZipFile(BytesIO(data)) as archive:
            _check_members(archive.infolist())
            for member in archive.infolist():
                name = member.filename
                if not name.lower().endswith((".xml", ".rels")):
                    continue
                root = ET.fromstring(archive.read(member), parser)
                if root.getroottree().docinfo.doctype:
                    raise ValueError("DTD prohibited")
                if name.lower().endswith(".rels"):
                    for rel in root:
                        if rel.get("TargetMode","").lower() == "external" and not (
                            rel.get("Type","").endswith("/hyperlink") and
                            rel.get("Target","").lower().startswith(("https://","http://","mailto:"))
                        ):
                            raise ValueError("External document dependencies are prohibited")
                parts[name] = root
    except (BadZipFile, ET.XMLSyntaxError) as exc:
        raise ValueError("Malformed Office package") from exc

    main = MAIN[ext]
    types = {
        n.get("PartName"): n.get("ContentType")
        for n in parts.get("[Content_Types].xml", ())
    }
    if main not in parts or types.get("/" + main) != MIME[ext] + ".main+xml":
        raise ValueError("Office content type mismatch")
    if any(
        "macroenabled" in (n.get("ContentType") or "").lower()
        for n in parts["[Content_Types].xml"]
    ):
        raise ValueError("Macro-enabled package")
    return parts


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
PARA_ID = "{http://schemas.microsoft.com/office/word/2010/wordml}paraId"
INVENTORY = {
    "ins": "insertions",
    "del": "deletions",
    "comment": "comments",
    "tbl": "tables",
    "bookmarkStart": "bookmarks",
    "fldSimple": "fields",
    "fldChar": "fields",
    "instrText": "instructions",
}


def _text(node, accepted=True):
    fragments = []
    for child in node.iter():
        if (
            child is not node
            and accepted
            and any(a.tag in (W + "del", W + "moveFrom") for a in child.iterancestors())
        ):
            continue
        if child.tag in (W + "t", W + "delText", W + "instrText"):
            if not accepted or child.tag == W + "t":
                fragments.append(child.text or "")
        elif child.tag in (W + "tab", W + "br", W + "cr"):
            fragments.append("\t" if child.tag == W + "tab" else "\n")
    return "".join(fragments)


def _inventory(part, root, inventory):
    for node in root.iter():
        if not isinstance(node.tag, str) or not node.tag.startswith(W):
            continue
        key = INVENTORY.get(ET.QName(node).localname)
        if not key or (
            node.tag == W + "fldChar" and node.get(W + "fldCharType") != "begin"
        ):
            continue
        attrs = {ET.QName(k).localname: v for k, v in node.attrib.items()}
        inventory[key].append(
            {"part": part, "attributes": attrs, "text": _text(node, False)}
        )


def _paragraph_spans(part, num, p, version_id, anchor=None):
    para_id = anchor.para_id if anchor else p.get(PARA_ID) or f"p{num}"
    comment = next(p.iterancestors(W + "comment"), None)
    kind = SpanKind.DOCX_PARAGRAPH
    loc = DocxSpanLocator(part=part, para_id=para_id)
    if comment is not None:
        kind = SpanKind.DOCX_COMMENT
        loc.comment_id = comment.get(W + "id")
    elif next(p.iterancestors(W + "tc"), None) is not None:
        kind = SpanKind.DOCX_TABLE_CELL
    text = _text(p)
    if text.strip():
        yield make_span(version_id, kind, text, loc, ExtractionMode.OOXML_LXML)
    for rev in p.iter(W + "ins", W + "del"):
        text = _text(rev, False)
        if text:
            revision = loc.model_copy(
                update={
                    "revision_id": rev.get(W + "id"),
                    "revision_author": rev.get(W + "author"),
                }
            )
            yield make_span(
                version_id,
                SpanKind.DOCX_REVISION,
                text,
                revision,
                ExtractionMode.OOXML_LXML,
            )


def word(parts, version_id):
    inventory = {key: [] for key in INVENTORY.values()}
    spans = []
    for part, root in parts.items():
        if not part.startswith("word/"):
            continue
        _inventory(part, root, inventory)
        if part == "word/document.xml":
            from backend.core.word.anchors import anchors
            for num, (anchor,p,_) in enumerate(anchors(root,version_id),1):
                spans.extend(_paragraph_spans(part,num,p,version_id,anchor))
            continue
        for num, p in enumerate(root.iter(W + "p"), 1):
            spans.extend(_paragraph_spans(part, num, p, version_id))
    return spans, inventory


def _sheets(parts):
    rels = parts["xl/_rels/workbook.xml.rels"]
    paths = {
        r.get("Id"): r.get("Target") for r in rels if r.get("TargetMode") != "External"
    }
    for sheet in parts["xl/workbook.xml"].findall(".//{*}sheet"):
        rid = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
        path = posixpath.normpath(posixpath.join("xl", paths[rid])).lstrip("/")
        if path.startswith("xl/worksheets/"):
            yield sheet.get("name"), parts[path]


def _rich(node):
    return "".join(t.text or "" for t in node.iter("{*}t"))


def _formats(parts):
    styles = parts.get("xl/styles.xml")
    if styles is None:
        return ["General"]
    formats = {
        "0": "General",
        "1": "0",
        "2": "0.00",
        "9": "0%",
        "10": "0.00%",
        "14": "mm-dd-yy",
    }
    formats.update(
        {n.get("numFmtId"): n.get("formatCode") for n in styles.findall(".//{*}numFmt")}
    )
    ids = [n.get("numFmtId", "0") for n in styles.findall("{*}cellXfs/{*}xf")]
    return [formats.get(i, f"builtin:{i}") for i in ids] or ["General"]


def _cells(parts):
    strings = [
        _rich(n) for n in parts.get("xl/sharedStrings.xml", ()) if n.tag.endswith("}si")
    ]
    formats = _formats(parts)
    for sheet, root in _sheets(parts):
        for c in root.iter("{*}c"):
            value = c.findtext("{*}v")
            if c.get("t") == "inlineStr":
                value = _rich(c)
            elif c.get("t") == "s":
                index = int(value)
                if index < 0 or index >= len(strings):
                    raise ValueError("Invalid shared string")
                value = strings[index]
            formula = c.find("{*}f")
            loc = XlsxSpanLocator(
                sheet=sheet,
                cell_ref=c.get("r"),
                cached_value=value,
                formula=None if formula is None else "=" + (formula.text or ""),
                number_format=formats[int(c.get("s", "0"))],
            )
            yield loc, c.get("t")


def workbook(parts, data, version_id, excel_engine):
    cells = list(_cells(parts))
    calc = parts["xl/workbook.xml"].find("{*}calcPr")
    full = calc is not None and calc.get("fullCalcOnLoad") in ("1", "true")
    needs = any(
        loc.formula and (full or not (loc.cached_value or "").strip())
        for loc, _ in cells
    )
    if needs:
        if excel_engine is None:
            try:
                from backend.core.excel import ExcelEngine
            except ModuleNotFoundError as exc:
                raise RuntimeError(
                    "ExcelEngine.pre_ingest_recalc required for uncached formulas"
                ) from exc
            excel_engine = ExcelEngine()
        staged, ran = excel_engine.pre_ingest_recalc(data)
        if not ran:
            raise ValueError("Calc UNO did not run")
        results = {
            (l.sheet, l.cell_ref): (l, t)
            for l, t in _cells(read_package(staged, "xlsx"))
        }

    spans = []
    for loc, kind in cells:
        if loc.formula and needs:
            result, kind = results[(loc.sheet, loc.cell_ref)]
            if not result.formula:
                raise ValueError("Formula lost during recalc")
            loc.cached_value = result.cached_value
        value = loc.cached_value
        if loc.formula and (
            kind == "e" or (value or "").strip().lower() in ("", "nan", "none")
        ):
            raise ValueError(
                f"Missing or invalid formula result: {loc.sheet}!{loc.cell_ref}"
            )
        if value:
            mode = (
                ExtractionMode.XLSX_CALC_UNO
                if needs and loc.formula
                else ExtractionMode.OOXML_LXML
            )
            spans.append(make_span(version_id, SpanKind.XLSX_CELL, value, loc, mode))
    return spans, {"recalculated": needs}
