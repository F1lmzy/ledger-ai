# Ledger AI — evidence-backed drafting workbench

**Pearson take-home · Helioform Series A** — Run `make demo` from the extracted folder. Open http://localhost:5173 when the frontend is ready. No API keys, external inference or hosting required.

| Deliverable | Review | Reproduce |
|---|---|---|
| Architecture | [One-page diagram: from source to Word redline](docs/Architecture.pdf) | [Implementation map](#architecture) |
| Finished product | [Five-minute walkthrough](outputs/Review_Walkthrough.mp4) · [Redlined SPA](outputs/Helioform_SPA_Redlined.docx) · [Accepted-view PDF](outputs/Helioform_SPA.pdf) · [Closing issues](outputs/Closing_Issues_List.md) | `make demo` for the workbench · `make benchmark` for the 38-original-file job |
| Evals | [30 cases: inputs, instructions and scoring](evals/CASES.md) · [Latest results](evals/latest_results.json) · [Earlier failure](evals/pre_excel_fix.json) | `make eval-docker` prints one verdict per case |

**Start here:** compare counsel’s 90-day closing window with the term sheet’s 120 days. The agent preserves the earlier revision and flags the dispute. Do not sign the draft as delivered.

### Local setup

Use a private Linux Docker host with Compose v2, Make, Bash and either `uv` or Python 3.12 with venv and pip. Tested on Linux x86-64 with cgroup v2. Internet access is required to install packages and images. Reserve ports 5173, 5432, 7233, 8000, 8082 and 8233. Allow several minutes for the first build. Keep the terminal open: the host broker runs isolated, network-disabled document jobs. Ctrl+C stops the demo and preserves matter volumes.

The full Chromium test took 13.2 minutes on a busy four-core host. It created a matter, ingested all 38 files, checked both revision authors, opened the scanned source and downloaded Word and PDF. The five-minute video skips waiting. Run the evals separately with the demo stopped. The eval stack also binds PostgreSQL and Temporal ports. Run `make down` after the evals to free them. The [manual processor setup](docs/processor.md#linux-quick-start) is for developers using `make up` instead of the demo launcher.

Leave the selector on **Partner / Alder** for this demo. It is a development identity, not authentication. Use only the supplied fictional data.

## Try the transaction

1. Create a matter. Use **Add draft** for the supplied Word file in `AGENT-DEV-DOCS/Helioform Data Room`.
2. Use **Add sources** for the term sheet and the 32 company files other than the four standalone Section 83(b) election forms. Add [the four static copies](docs/static-sources/) instead. The originals contain JavaScript; the browser service rejects them. Poppler `pdftocairo -pdf` removed active content and interactive fields. `pdftotext` returned the same words for all four pairs. These copies are review aids, not proof of filing. Keep the tab open until transfers finish. Check Files for failures.
3. Select the SPA and run **Full review**. Select **Changes & comments**, then **Next review**. Hover over a revision for its author. Open a source chip for the PDF passage or workbook cell. In **Issues**, choose **Inspect crop** for page 2. Approving a fill does not approve distribution.
4. Download the Word redline, closing issues list and PDF. The PDF keeps saved Word REF field results to avoid cross-reference renumbering in Writer. It renders the proposed accepted text, **including prior counsel insertions**, not the revision markup. It neither accepts revisions in Word nor resolves open issues.
5. Reopen the matter from **Recent matters**, or bookmark its URL. **Activity** reconnects to running work and offers cancel, retry, inputs and results. **History** lists immutable versions and review branches.

## Durable local application

Compose runs PostgreSQL, the API, a Temporal development server and a separate drafting worker by default. Use **Run** on the canonical target. Close the browser at any time after uploads finish. For `make demo`, restart the worker with `docker compose -p ledger-pearson restart worker`; do not start a second run to recover. The worker retries interrupted activities, including a committed publication whose acknowledgement was lost. A material input change stops publication: inspect the new evidence before retrying. Keep the PostgreSQL, Temporal and blob volumes together. **Do not use `down -v` to restart.** There is no automatic import of old in-memory sessions.

1. For structured edits, open **History → Counsel amendment**. Specify a unique exact passage and its replacement. The compiler preserves existing protected revisions. A concurrent change may require **Keep current** or **Re-draft clause**.
2. For native review, choose **Edit in ONLYOFFICE** on the draft toolbar. Save in ONLYOFFICE and choose **Back to review**. Wait for the callback in History. Force-save and closing can create separate immutable snapshots.
3. Select a pending version. **Compare with canonical** before promoting, reconciling text or rejecting. Check fields and formatting in the native downloads. Human edits need evidence review. If an editor changes existing comments, prefer text-only reconciliation. Export uses the displayed version.

[Architecture and operations](docs/phase-2.md) · [Durable workbook editing](docs/durable-excel.md) · [Measured recovery and limitations](outputs/reliability/Reliability_Summary.md) · [Recovered Word](outputs/reliability/recovered/Helioform_SPA_Redlined.docx) · [PDF](outputs/reliability/recovered/Helioform_SPA.pdf)

For the supplied transaction, the result is a **review draft, not a signature copy**. The negotiated economics belong in the pricing analysis, not all in the body of an SPA. The optional NVCA provisions, blank execution terms and missing ancillary instruments need legal review.

## Recorded benchmark

The [captioned demo](outputs/Review_Walkthrough.mp4) uses the merged 7B interface. It condenses indexing and worker wait times. At 1:30 review the redlines, 2:07 compare conflicting records, 3:00 inspect the scan and 4:30 review export controls.

| Run | Evidence and result |
|---|---|
| Browser, as filmed | [Word](outputs/browser/Helioform_SPA_Redlined.docx) · [PDF](outputs/browser/Helioform_SPA.pdf) · [Issues](outputs/browser/Closing_Issues_List.md). 38 files including four static copies. 24 proposed edits, 32 open comments, 28 blocking issues. Unconfirmed scan readings remain pending. |
| Offline benchmark, submitted SPA | [Word](outputs/Helioform_SPA_Redlined.docx) · [PDF](outputs/Helioform_SPA.pdf) · [Summary](outputs/Run_Summary.json) · [Citation report](outputs/Citation_Report.json). The isolated test client uses all 38 supplied originals and hash-matched replay. 26 proposed edits, 32 open comments, 28 blocking issues. |

The benchmark fills two additional scan-derived terms: monthly vesting and a four-seat board. These are proposals, not independently verified readings. The browser keeps both open for human review. The benchmark does not relax the browser’s PDF security policy. The exported citation report contains temporary API identifiers; use the running matter for interactive navigation.

The benchmark took 300 seconds. The [coverage inventory](outputs/Draft_Coverage.json) lists 302 decisions across 407 paragraphs: 23 source fills, 3 calculations, 68 open, 3 conflicts and 205 unchanged. Repeated series identifiers count separately. These are not 302 completed edits. The [ledger](outputs/Deal_Integrity_Report.json) tracks 97 issues. Resolve the closing window, Foxglove principal and reversed individual grants before treating pricing scenarios as allocations.

The earlier mixed-model comparison and recovery reports are historical, not results for the new recording. The benchmark command regenerates the top-level transaction documents and reports, not the movie or browser downloads.

## Reproduce and check

| Command | Result |
|---|---|
| `make benchmark-recovery` | Two 38-document API matters, two worker SIGKILLs, restart checks and semantic comparison. Writes `outputs/reliability/`. |
| `make test-concurrency` | Two API processes against shared PostgreSQL, disjoint and overlapping Word edits, replay and stale evidence. |
| `make test-lifecycle` / `make test-dispatch` | Publication rollback, duplicate callbacks, branch promotion and decision persistence / Temporal outage, cancellation and retry. |
| `make test-editor` | Real Chromium + ONLYOFFICE SPA save, reconciliation, refresh and PDF. |
| `make eval-reliability` | Runs the five isolated recovery checks above. Install the host prerequisites in [the operations guide](docs/phase-2.md) first. |
| `make benchmark` | Builds the API image and drives all 38 files through an isolated FastAPI client, including actual Calc/Writer and source navigation. Writes `outputs/`. |
| `make eval-docker` | Full 30-case offline suite, including a new isolated job, test database, Temporal and LibreOffice. Writes `evals/latest_results.json`. A failure **or block** returns nonzero. |
| `make eval` | Host equivalent using `.venv`; requires LibreOffice/PyUNO, test PostgreSQL and Temporal. Missing prerequisites are not a green run. |
| `cd frontend && npm ci && npx playwright install chromium && WORKBENCH_URL=http://localhost:5173 FULL_ROOM=1 npx playwright test tests/transaction.spec.ts` | Run against the running API. Includes a real full-room browser test with source rendering and both downloads. |
| `make benchmark-live OCR_LIVE_PAGE_BUDGET=1 OCR_HTTP_TIMEOUT=260` | Live review and one live OCR request, then content-addressed replay or native fallback. This **mixed** run writes `outputs/live/` separately. Omit the budget for a fully live attempt. |
| `.venv/bin/python -m evals.compare` | Compare existing offline and mixed packages without new inference. Saves `evals/benchmark_comparison.json`. |
| `make eval-live` | Host suite with additional live probes. Export model and OCR settings first. Writes `evals/latest_live_results.json` separately. |

The benchmark needs the original folder, not a ZIP. Expect roughly 2–6 minutes locally for the offline data room, depending on CPU and competing jobs. The test runner makes a new temporary directory, so stale artifacts cannot satisfy the later cases. E13–14 remain the fast component checks. The separate reliability suite exercises real service boundaries and restarts.

### Live settings

Only use external inference where document disclosure is authorized. Configure `OCR_BACKEND=vllm` and either `OCR_VLLM_BASE_URL` or `RUNPOD_ENDPOINT_ID` with `RUNPOD_API_KEY`. The Granite Docling client requests structured output with location tokens. Use `DEEPSEEK_API_KEY` for the default DeepSeek chat model or `LLM_MODEL` and `LLM_API_KEY` for another LiteLLM model. LiteLLM keeps provider-specific settings out of the editing and verification code. Durable uploads default to replay. [Authorized scan OCR and image review](docs/scan-review.md) use separate API settings. Browser instructions support a separate [policy-controlled advisory](docs/durable-inference.md), defaulting to replay. The live settings above apply only to the isolated benchmark adapter. Never commit secrets.

The local Word planner uses the same rule-based decisions and citation gate in both modes. The model reviews a compact fact/conflict/slot digest for counsel questions; it does not rewrite the document. These questions are advisory, not verified evidence. The separate tool loop remains available for live workbook operations. There is no inferred instruction to change the uploaded source cap table. The range reader uses a staged, recalculated copy. The mutation test uses an explicit input proposal against a disposable target workbook.

Replay keys are SHA-256 of the rendered PNG at the default 160 DPI. The term-sheet transcript is the supplied DocLang fixture; four **partial** tax-form transcripts identify the blank form and signature region only. They do not establish an election or filing. Additional hash-named transcripts may be supplied via `OCR_REPLAY_DIR` on the host. Missing digital-table replay preserves native glyph coordinates. A missing scan produces a source warning, never guessed OCR. Inspect the crop: replay and live text are not independently certified. OCR service latency can dominate live runs. The optional request budget is scoped to the OCR client, so use it only for isolated benchmark processes.

## Architecture

```mermaid
flowchart LR
    UI[React review + PDF.js] --> API[FastAPI]
    API --> PG[(PostgreSQL: workspace + queued runs)]
    PG --> D[Dispatcher → Temporal → worker]
    D --> L
    UI --> O[ONLYOFFICE]
    O --> B2[Signed save → branch → human review]
    B2 --> V
    V --> PG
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

**Why the ledger:** aggregate totals can agree even when the wrong person received the award. Reconciling holders and instruments before filling a template exposes exactly those errors. The closing list ties those differences, missing execution evidence and counsel requests to the draft. I cut a custom rich-text editor and general-purpose legal drafting to make time for this check. ONLYOFFICE handles native editing; targeted rules handle the SPA.

- `backend/api/state.py` stages and indexes a fresh version before publish. Word batches use one source coordinate system, apply nonoverlapping operations right-to-left, and compare independent accepted/rejected projections and prior XML. Reject agent-only returns the original accepted view. Word Reject All also rejects the earlier counsel edits.
- [Exhibit A review and synthetic rehearsal](docs/financing-review.md) covers decision-aware pricing, residuals and pending purchaser schedules.
- `backend/core/ledger/{financing,report}.py` extract evidenced financing terms and compute **illustrative** post-money cap scenarios. Confirm signed principal, pool definitions, current holdings, round size and rounding before pricing. The calculator deliberately does not solve arbitrary discount/MFN instruments.
- `backend/core/agent/{pipeline,plan}.py` inventory bracket starts, counsel revisions and the ordinary purchase schedule. Some rows describe outer optional blocks rather than discrete blanks. Counts are dispositions, not proof every legal election was made. Unpriced conversion shares and unknown signers remain unresolved. No destructive tranche deletion is inferred from silence.
- `backend/core/evidence/claims.py` validates scalar equivalence, some legal roles and contiguous names. This is not a general entailment or execution-status oracle. Unrecognized language, conflicting roles, stale snapshots and similarly named entities require counsel. Only unambiguous, explicitly authorized literal placeholders may be assumed.
- `outputs/Run_Summary.json`, `Draft_Coverage.json`, `Citation_Report.json` and `Deal_Integrity_Report.json` record review context. Durable matter URLs resolve against immutable versions. The isolated Phase 1 benchmark still uses temporary IDs. Document hashes identify the originals.

## Scope and next work

The workbench projects text, not Word pagination. Use native Word to review layout, formatting, fields, cross-references and counsel comments. Compose routes callbacks and downloads over its internal network. Set ONLYOFFICE_PUBLIC_URL for non-default browser addresses. ONLYOFFICE CE has AGPL licensing implications. PDF-to-Word is best effort; consult the conversion loss manifest.

**Model choice:** deterministic rules make the redlines reproducible. Granite Docling supplies location tokens that support scan navigation. DeepSeek Chat handles short advisory questions through a replaceable API, without authority to publish. The offline scan fixture is manually transcribed. Passing the replay checks does not establish live OCR accuracy. The [live scan study](docs/scan-review.md) records failures on rotated input.

**Cuts and next steps:** no in-place PDF editing or general-purpose conversion fidelity guarantee. PDF import can lose layout, forms, fonts and table structure. The browser draft is a projection, not a page-for-page rendering. Next, verify every scan-derived term against its image and complete the purchase schedule once counsel confirms the inputs.

### Separate deployment work

[Release certification](docs/release-certification.md) · [Staging & upgrade](docs/staging.md) · [Observability](docs/observability.md) · [Quality policy](docs/quality-policy.md) · [Cloudflare runbook](infra/cloudflare/README.md). Hosting is outside this submission. Map ownership before upgrading older matters.

The local stack exercises multi-tenant policy without authenticating people. Staging requires verified Cloudflare Access assertions, managed PostgreSQL with verified TLS, private R2 and service credentials. The release gate is still closed.
