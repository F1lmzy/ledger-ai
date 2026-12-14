"""Read original OOXML, writing only changed worksheet parts."""

from decimal import Decimal
from io import BytesIO
from posixpath import normpath
from zipfile import ZipFile

from lxml import etree as xml
from openpyxl.formula.translate import Translator
from openpyxl.styles.numbers import BUILTIN_FORMATS
from openpyxl.utils import get_column_letter, range_boundaries
from openpyxl.worksheet.cell_range import CellRange

from packages.contracts import WorkbookCellValue

X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def refs(area):
    left, top, right, bottom = range_boundaries(area)
    if None in (left, top, right, bottom) or not (
        1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576
    ):
        raise ValueError("Invalid cell range")
    if (right - left + 1) * (bottom - top + 1) > 100_000:
        raise ValueError("Cell range too large")
    for row in range(top, bottom + 1):
        for col in range(left, right + 1):
            yield f"{get_column_letter(col)}{row}"


def rich_text(node):
    return "".join(
        t.text or "" for t in node.xpath("./x:t | ./x:r/x:t", namespaces={"x": X[1:-1]})
    )


def numeric(raw):
    number = Decimal(str(raw))
    if not number.is_finite():
        raise ValueError("Non-finite number")
    return number


def set_value(cell, value, *, cache=False):
    for child in cell.findall(X + "v") + cell.findall(X + "is"):
        cell.remove(child)
    index = int(cell.find(X + "f") is not None)
    if isinstance(value, str) and not cache:
        cell.set("t", "inlineStr")
        inline = xml.Element(X + "is")
        text = xml.SubElement(inline, X + "t")
        text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        text.text = value
        cell.insert(index, inline)
        return
    cell.set("t", "str" if isinstance(value, str) else "n")
    node = xml.Element(X + "v")
    node.text = value if isinstance(value, str) else str(numeric(value))
    cell.insert(index, node)


class Sheet:
    def __init__(self, path, root):
        self.path, self.root = path, root
        self.cells = {c.attrib["r"]: c for c in root.iter(X + "c")}
        self.formulas = {}
        self.protected = []
        masters = {}
        for ref, cell in self.cells.items():
            f = cell.find(X + "f")
            if f is None:
                continue
            if f.get("ref"):
                self.protected.append(CellRange(f.get("ref")))
            if f.text:
                self.formulas[ref] = "=" + f.text
                if f.get("t") == "shared":
                    masters[f.get("si")] = Translator("=" + f.text, origin=ref)
            elif f.get("t") == "shared":
                self.formulas[ref] = masters[f.get("si")].translate_formula(ref)
            else:
                raise ValueError(f"Unsupported empty formula at {ref}")

    def editable(self, ref):
        if ref in self.formulas or any(ref in region for region in self.protected):
            return False
        for merge in self.root.iter(X + "mergeCell"):
            area = merge.attrib["ref"]
            if ref in CellRange(area) and ref != area.split(":")[0]:
                return False
        return ref in self.cells and "cm" not in self.cells[ref].attrib


class Workbook:
    def __init__(self, data):
        self.data = data
        with ZipFile(BytesIO(data)) as archive:
            if (
                len(archive.namelist()) != len(set(archive.namelist()))
                or sum(i.file_size for i in archive.infolist()) > 128 * 1024**2
            ):
                raise ValueError("Duplicate or oversized workbook parts")

            def parse(path):
                root = xml.fromstring(
                    archive.read(path),
                    xml.XMLParser(resolve_entities=False, no_network=True),
                )
                if root.getroottree().docinfo.doctype:
                    raise ValueError("Unexpected DTD")
                return root

            book = parse("xl/workbook.xml")
            calc = book.find(X + "calcPr")
            self.full_calc = calc is not None and calc.get("fullCalcOnLoad") in (
                "1",
                "true",
            )
            rels = parse("xl/_rels/workbook.xml.rels")
            paths = {
                r.get("Id"): normpath("xl/" + r.get("Target"))
                if not r.get("Target").startswith("/")
                else r.get("Target")[1:]
                for r in rels
                if r.get("Type").endswith("/worksheet")
            }
            self.sheets = {}
            for sheet in book.iter(X + "sheet"):
                path = paths.get(sheet.get(RID))
                if path:
                    self.sheets[sheet.attrib["name"]] = Sheet(path, parse(path))
            self.external = any(
                n.startswith("xl/externalLinks/") for n in archive.namelist()
            )
            self.strings = []
            if "xl/sharedStrings.xml" in archive.namelist():
                self.strings = [
                    rich_text(s) for s in parse("xl/sharedStrings.xml").iter(X + "si")
                ]
            self.formats = ["General"]
            if "xl/styles.xml" in archive.namelist():
                self._styles(parse("xl/styles.xml"))

    def _styles(self, styles):
        formats = dict(BUILTIN_FORMATS)
        for fmt in styles.iter(X + "numFmt"):
            formats[int(fmt.attrib["numFmtId"])] = fmt.attrib["formatCode"]
        xfs = styles.find(X + "cellXfs")
        if xfs is not None:
            self.formats = [formats.get(int(x.get("numFmtId", 0))) for x in xfs]

    def value(self, name, ref):
        cell = self.sheets[name].cells.get(ref)
        if cell is None:
            return None
        kind = cell.get("t", "n")
        raw = cell.findtext(X + "v")
        if kind == "inlineStr":
            return (
                rich_text(cell.find(X + "is"))
                if cell.find(X + "is") is not None
                else None
            )
        if not raw:
            return None
        if kind == "s":
            return self.strings[int(raw)]
        if kind == "b":
            return raw == "1"
        return numeric(raw) if kind == "n" else raw

    def read(self, name, ref):
        sheet = self.sheets[name]
        cell = sheet.cells.get(ref)
        style = int(cell.get("s", 0)) if cell is not None else 0
        return WorkbookCellValue(
            cell_ref=ref,
            value=self.value(name, ref),
            formula=sheet.formulas.get(ref),
            number_format=self.formats[style],
            data_type=cell.get("t", "n") if cell is not None else None,
        )

    def save(self, changed):
        updates = {
            self.sheets[n].path: xml.tostring(self.sheets[n].root, encoding="UTF-8")
            for n in changed
        }
        out = BytesIO()
        with ZipFile(BytesIO(self.data)) as src, ZipFile(out, "w") as dst:
            for info in src.infolist():
                path = info.filename
                dst.writestr(info, updates[path] if path in updates else src.read(info))
        return out.getvalue()
