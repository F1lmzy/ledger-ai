"""Synchronous export service. Call from a worker thread, not the API event loop."""

import asyncio
import re
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from docx import Document

from backend.core.excel import ExcelEngine
from backend.core.excel.office import run_office
from packages.contracts import (
    ConversionLossItem,
    ConversionReport,
    ExportFormat,
    IssueSeverity,
    OcrClient,
    OcrPageInput,
)


def write_manifest(report: ConversionReport, directory: Path) -> Path:
    path = directory / "conversion_report.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path


def loss(category, description, page=None):
    return ConversionLossItem(
        category=category,
        description=description,
        page=page,
        severity=IssueSeverity.WARNING,
    )


def render_input(page, number):
    width, height = page.get_size()
    if min(width, height) <= 0 or max(width, height) > 14400:
        raise ValueError("Unsupported page dimensions")
    bitmap = page.render(scale=min(3, 4096 / max(width, height)))
    image = BytesIO()
    bitmap.to_pil().save(image, format="PNG")
    bitmap.close()
    return OcrPageInput(
        number, image.getvalue(), width, height, page.get_rotation(), page.get_cropbox()
    )


def append_ocr(doc, result):
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer
    from docling_core.types.doc import TableItem, TextItem

    if result.raw_doclang.strip():
        parsed = DocLangDocDeserializer().deserialize_str(result.raw_doclang)
        for item, _ in parsed.iterate_items():
            if isinstance(item, TableItem):
                table = doc.add_table(rows=item.data.num_rows, cols=item.data.num_cols)
                for cell in item.data.table_cells:
                    table.cell(
                        cell.start_row_offset_idx, cell.start_col_offset_idx
                    ).text = cell.text
            elif isinstance(item, TextItem) and item.text.strip():
                doc.add_paragraph(item.text)
        if parsed.export_to_text().strip():
            return
    texts = [block.text for block in result.blocks if block.text.strip()]
    if not texts:
        raise ValueError(
            f"OCR returned no editable content on page {result.page_number}"
        )
    for text in texts:
        doc.add_paragraph(text)


def layout_docx(source):
    # Optional backend: pdf2docx pulls in PyMuPDF, so require explicit opt-in.
    from pdf2docx import Converter

    out = BytesIO()
    converter = Converter(stream=source)
    try:
        converter.convert(out, ignore_page_error=False)
    finally:
        converter.close()
    document = Document(out)
    if not document.tables and not any(p.text.strip() for p in document.paragraphs):
        raise ValueError("No editable PDF content")
    return out.getvalue()


def page_content(page):
    text = page.get_textpage().get_text_bounded().strip()
    width, height = page.get_size()
    images = page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])
    scanned = any(
        (x1 - x0) * (y1 - y0) > 0.75 * width * height
        for x0, y0, x1, y1 in (obj.get_bounds() for obj in images)
    )
    return text, not text or (scanned and len(text) < 150)


def append_native(doc, text, losses, number):
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "\ufffd", text)
    if clean != text:
        losses.append(loss("encoding", "Invalid XML characters replaced.", number))
    for line in clean.splitlines():
        doc.add_paragraph(line)


def freeze_references(root):
    """Use Word's saved REF results: Writer can renumber legal lists differently."""
    import re
    from backend.core.word.package import W

    for paragraph in root.iter(W+"p"):
        stack = []
        for node in list(paragraph.iter()):
            if node.tag == W+"instrText" and stack:
                stack[-1].append(node)
                continue
            if node.tag != W+"fldChar":
                continue
            kind = node.get(W+"fldCharType")
            if kind == "begin":
                stack.append([node])
            elif kind=="separate" and stack:
                stack[-1].append(node)
            elif kind=="end" and stack:
                field = stack.pop()
                instruction = "".join(n.text or "" for n in field if n.tag==W+"instrText")
                if re.match(r"\s*REF\s",instruction,re.I) and field[-1].get(W+"fldCharType")=="separate":
                    for control in [*field,node]:
                        control.getparent().remove(control)


def _flatten_revisions(root):
    from backend.core.word.package import W

    for node in reversed(list(root.iter())):
        if node.tag in (W + "del", W + "moveFrom"):
            node.getparent().remove(node)
        elif node.tag in (W + "ins", W + "moveTo"):
            for child in list(node):
                node.addprevious(child)
            node.getparent().remove(node)


def accepted_copy(data):
    """Flatten revision wrappers on a disposable render copy only.

    Writer's default PDF filter interleaves deleted placeholder text with
    inserted values. Preserve the actual DOCX and all pre-existing revisions.
    """
    from backend.core.word.package import DOC, W, pack, parse, unpack
    from backend.core.word.oracle import project
    from .outline import materialize
    parts = unpack(data)
    root = parse(parts[DOC])
    expected = project(root, True)
    _flatten_revisions(root)
    freeze_references(root)
    if project(root, True) != expected:
        raise ValueError("PDF staging changed the accepted text")
    materialize(root,parts)
    changes = {DOC: root}
    for name in parts:
        if not name.startswith("word/footer") or not name.endswith(".xml"):
            continue
        footer = parse(parts[name])
        if not any(n.tag in (W + "ins", W + "del") for n in footer.iter()):
            continue
        expected = project(footer, True)
        _flatten_revisions(footer)
        if project(footer, True) != expected:
            raise ValueError("PDF staging changed the accepted footer")
        changes[name] = footer
    return pack(data, changes)


class ConversionEngine:
    def __init__(self, ocr: OcrClient | None = None, *, use_pdf2docx=False):
        self.ocr = ocr
        self.use_pdf2docx = use_pdf2docx

    def _to_docx(self, source):
        losses = [
            loss(
                "layout",
                "Pagination, fonts, graphics, signatures and table structure may change. Review against the PDF.",
            )
        ]
        doc = Document()
        scans = []
        with pdfium.PdfDocument(source) as pdf:
            count = len(pdf)
            if not count:
                raise ValueError("Empty PDF")
            for number, page in enumerate(pdf, 1):
                if number > 1:
                    doc.add_page_break()
                text, scan = page_content(page)
                if scan:
                    self._scan(doc, page, number)
                    scans.append(number)
                    losses.append(
                        loss(
                            "ocr",
                            "Check recognized text, numbers and reading order.",
                            number,
                        )
                    )
                else:
                    append_native(doc, text, losses, number)
                page.close()
        if self.use_pdf2docx and not scans:
            return layout_docx(source), "pdf2docx", count, scans, losses
        losses.append(
            loss(
                "reflow",
                "Native lines become paragraphs. Images and original styles are omitted.",
            )
        )
        output = BytesIO()
        doc.save(output)
        engine = "pypdfium2+python-docx" + ("+docling-core" if scans else "")
        return output.getvalue(), engine, count, scans, losses

    def _scan(self, doc, page, number):
        if self.ocr is None:
            raise ValueError(f"Page {number} requires an OcrClient")
        result = asyncio.run(self.ocr.process_page(render_input(page, number)))
        if result.page_number != number:
            raise ValueError("Wrong OCR page")
        append_ocr(doc, result)

    def convert(
        self, source_bytes: bytes, *, source_filename: str, target_format: ExportFormat
    ) -> tuple[bytes, ConversionReport]:
        extension = Path(source_filename).suffix.lower().lstrip(".")
        target = ExportFormat(target_format)
        if extension == "pdf" and target == ExportFormat.DOCX:
            output, engine, count, scans, losses = self._to_docx(source_bytes)
        elif extension in ("docx", "xlsx") and target == ExportFormat.PDF:
            data = source_bytes
            if extension == "xlsx":
                data, _ = ExcelEngine().pre_ingest_recalc(data)
            else:
                data = accepted_copy(data)
            from .distribution import review_pdf

            output = review_pdf(run_office(data, extension))
            with pdfium.PdfDocument(output) as pdf:
                count = len(pdf)
                if not count:
                    raise ValueError("Empty PDF export")
            engine, scans = "LibreOffice UNO", []
            losses = [
                loss(
                    "fixed_layout",
                    "PDF freezes editable content. Check pagination, print areas and substituted fonts.",
                )
            ]
            if extension=="docx":
                losses.append(loss("accepted_view","Renders proposed text, including prior insertions. Review deletions and comments in Word."))
        else:
            raise ValueError("Unsupported conversion")
        report = ConversionReport(
            source_blob_sha256=sha256(source_bytes).hexdigest(),
            output_blob_sha256=sha256(output).hexdigest(),
            source_format=extension,
            target_format=target.value,
            engine=engine,
            page_count=count,
            ocr_pages=scans,
            losses=losses,
            created_at=datetime.now(UTC),
        )
        return output, report
