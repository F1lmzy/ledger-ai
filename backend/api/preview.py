"""Local native-text preview for offline evaluation, not the OCR/Calc ingestion service."""

import re
from hashlib import sha256
from io import BytesIO
from uuid import uuid5
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import fromstring
from fastapi import HTTPException
from openpyxl import load_workbook
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from starlette.concurrency import run_in_threadpool

from backend.core.ledger import IndexedDocument
from packages.contracts import domain as d
from packages.contracts.api import ClauseReviewItem

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"


def append(item, kind, text, locator, mode):
    v = item.document.head_version_id
    span = d.SourceSpan(
        id=uuid5(v, str(len(item.spans))),
        version_id=v,
        kind=kind,
        text=text,
        text_hash=sha256(text.encode()).hexdigest(),
        locator=locator,
        extraction_mode=mode,
    )
    item.spans.append(span)
    return span


def project(node, accepted):
    omitted = ("del", "moveFrom") if accepted else ("ins", "moveTo")
    if node.tag in {W + t for t in omitted}:
        return ""
    if node.tag in (W + "t", W + "delText"):
        return node.text or ""
    if node.tag in (W + "tab", W + "br"):
        return " "
    return "".join(project(child, accepted) for child in node)


def word(item, archive):
    comments = {}
    if "word/comments.xml" in archive.namelist():
        for c in fromstring(archive.read("word/comments.xml")):
            comments[c.get(W + "id")] = {
                "author": c.get(W + "author"),
                "text": project(c, True),
            }
    root = fromstring(archive.read("word/document.xml"))
    for n, p in enumerate(root.iter(W + "p")):
        pid = p.get(W14 + "paraId") or str(n)
        text = project(p, True)
        rejected = project(p, False)
        span = append(
            item, "docx_paragraph", text, d.DocxSpanLocator(para_id=pid), "ooxml_lxml"
        )
        doc = item.document
        refs = [r.get(W + "id") for r in p.iter(W + "commentReference")]
        anchor = d.ClauseAnchor(
            id=uuid5(doc.id, pid),
            document_id=doc.id,
            para_id=pid,
            text_sha256=span.text_hash,
        )
        item.clauses.append(
            ClauseReviewItem(
                anchor=anchor,
                accepted_text=text,
                rejected_text=rejected,
                has_prior_revisions=any(
                    x.tag in (W + "ins", W + "del", W + "moveFrom", W + "moveTo")
                    for x in p.iter()
                ),
                comments=[comments[k] for k in refs if k in comments],
            )
        )


def workbook(item, data):
    book = load_workbook(
        BytesIO(data), read_only=True, data_only=False, keep_links=False
    )
    for sheet in book:
        if (sheet.max_row or 0) * (sheet.max_column or 0) > 1000000:
            raise ValueError("Sheet too large")
        for row in sheet.rows:
            for cell in row:
                if cell.value is not None:
                    loc = d.XlsxSpanLocator(
                        sheet=sheet.title,
                        cell_ref=cell.coordinate,
                        formula=str(cell.value) if cell.data_type == "f" else None,
                        number_format=cell.number_format,
                    )
                    append(item, "xlsx_cell", str(cell.value), loc, "replay")
    book.close()


def audit_native(item):
    """Flag visible blanks for review. Never infer completed execution from extracted text."""
    section = None
    for span in item.spans:
        text = span.text.strip()
        exhibit = re.match(r"EXHIBIT\s+([\w-]+)\b", text, re.IGNORECASE)
        if exhibit:
            section = "Exhibit " + exhibit[1]
        if (
            re.search(r"Form\s+15620\b", text[:150], re.IGNORECASE)
            and "/s/" not in text
        ):
            item.exhibits["Form 15620"] = d.ExecutionAudit(
                status="blank_form_exhibit",
                is_blank_form_exhibit=True,
                notes="Signature not confirmed by native preview; verify original.",
            )
            continue
        if re.match(r"RECEIPT\b", text):
            section = text.splitlines()[0].strip()
        audit = (
            item.exhibits.setdefault(section, d.ExecutionAudit())
            if section
            else item.document.execution_audit
        )
        slots = re.findall(
            r"\[(?:_{2,}|[^\]\n]{1,50}(?:Date|Amount|Name|Price))\]",
            text,
            re.IGNORECASE,
        )
        audit.unfilled_brackets.extend(slots)
        company = re.search(r"COMPANY:\s*By:\s*_*\s*\(Signature\)", text, re.IGNORECASE)
        other = re.search(
            r"(?:PURCHASER|ASSIGNOR|EMPLOYEE|INVESTOR):\s*_*\s*\(Signature\)",
            text,
            re.IGNORECASE,
        )
        if not company and not other:
            continue
        audit.status = (
            d.ExecutionAuditStatus.PARTIALLY_EXECUTED
            if "/s/" in text
            else d.ExecutionAuditStatus.UNEXECUTED
        )
        if company:
            audit.has_company_signature = False
        if other:
            audit.has_counterparty_signature = False
        audit.signature_pages.append(span.locator.page)
        audit.notes = "Apparent blank in native text; verify against image."


def preview(doc, data):
    item = IndexedDocument(doc)
    ext = doc.filename.rsplit(".", 1)[-1].lower()
    if ext not in ("docx", "xlsx", "pdf") or not doc.role.endswith("_" + ext):
        raise ValueError("Unsupported preview")
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("Invalid PDF")
        for page_no, page in enumerate(PdfReader(BytesIO(data)).pages, 1):
            text = page.extract_text()
            if text.strip():
                append(
                    item,
                    "pdf_native_text",
                    text,
                    d.PdfSpanLocator(page=page_no),
                    "native",
                )
        audit_native(item)
        return item
    with ZipFile(BytesIO(data)) as z:
        if (
            sum(i.file_size for i in z.infolist()) > 64 * 1024 * 1024
            or len(z.infolist()) > 5000
        ):
            raise ValueError("Archive too large")
        if ext == "docx":
            word(item, z)
        else:
            workbook(item, data)
    return item


async def ingest_preview(doc, data):
    try:
        return await run_in_threadpool(preview, doc, data)
    except (BadZipFile, KeyError, ValueError, PdfReadError, SyntaxError) as error:
        raise HTTPException(422, "Unsupported or invalid preview document") from error
