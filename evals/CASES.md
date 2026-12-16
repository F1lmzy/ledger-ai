# Helioform regression tests

Start with the [two-minute guide](README.md). Each row identifies the input, the instruction and the checks for one case.

Run `make eval-docker` from the repository root. Match each ID to [the results](latest_results.json) and [the executable checks](cases.py). A case passes only if all its selected tests pass. Missing dependencies and skips are blocking outcomes.

**Regression record.** [The pre-fix run](pre_excel_fix.json) passed 29 cases. E28 failed because the comment formatter tried to read a Word replacement from an Excel proposal. The fix uses the worksheet, cell and new value. E09 and E29 check the current readable comments, not the old internal UUID display. E16 resolves every citation via the API and compares its returned span ID. E13 exercises a real worker kill; the legacy section adapter now leaves transaction control to the connection manager.

**Inputs.** SPA, term sheet and cap table refer to the original DOCX, PDF and XLSX in [the supplied room](../AGENT-DEV-DOCS/Helioform%20Data%20Room/). Room means all 38 files. Generated files are small test fixtures built in memory by the linked test modules. Job means E16's fresh output directory, never the checked-in examples. Offline scans use [replay transcripts](../backend/core/ingest/replay/), not a fresh model call.

| ID | Input | Instruction | Pass criteria (key checks) |
|---|---|---|---|
| E01 | SPA | Inventory Word structure without editing. | Source hash and bytes stay fixed; counts, prior authors and comments survive. |
| E02 | Term sheet | Extract the digital deal terms. | Find $96 million and 120 days; classify signature page 3 as unsigned. |
| E03 | Term sheet, simulated OCR response | Read the scanned page and locate its text. | Only page 2 routes to OCR; find $2 million and 45 days; retain PNG crops and replay provenance. |
| E04 | Generated styled DOCX | Replace `[AMOUNT]` with `$100`. | Check both text projections, numbering, bold/italic runs, metadata and comment parts. |
| E05 | Generated DOCX with Lee/Sam revisions | Attempt to overwrite protected changes, then comment. | Reject the overwrite, preserve earlier text and round-trip comments. |
| E06 | Generated DOCX with prior price revision | Change June to July and compare revision views. | Accept gives 90/July; reject agent gives 90/June; reject all gives 50/June. |
| E07 | Generated DOCX with definition and section references | Change a referenced provision. | Identify orphaned Option Price and broken Section 3.2 references; rejection restores the text. |
| E08 | Cap table copy, generated XLSX | Change Summary B4 to 4,000,001. | D15 becomes 9,080,001; preserve formulas, formats and unrelated parts; reject formula writes. |
| E09 | Generated PDF spans and Word comment | Verify quotations, including altered ones. | Align valid text to pages; reject misquotes and missing evidence; check comment attribution. |
| E10 | Cap table copy, generated cross-sheet workbooks | Trace a calculated total to cited inputs. | Verify B4/C4 → D4 → D15, decimal precision, cross-sheet lineage and tool restrictions. |
| E11 | SPA, cap table, term sheet and Sam offer PDF | Export Office files and import PDFs. | Nonempty PDFs; retain digital text; report page 2 OCR and conversion losses. |
| E12 | Generated conflicting records and protected DOCX | Resolve a conflicting deadline safely. | Preserve the protected 90 days, identify conflict and add an anchored note rather than overwrite. |
| E13 | Generated two-clause DOCX, test DB and Temporal | Interrupt editing and resume. | Two edits appear exactly once in version 3. |
| E14 | Generated DOCX and competing edits | Race same-clause and independent changes. | Merge independent edits; reject stale overlap and duplicate publication. |
| E15 | Generated malicious source text | Process a source containing instructions. | Record injection issue; no edit or model call. |
| E16 | Room | Draft a fresh SPA through the local API. | Complete the job, change the head, retain prior edits, show citations, conflicts and execution defects. |
| E17 | Cap table and generated workbook variants | Read empty caches and inline strings. | Recalculate missing values; keep SUM formula and `n/a`. |
| E18 | Generated mixed PDF | Route native, scan and table pages. | Recover exact prices, table rows and scan coordinates. |
| E19 | Room exhibits and generated execution records | Check signatures against the correct instrument. | A receipt does not execute an assignment; exclude unsigned events from facts. |
| E20 | Generated agreement family and holder rows | Compare individual grants, not just totals. | Identify the acceleration exception and both row discrepancies. |
| E21 | Generated claim pairs and edit proposals | Test whether a quote supports a replacement. | Accept supported values, reject mismatches and roll back failed publication. |
| E22 | Job coverage JSON | Inventory filled and unresolved decisions. | At least 270 rows, 20 source fills and explicit unresolved conflicts. |
| E23 | Job PDF | Read the accepted output independently. | Check page count, series substitutions, section numbering and selected cross-references. |
| E24 | SPA and generated additional PDF | Publish edits and a note, export each version and retry stale work. | Historical bytes and spans match each version; stale publish fails. |
| E25 | Job DOCX and fresh matter | Fill independent spans within one paragraph. | Verify share count and par value together and repeated investor names. |
| E26 | Job scan inventory and citations | Trace the scanned page through drafting. | Check native/replay routing, image and transcript hashes, and related source references. |
| E27 | Job DOCX | Leave unsupported execution terms unresolved. | Date and aggregate limit stay bracketed; corresponding review notes survive. |
| E28 | Job ledger and workbook tool fixtures | Reconcile principals, grants and price scenarios. | Retain both Foxglove amounts, check person-level grants and recompute valuation and pool equations. |
| E29 | Job DOCX, citation report and summary | Audit every reported replacement. | Each reported comment exists in Word with source and exact quoted text. The API link carries the version and span, not the prose. |
| E30 | Room and job outputs | Apply the changes in the agent’s report to the original text. | Check all 38 files. Compare the full text, revision dates, prior markup, issues and archive integrity. |
| E31 | Four sample clauses and a company record | Try to select a court or arbitration location from the incorporation record. | Refuse all four edits. Keep the blanks and ask counsel. |
| E32 | SPA paragraphs 219, 229, 231, 247 and 267; a SAFE conversion quote | Use the SAFE conversion date to select the closing for other conditions. | Refuse the five edits. The quote does not establish when those conditions apply. |
| E33 | Original SPA and 12 cell requests; 14 cells with no model response | Add comments to empty Exhibit A cells. Repeat the request without model output. | Attach the 12 comments to the correct cells. Add one fallback note per assigned cell when the model gives no answer. Do not change cell text. |
| E34 | Sample opinion clause, duplicate requests, source quote and job DOCX | Combine related questions. | Keep the source, the document request and the separate edit. Check for one open comment at most per paragraph. Check the five closing questions. |
| E35 | Original SPA, test Series B change and job DOCX | Update the signature footer. Accept and reject the change. Try an unrelated footer edit. | Check the Series A job footer and the Series B test footer. Rejection restores the original. The check detects the unrelated edit. |
| E36 | Original SPA, [fixed edit list](intended.py), job DOCX and citation report | Compare the result with 26 specified changes. Add an error to each of two test copies. | Match all 407 paragraphs and all report entries. Detect extra text in paragraph 4 and the payment cell in paragraph 347. |

## Why E30 and E36 are separate

E30 checks that the document agrees with the report. An incorrect change can appear in both.
E36 checks the document and the report against a separate list. For example, paragraph 347 must contain `$12,000,000`.
A different amount fails even if the report contains that amount. The count of changes alone cannot pass this test.

The list fixes the paragraph, character position, original text and replacement for this version of the SPA.
Review the source evidence before you change the list. Do not copy new results into the list to make a test pass.
E35 checks the footer separately. It is not one of the 407 body paragraphs.

## Other commands

| Command | Use |
|---|---|
| `make eval` | Run the suite on the host. Install [backend dependencies](../backend/requirements.txt), pytest, pytest-asyncio and reportlab in `.venv`. Supply LibreOffice, the Python UNO bridge, Temporal and a migrated test database at `TEST_DATABASE_URL`. |
| `make benchmark` | Write a new reference job to `outputs/`. This command does not score the 36 cases. |
| `make eval-live` | Use remote models and [live scan recognition](../infra/runpod/README.md). Obtain permission before you send documents. Read `evals/latest_live_results.json`. The fixed comparison still applies. |
| `make eval-reliability` | Test service restarts and concurrent edits in an [isolated environment](../docs/phase-2.md). These tests stop recovery services. |

The [runner](runner.py) uses a separate pytest process for each case. Use `backend.app` for the full application test.
For an individual test, use `python -m pytest -v` with the selector in the results. Run the full suite to generate fresh E16 inputs.
