# Drafting quality v1

Juniper and Quarry are public development cases, not blind measurements.
Both are engineer-authored. **Reserve the final holdout for a separate
reviewer.** Keep its inputs and v1 gold in private reviewer storage, outside
the repository, runner defaults, retrieval and planner tuning. Freeze the
candidate revision before that reviewer runs it. Do not represent the public
baseline as holdout or counsel review. No private holdout was supplied.

## Run from the repository root

Use Python 3.12 with `backend/requirements.txt`, `reportlab` and `pytest`.
Run only the two fictional cases on shared infrastructure:

```sh
.venv/bin/python -m evals.drafting --out tmp/public
```

In an authorized private checkout with the original room, LibreOffice and
PyUNO (`UNO_PYTHON`, default `/usr/bin/python3`), add the local sample:

```sh
.venv/bin/python -m evals.drafting --out tmp/private --helioform
.venv/bin/python -m pytest -q evals/drafting
.venv/bin/python -m pytest -q evals/product.py -k 'not history'
```

The last command checks **saved** artifacts separately. No benchmark reads
saved agent outputs. Each case uses a fresh in-memory ASGI application, real
upload, indexing and full draft routes, bundled OCR replay and native fallback.
The workbook goes through local Calc. No remote model, Temporal, PostgreSQL,
PDF export or deployed service is under test. The current API accepts full
mode, not arbitrary prompts. The instruction describes that assignment; the
adapter sends neither gold nor answer-bearing instructions to the application.

## Interface for 4C–5D and 7B

Read `<out>/drafting.json` privately. Version 1 has `mode` and `cases[]`.
Check the requested case names and statuses first. Exit codes, highest wins:
0 PASS, 1 QUALITY_FAIL, 2 BLOCKED (missing prerequisite), 3 ERROR (execution).
A quality failure is a measurement, not a failed job. E01–E30 are unchanged.

- `material_recall`: fully correct material keys / scorable material keys.
  Every occurrence of a key must pass. Nonmaterial checks still affect PASS.
- `instance_coverage`: correct supported Word occurrences / scorable fill
  and calculation slots. `by_action` counts decisions, not XML nodes.
  Each metric has numerator, denominator and rate (null for N/A).
- Inspect `decisions[].observations[]` for expected, actual and verdict.
  A mapping error excludes that occurrence and its decision from their
  respective denominators. `unscored` counts reasons. Any unscored observation
  or `unexpected_changes` entry prevents PASS. Changes are diagnostics, not
  independent decisions; one paragraph can violate more than one invariant.

## Add a development case

1. Copy `juniper.py` to a new module. Write the evidence and gold before
   running the agent. Generate only the target and named sources in the
   supplied folder. Keep filenames unique and the rubric outside it.
2. Return `schema.Case` v1 from `prepare(folder)`. Use one semantic key per
   decision and multiple slots for repeated obligations. Specify materiality,
   authorship, action and protected passages. Anchor to original accepted
   text, not paragraph numbers. Use `after` for repeated blanks or an empty
   original plus a heading and sibling `row_header` for an empty schedule cell.
3. List acceptable answers and every required file/location/role quote.
   Matching folds case and whitespace; list punctuation variants explicitly.
   For a ledger conflict provide a unique subject, both disputed values and
   the opposing page/cell evidence. For a preserved draft conflict use the
   target at `original` plus the opposing source. Test a wrong-role quotation.
4. Register the public module in `__main__.PUBLIC`. Run its tests and the
   command above. For a separate private assessment, keep gold unregistered:
   load `Case.model_validate_json(...)` and call `adapter.evaluate(case, folder)`
   with only the corresponding input files in the folder.

## Measured development baseline

Phase 3 application `4a6224a`, evaluator code through `d1027e1`. A fresh
private, network-disabled container run took 168 seconds and exited 1.
No unscored observations or unexpected changes occurred in these cases.

| Case | Status | Material decisions | Supported Word slots |
| --- | --- | ---: | ---: |
| Juniper | QUALITY_FAIL | 0/3 | 0/2 |
| Quarry | QUALITY_FAIL | 1/4 | 0/3 |
| Helioform (38 inputs) | PASS | 9/9 | 5/5 |

Juniper: expected Beryl cash of 750,000. Actual: `[cash]` and `[payment]`.
That is one missed decision out of three, not two missed decisions. The draft
also missed the competing deadlines and did not flag the date. It preserved
prior counsel's notice method (nonmaterial). Quarry flagged only the date.
In the controlled wrong-role DOCX test, replacing the investment quote
with the identical expense amount reduced supported coverage from 1/3 to 0/3.

Helioform: the sample covers §1.2's protected window, §2.2 common, option
and reserve counts, lead holder and cash, the Foxglove SAFE and each of two
reversed awards. An initial run scored 7/9: the matcher required a closing
quotation mark after the lead role, outside the cited excerpt. The final
run normalizes that punctuation and requires exact edit ranges. These are
development results, not independent validation on previously unseen matters.
The separate saved-artifact regression passed 18 tests (history deselected).

This host lacked PyUNO and LibreOffice (BLOCKED, exit 2). Equivalent private
reproduction with the existing local API image and host ReportLab package:

```sh
mkdir -p tmp/assessment
docker run --rm --network none -v "$PWD:/app:ro" -v "$PWD/tmp/assessment:/assessment" \
  -e PYTHONPATH=/opt/extra \
  -v "$(realpath .venv/lib/python3.12/site-packages/reportlab):/opt/extra/reportlab:ro" \
  ledger-p3-api python -m evals.drafting --out /assessment --helioform
```

### Limits

- The oracle samples the existing cap snapshot, not signed closing balances.
  The room adapters assume these file names, clause forms and schedule layout.
  The listed `other_blanks` can change without being graded in this partial sample.
- Word checks cover body paragraph text in stable order, prior revision XML
  and in-paragraph agent comments. They do not certify formatting, all package
  parts, cross-paragraph comments or Word rendering.
- Quote, location and flag matching use explicit text conventions. They do
  not establish legal entailment, the sufficiency of an open-item explanation
  or the correctness of every assertion in a linked span.
