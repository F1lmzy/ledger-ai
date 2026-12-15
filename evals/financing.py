"""Synthetic 5B rehearsal: reviewed terms, simulated indexed evidence, real Word XML."""

from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from docx import Document

from backend.app import project_word_clauses
from backend.core.evidence import make_span
from backend.core.financing.examples import build_solstice_inputs
from backend.core.ledger import Claim, IndexedDocument, build_ledger
from packages.contracts.domain import DocumentRecord, PdfSpanLocator, XlsxSpanLocator


def _record(mid, filename, role, data=b""):
    return DocumentRecord(
        id=uuid4(), head_version_id=uuid4(), matter_id=mid, filename=filename, role=role,
        original_blob_sha256=sha256(data).hexdigest(), created_at=datetime.now(UTC),
    )


def _agreement(mid):
    doc = Document()
    doc.add_heading("Solstice Robotics — review only", 1)
    doc.add_paragraph("The price per share is $[__].")
    doc.add_heading("Exhibit A", 1)
    table = doc.add_table(rows=4, cols=6)
    table.style = "Table Grid"
    labels = [
        "Name of Purchaser", "Cash Purchase Price ($)", "Shares Purchased by Cash",
        "Invested in Convertible Securities ($)", "Convertible Security Shares", "Total Shares",
    ]
    for cell, label in zip(table.rows[0].cells, labels):
        cell.text = label
    buf = BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    record = _record(mid, "SPA.docx", "target_docx", data)
    return data, IndexedDocument(record, clauses=project_word_clauses(record, data))


def _cell(book, ref, value, formula=None):
    loc = XlsxSpanLocator(sheet="Summary", cell_ref=ref, formula=formula, cached_value=str(value))
    span = make_span(book.document.head_version_id, "xlsx_cell", str(value), loc, "ooxml_lxml")
    book.spans.append(span)
    return span.id


def _book(mid):
    book = IndexedDocument(_record(mid, "Cap_Table.xlsx", "source_xlsx"))
    for key, col, start, amounts in [
        ("common_outstanding", "B", 2, [4500000, 3000000]),
        ("options_outstanding", "C", 4, [350000, 250000]),
    ]:
        refs = [col + str(start), col + str(start + 1)]
        inputs = tuple(_cell(book, r, v) for r, v in zip(refs, amounts))
        total = str(sum(amounts))
        sid = _cell(book, col + "6", total, f"=SUM({refs[0]}:{refs[1]})")
        book.claims.append(Claim(key, total, sid, inputs=inputs, quote=total))
    return book


def _claim(item, key, value):
    quote = f"{key} = {value}"
    span = make_span(item.document.head_version_id, "pdf_native_text", quote, PdfSpanLocator(page=1), "native")
    item.spans.append(span)
    item.claims.append(Claim(key, str(value), span.id, quote=quote))


def closing():
    mid = uuid4()
    deal = build_solstice_inputs()
    data, target = _agreement(mid)
    files = {}
    for s in deal.all_scalars():
        filename = s.evidence[0].filename
        if filename.endswith(".xlsx"):
            continue
        if filename not in files:
            files[filename] = IndexedDocument(_record(mid, filename, "source_pdf"))
        _claim(files[filename], s.key, s.value)
    key = deal.convertibles[0].principal.key
    alternate = IndexedDocument(_record(mid, "Second.pdf", "source_pdf"))
    _claim(alternate, key, 1100000)
    docs = [target, _book(mid), *files.values(), alternate]
    return data, target, build_ledger(mid, docs), docs, deal, key
