"""Contract verification tests for frozen Hour-1 schemas, tools, and SQL DDL."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from packages.contracts import (
    AGENT_ALL_TOOLS,
    AGENT_MUTATION_TOOLS,
    AGENT_READ_TOOLS,
    INIT_MIGRATION_PATH,
    CitationRef,
    ConversionReport,
    DocumentRole,
    EvalCaseResult,
    EvalCaseStatus,
    EvalReport,
    ExecutionAudit,
    ExecutionAuditStatus,
    ExtractionMode,
    FactStatus,
    FlagOpenItemInput,
    GetWorkbookRangeInput,
    GridBoundingBox,
    LogConflictInput,
    PdfBoundingBox,
    PdfSpanLocator,
    ProposeClauseRedlineInput,
    ProposeExcelInputInput,
    SourceSpan,
    SpanKind,
    canonical_payload_hash,
    compute_idempotency_key,
    export_openai_tool_schemas,
    load_init_migration_sql,
    sha256_text,
)
from packages.contracts.scripts.export_schemas import OUTPUT_PATH, build_schema_bundle

EXPECTED_SQL_TABLES = {
    "matters",
    "blobs",
    "documents",
    "document_versions",
    "source_spans",
    "clause_anchors",
    "deal_facts",
    "evidence_links",
    "ledger_issues",
    "edit_ledger",
    "workflow_runs",
    "run_events",
}


def test_init_migration_sql_contains_all_tables_and_extensions() -> None:
    assert INIT_MIGRATION_PATH.exists()
    sql = load_init_migration_sql()

    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm;" in sql
    assert "CREATE EXTENSION IF NOT EXISTS vector;" in sql
    assert "USING GIN (text gin_trgm_ops)" in sql

    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)\s*\(", sql))
    assert EXPECTED_SQL_TABLES.issubset(created)


def test_tool_surface_matches_spec_and_forbids_extra_fields() -> None:
    expected_read = {
        "list_documents",
        "search_evidence",
        "get_span",
        "get_clause",
        "get_workbook_range",
        "get_defined_term_usages",
        "get_family_delta_table",
    }
    expected_mutation = {
        "propose_clause_redline",
        "propose_excel_input",
        "flag_open_item",
        "log_conflict",
    }
    assert set(AGENT_READ_TOOLS) == expected_read
    assert set(AGENT_MUTATION_TOOLS) == expected_mutation
    assert set(AGENT_ALL_TOOLS) == expected_read | expected_mutation

    schemas = export_openai_tool_schemas()
    assert len(schemas) == 11
    assert all(item["type"] == "function" for item in schemas)

    # Reject hallucinated raw XML or shell arguments on mutation tools
    with pytest.raises(ValidationError):
        ProposeClauseRedlineInput(
            anchor_id=uuid4(),
            expected_substring="[Purchase Price]",
            replacement_text="$12,000,000",
            reason="Term sheet price",
            raw_xml="<w:ins/>",  # type: ignore[call-arg]
        )


def test_workbook_range_alias_and_excel_cell_validation() -> None:
    req = GetWorkbookRangeInput.model_validate({"sheet": "Cap Table", "range": "A1:F25"})
    assert req.cell_range == "A1:F25"

    valid_excel = ProposeExcelInputInput(
        document_id=uuid4(),
        sheet="Inputs",
        cell_ref="B12",
        expected_old_value=0,
        new_value=12000000,
        citations=[CitationRef(span_id=uuid4(), verbatim_quote="$12,000,000")],
    )
    assert valid_excel.cell_ref == "B12"

    with pytest.raises(ValidationError):
        ProposeExcelInputInput(
            document_id=uuid4(),
            sheet="Inputs",
            cell_ref="=SUM(A1:A5)",
            new_value=10,
            citations=[CitationRef(span_id=uuid4(), verbatim_quote="10")],
        )


def test_source_span_and_bbox_roundtrip() -> None:
    span = SourceSpan(
        id=uuid4(),
        version_id=uuid4(),
        kind=SpanKind.PDF_OCR_TEXT,
        text="Series A Preferred Stock Purchase Price: $1.25000",
        text_hash=sha256_text("Series A Preferred Stock Purchase Price: $1.25000"),
        locator=PdfSpanLocator(
            page=2,
            bboxes=[
                PdfBoundingBox(
                    page=2,
                    x0=72.0,
                    y0=144.0,
                    x1=540.0,
                    y1=168.0,
                    page_width=612.0,
                    page_height=792.0,
                    rotation=0,
                    grid_bbox=GridBoundingBox(x0=60.0, y0=93.0, x1=451.0, y1=108.0),
                )
            ],
            doclang_tag="paragraph",
        ),
        extraction_mode=ExtractionMode.GRANITE_DOCLING_OCR,
        confidence=0.98,
        verified_against_image=True,
    )
    restored = SourceSpan.model_validate_json(span.model_dump_json())
    assert restored == span


def test_idempotency_key_and_payload_hash_determinism() -> None:
    anchor_id = uuid4()
    h1 = canonical_payload_hash({"b": 2, "a": 1})
    h2 = canonical_payload_hash({"a": 1, "b": 2})
    assert h1 == h2
    assert len(h1) == 64

    k1 = compute_idempotency_key(
        workflow_id="wf-1",
        section_id="sec-2.1",
        anchor_id=anchor_id,
        payload_hash=h1,
    )
    k2 = compute_idempotency_key(
        workflow_id="wf-1",
        section_id="sec-2.1",
        anchor_id=str(anchor_id),
        payload_hash=h2,
    )
    assert k1 == k2
    assert len(k1) == 64


def test_execution_audit_conversion_and_eval_models() -> None:
    audit = ExecutionAudit(
        status=ExecutionAuditStatus.PARTIALLY_EXECUTED,
        has_company_signature=False,
        has_counterparty_signature=True,
        unfilled_brackets=["[Vesting Commencement Date]"],
        is_blank_form_exhibit=False,
        signature_pages=[12],
    )
    assert audit.has_company_signature is False

    report = ConversionReport(
        source_blob_sha256=sha256_text("src"),
        output_blob_sha256=sha256_text("out"),
        source_format="pdf",
        target_format="docx",
        engine="docling-core+pdf2docx",
        page_count=3,
        ocr_pages=[2],
        created_at=datetime.now(timezone.utc),
    )
    assert report.ocr_pages == [2]

    eval_report = EvalReport(
        mode="offline",
        generated_at=datetime.now(timezone.utc),
        total_cases=1,
        passed=1,
        failed=0,
        blocked=0,
        skipped=0,
        cases=[
            EvalCaseResult(
                case_id="E01",
                name="DOCX Structural Inventory",
                status=EvalCaseStatus.PASS,
                duration_ms=42,
                summary="All tracked changes and comments inventoried.",
            )
        ],
    )
    assert eval_report.cases[0].case_id == "E01"

    # Also verify FlagOpenItemInput & LogConflictInput serialize cleanly
    flag = FlagOpenItemInput(
        anchor_id=uuid4(),
        expected_substring="[Closing Date]",
        missing_fact_key="closing_date",
        explanation="Term sheet has no execution date.",
        requested_doc="Closing Checklist",
    )
    conflict = LogConflictInput(
        fact_key="exclusivity_window_days",
        anchor_id=uuid4(),
        source_a_span_id=uuid4(),
        source_b_span_id=uuid4(),
        explanation="Term sheet states 90 days; draft template states 120 days.",
        proposed_resolution="Confirm with counsel whether to adopt 90 days.",
    )
    assert flag.missing_fact_key == "closing_date"
    assert conflict.fact_key == "exclusivity_window_days"
    assert FactStatus.EXECUTION_DEFECT == "execution_defect"
    assert DocumentRole.TARGET_DOCX == "target_docx"


def test_exported_json_schema_is_in_sync() -> None:
    assert OUTPUT_PATH.exists(), "Run export_schemas.py to generate contracts.schema.json"
    on_disk = json.loads(Path(OUTPUT_PATH).read_text(encoding="utf-8"))
    assert on_disk == build_schema_bundle()
