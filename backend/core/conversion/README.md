# Excel and conversion workers

These synchronous services implement `packages.contracts.ExcelEngine` and `packages.contracts.ConversionEngine`. Run them in a Linux worker process, not the API event loop. Serialize PDFium access per process. Use the ingestion ZIP/MIME gate first. Run office workers without network access and with container resource limits. A private LibreOffice profile is not a sandbox.

## Install and test

Use Python 3.12 for the application. Install `libreoffice-calc libreoffice-writer python3-uno fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea` in the Debian worker image. Pin the font packages with the image for repeatable pagination. `UNO_PYTHON` defaults to `/usr/bin/python3` and must match the distro PyUNO package.

From the repository root:

```sh
python -m pip install -r backend/core/conversion/requirements.txt pytest
python -m pytest -q backend/core/excel backend/core/conversion
```

The integration tests skip if `soffice` is absent. They use the real Helioform documents and replay one OCR page. The optional digital-only layout converter requires `pdf2docx==0.5.13` and `ConversionEngine(use_pdf2docx=True)`. It brings in PyMuPDF; review its license before deployment. The default path uses PDFium and python-docx.

## Integration

```python
from backend.core.excel import ExcelEngine
from backend.core.conversion import ConversionEngine, write_manifest
from packages.contracts import ExportFormat

excel = ExcelEngine()
staged, recalculated = excel.pre_ingest_recalc(source_bytes)
cells = excel.read_range(staged, sheet=sheet, cell_range="A1:G15")
lineage = excel.lineage(staged)
updated, gate = excel.patch_and_recalc(staged, verified_proposal)

converter = ConversionEngine(ocr=ocr_client)
editable, report = converter.convert(
    pdf_bytes, source_filename="input.pdf", target_format=ExportFormat.DOCX
)
write_manifest(report, job_directory)  # job-specific conversion_report.json
```

- Persist the original blob separately. Recalculation transplants caches only, not the LibreOffice document. The original full-calculation flag remains intact. `read_range` reads existing caches; stage before indexing.
- Verify citations upstream. Publish `updated` only when `gate.allowed` is true. On rejection it contains the unchanged input. Only existing input cells are editable. Text edits use inline strings to avoid changing shared aliases.
- `lineage` and `gate.details['lineage']` map `Sheet!A1` to `formula`, `decimal`, and direct `inputs`. Follow formula inputs recursively to cite the original cells. The citation and Word services own span resolution and comment insertion.
- The Decimal interpreter supports numeric A1 references, sheet-qualified ranges, arithmetic, percentages, SUM, MIN, MAX, AVERAGE and ROUND. It rejects unsupported formulas, external references, errors and differences over `0.000001`. Ranges are limited to 100,000 cells. Ingestion raises on unverifiable data instead of indexing a guess.
- Supply the ingestion team's `OcrClient` for scans. Conversion raises if it cannot get editable scan content. Store the returned report with the export. Use `ExportFormat.PDF` for `.docx` and `.xlsx` sources.
