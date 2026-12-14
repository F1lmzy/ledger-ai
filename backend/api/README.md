# Ledger API

For the durable application use `make up` at the repository root. Compose mounts the integrated API via `backend.workflows.server:app`. Refer to [Phase 2](../../docs/phase-2.md) for the database, worker, editor and recovery model. The standalone preview below intentionally uses memory.

## Offline API and drafting activities

From the repository root, with Python 3.11+:

```sh
uv venv
uv pip install -r backend/api/requirements.txt
.venv/bin/python -m pytest -q backend/api/tests packages/contracts/tests
.venv/bin/python -m uvicorn backend.api:app --host 127.0.0.1
```

Open `/docs` for the request schemas. The default ASGI app is a **local, single-process preview**.
It has no authentication or durable storage. Use trusted files only. All state is lost on restart.
The preview reads native PDF text, Word paragraphs and workbook cells. It does not do OCR, verify
signatures against page images, recalculate spreadsheets or write OOXML.

1. POST `/api/matters` (optional `metadata_json.expected_sources`: exact filenames).
2. POST `/api/matters/{mid}/upload-url`, PUT bytes with the returned headers, then POST
   `/api/matters/{mid}/documents` with the issued URI, matching role, size and SHA-256.
3. Read inventory and ledger. POST `/api/matters/{mid}/runs` with the target ID and
   `"mode":"audit_only"`. Subscribe to `/api/runs/{rid}/events`; reconnect with
   `Last-Event-ID`. SSE data is the redacted RunEvent; id and event are SSE fields.
4. Resolve a conflict with an explicit selected_value. Merely closing it does not grant
   permission to cite conflicting evidence. Assumptions are authorized by exact placeholder
   and replacement in StartRunRequest.authorized_assumptions.

## Integration seams

Use `backend.api.create_app(Services(...), state=...)` (a supplied state owns its services).
The default app deliberately returns 503 rather than simulating unavailable operations.

- Storage/workflow: replace local State for production, provide BlobStore, bucket and an async
  fetch_upload(uri) for issued staging keys. Supply WorkflowOrchestrator plus async
  events_after(workflow_id, cursor) returning all newer RunEvents in ascending ID order.
- Ingestion: async ingest(document, bytes) returns backend.core.ledger.IndexedDocument with
  immutable head-version spans, review projections, execution audits and per-exhibit metadata.
  Provide typed Claim entries with canonical keys, normalized string values and input span IDs
  for formula lineage. Provide Position lists (schedule vs records) for nonstandard layouts,
  and fields for template-specific deltas. Native heuristics are a fallback, not a legal oracle.
- Drafting: agent_factory(state, run) returns one DraftingAgent per run. Supply a CitationGate,
  an async commit(proposal, comment) returning GateDecision, and optionally a synchronous
  read_range(document, sheet, range). EngineCommit adapts Word/Excel engines; the workflow
  supplies read_head, atomic OCC/idempotent publish, and comment-only attachment. Never publish
  unverified bytes. Persist the resulting version and review projections in the shared store.
- ReplayProvider accepts one OpenAI assistant message or completion per turn, ending each section
  with a message without tool calls. Missing turns fail closed. For live calls install
  `litellm` separately and configure LLM_MODEL and LLM_API_KEY. No live calls in tests.
- Editor: set editor_secret, editor_url, api_url and a size-limited async fetch_editor(url)
  with redirects disabled. Signed saves create review branches, not canonical HEAD updates.
  Exports use the injected ConversionEngine and retain the conversion report.

The focused benchmark test uses only the native-text subset of the supplied data room.
It does not certify full E16, image/OCR accuracy or production integrations.
