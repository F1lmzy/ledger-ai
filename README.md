# Ledger AI — evidence-backed drafting workbench

**Start:** from this directory, run `make up` with Docker Compose v2. Open http://localhost:5173 once the frontend has installed its packages. Check the backend, database, Temporal and office service with `make doctor`. The local stack needs no model keys by default. Allow several minutes for the initial build. Do not expose the development services to the internet.

## Try the transaction

1. Create a matter. Use **Add draft** for the supplied Word file in `AGENT-DEV-DOCS/Helioform Data Room`.
2. Use **Add sources** for the term sheet and all 36 files inside `Series A Data Room`. Multiple selections queue while earlier files index. Check the Files tab for upload failures.
3. Select the draft, choose **Full review**, and run. Use **Changes & comments** for the annotated paragraphs. Hover over revisions for the author. Follow a numbered reference to a source, cell or highlighted PDF passage. Compare original records in Integrity and Issues.
4. Download the Word redline, closing issues list and PDF. The PDF keeps saved Word REF field results to avoid cross-reference renumbering in Writer. It renders the proposed accepted text, **including prior counsel insertions**, not the revision markup. It neither accepts revisions in Word nor resolves open issues.
5. Keep the downloads. The application index, matters and review decisions are process-local. Restarting the API loses those sessions, even if the content-addressed blobs survive. Do not enable the incomplete durable section handler.

For the supplied transaction, the result is a **review draft, not a signature copy**. The negotiated economics belong in the pricing analysis, not all in the body of an SPA. The optional NVCA provisions, blank execution terms and missing ancillary instruments need legal review.

## Recorded benchmark

Open [the redline](outputs/Helioform_SPA_Redlined.docx), [the accepted-view PDF](outputs/Helioform_SPA.pdf) and [the closing list](outputs/Closing_Issues_List.md) together. The [five-minute walkthrough](outputs/Review_Walkthrough.mp4) cuts out indexing wait time. It shows an earlier build of the same workflow; the Integrity panel now shows conflicting values side by side. The benchmark command regenerates the documents and reports, not the video.

The 38-file offline job took 330 seconds. Of 289 inventoried decisions across 407 paragraphs, 23 used direct evidence and 3 used calculations. The remaining 58 open, 3 conflict and 205 unchanged entries are **not** completed edits. Repeated series identifiers count separately. The 32 agent comments group related decisions. The ledger separately tracks 97 issues, including 28 blocking flags. These counts do not measure legal sufficiency.

Resolve the 90/120-day window, the competing Foxglove amounts and the reversed individual option grants first. Do not use the pricing scenarios as definitive allocations. The mixed run took 374 seconds and used 3,753 chat tokens; provider cost was unavailable. Both runs yielded the same accepted text. See [comparison checks](evals/benchmark_comparison.json). The offline suite passed all 30 cases. After further PDF outline adjustments, both PDFs were regenerated and checked against the saved jobs. The checks cover selected labels and references, not a page-by-page Word layout certification.

## Reproduce and check

| Command | Result |
|---|---|
| `make benchmark` | Builds the API image and drives all 38 files through an isolated FastAPI client, including actual Calc/Writer and source navigation. Writes `outputs/`. |
| `make eval-docker` | Full 30-case offline suite, including a new isolated job, test database, Temporal and LibreOffice. Writes `evals/latest_results.json`. A failure **or block** returns nonzero. |
| `make eval` | Host equivalent using `.venv`; requires LibreOffice/PyUNO, test PostgreSQL and Temporal. Missing prerequisites are not a green run. |
| `cd frontend && npm ci && npx playwright install chromium && REAL_API=1 FULL_ROOM=1 npm test` | Run against the running API. Includes a real full-room browser test with source rendering and both downloads. |
| `make benchmark-live OCR_LIVE_PAGE_BUDGET=1 OCR_HTTP_TIMEOUT=260` | Live review and one live OCR request, then content-addressed replay or native fallback. This **mixed** run writes `outputs/live/` separately. Omit the budget for a fully live attempt. |
| `.venv/bin/python -m evals.compare` | Compare existing offline and mixed packages without new inference. Saves `evals/benchmark_comparison.json`. |
| `make eval-live` | Host suite with additional live probes. Export model and OCR settings first. Writes `evals/latest_live_results.json` separately. |

The benchmark needs the original folder, not a ZIP. Expect roughly 2–6 minutes locally for the offline data room, depending on CPU and competing jobs. The test runner makes a new temporary directory, so stale artifacts cannot satisfy the later cases. E13–14 exercise the storage/workflow components, **not** process recovery of a UI session.

### Live settings

Only use external inference where document disclosure is authorized. Configure `OCR_BACKEND=vllm` and either `OCR_VLLM_BASE_URL` or `RUNPOD_ENDPOINT_ID` with `RUNPOD_API_KEY`. The Granite Docling client requests structured output with location tokens. Use `DEEPSEEK_API_KEY` for the default DeepSeek chat model or `LLM_MODEL` and `LLM_API_KEY` for another LiteLLM model. LiteLLM keeps provider-specific settings out of the editing and verification code. Start the browser stack in live mode with `EVAL_MODE=live make up`. Never commit secrets.

The local Word planner uses the same rule-based decisions and citation gate in both modes. The model reviews a compact fact/conflict/slot digest for counsel questions; it does not rewrite the document. These questions are advisory, not verified evidence. The separate tool loop remains available for live workbook operations. There is no inferred instruction to change the uploaded source cap table. The range reader uses a staged, recalculated copy. The mutation test uses an explicit input proposal against a disposable target workbook.

Replay keys are SHA-256 of the rendered PNG at the default 160 DPI. The term-sheet transcript is the supplied DocLang fixture; four **partial** tax-form transcripts identify the blank form and signature region only. They do not establish an election or filing. Additional hash-named transcripts may be supplied via `OCR_REPLAY_DIR` on the host. Missing digital-table replay preserves native glyph coordinates. A missing scan produces a source warning, never guessed OCR. Inspect the crop: replay and live text are not independently certified. OCR service latency can dominate live runs. The optional request budget is scoped to the OCR client, so use it only for isolated benchmark processes.

## Architecture

```mermaid
flowchart LR
    UI[React review + PDF.js] --> API[FastAPI / local matter lock]
    API --> I[Code: validate and index immutable uploads]
    I --> P[Native PDF or DocLang replay]
    I --> M[Model: Granite OCR]
    I --> X[Code: Excel XML + UNO + Decimal]
    I --> W[Code: Word paragraphs + existing revisions]
    P & M & X & W --> L[Deal Integrity Ledger]
    L --> A[Code: clause decisions + grouped open items]
    A --> R[Optional model: advisory review]
    L --> T[Live model: constrained workbook tools]
    A & T --> G[Code: scope + exact quote + claim + dependencies]
    G --> B[Word batch or Excel patch + verification]
    B --> V[Stage, reindex, refresh ledger, switch head]
    V --> UI
    V --> E[Writer accepted-copy PDF / downloads]
    R --> Q[Counsel issues]
    L --> Q
    Q --> UI
```

**Why the ledger:** aggregate totals can agree even when the wrong person received the award. Reconciling holders and instruments before filling a template exposes exactly those errors. The closing list ties those differences, missing execution evidence and counsel requests to the draft. That took priority over distributed editing and a custom rich-text editor.

- `backend/api/state.py` stages and indexes a fresh version before publish. Word batches use one source coordinate system, apply nonoverlapping operations right-to-left, and compare independent accepted/rejected projections and prior XML. Reject agent-only returns the original accepted view. Word Reject All also rejects the earlier counsel edits.
- `backend/core/ledger/{financing,report}.py` extract evidenced financing terms and compute **illustrative** post-money cap scenarios. Confirm signed principal, pool definitions, current holdings, round size and rounding before pricing. The calculator deliberately does not solve arbitrary discount/MFN instruments.
- `backend/core/agent/{pipeline,plan}.py` inventory bracket starts, counsel revisions and the ordinary purchase schedule. Some rows describe outer optional blocks rather than discrete blanks. Counts are dispositions, not proof every legal election was made. Unpriced conversion shares and unknown signers remain unresolved. No destructive tranche deletion is inferred from silence.
- `backend/core/evidence/claims.py` validates scalar equivalence, some legal roles and contiguous names. This is not a general entailment or execution-status oracle. Unrecognized language, conflicting roles, stale snapshots and similarly named entities require counsel. Only unambiguous, explicitly authorized literal placeholders may be assumed.
- `outputs/Run_Summary.json`, `Draft_Coverage.json`, `Citation_Report.json` and `Deal_Integrity_Report.json` record review context. Span URLs resolve in the originating session; use filenames, quotations and locators outside it. Document hashes identify the originals.

## Scope and next work

The workbench projects text, not Word pagination. Use native Word to review layout, formatting, fields, cross-references and counsel comments. ONLYOFFICE branch editing needs a separately configured reachable callback and save adapter; it is not required for the structured review and download path. ONLYOFFICE CE has AGPL licensing implications. PDF-to-Word is best effort; consult the conversion loss manifest.

Next: persist matter/version/evidence and issue relationships transactionally in PostgreSQL, wire the Temporal section handler to the verified batch boundary with idempotent recovery, then add clause-level concurrency and branch merge tests. Harden authentication, retention, provider privacy and observability before production use.
