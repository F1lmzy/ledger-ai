# Ingestion and evidence handoff

Run from the repository root with Python 3.12:

```sh
uv venv --python 3.12
uv pip install -r backend/core/ingest/requirements.txt pytest reportlab
.venv/bin/python -m pytest -q backend/core/ingest/tests packages/contracts/tests -rs
```

```python
from backend.core.ingest import ingest_document
from backend.core.evidence import CitationGate

result = await ingest_document(data, filename=name, version_id=version.id,
                               blob_store=store, excel_engine=excel, ocr_client=ocr)
spans = {span.id: span for span in result.spans}
decision = CitationGate().verify_redline_citations(proposal, spans)
```

- Pass only authorized spans for the intended versions. Gate failure blocks mutation. Check assumption authorization separately. `CALCULATED_LINEAGE` checks the cited formula cell and cached result; the Excel engine verifies arithmetic and dependencies. `decision.details['citations']` contains half-open source offsets, scoped locators and API links. Native PDF boxes follow non-whitespace code points. OCR boxes cover whole blocks. Coordinates are unrotated top-left media points, not bottom-left PDF user coordinates.
- Store `result.inventory` with version metadata and `result.execution_audit` on the document. Forward `result.exhibits` and `result.issues` to the ledger. `index_document(document, data, **options)` adapts to Agent 5's `Services.ingest` after merge. Bind the store with `functools.partial`. Without a store, `ingest_document` returns SHA-256 keyed bytes in `result.artifacts` for the caller to persist. OCR spans remain unverified until human review. The optional `audit_provider` receives signature excerpts only for advisory notes. Signature heuristics cannot authenticate handwriting.
- `OCR_BACKEND=replay` is the offline default. Pass `GraniteOcrClient('replay', fixtures={png_sha256: raw_xml})`. Missing fixtures fail closed. `tests/term_page2.xml` is a manual transcription with approximate block coordinates, not measured model output. It tests routing, parsing and evidence mapping. For `vllm` or `mlx`, set `OCR_VLLM_BASE_URL` or `OCR_MLX_BASE_URL` to an authorized OpenAI-compatible endpoint and optionally set `OCR_API_KEY` and `OCR_MODEL_ID`. `transformers` requires PyTorch, Accelerate and `transformers>=5.23.0`. Set `OCR_RENDER_DPI` from 144 to 200 (default 160).
- The E17 integration test needs Agent 4's Excel package, LibreOffice Calc and the system Python UNO bridge. Unit tests use an injected staging engine. Never index stale formula values as a fallback.
