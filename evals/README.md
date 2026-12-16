# Ledger evaluation runner

For legal drafting decisions, use the [independent offline benchmark](drafting/README.md).
Its scores and exit codes are separate from the 30 engineering cases.

Use `make eval-docker` for the 30 original cases and `make eval-reliability` for the separate PostgreSQL, worker, multi-session and native editor scenarios. These use different environments. The latter deliberately stops services in the `ledger-recovery` Compose project. Refer to [setup and limitations](../docs/phase-2.md).

Use the [case cards](CASES.md) for inputs, instructions and expected outcomes. The host equivalents, with dependencies already installed, are:
```sh
make eval
make eval-live  # opt in to external model calls
```

The underlying command is `python3 -m evals.runner` or add `--live`.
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

The offline Docker report is in `evals/latest_results.json`. Recovery artifacts are in `outputs/reliability/`.
