# Document jobs: durable boundary inventory

Baseline dev 26857a5. Follow both the API and workflow worker; database
authorization, blob IO, provider calls, evidence gates and publication stay outside.

| Path | Baseline byte consumer | Destination |
|---|---|---|
| Upload, reindex, native callback, published versions | isolated_ingest child (app.make_ingest includes Word projection and workbook staging) | index |
| Scan selection, replay, live OCR | raster child; trusted service forwards bounded PNGs and receives transcripts | render, index |
| Word layout, batch and oracle | Pipeline/Plan worker; collaboration.patch API | layout, compile, verify |
| Selected proposals, Exhibit A, comment links | selection and financing.queue in API/worker | isolated compilation and verification |
| Branch comparison/reconciliation | collaboration.compare API, then patch | compare, compile |
| Excel pre-stage and ranges | Pipeline worker | stage, range |
| Excel snapshot, proposal and evidence preconditions | api.workbook and agent.workbook in API/worker | workbook inspection |
| Excel mutation | workbook child; verify_package and lineage in parent | workbook, separate verification |
| Conversion, approved clean PDF | convert/distribution children; API stores bytes | pdf, docx, distribution |
| Browser PDF preview and originals | browser receives stored bytes | enforce policy before release |

Native editor and model gateway are separate trust domains. Non-durable benchmark
engines and offline evaluation utilities use direct library calls, not this boundary.
