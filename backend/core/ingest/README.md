# Source files and citations

The [indexer](__init__.py) reads PDF pages, Word paragraphs, and spreadsheet cells.
It divides the contents into **spans**. Each span identifies a passage or cell in one file version.
A citation links a proposed change to one or more spans.

## Process a file

1. Keep the original bytes and their SHA-256 digest. Check the file type and package contents.
2. Supply the file version to `ingest_document`. Supply an Excel engine for workbook recalculation.
3. Store `inventory` with the version and `execution_audit` with the document. Send `exhibits` and `issues` to the ledger.
4. Select only spans that the reviewer can access for the required versions.
5. Verify the citations before you change the draft. Check permission for assumptions separately.

Use this example inside an asynchronous function. The caller supplies the file, version, storage, and document services.

```python
from backend.core.ingest import ingest_document
from backend.core.evidence import CitationGate

result = await ingest_document(data, filename=name, version_id=version.id,
                               blob_store=store, excel_engine=excel, ocr_client=ocr)
spans = {span.id: span for span in result.spans}
decision = CitationGate().verify_redline_citations(proposal, spans)
```

Stop the change if `decision.allowed` is false.
Without a file store, the caller must save the bytes in `result.artifacts`.
Use `index_document` to adapt the result for the API.

## Interpret the evidence

- **Text:** The offsets in `decision.details["citations"]` include the start but exclude the end.
- **PDF:** Coordinates start at the top left of the unrotated page. Native text boxes locate non-space characters.
- **Scans:** Optical character recognition (OCR) boxes cover whole blocks. Check the page image before you rely on a reading.
- **Formulas:** The citation check compares the cell and stored result. The [Excel engine](../conversion/README.md) checks the arithmetic and input cells.
- **Signatures:** The audit can identify a possible signature. It cannot authenticate handwriting.

The application rejects active PDFs unless an [approved static copy](../../static_sources.py) matches the original.
The application records the substitution and keeps the original bytes. A static copy does not prove that anyone filed a form.

## Test without a remote service

The default replay client uses the SHA-256 digest of a page image to find a stored transcript.
It cannot read an unfamiliar scan. A manual transcript tests evidence locations, not recognition accuracy.
Refer to [scan review](../../../docs/scan-review.md) and [remote OCR](../../../infra/runpod/README.md) for other options.

Run these commands from the repository root with Python 3.12:

```sh
uv pip install -r backend/requirements.txt pytest pytest-asyncio reportlab
.venv/bin/python -m pytest -q backend/core/ingest/tests packages/contracts/tests -rs
```

Create the [Python environment](../../api/README.md) first. The workbook integration tests also need LibreOffice Calc and the system Python UNO bridge.
