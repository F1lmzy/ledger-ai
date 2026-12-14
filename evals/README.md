# Ledger evaluation runner

From the merged repository root, use Agent 1's Makefile:
```sh
make eval
make eval-live  # opt in to external model calls
```

On this isolated workstream use `python3 -m evals.runner` or add `--live`.
The runner uses the current interpreter and Python's standard library.
Install pytest, pytest-asyncio, reportlab and the backend packages' test
dependencies in that interpreter. Run `python -m pytest evals/test_runner.py`
to test the runner with the frozen Pydantic contracts.

Each case runs the explicit pytest nodes in cases.py in a separate process.
The terminal table and atomic latest_results.json report follow EvalReport.
Failures return nonzero. Missing workstreams, unavailable prerequisites and
skipped checks count as BLOCKED, not passes. A release gate must also require
blocked == 0. Rerun any case with `python -m pytest -v` followed by its selectors.

- Offline uses replay fixtures, including the manually transcribed scan.
  PASS measures the selected checks, not deployed services or live OCR quality.
- E08/E10/E11/E17 need LibreOffice and the system PyUNO bridge. E13/E14
  require TEST_DATABASE_URL pointing at a dedicated migrated test database.
- E16 runs the native subset plus a full local ASGI job. Set EVAL_APP to an
  importable module exposing app with ingestion, storage and drafting wired.
  The module must honor EVAL_MODE (offline replay or live), use local upload
  routes and isolate test data. The preview alone cannot pass. The job checks
  revision, citation, comment, window and issue invariants, not legal accuracy.
- Live adds a real scanned term-sheet check (OCR_BACKEND, e.g. vllm with
  OCR_VLLM_BASE_URL) and a synthetic injection check (litellm, LLM_MODEL,
  LLM_API_KEY). Only use approved endpoints for benchmark material.

The included report was generated in a temporary integration tree combining
the Agent 1–5 backend snapshots and this runner. This isolated branch does
not contain those test suites. To reproduce after merge, rerun make eval.
