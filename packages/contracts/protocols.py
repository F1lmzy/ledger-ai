"""Cross-agent Python Protocols so all 6 workstreams stay decoupled and testable."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from .domain import (
    BlobRef,
    CascadeWarning,
    ClauseAnchor,
    ConversionReport,
    PdfBoundingBox,
    RedlineVerificationResult,
    SourceSpan,
    WorkflowRun,
)
from .enums import ExportFormat
from .tools import (
    CitationRef,
    GateDecision,
    ProposeClauseRedlineInput,
    ProposeExcelInputInput,
    WorkbookCellValue,
)


@dataclass(frozen=True)
class OcrPageInput:
    page_number: int
    image_png_bytes: bytes
    page_width_pt: float
    page_height_pt: float
    rotation_deg: int = 0
    crop_box: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class OcrBlock:
    doclang_tag: str
    text: str
    bbox_pdf: PdfBoundingBox
    confidence: float | None = None
    is_table: bool = False


@dataclass(frozen=True)
class OcrPageOutput:
    page_number: int
    raw_doclang: str
    blocks: list[OcrBlock]
    model_id: str


@runtime_checkable
class BlobStore(Protocol):
    """Agent 1: Immutable SHA-256 blob storage (Cloudflare R2 or local fsync disk)."""

    async def put_bytes(self, data: bytes, *, content_type: str = "application/octet-stream") -> BlobRef: ...

    async def get_bytes(self, sha256: str) -> bytes: ...

    async def exists(self, sha256: str) -> bool: ...

    async def presign_put(self, object_key: str, *, content_type: str, expires_seconds: int = 900) -> str: ...

    async def presign_get(self, sha256: str, *, expires_seconds: int = 900) -> str: ...


@runtime_checkable
class OcrClient(Protocol):
    """Agent 2: Single-pass granite-docling-v2-2b DocLang OCR adapter."""

    async def process_page(self, page: OcrPageInput) -> OcrPageOutput: ...


@runtime_checkable
class CitationGate(Protocol):
    """Agent 2: Deterministic verbatim + whitespace-normalized citation gate."""

    def verify_citation(self, citation: CitationRef, span: SourceSpan) -> GateDecision: ...

    def verify_redline_citations(
        self,
        proposal: ProposeClauseRedlineInput,
        spans_by_id: dict[UUID, SourceSpan],
    ) -> GateDecision: ...


@runtime_checkable
class WordRedlineEngine(Protocol):
    """Agent 3: lxml OOXML redline compiler, oracle verifier, and cascade analyzer."""

    def extract_anchors(self, docx_bytes: bytes, *, document_id: UUID) -> list[ClauseAnchor]: ...

    def apply_redline(
        self,
        docx_bytes: bytes,
        proposal: ProposeClauseRedlineInput,
        *,
        author: str = "ledger-ai",
        comment_text: str | None = None,
    ) -> tuple[bytes, GateDecision]: ...

    def verify_roundtrip(
        self,
        original_docx_bytes: bytes,
        patched_docx_bytes: bytes,
        *,
        agent_author: str = "ledger-ai",
    ) -> RedlineVerificationResult: ...

    def analyze_cascade(
        self,
        docx_bytes: bytes,
        *,
        source_anchor_id: UUID,
        removed_text: str,
    ) -> CascadeWarning | None: ...


@runtime_checkable
class ExcelEngine(Protocol):
    """Agent 4: Targeted XLSX XML patcher + LibreOffice Calc UNO + Python Decimal verifier."""

    def pre_ingest_recalc(self, xlsx_bytes: bytes) -> tuple[bytes, bool]: ...

    def read_range(self, xlsx_bytes: bytes, *, sheet: str, cell_range: str) -> list[WorkbookCellValue]: ...

    def patch_and_recalc(
        self,
        xlsx_bytes: bytes,
        proposal: ProposeExcelInputInput,
    ) -> tuple[bytes, GateDecision]: ...


@runtime_checkable
class ConversionEngine(Protocol):
    """Agent 4: Headless LibreOffice & PDF->DOCX conversion with Fidelity Loss Manifest."""

    def convert(
        self,
        source_bytes: bytes,
        *,
        source_filename: str,
        target_format: ExportFormat,
    ) -> tuple[bytes, ConversionReport]: ...


@runtime_checkable
class LLMProvider(Protocol):
    """Agent 5: LiteLLM / deterministic Replay drafting provider."""

    async def complete_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
    ) -> dict[str, Any]: ...


@runtime_checkable
class WorkflowOrchestrator(Protocol):
    """Agent 1: Cloudflare Workflows (cloud) / Temporal (local) crash-safe runner."""

    async def start_drafting_run(
        self,
        *,
        matter_id: UUID,
        target_document_id: UUID,
        mode: str = "full",
        authorized_assumptions: dict[str, Any] | None = None,
    ) -> WorkflowRun: ...

    async def get_run_status(self, run_id: UUID) -> WorkflowRun: ...
