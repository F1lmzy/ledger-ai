# Per-change proposal review (5C)

Open **Issues** and preview a targeted redraft, then select **Queue**.
Choose the set and check the base and ranges. Tab to the controls or use
Alt+Up/Down inside the queue. A contributor or lead records a reason and
recommendation. A viewer can inspect the evidence but cannot recommend.
A requested alternative must pass the evidence gate and receive its own vote.
Use History for protected counsel edits and native branch comparison.

Only a lead can publish. Expand **Publish selection** to check every accepted
range, including those hidden by filters. The result is a new canonical
*tracked review draft*, never a signature copy or a Word Accept All operation.
An incomplete group blocks the batch. Other pending or rejected items remain
untouched. Reload a concurrent selection; regenerate a stale proposal.

## Synthetic replay

Use a fresh isolated local project with the Phase 3 prerequisites, python-docx,
ReportLab and installed Chromium. These commands assume the repo root. Keep
port 5176 free. Use a different project and ports if already occupied.

```sh
export RECOVERY_PROJECT=ledger-5c RECOVERY_DIR=/tmp/review5c
export PG_PORT=25435 API_PORT=28005 PEER_PORT=28006 SECOND_API=http://127.0.0.1:28006
export TEMPORAL_PORT=27235 TEMPORAL_UI_PORT=28235 OFFICE_PORT=28085
export PUBLIC_URL=http://127.0.0.1:5176 API_PROXY=http://127.0.0.1:28005
export REVIEW_NATIVE="$RECOVERY_DIR/native.docx"
mkdir -p "$RECOVERY_DIR"
make test-concurrency
REVIEW_SEED="$(.venv/bin/python -m evals.review)" && export REVIEW_SEED
make test-editor
(cd frontend && npm run build && npx playwright test tests/review.spec.ts)
docker compose -p "$RECOVERY_PROJECT" restart api
# Wait for curl -fsS "$API_PROXY/_health" to succeed.
.venv/bin/python -m evals.review_verify
```

The browser test consumes one seed. Use a new seed per run. The verifier
checks both the new matter and the latest synthetic native test matter. It
writes `Synthetic-reviewed.docx` outside Git. Start the workbench with
`(cd frontend && npm run dev -- --port 5176 --strictPort)` for manual inspection.
Word links require the original workspace and a valid assignment. PUBLIC_URL
must be a trusted HTTPS origin or loopback HTTP. Without one, read the
filename and quote offline. Chromium navigation and relationship checks
are not desktop Word compatibility certification.

For the commit races, run the following from the same shell. PostgreSQL,
grant changes, callback signature and publication are real. The editor
download is substituted, and a test barrier pauses after compilation.

```sh
for mode in '' source; do
  seed="$(.venv/bin/python -m evals.review)" || break
  docker compose -p "$RECOVERY_PROJECT" run --rm --no-deps \
    -e REVIEW_SEED="$seed" -e RACE_SOURCE="$mode" \
    -v "$PWD/evals:/app/evals:ro" api python -m evals.review_race || break
done
```

## Interfaces for the next stage

- GET `/api/proposals/{pid}/queue?offset=0&limit=50` returns version-bound
  cards and append-only history. POST `recommend`, `alternative` and `apply`
  under the same proposal ID with revision equal to history length. A lost
  acknowledgement can retry the same apply revision to recover the receipt.
- The immutable result records `review_set`, `dependency_fingerprint`,
  `recommendations`, `edits`, base/result anchors and publishing principal.
  Inspect the parent and exact source versions, not just current heads.
  The receipt is not approval for release. Recheck grants and open issues.
- Trusted 5B callers can use `backend.core.financing.queue.schedule_set`
  with reviewed terms and seed keys, then the 5A stage/finalize functions.
  There is no endpoint to assert approved legal terms. The approval set is
  indivisible and must reproduce its group, fingerprint, cells and base.
  Unresolved allocations and structural row insertions require separate review.
