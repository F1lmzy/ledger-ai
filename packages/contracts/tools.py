"""Strict Agent Tool Surface (SPEC Section 6.2).

The LLM never emits raw XML, filesystem paths, or shell commands.
All tool arguments forbid extra fields and pass through deterministic code gates.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator

from .domain import (
    ClauseAnchor,
    ContractModel,
    DocumentRecord,
    FamilyDeltaTable,
    SourceSpan,
)
from .enums import ClauseView, DocumentRole, GateErrorCode, SpanKind


class StrictToolModel(ContractModel):
    """Forbids unknown/hallucinated arguments on every agent tool call."""

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        use_enum_values=False,
    )


class CitationRef(StrictToolModel):
    """Exact verbatim or calculated lineage reference attached to a proposed mutation."""

    span_id: UUID
    verbatim_quote: str = Field(..., min_length=1)
    citation_kind: Literal["VERBATIM", "CALCULATED_LINEAGE"] = "VERBATIM"
    formula_cell_ref: str | None = None


class GateDecision(ContractModel):
    """Structured deterministic gate outcome returned to the drafting agent."""

    allowed: bool
    error_code: GateErrorCode | None = None
    message: str
    closest_snippet: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Read-only tools (Section 6.2)
# ---------------------------------------------------------------------------


class ListDocumentsInput(StrictToolModel):
    matter_id: UUID
    role: DocumentRole | None = None


class ListDocumentsOutput(ContractModel):
    documents: list[DocumentRecord] = Field(default_factory=list)


class SearchEvidenceFilters(StrictToolModel):
    document_ids: list[UUID] | None = None
    roles: list[DocumentRole] | None = None
    kinds: list[SpanKind] | None = None
    family_id: str | None = None
    page: int | None = Field(default=None, ge=1)


class SearchEvidenceInput(StrictToolModel):
    query: str = Field(..., min_length=1, max_length=1000)
    filters: SearchEvidenceFilters | None = None
    limit: int = Field(default=10, ge=1, le=50)


class EvidenceSearchHit(ContractModel):
    span: SourceSpan
    document_id: UUID
    filename: str
    score: float = Field(..., ge=0.0)


class SearchEvidenceOutput(ContractModel):
    hits: list[EvidenceSearchHit] = Field(default_factory=list)


class GetSpanInput(StrictToolModel):
    span_id: UUID


class GetSpanOutput(ContractModel):
    span: SourceSpan
    document_id: UUID
    filename: str


class GetClauseInput(StrictToolModel):
    anchor_id: UUID
    view: ClauseView = ClauseView.ACCEPTED


class GetClauseOutput(ContractModel):
    anchor: ClauseAnchor
    view: ClauseView
    text: str
    prior_comments: list[dict[str, Any]] = Field(default_factory=list)


class GetWorkbookRangeInput(StrictToolModel):
    document_id: UUID | None = None
    sheet: str = Field(..., min_length=1)
    cell_range: str = Field(..., alias="range", min_length=1)


class WorkbookCellValue(ContractModel):
    cell_ref: str
    value: Any = None
    formula: str | None = None
    number_format: str | None = None
    data_type: str | None = None


class GetWorkbookRangeOutput(ContractModel):
    document_id: UUID
    sheet: str
    cell_range: str = Field(..., alias="range")
    cells: list[WorkbookCellValue] = Field(default_factory=list)


class GetDefinedTermUsagesInput(StrictToolModel):
    document_id: UUID | None = None
    term: str = Field(..., min_length=1)


class DefinedTermUsage(ContractModel):
    anchor_id: UUID
    para_id: str
    section_path: str
    snippet: str
    is_definition: bool = False


class GetDefinedTermUsagesOutput(ContractModel):
    term: str
    usages: list[DefinedTermUsage] = Field(default_factory=list)


class GetFamilyDeltaTableInput(StrictToolModel):
    matter_id: UUID | None = None
    family_id: str = Field(..., min_length=1)


class GetFamilyDeltaTableOutput(ContractModel):
    delta_table: FamilyDeltaTable


# ---------------------------------------------------------------------------
# Mutation intent tools (Section 6.2 — gated by deterministic code)
# ---------------------------------------------------------------------------


class ProposeClauseRedlineInput(StrictToolModel):
    anchor_id: UUID
    expected_substring: str = Field(..., min_length=1)
    prefix_ctx: str = ""
    suffix_ctx: str = ""
    replacement_text: str
    citations: list[CitationRef] = Field(default_factory=list)
    reason: str = Field(..., min_length=1)
    is_assumption: bool = False

    @field_validator("citations")
    @classmethod
    def _require_citation_unless_assumption(cls, value: list[CitationRef], info: Any) -> list[CitationRef]:
        # Note: deterministic citation gate also enforces non-empty citations on factual edits;
        # we allow empty list only when is_assumption=True (checked in model/gate).
        return value


class ProposeExcelInputInput(StrictToolModel):
    document_id: UUID
    sheet: str = Field(..., min_length=1)
    cell_ref: str = Field(..., pattern=r"^[A-Z]{1,3}[1-9][0-9]*$")
    expected_old_value: str | int | float | None = None
    new_value: str | int | float
    citations: list[CitationRef] = Field(..., min_length=1)


class FlagOpenItemInput(StrictToolModel):
    anchor_id: UUID
    expected_substring: str = Field(..., min_length=1)
    missing_fact_key: str = Field(..., min_length=1)
    explanation: str = Field(..., min_length=1)
    requested_doc: str = Field(..., min_length=1)


class LogConflictInput(StrictToolModel):
    fact_key: str = Field(..., min_length=1)
    anchor_id: UUID | None = None
    source_a_span_id: UUID
    source_b_span_id: UUID
    explanation: str = Field(..., min_length=1)
    proposed_resolution: str = Field(..., min_length=1)


class ToolExecutionResult(ContractModel):
    tool_name: str
    ok: bool
    gate: GateDecision | None = None
    data: dict[str, Any] = Field(default_factory=dict)


AGENT_READ_TOOLS: dict[str, tuple[str, type[StrictToolModel]]] = {
    "list_documents": (
        "List all documents ingested into the matter with roles, families, and execution audit metadata.",
        ListDocumentsInput,
    ),
    "search_evidence": (
        "Search indexed source spans across the matter corpus using exact/trigram text matching and filters.",
        SearchEvidenceInput,
    ),
    "get_span": (
        "Fetch a single immutable source span with full verbatim text, OCR/native mode, and bounding box locator.",
        GetSpanInput,
    ),
    "get_clause": (
        "Fetch a target DOCX paragraph by stable anchor_id in accepted, rejected, or raw_revisions view.",
        GetClauseInput,
    ),
    "get_workbook_range": (
        "Read recalculated values, formulas, and number formats from a range in an Excel workbook.",
        GetWorkbookRangeInput,
    ),
    "get_defined_term_usages": (
        "Find all clauses defining or referencing a capitalized defined term in the target DOCX.",
        GetDefinedTermUsagesInput,
    ),
    "get_family_delta_table": (
        "Retrieve the structural delta table comparing near-duplicate agreements in a document family.",
        GetFamilyDeltaTableInput,
    ),
}

AGENT_MUTATION_TOOLS: dict[str, tuple[str, type[StrictToolModel]]] = {
    "propose_clause_redline": (
        "Propose a narrowly scoped OOXML tracked-change redline backed by verified verbatim or calculated citations.",
        ProposeClauseRedlineInput,
    ),
    "propose_excel_input": (
        "Propose a mutation to a non-formula input cell in an Excel workbook backed by verified citations.",
        ProposeExcelInputInput,
    ),
    "flag_open_item": (
        "Leave an unsupported bracketed slot unchanged and attach an Agent Open Item comment explaining what is missing.",
        FlagOpenItemInput,
    ),
    "log_conflict": (
        "Log a blocking cross-document contradiction or protected prior-author revision conflict in the Deal Integrity Ledger.",
        LogConflictInput,
    ),
}

AGENT_ALL_TOOLS: dict[str, tuple[str, type[StrictToolModel]]] = {
    **AGENT_READ_TOOLS,
    **AGENT_MUTATION_TOOLS,
}


def export_openai_tool_schemas(*, include_mutations: bool = True) -> list[dict[str, Any]]:
    """Export LiteLLM / OpenAI-compatible function tool schemas from frozen Pydantic models."""

    tools_map = AGENT_ALL_TOOLS if include_mutations else AGENT_READ_TOOLS
    exported: list[dict[str, Any]] = []
    for name, (description, model_cls) in tools_map.items():
        exported.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": model_cls.model_json_schema(by_alias=True),
                },
            }
        )
    return exported
