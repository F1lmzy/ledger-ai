"""Shared string enums for ledger-ai contracts."""

from __future__ import annotations

from enum import StrEnum


class DocumentRole(StrEnum):
    TARGET_DOCX = "target_docx"
    TARGET_XLSX = "target_xlsx"
    SOURCE_PDF = "source_pdf"
    SOURCE_DOCX = "source_docx"
    SOURCE_XLSX = "source_xlsx"
    EXPORT_PDF = "export_pdf"
    EXPORT_DOCX = "export_docx"
    OTHER = "other"


class SpanKind(StrEnum):
    PDF_NATIVE_TEXT = "pdf_native_text"
    PDF_OCR_TEXT = "pdf_ocr_text"
    PDF_OCR_TABLE = "pdf_ocr_table"
    DOCX_PARAGRAPH = "docx_paragraph"
    DOCX_TABLE_CELL = "docx_table_cell"
    DOCX_COMMENT = "docx_comment"
    DOCX_REVISION = "docx_revision"
    XLSX_CELL = "xlsx_cell"
    XLSX_RANGE = "xlsx_range"


class ExtractionMode(StrEnum):
    NATIVE = "native"
    GRANITE_DOCLING_OCR = "granite_docling_ocr"
    OOXML_LXML = "ooxml_lxml"
    XLSX_CALC_UNO = "xlsx_calc_uno"
    REPLAY = "replay"


class FactStatus(StrEnum):
    VERIFIED = "verified"
    CALCULATED = "calculated"
    CONFLICTING = "conflicting"
    MISSING = "missing"
    ASSUMPTION = "assumption"
    EXECUTION_DEFECT = "execution_defect"
    OUT_OF_SCOPE = "out_of_scope"


class EvidenceRelationship(StrEnum):
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    DEPENDS_ON = "DEPENDS_ON"
    USED_IN = "USED_IN"


class IssueSeverity(StrEnum):
    BLOCKING = "BLOCKING"
    WARNING = "WARNING"
    INFO = "INFO"


class IssueState(StrEnum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"
    DEFERRED = "DEFERRED"


class IssueType(StrEnum):
    CROSS_DOCUMENT_CONFLICT = "CROSS_DOCUMENT_CONFLICT"
    PROTECTED_REVISION = "PROTECTED_REVISION"
    EXECUTION_DEFECT = "EXECUTION_DEFECT"
    SOURCE_MISSING = "SOURCE_MISSING"
    OPEN_ITEM = "OPEN_ITEM"
    CASCADE_WARNING = "CASCADE_WARNING"
    ROW_RECONCILIATION_MISMATCH = "ROW_RECONCILIATION_MISMATCH"
    FORMULA_ERROR = "FORMULA_ERROR"
    QUOTE_MISMATCH = "QUOTE_MISMATCH"
    PROMPT_INJECTION_BLOCKED = "PROMPT_INJECTION_BLOCKED"


class EditStatus(StrEnum):
    PENDING = "PENDING"
    COMMITTED = "COMMITTED"
    REJECTED = "REJECTED"
    CONFLICT = "CONFLICT"


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class GateErrorCode(StrEnum):
    QUOTE_MISMATCH = "QUOTE_MISMATCH"
    PROTECTED_REVISION = "PROTECTED_REVISION"
    CASCADE_WARNING = "CASCADE_WARNING"
    ANCHOR_NOT_FOUND = "ANCHOR_NOT_FOUND"
    ANCHOR_STALE_CONFLICT = "ANCHOR_STALE_CONFLICT"
    SUBSTRING_NOT_FOUND = "SUBSTRING_NOT_FOUND"
    FORMULA_CELL_PROTECTED = "FORMULA_CELL_PROTECTED"
    FORMULA_EVAL_ERROR = "FORMULA_EVAL_ERROR"
    DECIMAL_MISMATCH = "DECIMAL_MISMATCH"
    MISSING_CITATION = "MISSING_CITATION"
    PROMPT_INJECTION_DETECTED = "PROMPT_INJECTION_DETECTED"


class ExportFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"


class StorageMode(StrEnum):
    R2 = "r2"
    LOCAL = "local"


class OcrBackend(StrEnum):
    VLLM = "vllm"
    MLX = "mlx"
    TRANSFORMERS = "transformers"
    REPLAY = "replay"


class ClauseView(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    RAW_REVISIONS = "raw_revisions"


class ExecutionAuditStatus(StrEnum):
    FULLY_EXECUTED = "fully_executed"
    PARTIALLY_EXECUTED = "partially_executed"
    UNEXECUTED = "unexecuted"
    BLANK_FORM_EXHIBIT = "blank_form_exhibit"
    NOT_APPLICABLE = "not_applicable"


class EventType(StrEnum):
    RUN_STARTED = "run.started"
    PHASE_CHANGED = "run.phase_changed"
    DOCUMENT_INGESTED = "document.ingested"
    OCR_PAGE_PROCESSED = "ocr.page_processed"
    LEDGER_UPDATED = "ledger.updated"
    ISSUE_LOGGED = "issue.logged"
    ISSUE_RESOLVED = "issue.resolved"
    EDIT_PROPOSED = "edit.proposed"
    EDIT_REJECTED = "edit.rejected"
    EDIT_COMMITTED = "edit.committed"
    EDIT_CONFLICT = "edit.conflict"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"


class EvalCaseStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"
