# Distribution approval (5D)

Use **Approval** on a canonical Word target in the durable workbench. Ordinary
Word originals, historical versions and branch files are still available. A new
generic PDF export adds a review strip outside each page. Existing historical
exports are not rewritten. No export or completed run is an approval.

## What the receipt means

An assigned lead approved this exact PDF digest at the recorded database time.
The receipt identifies the principal UUID, not a Word author or display name.
It does not certify that a person read every page, the facts are true, the
agreement is legally sufficient, or anyone signed or executed it.

Policy `plain-word-v1` supports **plain-text PDF only**. Resolve prior-author
findings and explicitly accept all inline insertions and deletions for the
distribution projection. To reject a change, first correct the canonical draft.
Never publish the edited source as a clean DOCX. The isolated processor builds
new PDF pages from accepted printable ASCII paragraph text, with new line and
page breaks; it checks extracted words in order. It copies no Office comments,
relationships, document properties, embedded files or deleted text. Fields
(including cached results), hidden runs, tables, headers, moves, unsupported
styles and other complex markup fail closed. Review the preview for meaning
and layout. Visible body text can itself contain sensitive information.

Readiness concerns the current evidence, not format support. A matter with
no blockers can still fail PDF verification (422). The policy is conservative:
unverified image readings, unresolved/deferred findings, unsupported assumptions,
missing schedule data, stale calculations, material template slots and pending
branches prevent release. This is not a general detector of legal omissions.

## Durable API

Under `/api/documents/{did}`:

1. GET `readiness` returns canonical version, fingerprint, blockers with evidence
   IDs and history (including superseded receipts and their bindings).
2. POST `distribution-preview` with `fingerprint` and
   `disposition: "accept_all_inline_revisions"`. Inspect the returned PDF.
   Read `X-Preview` and verify `X-SHA256` against the body.
3. POST `approve` with `preview` and `digest` from that response. Lead only.
   Duplicate, blocked or stale selections return 409. Refresh before retrying.
4. GET `approved/{preview_id}` as a currently assigned reader. Only current
   approvals can return bytes. No fallback to rerendering or a newer approval.

Apply migration 009 and the runtime grants. The preview and its receipt are
insert-only for the runtime role. PostgreSQL stores the PDF with its binding,
including the canonical version, non-export heads, decisions, review hash,
branches and policy. Matter erasure cascades to these records. Budget database
and backup capacity for previews, including unapproved ones. Version publication
and decisions advance the workspace revision; release operations recheck that
revision and the assignment under lock. Changes to sources, targets, reviews
or branches invalidate approval. A policy change must also bump the policy ID.
Previously downloaded files cannot be recalled.

## Local synthetic rehearsal

From the repo root, with Docker Compose and unused ports:

```sh
export RECOVERY_PROJECT=ledger-5d COMPOSE_PROJECT_NAME=ledger-5d
export PG_PORT=25435 API_PORT=28005 TEMPORAL_PORT=27235 TEMPORAL_UI_PORT=28235
make test-lifecycle RECOVERY_DIR=/tmp/5dlife
docker compose run --rm --no-deps -v "$PWD/evals:/app/evals:ro" api python -m evals.approval
```

The rehearsal uses real PostgreSQL, local blob storage, the API through
TestClient and LibreOffice. It simulates the editor file fetch, not an
interactive ONLYOFFICE session. It prints preview and download SHA-256 values,
denials and the reapproval result. Same-name replacement is a new registration;
a separate unit test switches the source head in place.

With frontend dependencies installed and a Python environment containing
python-docx, run `cd frontend` and
`API_PROXY=http://127.0.0.1:28005 APPROVAL_PYTHON=../.venv/bin/python npm test -- approval.spec.ts`.
The browser test uses the local service and synthetic Word files.
`backend/tests/test_approval.py` also replays the recorded Helioform ledger
without uploading the original room: the closing window conflict, Foxglove
discrepancy and prior revisions remain blockers.
