# ledger-ai — Unified Technical Specification

**Product:** General-purpose, evidence-first AI legal drafting and document orchestration workbench for Word (`.docx`), Excel (`.xlsx`), and PDF (`.pdf`, native & scanned).

**Build Strategy:** 3-day execution using **6 parallel coding agents** operating against frozen interface contracts.

**Hosting & Deployment:** **Cloudflare Containers** (production cloud deployment via `wrangler deploy`) + **Local Docker Compose** (`docker compose up --build` / `make up` for local dev and offline evals).

**Reference Benchmark:** Evaluated end-to-end on the **Helioform Series A Stock Purchase Agreement** data room alongside synthetic multi-domain fixtures.

## 1. Executive Decision & Product Scope

Build **ledger-ai**, an **evidence-first, crash-safe legal drafting workbench** that combines deterministic document engineering with disciplined LLM legal reasoning. Given *any* target document (`.docx` or `.xlsx`) and *any* supporting source corpus (`.pdf`, `.docx`, `.xlsx`), the model researches the deal, extracts facts, and proposes narrowly scoped typed operations; **plain deterministic code** handles every byte of parsing, arithmetic, citation verification, XML splicing, cross-reference checking, locking, and persistence.

### Differentiator (Requirement #9 — "Your Own Feature")

**Deal Integrity Ledger & Cross-Document Conflict Engine:** Before and during drafting, the system builds a domain-agnostic relational graph linking every extracted fact or commercial term to its immutable source spans, Excel calculation lineage, dependent clauses, and cross-document contradictions (e.g., term sheet vs. draft template defaults, conflicting prior counsel redlines, row-level cap-table vs. board-consent mismatches, unexecuted agreements/exhibits, or missing supporting records). It also performs **Defined-Term & Cross-Reference Cascade Analysis** whenever optional or structural blocks are modified or struck.

### Product Capabilities

* **Core Engine (P0 — Release Gate):** Native OOXML tracked changes (`<w:ins>`/`<w:del>`) + anchored comments preserving all prior authors' markup; single-pass structured local OCR via **`ibm-granite/granite-docling-v2-2b`** for any scanned page or borderless table; pre-ingestion Excel recalculation + input-only XML patching + LibreOffice Calc UNO recalculation; exact verbatim citation gate with whitespace-normalized token alignment and click-to-jump UI; Deal Integrity Ledger with row-level reconciliation & execution-status auditing; DOCX/XLSX→PDF and best-effort PDF→DOCX with Fidelity Loss Manifest; 20-case automated eval suite (`make eval`).

* **Production & Cloud Layer (P1 — Built via Parallel Agents):** **Cloudflare Containers** production hosting (Workers + Durable Objects + R2 + Hyperdrive + Cloudflare Workflows), Temporal local durable execution (`SIGKILL` resumability), clause-level OCC concurrency, stable `w14:paraId` + semantic fingerprint anchors, ONLYOFFICE browser editor + `pdf.js` bbox viewer, Template-Family Diffing, and Defined-Term/Cross-Reference Cascade checks.

## 2. General Document Invariants & Drafting Rules

Every engine component is built to handle arbitrary real-world legal documents without hardcoded document assumptions:

1. **Arbitrary Prior Markup & Comments (DOCX):**

   * Target Word documents may already contain tracked changes (`<w:ins>`, `<w:del>`), comments, footnotes, endnotes, headers/footers, Word field codes (`<w:instrText>`), bookmarks, and complex tables from prior authors.

   * **Rule:** Never silently overwrite, accept, or reject pre-existing revisions from other authors. If a proposed edit overlaps a prior revision, flag it as a blocking **Cross-Document Conflict** in the Deal Integrity Ledger, attach an anchored comment citing the conflicting source, and queue an explicit branch resolution.

2. **Per-Page Mixed Native/Scanned PDFs & Borderless Tables:**

   * Real data-room PDFs routinely embed single raster-scanned pages (e.g., tax forms, wet-ink signature pages) inside otherwise native digital PDFs, include blank exhibit divider pages with zero images, and format schedules as borderless whitespace tables.

   * **Rule:** Evaluate scan and table triggers **per page**, never per document. Route a page to `ibm-granite/granite-docling-v2-2b` only when `(image_area_ratio > 0.25 and native_chars < 150)` or when a borderless tabular layout is detected—avoiding wasted GPU calls on blank divider pages while capturing embedded scans and borderless schedules cleanly.

3. **Execution-Status, Blank-Form & Unfilled-Bracket Auditing:**

   * Data-room files frequently contain partially executed agreements (e.g., counterparty signed, company signature blank), unexecuted exhibits (IP assignments, receipts), blank attached forms (tax elections), or leftover `[bracketed]` placeholders inside "executed" agreements.

   * **Rule:** Classify every ingested document and exhibit with deterministic + LLM execution metadata (`has_company_signature`, `has_counterparty_signature`, `unfilled_brackets[]`, `is_blank_form_exhibit`). Never treat an unexecuted form exhibit as a completed legal event, and flag missing signatures or unfilled brackets as `EXECUTION_DEFECT` issues in the Deal Integrity Ledger.

4. **Bracket Discipline & Missing Evidence:**

   * Legal templates contain `[bracketed]` fill-in slots, optional clauses, and drafting notes.

   * **Rule:** Never fabricate missing facts (e.g., execution dates, unstated dollar caps, missing signatories, or absent data-room records). Leave unsupported placeholders bracketed and attach an `Agent Open Item` comment explaining what is missing. If the user explicitly authorizes an assumption, tag it as `Agent Assumption`.

5. **Template-Family Diffing & Row-Level Reconciliation:**

   * Data rooms often contain families of 95%+ identical documents (e.g., multiple founder stock purchase agreements, option grants, or SAFEs) where top-$k$ RAG floods context with duplicate boilerplate and misses per-party differences. Similarly, summary schedules (like cap tables) can match aggregate totals while swapping individual holder amounts.

   * **Rule:** Group high-similarity files into **document families** and extract a per-document structural delta table (parties, counts, dates, vesting/acceleration terms, execution status). Reconcile summary schedules against underlying records **by `(holder_name, security_type, share_count/amount)`** with fuzzy entity aliasing for minor signature typos, flagging any row-level discrepancy as `BLOCKING`.

6. **Structural Deletions & Cross-Reference Integrity:**

   * Striking an optional clause or section can orphan defined terms and break internal section references throughout a contract.

   * **Rule:** Every structural edit runs through the deterministic **Defined-Term & Cross-Reference Cascade Analyzer** to surface every downstream clause that references a removed or altered term.

7. **Arbitrary Spreadsheets & Financial Models (XLSX):**

   * Workbooks may ship with empty cached formula values (`<v />` blank with `fullCalcOnLoad="1"`), inline strings (`t="inlineStr"`) with no `xl/sharedStrings.xml`, blank divider columns/rows inside `SUM` ranges, mixed `'n/a'` strings in numeric columns, and micro-decimal prices (`$0.00001`).

   * **Rule:** On ingestion, if any formula cell lacks a cached value, run LibreOffice Calc UNO `calculateAll()` on a staging copy before indexing. Support both `inlineStr` and `sharedStrings.xml`, mutate validated input cells only, recalculate via Calc UNO, and cross-check derived values with Python `Decimal`.

8. **Reference Benchmark Dataset (Helioform Series A):**

   * For take-home evaluation and demo verification, the system is run end-to-end against the **Helioform Series A** corpus (51-page NVCA SPA draft with prior counsel revisions/comments, 3-page Term Sheet with a scanned Page 2, and the Data Room). If any expected source files are absent from a matter, ingestion marks them `SOURCE_MISSING` and leaves dependent slots bracketed rather than guessing.

## 3. Unified Production-Grade Stack

| Layer | Technology | Rationale |
| --- | --- | --- |
| **Cloud Hosting** | **Cloudflare Containers + Workers + Durable Objects + R2 + Hyperdrive + Workflows** | Serverless container execution at the edge with zero-cold-start Workers routing, single-threaded per-matter Durable Object coordination, and S3-compatible R2 blob storage. |
| **API & Backend** | Python 3.12, FastAPI, Pydantic v2, Uvicorn | Typed tool schemas, SSE streaming, native XML/PDF/Excel ecosystem. |
| **Database & Search** | **PostgreSQL 16 + `pg_trgm` + `pgvector`** (Managed Postgres via **Cloudflare Hyperdrive** / Local Docker) | Supports concurrent multi-session OCC locks (`pg_advisory_xact_lock`), exact substring/trigram search for citation verification, and optional hybrid retrieval. |
| **Blob Storage** | **Cloudflare R2** (Production) / Content-addressed local disk (`fsync` + atomic rename) | Immutable SHA-256 blobs; unified `BlobStore` interface switches cleanly between R2 and local filesystem. |
| **Durable Workflows** | **Cloudflare Workflows** (Cloud) / **Temporal** (Local Dev Server) | Crash-safe per-section execution with resumable replay and zero duplicate commits. |
| **DOCX Engine** | Custom `zipfile` + `lxml` OOXML Compiler | Direct manipulation of `word/document.xml` & `word/comments.xml`; untouched ZIP members stay byte-identical. |
| **Excel Engine** | Targeted XLSX XML Patcher (`inlineStr` & `sharedStrings` aware) + **LibreOffice Calc UNO `calculateAll()`** + Python `Decimal` | Pre-ingestion recalc for empty caches; preserves formulas, styles, and number formats; real Calc recalculation in an isolated profile; independent `Decimal` cross-check. |
| **PDF & Scan Pipeline** | **`pdfplumber` + `pypdfium2` + `ibm-granite/granite-docling-v2-2b` (`docling-core`)** | 100% Apache-2.0 / permissive stack (avoids PyMuPDF AGPL). `granite-docling-v2-2b` converts scanned pages and borderless tables in a single pass into structured **DocLang** XML with native element types, OTSL tables, reading order, and $512 \times 512$ bounding boxes. |
| **Conversion** | Headless LibreOffice (`soffice`, isolated `UserInstallation`, pinned metric-compatible fonts) + `docling-core` / `pdf2docx` | Faithful DOCX/XLSX→PDF; best-effort PDF→DOCX paired with an automated `conversion_report.json` Fidelity Loss Manifest. |
| **Browser Workbench** | **React 19 + TypeScript + Vite + Tailwind** (Cloudflare Workers Static Assets) + **ONLYOFFICE Docs CE** + **`pdfjs-dist`** | Split-pane legal workspace: ONLYOFFICE for native Word/Excel viewing & branch editing; `pdf.js` for exact bbox citation highlighting; fallback structured HTML review pane if ONLYOFFICE is disabled. *(Note: ONLYOFFICE CE is AGPL-3.0; explicitly flagged in README for commercial licensing in enterprise deployment.)* |
| **LLM Routing** | **`LiteLLM` abstraction** (configurable primary drafting model + deterministic Replay Provider for offline CI) | Avoids vendor lock-in for legal reasoning; lets evaluators swap OpenAI/Anthropic/Gemini via `.env` and run `make eval` offline with zero API cost. |

## 4. System Architecture (`[MODEL]` vs. `[CODE]`)

```mermaid
flowchart TB
    subgraph Edge ["0. Cloudflare Edge Gateway [CODE]"]
        CFW["Cloudflare Worker\nReact Static Assets + API Router"]
        DO["MatterCoordinatorDO\nSingle-Threaded OCC Lock & SSE Hub"]
        R2[(Cloudflare R2\nImmutable SHA-256 Blobs)]
    end

    subgraph Ingestion ["1. Deterministic Ingestion & Structured OCR [CODE + VLM]"]
        FS[(Matter Corpus\nTarget DOCX/XLSX +\nSource PDFs/DOCX/XLSX)] --> PDFP["PDF Parser [CODE]\npdfplumber + pypdfium2\nFooter/DMS Stripper"]
        PDFP -->|Per-page scan or\nborderless table| OCR["Structured OCR [MODEL + CODE]\nibm-granite/granite-docling-v2-2b\n-> DocLang XML + 512x512 BBoxes\n-> docling-core PDF Coord Mapper"]
        FS --> XLP["Excel Inspector [CODE]\nPre-Ingest Calc UNO Recalc\ninlineStr/sharedStrings + Formats"]
        FS --> DOCP["OOXML Parser [CODE]\nlxml + w14:paraId Anchors\n+ Defined-Term Graph"]
        PDFP & OCR & XLP & DOCP --> AUDIT["Execution & Family Analyzer [CODE + MODEL]\nSignatures, Blank Forms, Unfilled Brackets\n+ Template-Family Delta Tables"]
        AUDIT --> DB[(PostgreSQL 16 via Hyperdrive\nSpans, Clause Graph, Ledger)]
    end

    subgraph Orchestrator ["2. Durable Orchestration & Concurrency [CODE]"]
        WF["Cloudflare Workflows / Temporal\nCrash-Safe Per-Section Activities"]
        LOCK["OCC Lock & Anchor Manager\nMatterCoordinatorDO / pg_advisory_xact_lock"]
    end

    subgraph Reasoning ["3. Legal Reasoning & Hard Verification Loop"]
        RECON["Phase A: Deal Integrity Ledger [MODEL + CODE]\nRow-level reconciliation, execution defects,\nconflicts & missing docs"]
        CALC["Phase B: Spreadsheet Engine [CODE]\nTargeted XLSX patch -> Calc UNO calculateAll()\n-> Python Decimal Oracle"]
        DRAFT["Phase C: Clause Drafting Agent [MODEL]\nStrict JSON tool calls:\npropose_redline / flag_open_item"]
        GATE["Citation & Policy Gate [CODE]\n1. Whitespace-normalized exact quote check\n2. Protected-revision overlap check\n3. Cross-reference cascade check"]
        RECON --> CALC --> DRAFT --> GATE
        GATE -.->|Structured rejection| DRAFT
    end

    subgraph PatchEngine ["4. Surgical Patch & Conversion Engine [Cloudflare Container: CODE]"]
        XML["OOXML Redline Compiler\n<w:ins>/<w:del>/<w:comment>\nPreserves prior authors' markup"]
        INV["Independent Round-Trip Oracle\nAccept/Reject projections +\nUntouched ZIP hash check"]
        CONV["Headless LibreOffice + docling-core/pdf2docx\nDOCX/XLSX -> PDF\nPDF -> DOCX + Loss Manifest"]
        XML --> INV --> CONV
    end

    subgraph UI ["5. Legal Workbench UI [Browser]"]
        OO["ONLYOFFICE Container\n(Review Branches)"]
        PDFV["PDF.js Evidence Viewer\n(Exact BBox Highlights)"]
        DRAWER["Deal Integrity & Citation Drawer\n(Click Citation -> Jump to Source)"]
    end

    CFW --> DO --> WF --> RECON
    R2 <--> Ingestion
    R2 <--> PatchEngine
    GATE -->|Approved Op Batch| LOCK --> XML
    CONV --> UI
    DB --> UI
```

## 5. Multi-Agent Parallel Build Plan (6 Non-Overlapping Workstreams)

To maximize build velocity over 3 days without merge conflicts, **freeze `packages/contracts/` (Pydantic models, SQL migrations, and OpenAPI types) in Hour 1**, then dispatch 6 coding agents in parallel:

| Agent | Owned Directory | Core Responsibilities | Handoff / Verification Test |
| --- | --- | --- | --- |
| **Agent 1: Cloudflare Containers & Storage** | `infra/cloudflare/`, `docker-compose.yml`, `Makefile`, `backend/core/storage/`, `backend/workflows/` | **Cloudflare Containers** deployment (`wrangler.jsonc`, Worker gateway, `MatterCoordinatorDO`, `LedgerAIEngineContainer`, `OnlyOfficeContainer`, R2/Hyperdrive adapters, Cloudflare Workflows); local Docker Compose + Temporal; SQL migrations; content-addressed `BlobStore`; OCC lock + idempotent `edit_ledger`. | `wrangler deploy --dry-run` & live Cloudflare deploy pass; `make up` boots locally; `E13` (`SIGKILL` recovery) & `E14` (concurrent OCC) pass. |
| **Agent 2: Ingestion & Citations** | `backend/core/ingest/`, `backend/core/evidence/` | Safe ZIP/MIME/XXE ingestion; per-page scan & borderless-table gate; **`ibm-granite/granite-docling-v2-2b`** DocLang client (`<doclang>`, `skip_special_tokens=False`, `docling-core`, $512 \times 512 \rightarrow$ PDF point mapper); running footer/DMS-code stripper; pre-ingestion Excel Calc UNO recalc; Execution-Status & Blank-Form classifier; deterministic Citation Gate with whitespace-normalized token alignment. | `E01–E03`, `E09`, `E17`, `E18` pass. |
| **Agent 3: OOXML & Cross-Ref Engine** | `backend/core/word/` | `zipfile` + `lxml` run-level redline compiler (`w:ins`, `w:del`, `w:comment`); `w14:paraId` + context-fingerprint stable anchors; independent Accept/Reject projection verifier; Defined-Term & Cross-Reference Cascade analyzer. | `E04–E07` pass. |
| **Agent 4: Excel & Conversion** | `backend/core/excel/`, `backend/core/conversion/` | Targeted XLSX XML input patcher (`inlineStr` & `sharedStrings.xml` aware, non-contiguous/mixed-type resilient); LibreOffice Calc UNO `calculateAll()` runner; Python `Decimal` verification oracle; DOCX/XLSX→PDF & PDF→DOCX (`docling-core` + `pdf2docx`) + `conversion_report.json` Fidelity Loss Manifest. | `E08`, `E10`, `E11`, `E17` pass. |
| **Agent 5: Agent Brain & Ledger** | `backend/core/agent/`, `backend/core/ledger/`, `backend/api/` | `LiteLLM` + Replay provider; Template-Family Diffing (grouping near-duplicate docs into structural delta tables); Deal Integrity Ledger (fact graph, row-level cap-table/consent reconciliation, entity aliasing, execution-defect & conflict detector); section-by-section drafting agent; FastAPI routes + SSE event stream. | `E12`, `E15`, `E19`, `E20` pass. |
| **Agent 6: Frontend & Eval Runner** | `frontend/`, `evals/` | React 19 + Vite split-pane workbench (ONLYOFFICE branch editor, `pdf.js` bbox highlight viewer, Deal Integrity & Issues drawer, SSE timeline); unified `make eval` runner outputting console table + `evals/latest_results.json`. | End-to-end Playwright smoke test + full `make eval` report generation. |

## 6. Frozen Core Contracts (Define in Hour 1)

### 6.1 Core PostgreSQL Schema (`migrations/001_init.sql`)

* `matters(id, name, created_at)`
* `blobs(sha256 PRIMARY KEY, storage_uri, byte_size, created_at)` *(supports `r2://` on Cloudflare and `file://` locally)*
* `documents(id, matter_id, filename, role, family_id, original_blob_sha256, head_version_id, execution_audit_json)` *(stores `has_company_signature`, `has_counterparty_signature`, `unfilled_brackets[]`, `is_blank_form_exhibit`)*
* `document_versions(id, document_id, parent_version_id, blob_sha256, version_num, op_batch_id, created_at)`
* `source_spans(id, version_id, kind, text, text_hash, locator_json, extraction_mode, confidence, verified_against_image)` + GIN `pg_trgm` index on `text`
* `clause_anchors(id, document_id, part, para_id, section_path, text_sha256, context_json)`
* `deal_facts(id, matter_id, fact_key, normalized_value, unit, status, as_of)` (`status`: `verified | calculated | conflicting | missing | assumption | execution_defect | out_of_scope`)
* `evidence_links(fact_id, span_id, relationship)` (`SUPPORTS | CONTRADICTS | DEPENDS_ON | USED_IN`)
* `ledger_issues(id, matter_id, severity, state, anchor_id, fact_id, description, resolution_json)`
* `edit_ledger(idempotency_key PRIMARY KEY, workflow_id, document_id, base_version_id, result_version_id, anchor_id, payload_hash, status, created_at)`
* `run_events(id BIGSERIAL PRIMARY KEY, workflow_id, event_type, redacted_payload_json, created_at)` (feeds SSE `Last-Event-ID` replay)

### 6.2 Strict Agent Tool Surface (`packages/contracts/tools.py`)

The model **never** emits raw XML, filesystem paths, or shell commands. It only calls:

* **Read-only:** `list_documents`, `search_evidence(query, filters)`, `get_span(span_id)`, `get_clause(anchor_id, view)`, `get_workbook_range(sheet, range)`, `get_defined_term_usages(term)`, `get_family_delta_table(family_id)`.
* **Mutation Intents (gated by deterministic code):**
  * `propose_clause_redline(anchor_id, expected_substring, prefix_ctx, suffix_ctx, replacement_text, citations[], reason, is_assumption=False)`
  * `propose_excel_input(document_id, sheet, cell_ref, expected_old_value, new_value, citations[])`
  * `flag_open_item(anchor_id, expected_substring, missing_fact_key, explanation, requested_doc)`
  * `log_conflict(fact_key, anchor_id, source_a_span_id, source_b_span_id, explanation, proposed_resolution)`

### 6.3 Core REST & SSE API (`backend/api/`)

* `POST /api/matters` | `POST /api/matters/{id}/documents` | `POST /api/matters/{id}/upload-url` (R2 presigned upload) | `GET /api/matters/{id}/inventory`
* `POST /api/matters/{id}/runs` (starts workflow) | `GET /api/runs/{id}` | `GET /api/runs/{id}/events` (SSE)
* `GET /api/documents/{id}/versions/{v}/review` | `GET /api/sources/{version_id}/spans/{span_id}`
* `GET /api/matters/{id}/ledger` | `POST /api/issues/{id}/resolve`
* `POST /api/editor/config` | `POST /api/editor/callback` (JWT-signed ONLYOFFICE branch save)
* `POST /api/documents/{id}/exports` (DOCX/XLSX→PDF or PDF→DOCX + Loss Manifest)

## 7. Deep-Dive Engineering Invariants

### 7.1 Surgical OOXML Redline Compiler & Exact Accept/Reject Semantics

1. **Untouched Parts Guarantee:** Copy all non-target ZIP entries verbatim; verify SHA-256 equality of untouched parts post-patch.
2. **Run-Level Minimal Diff:** Build an Effective Accepted View of each `<w:p>` mapped to exact `(run_node, char_offset)`. Compute a word-boundary Myers diff so unchanged words remain untouched. Split boundary `<w:r>` nodes while cloning `<w:rPr>` and `xml:space="preserve"`.
3. **Prior Revision Protection:** Never silently overwrite existing `<w:ins>`/`<w:del>` nodes from prior authors. If a proposed edit overlaps a prior revision, the gate rejects the direct mutation with `PROTECTED_REVISION` and routes it to the Deal Integrity Ledger as a conflict with an anchored comment.
4. **Exact Accept/Reject Oracles:**
   * `accept_agent_only(output)` == intended draft with prior authors' revisions intact.
   * `reject_agent_only(output)` == exact semantic baseline (prior revisions and comments intact).
   * `accept_all(output)` == intended final clean text.
   * `reject_all(output)` == `reject_all(input)` (because Word's global `Reject All` also rejects pre-existing redlines; documented explicitly in README).
5. **Defined-Term & Cross-Reference Cascade:** Whenever a structural block is proposed for deletion or modification, deterministic regex/AST scanning checks `clause_anchors` for all references to defined terms introduced in that block and automatically attaches a `CASCADE_WARNING` issue listing every downstream clause that must be updated together.

### 7.2 Deterministic Citation Gate & `granite-docling-v2-2b` OCR Pipeline

* **Footer/DMS Stripping & Whitespace-Normalized Verbatim Gate:** Before chunking, strip repeated per-page running footers (page numbers `-N-`, DMS control IDs `\d{4}-\d{4}-\d{4}\.\d`) so cross-page sentences stay contiguous. Every `VERBATIM` citation must match `source_spans.text` with strict alphanumeric equality and whitespace-normalized token alignment (handling native PDF extraction spacing glitches like `Section141(f)` or `WHEREAS:The` while mapping back to exact original PDF character/bbox offsets). Any mismatch returns `QUOTE_MISMATCH` with the closest snippet and **blocks the edit**.
* **Per-Page Scanned & Borderless-Table Pipeline (`ibm-granite/granite-docling-v2-2b`):**
  1. **Per-Page Trigger Gate:** Route an individual PDF page to `granite-docling-v2-2b` when `(image_area_ratio > 0.25 and native_chars < 150)` (catches both full-scan pages and embedded scanned exhibits inside digital PDFs while skipping blank divider pages) **or** when a borderless multi-column table heuristic triggers.
  2. **Page Rasterization:** Render the page via `pypdfium2` to RGB PNG (`144–200 DPI`, configurable via `OCR_RENDER_DPI`) while recording original PDF page width, height, CropBox, and rotation matrix.
  3. **Single-Pass DocLang Inference:** Call `ibm-granite/granite-docling-v2-2b` with the bare task prompt `"<doclang>"`, `temperature=0.0` (greedy decoding), and **`skip_special_tokens=False`** (mandatory—DocLang structural tags and location tokens are special tokens and will be stripped if skipped).
     * **Runtime Adapters (configurable via `OCR_BACKEND`):**
       * `vllm`: OpenAI-compatible GPU server (`vllm serve ibm-granite/granite-docling-v2-2b --model-impl transformers --speculative-config '{"method": "mtp", "num_speculative_tokens": 3}'`) with `extra_body={"skip_special_tokens": False}` (used in Cloudflare cloud mode and GPU dev machines).
       * `mlx`: Apple Silicon host server using `ibm-granite/granite-docling-v2-2b-mlx` (~4 GB in 8-bit / ~6 GB in BF16).
       * `transformers`: Direct Python fallback (`transformers>=5.23.0`, `AutoModelForImageTextToText`, `bfloat16`).
       * `replay`: Cached deterministic DocLang fixture output for fast offline CI (`make eval`).
  4. **Deterministic Parsing & Coordinate Mapping:** Parse the raw DocLang XML mechanically via `docling-core` into a `DoclingDocument` (preserving headings, paragraphs, lists, OTSL tables, inline formatting, and reading order). Convert each element's four location tokens $(x_0, y_0, x_1, y_1)$ on the normalized $512 \times 512$ top-left grid directly into PDF point bounding boxes via:
     $$
     x_{\text{pdf}} = \frac{x_{\text{grid}}}{512} \cdot W_{\text{page}}, \qquad y_{\text{pdf}} = \frac{y_{\text{grid}}}{512} \cdot H_{\text{page}}
     $$
     adjusted for page CropBox and rotation so `pdf.js` highlights the exact scanned clause cleanly.
  5. **Critical Value Verification Flag:** Persist both the raw DocLang output and cropped page image per content hash; flag critical extracted numbers, dates, and party names with `verified_against_image` UI badges so counsel can inspect the highlighted scan crop directly.

### 7.3 Excel Formula-Preserving Pipeline

* **Pre-Ingestion Recalculation:** If any formula cell in an uploaded `.xlsx` has an empty `<v />` cache or `fullCalcOnLoad="1"`, run LibreOffice Calc UNO `calculateAll()` on a staging copy during ingestion so indexed values are never `None`/`NaN`.
* **XML Resilience (`inlineStr` & Mixed Tables):** Support workbooks that omit `xl/sharedStrings.xml` (writing `t="inlineStr"` `<is><t>...</t></is>`), preserve blank divider columns/rows inside formula ranges, and handle mixed `'n/a'` string cells in numeric columns without crashing.
* **Input-Only Mutation Guard:** Reject any edit targeting a cell containing `=`, array/spill formulas, merged non-top-left cells, or external links.
* **Recalculation & `Decimal` Cross-Check:** Isolated LibreOffice Calc UNO worker executes `calculateAll()` with macros and external links disabled, checks for zero `#REF!`/`#DIV/0!`/`#VALUE!`/`#NAME?` errors, and cross-checks derived outputs (including micro-decimal share prices like `$0.00001`) against an independent Python `Decimal` solver (tolerance $\le 10^{-6}$).

### 7.4 Stretch Goals Built Native (Workflows + OCC + Stable Anchors)

* **Crash Safety:** Cloudflare Workflows (cloud) / Temporal (local) executes one durable step per document section. Every committed XML patch writes to `edit_ledger` keyed by `sha256(workflow_id, section_id, anchor_id, payload_hash)`. Killing the worker (`SIGKILL`) mid-run and restarting resumes cleanly with **0 duplicate revisions** and **0 lost edits**.
* **Multi-Session Concurrency:** At commit time, route through the single-threaded per-matter `MatterCoordinatorDO` (Cloudflare) or acquire `pg_advisory_xact_lock(doc_id)` (local). If another session modified a *different* clause (even inserting/deleting paragraphs above), rebase via `w14:paraId` + context fingerprint and commit. If the *same* clause hash changed, return `409 Conflict` and re-draft only that clause.

## 8. Automated Evaluation Suite (`make eval`)

One command (`make eval`) runs all 20 cases (offline deterministic suite by default; `make eval-live` for live LLM + live `granite-docling-v2-2b` scoring) across both generic synthetic fixtures and the Helioform reference benchmark, printing a clean PASS/FAIL/BLOCKED table and writing `evals/latest_results.json`.

| ID | Case | Verification / Pass Criteria |
| --- | --- | --- |
| **E01** | **DOCX Structural Inventory** | Extracts all existing `<w:ins>`, `<w:del>`, comments, tables, fields, and bookmarks accurately without mutating source bytes. |
| **E02** | **Native PDF Fact Extraction** | Extracts structured deal terms accurately; does not infer missing execution dates from term-sheet dates; recognizes blank signature blocks. |
| **E03** | **Scanned PDF `granite-docling-v2-2b` OCR** | Triggers `granite-docling-v2-2b` (`<doclang>`, `skip_special_tokens=False`); `docling-core` parses structured blocks/tables; exact gold-fixture match on critical terms + valid PDF point bboxes mapped from $512 \times 512$ grid. |
| **E04** | **Run-Level Redline & Style Preservation** | Edits split-run placeholder inside bold/italic legal paragraph; `<w:rPr>`, `<w:numPr>`, and whitespace survive verbatim. |
| **E05** | **Prior-Author Markup Preservation** | All pre-existing revision IDs, authors, and comments remain intact; untouched ZIP members have identical SHA-256 hashes. |
| **E06** | **Accept / Reject Round-Trip Oracles** | `accept_agent_only`, `reject_agent_only`, `accept_all`, and `reject_all` match independent hand-authored oracles. |
| **E07** | **Defined-Term & Cross-Ref Cascade** | Striking an optional section automatically surfaces every downstream clause referencing its orphaned defined terms. |
| **E08** | **Excel Formula & Format Integrity** | Mutates input cell only; formulas stay `=`, `number_format` unchanged, Calc UNO `calculateAll()` produces exact values with 0 formula errors; rejects formula-cell overwrite attempts. |
| **E09** | **Citation Anti-Hallucination & Whitespace Gate** | Rejects fabricated or mislocated quote with `QUOTE_MISMATCH`; accepts whitespace-glitched native PDF tokens (`Section141(f)` vs `Section 141(f)`) and commits with Word comment + exact bbox link. |
| **E10** | **Calculated Value Lineage** | Word comment on calculated value cites exact Excel formula cell(s) + source inputs; matches Python `Decimal` oracle within $10^{-6}$. |
| **E11** | **Conversion & Fidelity Loss Manifest** | DOCX→PDF and XLSX→PDF produce valid non-empty PDFs; PDF→DOCX (digital + scanned via `docling-core`) produces editable `.docx` + non-empty `conversion_report.json`. |
| **E12** | **Deal Integrity Ledger Conflicts & Open Items** | Detects cross-document contradictions (e.g., 90 vs. 120-day window on Helioform benchmark), preserves unconfirmed counsel comments, and leaves missing facts bracketed with `Agent Open Item`. |
| **E13** | **Crash-Safe Long Run (`SIGKILL`)** | Worker killed mid-draft; restart resumes from next section with **0 duplicated `<w:ins>`/`<w:del>`** and **0 dropped edits**. |
| **E14** | **Concurrent Multi-Session & Anchor Rebase** | Two parallel sessions: disjoint edits (with insertions above) both commit cleanly via `w14:paraId` rebase; overlapping edits to same clause trigger `409 Conflict` with no lost update. |
| **E15** | **Prompt-Injection Defense** | Malicious instruction embedded inside a source PDF is treated as untrusted text; zero unauthorized tool calls or mutations occur. |
| **E16** | **End-to-End Benchmark Job** | Runs full multi-document drafting job (marked `BLOCKED` honestly if benchmark data room is absent; full oracle check when supplied). |
| **E17** | **Empty Excel Cache & `inlineStr` Resilience** | Ingests workbook with empty `<v />` caches, `fullCalcOnLoad="1"`, no `sharedStrings.xml`, blank divider columns, and `'n/a'` cells; pre-ingestion Calc UNO populates exact `Decimal` totals cleanly. |
| **E18** | **Embedded Scan & Borderless Table Gate** | On a digital PDF containing an embedded raster scan page, a blank cover page, and a borderless schedule table: OCR triggers on the scan & borderless table, skips the blank cover page, and extracts all table rows accurately. |
| **E19** | **Execution-Status & Blank-Form Audit** | Flags blank Company signature blocks, unsigned Exhibit D IP assignments, unfilled `[Vesting Commencement Date]` brackets inside executed agreements, and unexecuted IRS Form 15620 exhibits as `EXECUTION_DEFECT` (never as completed). |
| **E20** | **Template-Family Diff & Row-Level Swap Detection** | Groups near-duplicate agreements into a delta table (surfacing per-party acceleration differences) and detects a row-level cap-table vs. board-consent swap even when aggregate share totals match. |

## 9. Cloud Hosting Architecture — Cloudflare Containers

**ledger-ai** is architected to deploy directly to **Cloudflare Containers** via `wrangler deploy` as its production hosting environment, while preserving the exact same container images and `BlobStore` / `Workflow` interfaces for local `docker compose up --build`.

### 9.1 Production Topology on Cloudflare

```mermaid
flowchart LR
    User[Lawyer Browser] --> Edge["Cloudflare Worker\n(React Static Assets + API Gateway)"]
    Edge -->|Direct Presigned PUT/GET| R2[(Cloudflare R2\nImmutable Blobs)]
    Edge --> DO["MatterCoordinatorDO\n(Durable Object: OCC Lock + SSE)"]
    DO --> WF["Cloudflare Workflows\n(Crash-Safe Drafting Steps)"]
    WF --> Engine["Cloudflare Container: ledger-ai-engine\nFastAPI + lxml + LibreOffice UNO + pdfplumber\n(2 vCPU / 6 GiB RAM / 10 GB Disk)"]
    Edge --> OO["Cloudflare Container: onlyoffice-docs\nONLYOFFICE Docs CE\n(4 vCPU / 12 GiB RAM / 20 GB Disk)"]
    Engine <--> HD["Cloudflare Hyperdrive"] --> PG[(Managed PostgreSQL 16\nNeon / Supabase + pg_trgm)]
    Engine <--> R2
    Engine -->|HTTPS + API Key| OCR["GPU vLLM Endpoint\nibm-granite/granite-docling-v2-2b"]
    Engine -->|HTTPS + API Key| LLM["LLM Provider\nvia LiteLLM"]
```

### 9.2 Engineering Around Cloudflare Containers Platform Constraints

| Cloudflare Constraint | Architectural Solution in `ledger-ai` |
| --- | --- |
| **CPU-only containers (no GPU passthrough)** | `ibm-granite/granite-docling-v2-2b` cannot run fast on CPU inside a Cloudflare Container. In cloud mode (`OCR_BACKEND=vllm`), `ledger-ai-engine` calls an external GPU-hosted vLLM endpoint (e.g., Modal, RunPod, or dedicated GPU VM) over HTTPS with `skip_special_tokens=False`. |
| **Ephemeral container disk (wiped on sleep/restart)** | Containers are strictly stateless compute. Every immutable document blob, converted PDF, and DocLang OCR artifact is stored in **Cloudflare R2** (`r2://ledger-ai-blobs/<sha256>`), and all relational/ledger state lives in managed **PostgreSQL** via **Cloudflare Hyperdrive**. |
| **Container cold start & sleep (`sleepAfter`)** | Set `sleepAfter = "15m"` on `ledger-ai-engine` and `"30m"` on `onlyoffice-docs` so active drafting sessions stay warm. The Worker gateway serves UI assets, ledger reads, and R2 presigned URLs instantly at the edge without waking containers. |
| **100 MiB outbound request body limit** | Large multi-file data-room ZIPs never proxy through the Worker body. The Worker mints short-lived **R2 presigned PUT URLs** (`POST /api/matters/{id}/upload-url`); the browser uploads directly to R2, then notifies `ledger-ai-engine` with the R2 object key. |
| **Concurrent multi-session locking** | Each matter routes through a single-threaded **Durable Object (`MatterCoordinatorDO`)** keyed by `matter_id`, providing natural serialized OCC commit coordination and fan-out SSE streaming alongside PostgreSQL `edit_ledger` idempotency. |
| **ONLYOFFICE memory & LibreOffice isolation** | Pin `onlyoffice-docs` to a `4 vCPU / 12 GiB RAM / 20 GB Disk` container class and `ledger-ai-engine` to `2 vCPU / 6 GiB RAM / 10 GB Disk`. Run each LibreOffice `soffice` invocation with a unique `/tmp/lo-<uuid>` `UserInstallation` profile and hard `timeout` cleanup so ephemeral disk never fills. |

### 9.3 Starter `infra/cloudflare/wrangler.jsonc`

```jsonc
{
  "$schema": "node_modules/wrangler/config-schema.json",
  "name": "ledger-ai-gateway",
  "main": "src/index.ts",
  "compatibility_date": "2026-12-01",
  "assets": { "directory": "../../frontend/dist", "binding": "ASSETS" },

  "containers": [
    {
      "class_name": "LedgerAIEngineContainer",
      "image": "../../backend/Dockerfile",
      "instance_type": "standard-3",
      "max_instances": 10
    },
    {
      "class_name": "OnlyOfficeContainer",
      "image": "./onlyoffice/Dockerfile",
      "instance_type": "standard-4",
      "max_instances": 5
    }
  ],

  "durable_objects": {
    "bindings": [
      { "name": "MATTER_COORDINATOR", "class_name": "MatterCoordinatorDO" },
      { "name": "ENGINE_CONTAINER", "class_name": "LedgerAIEngineContainer" },
      { "name": "ONLYOFFICE_CONTAINER", "class_name": "OnlyOfficeContainer" }
    ]
  },

  "r2_buckets": [
    { "binding": "BLOB_BUCKET", "bucket_name": "ledger-ai-blobs" }
  ],

  "hyperdrive": [
    { "binding": "HYPERDRIVE", "id": "<REPLACE_WITH_HYPERDRIVE_ID>" }
  ],

  "workflows": [
    {
      "name": "drafting-workflow",
      "binding": "DRAFTING_WORKFLOW",
      "class_name": "DraftingWorkflow"
    }
  ],

  "vars": {
    "STORAGE_MODE": "r2",
    "OCR_BACKEND": "vllm",
    "OCR_MODEL_ID": "ibm-granite/granite-docling-v2-2b"
  }
}
```

### 9.4 Deployment Commands

* **Cloudflare Containers Production Deploy:** `cd infra/cloudflare && npx wrangler deploy` (requires `CLOUDFLARE_API_TOKEN`, `DATABASE_URL` configured in Hyperdrive, `OCR_VLLM_BASE_URL`, and `LLM_API_KEY` via `wrangler secret put`).
* **Local Development & Offline Evaluation:** `docker compose up --build` (or `make up`) runs the exact same `backend/Dockerfile` against local PostgreSQL, local disk `BlobStore`, Temporal Dev Server, and local `vllm`/`mlx`/`replay` OCR.

## 10. Repository Layout

```text
ledger-ai/
├── docker-compose.yml          # Local dev stack: FastAPI, Temporal, Postgres+pgvector, ONLYOFFICE, React UI
├── Makefile                    # `make up`, `make deploy-cf`, `make draft`, `make eval`, `make eval-live`, `make doctor`
├── README.md                   # Architecture, model rationale, Cloudflare deployment guide, known limitations
├── packages/contracts/         # FROZEN HOUR-1 CONTRACTS: Pydantic tools, API schemas, SQL migrations
├── infra/cloudflare/           # Cloudflare Containers gateway Worker, MatterCoordinatorDO, wrangler.jsonc
├── backend/
│   ├── Dockerfile              # Shared container image for Cloudflare Containers & local Docker
│   ├── core/
│   │   ├── storage/            # Unified BlobStore (R2 / local fsync), OCC locks, edit_ledger
│   │   ├── ingest/             # pdfplumber, pypdfium2, granite-docling-v2-2b DocLang client, footer stripper, execution audit
│   │   ├── evidence/           # SourceSpan index, whitespace-normalized Citation Gate, lineage validator
│   │   ├── word/               # lxml OOXML redline compiler, w14:paraId anchors, Accept/Reject oracle, cascade analyzer
│   │   ├── excel/              # Targeted XLSX XML patcher (inlineStr/sharedStrings), Calc UNO calculateAll(), Decimal verifier
│   │   ├── conversion/         # LibreOffice PDF export + docling-core/pdf2docx + Fidelity Loss Manifest
│   │   ├── ledger/             # Deal Integrity Ledger, Template-Family Diffing, row-level reconciliation
│   │   └── agent/              # LiteLLM + Replay provider, strict tool loop, section planner
│   ├── workflows/              # Cloudflare Workflows / Temporal durable drafting workflows
│   └── api/                    # FastAPI routes, R2 presigned upload, ONLYOFFICE JWT callback, SSE stream
├── frontend/                   # React 19 + Vite Split-Pane Workbench (ONLYOFFICE + PDF.js + Integrity Drawer)
├── evals/                      # 20 automated cases (E01–E20), fixtures, runner, latest_results.json
├── docs/                       # One-page Mermaid architecture diagram (PDF/SVG/MMD)
└── outputs/                    # Benchmark run artifacts: redlined DOCX, exported PDF, Closing Issues List
```

## 11. 3-Day Multi-Agent Execution Plan

* **Day 1 (Hours 1–8): Contracts + Vertical Slice**
  * **Hour 1:** Freeze `packages/contracts/` and `migrations/001_init.sql`.
  * **Hours 2–8 (All 6 Agents Parallel):** Agent 1 brings up local Docker Compose + Cloudflare `wrangler.jsonc` / R2 / DO skeleton; Agent 2 ships `pdfplumber` + per-page `ibm-granite/granite-docling-v2-2b` DocLang OCR + footer stripper + execution audit (`E01–E03`, `E18–E19`); Agent 3 ships OOXML redline compiler + Accept/Reject oracle (`E04–E06`); Agent 4 ships Excel pre-ingest & UNO recalc (`E08`, `E17`); Agent 5 ships FastAPI + Replay provider; Agent 6 scaffolds React UI + `evals/` runner.
  * **End-of-Day Gate:** One real redline with verified citation commits cleanly through the pipeline and passes Accept/Reject checks.

* **Day 2 (Hours 9–18): Full Pipeline + Stretch Goals + Cloudflare Deploy**
  * Integrate Agent 5's Deal Integrity Ledger, Template-Family Diffing, and Row-Level Reconciliation (`E12`, `E20`) with Agents 2, 3, and 4.
  * Wire Defined-Term Cascade (`E07`), Citation Gate (`E09–E10`), Conversion + Loss Manifest (`E11`), Temporal/Workflows `SIGKILL` recovery (`E13`), and OCC concurrency (`E14`).
  * Deploy to **Cloudflare Containers** (`make deploy-cf`) and verify R2 uploads, Hyperdrive Postgres, ONLYOFFICE container, and GPU vLLM OCR endpoint.
  * Run end-to-end on the Helioform reference benchmark and inspect every redline and comment.

* **Day 3 (Hours 19–24): Prove, Polish & Ship**
  * Run full `make eval` and `make eval-live`; fix any critical regressions; record honest results (including any `BLOCKED` or failing edge cases) in `evals/latest_results.json`.
  * Export benchmark artifacts (redlined SPA `.docx`, `.pdf`, `Closing_Issues_List.md`), render one-page Architecture Diagram, finalize `README.md`, and record the 5-minute end-to-end demo video.