# Durable Excel input editing (4E)

## No-key offline flow

No model keys are required for explicit evidence-backed workbook edits:

1. Upload a target workbook (`target_xlsx`) and one or more supporting PDFs (`source_pdf`). Any uploaded `source_xlsx` stays immutable.
2. Open the target `.xlsx` in the browser. `GET /api/documents/{did}/versions/{v}/workbook` lists sheet cells, editability/lock reasons, indexed PDF source spans, applied input history and formula lineage.
3. Choose an editable numeric input cell, enter a replacement value and choose a verbatim PDF citation.
4. Click **Preview change** (`POST /api/documents/{did}/versions/{v}/workbook/preview`). The server runs the same citation, amount, currency, protection, merge and link checks and computes dependent Decimal formula previews without mutating the workbook.
5. Click **Apply input change**. The browser enqueues `POST /api/matters/{mid}/runs` with `mode="draft_only"` and a pinned `workbook` operation (`WorkbookInput`, requiring `version_id` and explicit `expected_old_value`, including `null` for expected blanks).
6. Step 0 verifies the operation and freezes a discriminated `xlsx-v1` checkpoint in PostgreSQL. Step 1 rechecks the current cell state, stages and recalculates the single batch inside the restricted Linux child (`backend/processing.py:workbook` -> `backend/processor.py`), verifies untouched OOXML package parts and independent Decimal lineage, and atomically publishes the new version, recalculated index, lineage metadata, citations and run events.

## Enabled modes and boundaries

- **Offline (no keys):** `audit_only` and explicit `draft_only` single-cell numeric `workbook` edits are enabled. `full` review is Word-only and explicitly disabled in the UI and API (HTTP 422).
- **Authorized model proposals:** `draft_only` with `workbook_scope` (`WorkbookScope`) and `instruction` requires an organization policy of `private` or `remote` (not `disabled` or `replay`). Proposals use `propose_excel_input` only and pass through `enforce_scope`, `verify`, `freeze_inputs` and the same isolated Calc/Decimal publication path.
- **Immutability and recovery:** Prior versions (`GET /api/download/{v1}`) and `source_xlsx` uploads never change. Repeated delivery after a lost acknowledgement publishes once. Evidence drift or cancellation between steps stops publication with no mutation.

## Reproduction

- Calc + Excel + ingestion checks: `.venv/bin/python -m pytest -q backend/core/excel/test_excel.py backend/core/ingest/tests/test_calc_integration.py`
- Contract, guard, checkpoint, preview and scripted-provider scope tests: `.venv/bin/python -m pytest -q backend/workflows/tests/test_workbook.py evals/drafting/test_excel.py`
- Durable PostgreSQL + restricted Calc child rehearsal: `EXCEL_REHEARSAL=1 python -m pytest -q evals/drafting/test_durable_excel.py`
- Browser suite: `cd frontend && npm run build && npx playwright test workbook.spec.ts` (set `REAL_EXCEL=1` and `WORKBENCH_URL` for a live durable stack run).
