# Helioform evaluation cards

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
| E30 | Room and job outputs | Reconstruct the intended accepted text independently. | All 38 files accounted for; replay edits against original offsets; compare full text, dates, issues and archive integrity. |
