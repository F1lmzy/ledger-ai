"""Core domain models mirroring migrations/001_init.sql and engine artifacts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

from .enums import (
    DocumentRole,
    EditStatus,
    EvalCaseStatus,
    EventType,
    EvidenceRelationship,
    ExecutionAuditStatus,
    ExtractionMode,
    FactStatus,
    GateErrorCode,
    IssueSeverity,
    IssueState,
    IssueType,
    RunStatus,
    SpanKind,
)

SHA256_PATTERN = r"^[a-f0-9]{64}$"


class ContractModel(BaseModel):
    """Base Pydantic v2 model for all frozen contracts."""

    model_config = ConfigDict(
        populate_by_name=True,
        use_enum_values=False,
        str_strip_whitespace=False,
    )


class GridBoundingBox(ContractModel):
    """Normalized 512x512 top-left DocLang bounding box emitted by granite-docling-v2-2b."""

    x0: float = Field(..., ge=0.0, le=512.0)
    y0: float = Field(..., ge=0.0, le=512.0)
    x1: float = Field(..., ge=0.0, le=512.0)
    y1: float = Field(..., ge=0.0, le=512.0)


class PdfBoundingBox(ContractModel):
    """PDF point coordinates mapped from native pdfplumber or 512x512 DocLang grid."""

    page: int = Field(..., ge=1, description="1-based page index.")
    x0: float
    y0: float
    x1: float
    y1: float
    page_width: float = Field(..., gt=0.0)
    page_height: float = Field(..., gt=0.0)
    rotation: int = Field(default=0, description="Page rotation in degrees (0, 90, 180, 270).")
    grid_bbox: GridBoundingBox | None = None

    @field_validator("rotation")
    @classmethod
    def _validate_rotation(cls, value: int) -> int:
        if value not in (0, 90, 180, 270):
            raise ValueError("rotation must be one of 0, 90, 180, 270")
        return value


class PdfSpanLocator(ContractModel):
    _page_runs: list[tuple[int, int]] = PrivateAttr(default_factory=list)
    kind: Literal["pdf"] = "pdf"
    page: int = Field(..., ge=1)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    bboxes: list[PdfBoundingBox] = Field(default_factory=list)
    doclang_tag: str | None = None
    crop_blob_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)


class DocxSpanLocator(ContractModel):
    kind: Literal["docx"] = "docx"
    part: str = "word/document.xml"
    para_id: str
    section_path: str = ""
    run_start: int | None = Field(default=None, ge=0)
    run_end: int | None = Field(default=None, ge=0)
    revision_id: str | None = None
    revision_author: str | None = None
    comment_id: str | None = None


class XlsxSpanLocator(ContractModel):
    kind: Literal["xlsx"] = "xlsx"
    sheet: str
    cell_ref: str
    formula: str | None = None
    number_format: str | None = None
    cached_value: str | None = None


SpanLocator = PdfSpanLocator | DocxSpanLocator | XlsxSpanLocator


class ExecutionAudit(ContractModel):
    """Deterministic + LLM execution-status & blank-form audit per ingested document."""

    status: ExecutionAuditStatus = ExecutionAuditStatus.NOT_APPLICABLE
    has_company_signature: bool | None = None
    has_counterparty_signature: bool | None = None
    unfilled_brackets: list[str] = Field(default_factory=list)
    is_blank_form_exhibit: bool = False
    signature_pages: list[int] = Field(default_factory=list)
    notes: str | None = None


class Matter(ContractModel):
    id: UUID
    name: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class BlobRef(ContractModel):
    sha256: str = Field(..., pattern=SHA256_PATTERN)
    storage_uri: str = Field(..., pattern=r"^(r2|file)://.+")
    byte_size: int = Field(..., ge=0)
    content_type: str | None = None
    created_at: datetime | None = None


class DocumentRecord(ContractModel):
    id: UUID
    matter_id: UUID
    filename: str
    mime_type: str = "application/octet-stream"
    role: DocumentRole
    family_id: str | None = None
    original_blob_sha256: str = Field(..., pattern=SHA256_PATTERN)
    head_version_id: UUID | None = None
    execution_audit: ExecutionAudit = Field(default_factory=ExecutionAudit)
    created_at: datetime


class DocumentVersion(ContractModel):
    id: UUID
    document_id: UUID
    parent_version_id: UUID | None = None
    blob_sha256: str = Field(..., pattern=SHA256_PATTERN)
    version_num: int = Field(..., ge=1)
    op_batch_id: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class SourceSpan(ContractModel):
    id: UUID
    version_id: UUID
    kind: SpanKind
    text: str
    text_hash: str = Field(..., pattern=SHA256_PATTERN)
    locator: SpanLocator
    extraction_mode: ExtractionMode
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    verified_against_image: bool = False
    created_at: datetime | None = None


class AnchorContextFingerprint(ContractModel):
    """Context fingerprint used alongside w14:paraId for OCC rebasing."""

    prev_para_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    next_para_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    heading_path: list[str] = Field(default_factory=list)
    defined_terms_introduced: list[str] = Field(default_factory=list)
    has_prior_revisions: bool = False
    prior_authors: list[str] = Field(default_factory=list)


class ClauseAnchor(ContractModel):
    id: UUID
    document_id: UUID
    part: str = "word/document.xml"
    para_id: str
    section_path: str = ""
    text_sha256: str = Field(..., pattern=SHA256_PATTERN)
    context: AnchorContextFingerprint = Field(default_factory=AnchorContextFingerprint)
    created_at: datetime | None = None


class DealFact(ContractModel):
    id: UUID
    matter_id: UUID
    fact_key: str
    normalized_value: Any = None
    display_value: str | None = None
    unit: str | None = None
    status: FactStatus
    as_of: datetime | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class EvidenceLink(ContractModel):
    fact_id: UUID
    span_id: UUID
    relationship: EvidenceRelationship
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None


class LedgerIssue(ContractModel):
    id: UUID
    matter_id: UUID
    issue_type: IssueType
    severity: IssueSeverity
    state: IssueState = IssueState.OPEN
    anchor_id: UUID | None = None
    fact_id: UUID | None = None
    description: str
    resolution_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class EditLedgerEntry(ContractModel):
    idempotency_key: str = Field(..., pattern=SHA256_PATTERN)
    workflow_id: str
    document_id: UUID
    base_version_id: UUID | None = None
    result_version_id: UUID | None = None
    anchor_id: UUID | None = None
    payload_hash: str = Field(..., pattern=SHA256_PATTERN)
    status: EditStatus
    error_code: GateErrorCode | None = None
    created_at: datetime | None = None


class WorkflowRun(ContractModel):
    id: UUID
    matter_id: UUID
    target_document_id: UUID | None = None
    workflow_id: str
    status: RunStatus = RunStatus.QUEUED
    current_phase: str | None = None
    progress_json: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class RunEvent(ContractModel):
    id: int
    workflow_id: str
    event_type: EventType
    redacted_payload_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class FamilyDeltaRow(ContractModel):
    """Per-document structural delta within a high-similarity template family."""

    document_id: UUID
    filename: str
    fields: dict[str, Any] = Field(default_factory=dict)
    execution_audit: ExecutionAudit = Field(default_factory=ExecutionAudit)
    differs_from_baseline: list[str] = Field(default_factory=list)


class FamilyDeltaTable(ContractModel):
    family_id: str
    matter_id: UUID
    template_label: str
    similarity_threshold: float = Field(default=0.95, ge=0.0, le=1.0)
    baseline_fields: dict[str, Any] = Field(default_factory=dict)
    rows: list[FamilyDeltaRow] = Field(default_factory=list)


class CascadeReference(ContractModel):
    anchor_id: UUID
    para_id: str
    section_path: str
    matched_term_or_ref: str
    snippet: str


class CascadeWarning(ContractModel):
    source_anchor_id: UUID
    orphaned_terms: list[str] = Field(default_factory=list)
    broken_section_refs: list[str] = Field(default_factory=list)
    downstream_references: list[CascadeReference] = Field(default_factory=list)


class RedlineVerificationResult(ContractModel):
    """Output of Agent 3's independent Accept/Reject round-trip oracle (E05, E06)."""

    passed: bool
    untouched_zip_hashes_match: bool
    prior_revisions_intact: bool
    accept_agent_only_text: str
    reject_agent_only_text: str
    accept_all_text: str
    reject_all_text: str
    mismatches: list[str] = Field(default_factory=list)


class ConversionLossItem(ContractModel):
    category: str
    severity: IssueSeverity
    page: int | None = Field(default=None, ge=1)
    description: str


class ConversionReport(ContractModel):
    """Fidelity Loss Manifest written as conversion_report.json (E11)."""

    source_blob_sha256: str = Field(..., pattern=SHA256_PATTERN)
    output_blob_sha256: str = Field(..., pattern=SHA256_PATTERN)
    source_format: str
    target_format: str
    engine: str
    page_count: int | None = Field(default=None, ge=0)
    ocr_pages: list[int] = Field(default_factory=list)
    losses: list[ConversionLossItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime


class EvalCaseResult(ContractModel):
    case_id: str = Field(..., pattern=r"^E\d{2}$")
    name: str
    status: EvalCaseStatus
    duration_ms: int = Field(..., ge=0)
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class EvalReport(ContractModel):
    """Top-level schema for evals/latest_results.json."""

    mode: Literal["offline", "live"] = "offline"
    generated_at: datetime
    git_sha: str | None = None
    total_cases: int = Field(..., ge=0)
    passed: int = Field(..., ge=0)
    failed: int = Field(..., ge=0)
    blocked: int = Field(..., ge=0)
    skipped: int = Field(..., ge=0)
    cases: list[EvalCaseResult] = Field(default_factory=list)
