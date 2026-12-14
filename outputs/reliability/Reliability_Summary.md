# Phase 2 — local recovery evidence

**Result:** two PostgreSQL-backed, browser-accessible matters each contained the 38 supplied documents. Both Temporal jobs completed with one new canonical Word version. The interrupted job reused its verified plan after SIGKILL. A second SIGKILL, after publication but before acknowledgement, did not duplicate the publication. The API exposed 58 committed operation events and one completion for each job. This is a review draft, not a signature copy.

[Recovered Word](recovered/Helioform_SPA_Redlined.docx) · [PDF](recovered/Helioform_SPA.pdf) · [issues](recovered/Closing_Issues_List.md) · [comparison](Recovery_Comparison.json) · [timing](Performance_Report.json) · [technical notes and commands](../../docs/phase-2.md)

## What ran

| Check | Result | Evidence |
|---|---|---|
| Offline regression | PASS | `make eval-docker`: [30 passed, 0 failed, 0 blocked](../../evals/latest_results.json). An initial workbook-tools failure exposed the base class shadowing the range reader. The rerun includes the fix. |
| Crash and replay | PASS | [Reference](reference/Run_Summary.json) and [recovered](recovered/Run_Summary.json) used the real API, worker, PostgreSQL, shared disk blobs, Temporal and Writer. [Events](recovered/Events.json) replayed in order from a nonzero SSE cursor. [Versions](recovered/Version_History.json) show one upload and one publication. |
| Browser reconnection | PASS | Chromium opened the queued recovered run, reloaded Activity after start and observed the same run finish with native ledger-ai revisions. [Reconnected](Reconnected.png) · [Completed](Completed.png). |
| Restart and evidence | PASS | [Restart test](Restart_Report.json) restarted PostgreSQL, Temporal, both APIs, the worker and ONLYOFFICE. Inventory, ledger, run and version history remained equal. All 32 distinct citation URL/quote pairs resolved. The same Word and cached PDF bytes downloaded again. Chromium also [rendered the scanned citation](Recovered_Citation.png) from the recovered draft. The reopen time measures the API, not editor warm-up. |
| Concurrent editing | PASS | `make test-concurrency`: [separate API processes](Concurrency_Report.json), two simultaneous Word publications in 0.31 s, one rebase, replay without duplication, overlap returned 409, keep-current recorded, changed evidence blocked the next stale proposal. Reject All restored the fixture. |
| Rollback and branch decisions | PASS | `make test-lifecycle`: [real DB constraint failure and rollback](Lifecycle_Report.json), signed callback replay with substituted download, branch reopen/rejection/promotion, rebase after paragraph insertion and issue resolution retained. |
| Dispatch interruption | PASS | `make test-dispatch`: [Temporal stopped before dispatch](Dispatch_Report.json), API restarted, run request deduplicated, cancellation retained, retry completed, stale evidence produced the expected failed run. |
| Native editor | PASS | `make test-editor`: Chromium opened the supplied SPA, typed and saved text, compared it, reconciled text, refreshed and exported a PDF. A separate real editor session on a drafted SPA [flagged comment changes](Branch_Review_Report.json) and regenerated paragraph IDs. The reviewer applied only the text onto the canonical package. [Compare](Native_Comparison.png) · [Reconciled](Reconciled.png) · [Word](Counsel_Reconciled.docx) · [PDF](Counsel_Reconciled.pdf). |

## Legal and document checks

Both jobs reviewed 407 paragraphs. The **292 decision rows** include 23 direct, 3 calculated, 58 open, 3 conflicting and 205 unchanged. The earlier README recorded 289; the listed categories actually total 292. The comparison uses the generated rows, not a fixed expected count. Zero decision identities were lost or added. The 26 applied edits and 32 open comments produced 58 agent comments. Both packages contained 79 agent revision elements, six prior R. Alvarez revision elements and two prior counsel comments. The 48 citation references, 38 ledger facts and 97 issues (28 blocking) matched. The Word oracle also passed against the original upload and the saved Phase 1 accepted text. Timestamps, generated UUIDs and ZIP metadata are not equality requirements.

## Measurements and qualifications

- Reference: inventory 48 ms; draft 35.36 s; review 241 ms; PDF 4.12 s. The reference had no injected kill, but Temporal retried the publication activity after a heartbeat timeout under concurrent load. Ledger refresh now runs off the event loop.
- Recovered: inventory 28 ms; draft 51.77 s; crash after plan to publication 45.13 s; second crash to workflow completion 10.66 s; review 153 ms; PDF 4.11 s. Database completion precedes Temporal acknowledgement.
- The initial upload driver was interrupted after 19 documents in each matter. The existing matters survived. Full glyph-map hydration caused memory pressure; the implementation now loads compact page-run indexes for drafting and full coordinates for navigation. Uploads resumed from inventory. The reported ingestion times (308 s and 315 s) cover **only the remaining 19 documents** with both matters and the regression suite running concurrently. They are not an end-to-end comparison to the recorded 330 s Phase 1 job. The separate Phase 1 E16 regression took 316 s.
- The recovery runner was executed in stages (`upload(..., resume=...)`, `run`, `restart`) rather than timing a fresh uninterrupted `make eval-reliability`. The component commands were rerun separately. The host API/product/contract subset passed 22 tests, one local LibreOffice skip; Docker covered the workbook path. Frontend build and both mock browser tests passed; the real native test passed separately. The optional full-room file-picker browser test was not run. The corpus entered via HTTP, and browser reconnection used that actual run.

## Remaining boundaries

The tests use separate matters for crash recovery, concurrent mutations and the native editor, not a single continuous all-actions browser recording. No external inference or live Excel editor test ran. An input change invalidates a full agent batch, even if disjoint; counsel splices can rebase. Structural or ambiguous changes do not auto-merge. The editor comparison is not a visual layout oracle. Database projection updates serialize briefly per matter. Uncommitted staged hashes are not garbage-collected. No authentication, tenant isolation, distributed production deployment or disaster recovery certification is implied. Refer to the [operations guide](../../docs/phase-2.md) for the next priorities.
