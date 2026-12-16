# Drafting quality evaluation

This evaluation checks what the application changes, preserves, or flags.
The [engineering tests](../README.md) check software behavior separately.
A successful run can still report incorrect drafting decisions.

## Run the public cases

Use Python 3.12 and a virtual environment. Run these commands from the repository root:

```sh
uv pip install -r backend/requirements.txt reportlab pytest pytest-asyncio
.venv/bin/python -m evals.drafting --out tmp/public
.venv/bin/python -m pytest -q evals/drafting
```

Use LibreOffice Calc and the system Python UNO bridge for workbook cases.
Set `UNO_PYTHON` if the system interpreter is not `/usr/bin/python3`.

The [adapter](adapter.py) creates a new in-memory application for each case.
It uploads the documents, indexes the sources, and requests a full draft.
It does not send the expected answers to the application.
The test uses local scan transcripts. It does not test remote inference, Temporal, PostgreSQL, or a deployed service.

## Read the results

Open `tmp/public/drafting.json`. Check the case names and statuses first.
The highest exit code determines the command result.

| Code | Status | Meaning |
| ---: | --- | --- |
| 0 | PASS | All required checks passed. |
| 1 | QUALITY_FAIL | The result did not meet the scoring rules. |
| 2 | BLOCKED | A prerequisite was missing. |
| 3 | ERROR | The evaluation could not finish. |

- **Material recall** (`material_recall`) counts correct material decisions. Every occurrence of the same decision must pass.
- **Instance coverage** (`instance_coverage`) counts correct, supported changes at individual locations in Word.
- **Observations** (`decisions[].observations[]`) show the expected result, actual result, and verdict.

For example, suppose the same amount belongs in two places. One correct entry gives coverage of 1/2.
The material decision still fails because the second entry is missing.

A mapping error excludes the location and its decision from their respective totals.
A null rate means that no item qualified. Unscored observations and unexpected changes prevent a pass.

## Add a development case

1. Define the source evidence and expected decisions before you run the application.
2. Create a [Case](schema.py) in a new module. Keep the scoring rules outside the upload folder.
3. Use one key per decision. Specify each location, required source quotation, author, and protected passage.
4. Anchor each change to the original accepted text. Include both values and sources for a conflict.
5. Register the case in [PUBLIC](__main__.py). Test a quotation that has the right amount but the wrong purpose.

## Historical comparison

The application at `4a6224a` used the evaluator through `d1027e1`.
The following results describe that run only. They do not measure the current revision.

| Case in run order | Result | Material decisions | Supported locations |
| --- | --- | ---: | ---: |
| First public case | QUALITY_FAIL | 0/3 | 0/2 |
| Second public case | QUALITY_FAIL | 1/4 | 0/3 |
| Additional local case | PASS | 9/9 | 5/5 |

The run took 168 seconds and returned exit code 1.
The evaluator found no unscored observations or unexpected changes.
The two public cases exposed missed entries and conflicts.

## Interpret the limits

The public cases support development. They do not provide an independent assessment.
For an independent test, freeze the application revision first.
Ask a separate reviewer to keep the new documents and expected answers outside the repository.

The checks compare text, revision records, and citations. They cannot establish legal meaning or verify every aspect of Word formatting.
