"""Public ingestion boundary. Call once per immutable document version."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from typing import Any
from uuid import UUID

from packages.contracts import (
    BlobStore,
    DocumentRecord,
    ExcelEngine,
    ExecutionAudit,
    IssueType,
    LLMProvider,
    OcrClient,
    SourceSpan,
)

from .audit import audit_sections, defects, review_audits
from .ocr import GraniteOcrClient, map_bbox, parse_doclang
from .office import read_package, validate_upload, word, workbook
from .pdf import pdf, render_page, should_ocr

__all__ = [
    "GraniteOcrClient",
    "IngestionResult",
    "index_document",
    "ingest_document",
    "map_bbox",
    "missing_sources",
    "parse_doclang",
    "render_page",
    "should_ocr",
]


@dataclass
class IngestionResult:
    source_sha256: str
    spans: list[SourceSpan]
    inventory: dict[str, Any]
    execution_audit: ExecutionAudit
    exhibits: dict[str, ExecutionAudit]
    issues: list[dict]
    artifacts: dict[str, bytes]


async def index_document(document: DocumentRecord, data: bytes, **options):
    """Adapter for the API Services.ingest(document, data) callback."""
    from backend.core.ledger import IndexedDocument

    if not document.head_version_id:
        raise ValueError("Document version required")
    result = await ingest_document(
        data,
        filename=document.filename,
        mime_type=document.mime_type,
        version_id=document.head_version_id,
        **options,
    )
    if result.artifacts:
        raise ValueError("Configure blob_store to retain OCR evidence before indexing")
    document.execution_audit = result.execution_audit
    return IndexedDocument(
        document=document, spans=result.spans, exhibits=result.exhibits
    )


def missing_sources(expected, received):
    return [
        {"issue_type": IssueType.SOURCE_MISSING, "filename": name}
        for name in sorted(set(expected) - set(received))
    ]


async def ingest_document(
    data: bytes,
    *,
    filename: str,
    version_id: UUID,
    mime_type: str | None = None,
    ocr_client: OcrClient | None = None,
    excel_engine: ExcelEngine | None = None,
    blob_store: BlobStore | None = None,
    audit_provider: LLMProvider | None = None,
    inspected_pages: list[dict[str, Any]] | None = None,
) -> IngestionResult:
    ext = validate_upload(filename, data, mime_type)
    artifacts = {}
    if ext == "pdf":
        spans, inventory = await pdf(
            data, version_id, ocr_client, blob_store, artifacts, pages=inspected_pages
        )
    else:
        parts = await asyncio.to_thread(read_package, data, ext)
        if ext == "docx":
            spans, inventory = await asyncio.to_thread(word, parts, version_id)
        else:
            spans, inventory = await asyncio.to_thread(
                workbook, parts, data, version_id, excel_engine
            )
    audits = audit_sections(spans)
    if audit_provider is not None:
        await review_audits(audit_provider, spans, audits)
    issues = defects(audits)
    return IngestionResult(
        sha256(data).hexdigest(),
        spans,
        inventory,
        audits.pop("document"),
        audits,
        issues,
        artifacts,
    )
