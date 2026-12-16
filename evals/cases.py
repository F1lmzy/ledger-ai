"""Explicit pytest selectors: collection of unrelated tests must never give a pass."""

INGEST = "backend/core/ingest/tests/test_ingest.py::test_"
WORD = "backend/core/word/tests/test_word.py::test_"
EXCEL = "backend/core/excel/test_excel.py::test_"
CONVERT = "backend/core/conversion/test_conversion.py::test_"
API = "backend/api/tests/test_agent5.py::test_"
INFRA = "backend/workflows/tests/test_infra.py::test_"
CHECK = "evals/checks.py::test_"
GUARD = "backend/tests/test_spa_drafting_guards.py::test_"
INTENT = "evals/intended.py::test_"

CASES = {
    "E01": ("DOCX structural inventory", INGEST + "e01_word"),
    "E02": ("Native PDF facts", INGEST + "e02_e03_term_sheet"),
    "E03": ("Granite scanned PDF", INGEST + "e02_e03_term_sheet",
            INGEST + "live_request_and_rotation"),
    "E04": ("Redlines and styles", WORD + "e04"),
    "E05": ("Prior markup", WORD + "e05_protection_and_comments"),
    "E06": ("Accept / reject oracles", WORD + "e06_independent_oracles"),
    "E07": ("Cross-reference cascade", WORD + "e07"),
    "E08": ("Excel integrity", EXCEL + "e08_e10", EXCEL + "input_guards",
            EXCEL + "shared_string_patch_is_local"),
    "E09": ("Citation gate", INGEST + "e09_gate", "evals/citations.py::test_pdf_comment"),
    "E10": ("Calculated lineage", EXCEL + "e08_e10", EXCEL + "cross_sheet_cached_lineage", EXCEL + "micro_decimal",
            "evals/citations.py::test_excel_comment",
            API + "tool_scope_citation_feedback_and_lineage"),
    "E11": ("Conversion and losses", CONVERT + "e11_mixed", CONVERT + "e11_pdf",
            CONVERT + "digital_pdf"),
    "E12": ("Conflicts and open items", API + "e12_conflict_and_open_item",
            WORD + "open_item", API + "protected_revision_only_commits_anchored_comment"),
    "E13": ("Crash recovery", INFRA + "e13"),
    "E14": ("Concurrent rebase", INFRA + "e14", INFRA + "same_clause_race",
            WORD + "stale_context_rebase"),
    "E15": ("Prompt injection", API + "e15_untrusted_source_never_reaches_model"),
    "E16": ("Full Helioform job", API + "benchmark_native_subset", CHECK + "benchmark"),
    "E17": ("Empty caches and inlineStr", EXCEL + "e17", INGEST + "e17_pre_ingest",
            "backend/core/ingest/tests/test_calc_integration.py::test_e17_live_calc"),
    "E18": ("Mixed PDF routing", INGEST + "e18_mixed"),
    "E19": ("Execution audit", INGEST + "e19_exhibits",
            INGEST + "signature_on_following_receipt_does_not_execute_assignment",
            API + "e19_execution_audit_excludes_unexecuted_events"),
    "E20": ("Family and row deltas", API + "e20_family_swap_and_alias"),
    "E21": ("Claim entailment", "evals/product.py::test_claim", "backend/tests/test_product.py::test_integrated_claim_failure_and_rollback"),
    "E22": ("Decision coverage", "evals/product.py::test_coverage"),
    "E23": ("Post-draft PDF", "evals/product.py::test_pdf"),
    "E24": ("Version lifecycle", "evals/product.py::test_history"),
    "E25": ("Multiple independent slots", "evals/product.py::test_multiple", "backend/tests/test_product.py::test_new_matter_multi_slot"),
    "E26": ("Integrated scan", "evals/product.py::test_scan"),
    "E27": ("No unsupported terms", "evals/product.py::test_missing"),
    "E28": ("Financing reconciliation", "evals/product.py::test_financial", "backend/tests/test_product.py::test_workbook_tools"),
    "E29": ("Citation completeness", "evals/product.py::test_citations"),
    "E30": ("Full product regression", "evals/product.py::test_product"),
    "E31": ("Forum requires counsel", GUARD + "incorporation_does_not_select_forum"),
    "E32": ("Closing conditions", GUARD + "safe_conversion_does_not_set_other_closing_conditions"),
    "E33": ("Exhibit A cell comments", GUARD + "empty_exhibit_comments_have_real_cell_ranges",
            GUARD + "silent_section_agent_does_not_hide_unresolved_schedule_cells"),
    "E34": ("Review comment grouping", GUARD + "grouped_review_keeps_evidence_requests_and_separate_edits",
            INTENT + "review_threads"),
    "E35": ("Signature footer", GUARD + "signature_footer_is_tracked_and_other_modifications_fail",
            INTENT + "actual_footer"),
    "E36": ("Exact permitted changes", INTENT + "exact_changes", INTENT + "detect_unexpected_text"),
}

LIVE = {"E03": CHECK + "live_ocr", "E15": CHECK + "live_llm"}
