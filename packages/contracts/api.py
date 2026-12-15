"""Core REST & SSE API request/response contracts (SPEC Section 6.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, StrictFloat, StrictInt, field_validator, model_validator

from .tools import ProposeExcelInputInput

from .domain import (
    ClauseAnchor,
    ContractModel,
    ConversionReport,
    DealFact,
    DocumentRecord,
    DocumentVersion,
    EvidenceLink,
    FamilyDeltaTable,
    LedgerIssue,
    Matter,
    RunEvent,
    SHA256_PATTERN,
    SourceSpan,
    WorkflowRun,
)
from .enums import DocumentRole, ExportFormat, IssueState


class ErrorResponse(ContractModel):
    error_code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


# POST /api/matters
class CreateMatterRequest(ContractModel):
    name: str = Field(..., min_length=1, max_length=255)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class MatterResponse(ContractModel):
    matter: Matter


# POST /api/matters/{id}/upload-url
class PresignedUploadRequest(ContractModel):
    filename: str = Field(..., min_length=1, max_length=512)
    content_type: str = "application/octet-stream"
    byte_size: int = Field(..., ge=1)
    sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    role: DocumentRole


class PresignedUploadResponse(ContractModel):
    upload_url: str
    object_key: str
    storage_uri: str
    expires_at: datetime
    required_headers: dict[str, str] = Field(default_factory=dict)


# POST /api/matters/{id}/documents
class RegisterUploadedDocumentRequest(ContractModel):
    """Used after direct-to-R2 presigned PUT upload (or alongside multipart upload)."""

    filename: str = Field(..., min_length=1, max_length=512)
    mime_type: str = "application/octet-stream"
    role: DocumentRole
    storage_uri: str = Field(..., pattern=r"^(r2|file)://.+")
    sha256: str = Field(..., pattern=SHA256_PATTERN)
    byte_size: int = Field(..., ge=1)


class UploadDocumentResponse(ContractModel):
    document: DocumentRecord
    version: DocumentVersion
    spans_indexed: int = Field(default=0, ge=0)


# GET /api/matters/{id}/inventory
class MatterInventoryResponse(ContractModel):
    matter: Matter
    documents: list[DocumentRecord] = Field(default_factory=list)
    family_deltas: list[FamilyDeltaTable] = Field(default_factory=list)
    missing_sources: list[str] = Field(default_factory=list)


class WorkbookInput(ProposeExcelInputInput):
    """An explicit numeric input, including a required (possibly blank) precondition."""

    version_id: UUID
    expected_old_value: StrictInt | StrictFloat | None
    new_value: StrictInt | StrictFloat = Field(allow_inf_nan=False)

    @model_validator(mode="after")
    def changed(self):
        if self.new_value == self.expected_old_value:
            raise ValueError("Unchanged input")
        return self


class WorkbookScope(ContractModel):
    """Explicit sheet/cell boundary for an authorized model workbook proposal."""

    document_id: UUID
    version_id: UUID
    sheet: str = Field(..., min_length=1, max_length=64)
    cell_ref: str | None = Field(default=None, pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")


# POST /api/matters/{id}/runs | GET /api/runs/{id}
class StartRunRequest(ContractModel):
    workbook: WorkbookInput | None = None
    workbook_scope: WorkbookScope | None = None

    @model_validator(mode="after")
    def scoped(self):
        if self.workbook and (
            self.workbook.document_id != self.target_document_id
            or self.mode != "draft_only"
            or self.authorized_assumptions
            or self.instruction
            or self.workbook_scope
        ):
            raise ValueError("Expected a single scoped workbook edit")
        if self.workbook_scope and (
            self.workbook_scope.document_id != self.target_document_id
            or self.mode != "draft_only"
            or self.authorized_assumptions
            or not self.instruction
        ):
            raise ValueError("Expected a scoped draft_only workbook instruction")
        return self

    instruction: str | None = Field(None, min_length=1, max_length=2000)

    @field_validator("instruction")
    @classmethod
    def plain_text(cls, value):
        if value is not None and (
            not value.strip() or any(not c.isprintable() and c not in "\r\n\t" for c in value)
        ):
            raise ValueError("Expected nonblank plain text")
        return value
    target_document_id: UUID
    authorized_assumptions: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["full", "audit_only", "draft_only"] = "full"


class RunResponse(ContractModel):
    run: WorkflowRun


# GET /api/runs/{id}/events (SSE payload shape)
class SSEEventEnvelope(ContractModel):
    id: int
    event: str
    data: RunEvent


# GET /api/documents/{id}/versions/{v}/review
class ClauseReviewItem(ContractModel):
    anchor: ClauseAnchor
    accepted_text: str
    rejected_text: str
    raw_html: str | None = None
    has_agent_revisions: bool = False
    has_prior_revisions: bool = False
    comments: list[dict[str, Any]] = Field(default_factory=list)
    linked_issue_ids: list[UUID] = Field(default_factory=list)
    cited_span_ids: list[UUID] = Field(default_factory=list)


class DocumentReviewResponse(ContractModel):
    document: DocumentRecord
    version: DocumentVersion
    clauses: list[ClauseReviewItem] = Field(default_factory=list)
    approved_fill_anchors: list[UUID] = Field(default_factory=list)
    edit_dependencies: str | None = None
    download_url: str | None = None


# GET /api/sources/{version_id}/spans/{span_id}
class SpanDetailResponse(ContractModel):
    span: SourceSpan
    document_id: UUID
    filename: str
    source_download_url: str | None = None
    crop_image_url: str | None = None


# GET /api/matters/{id}/ledger | POST /api/issues/{id}/resolve
class MatterLedgerResponse(ContractModel):
    matter_id: UUID
    facts: list[DealFact] = Field(default_factory=list)
    evidence_links: list[EvidenceLink] = Field(default_factory=list)
    issues: list[LedgerIssue] = Field(default_factory=list)
    family_deltas: list[FamilyDeltaTable] = Field(default_factory=list)


class ResolveIssueRequest(ContractModel):
    state: IssueState = IssueState.RESOLVED
    resolution_note: str = Field(..., min_length=1)
    selected_value: Any = None
    evidence_span_ids: list[UUID] = Field(default_factory=list)
    authorize_assumption: bool = False
    expected_state: IssueState | None = None
    expected_decision_id: UUID | None = None
    dependency_fingerprint: str | None = None
    resolved_by: str = "counsel"


class ResolveIssueResponse(ContractModel):
    issue: LedgerIssue
    decision: dict[str, Any] | None = None


# POST /api/editor/config | POST /api/editor/callback (ONLYOFFICE JWT)
class EditorConfigRequest(ContractModel):
    document_id: UUID
    version_id: UUID | None = None
    mode: Literal["edit", "view"] = "view"
    user_id: str = "counsel-1"
    user_name: str = "Deal Counsel"


class EditorConfigResponse(ContractModel):
    document_server_url: str
    config: dict[str, Any]
    token: str


class EditorCallbackRequest(ContractModel):
    key: str
    status: int
    url: str | None = None
    changesurl: str | None = None
    users: list[str] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(default_factory=list)
    token: str | None = None


class EditorCallbackResponse(ContractModel):
    error: int = 0


# POST /api/documents/{id}/exports
class ExportDocumentRequest(ContractModel):
    version_id: UUID | None = None
    target_format: ExportFormat


class ExportDocumentResponse(ContractModel):
    export_document_id: UUID
    blob_sha256: str = Field(..., pattern=SHA256_PATTERN)
    download_url: str
    target_format: ExportFormat
    conversion_report: ConversionReport | None = None
