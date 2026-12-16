# Workbook checks and document conversion

Use [ExcelEngine](../excel/) to check formulas and change workbook inputs.
Use [ConversionEngine](__init__.py) to make a review PDF or an editable Word copy of a PDF.
Keep the original file. A conversion can change the layout or omit information.

## Check a workbook

1. Check the file type and package contents before processing.
2. Call `pre_ingest_recalc` to recalculate the workbook with LibreOffice Calc.
3. Read the cells from the resulting copy. The range reader uses stored formula results.
4. Follow each formula to its input cells. Verify the citations for those cells.
5. Publish an edit only if `gate.allowed` is true. A rejected edit returns the input bytes.

The engine copies calculated values back into the workbook package. It does not substitute the LibreOffice file.
The editor changes existing input cells only. It uses inline text to protect shared strings.

The independent decimal check supports A1 references, ranges, arithmetic, percentages, SUM, MIN, MAX, AVERAGE, and ROUND.
It rejects external references, unsupported formulas, errors, and differences above `0.000001`.
The range limit is 100,000 cells. Do not index an old value if recalculation fails.

## Convert a document

For Word input, the review PDF shows accepted text, including earlier insertions.
The converter retains saved cross-reference results in the rendering copy. It does not accept changes in the original file.
For a scanned PDF, supply an optical character recognition (OCR) client.
Keep the conversion report with the output.

The example assumes that the caller supplies the files, proposal, sheet name, OCR client, and job directory.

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

`lineage` maps each formula cell to its formula, decimal result, and direct inputs.
Use `ExportFormat.PDF` for Word or Excel input.

## Test the engines

Run the tests from the repository root in a Python 3.12 environment with the [backend dependencies](../../requirements.txt).

```sh
python -m pip install -r backend/core/conversion/requirements.txt pytest
python -m pytest -q backend/core/excel backend/core/conversion -rs
```

Install LibreOffice Calc, Writer, and the system Python UNO bridge. Check the test report for skipped tests.
`UNO_PYTHON` defaults to `/usr/bin/python3`. Use the same fonts as the [worker image](../../Dockerfile) for repeatable page breaks.

Run office jobs in [isolated processes](../../../docs/processor.md). Allow only one PDFium operation at a time in each process.
The optional `use_pdf2docx=True` path requires `pdf2docx`. Check the PyMuPDF license before deployment.
