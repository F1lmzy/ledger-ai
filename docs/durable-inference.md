# Durable advisory (4B)

## Synthetic proof

1. Use the Phase 3 Python environment, Docker and local processing dependencies.
2. Run `make test-phase3`. The rehearsal creates and removes its own PostgreSQL container.
3. Run `cd frontend && npm ci && npm run build && npx playwright test instruction.spec.ts`
   with Chromium installed. Browser HTTP responses are simulated.

The Phase 3 rehearsal posts a synthetic instruction twice with one key.
Alder uses deterministic replay. Birch disables instructions and rejects the same text
before enqueue. A subprocess executes the actual planning step, pauses after journal
commit and takes SIGKILL. A new process runs step zero and checks that exactly the
same single result remains. After database restore, duplicate publication deliveries
must produce one publication audit record. This is a step-process test, not a hosted
Temporal, Cloudflare or live billing claim. Tests also cover a cancelled run, grant
revocation, changed evidence, stale form revision and a retry with saved intent.

## Operators

Stop old publishers. Apply all numbered migrations in order, including 005 and 006,
then reapply `infra/runtime.sql` as owner. Do not use a database owner as runtime.
Keep `EVAL_MODE=offline` for durable work. Set `ocr_provider=offline` for deterministic ingestion. The isolated
benchmark's provider variables do not enable the advisory.

Only the owner changes organizations.provider (offline, disabled, private, remote)
and organizations.ocr_provider (offline, private, remote). Both default to offline.
For example, in an isolated synthetic installation:

    UPDATE organizations SET provider='disabled' WHERE org='Birch';
    UPDATE organizations SET provider='offline',ocr_provider='offline' WHERE org='Alder';

Changes to either permission rotate the shared revision. [Durable OCR](scan-review.md) requires migration 007 and separate API settings. Restore guard disables network-enabled firms.
Reconcile external charges and authorize new runs before re-enabling them.

Network mode requires worker-only ADVISORY_PRIVATE_KEY or ADVISORY_REMOTE_KEY and the
matching ADVISORY_PRIVATE_MICROS_PER_TOKEN or ADVISORY_REMOTE_MICROS_PER_TOKEN.
Configure a conservative integer upper bound in micro-USD per input **or** output
token including overhead. Do not enable an unpriced model. Enforce matching
provider-side ceilings; local accounting cannot cap a vendor's actual invoice.
Private requires the operator's TLS service at inference.internal/v1/chat/completions
(model local-advisor-v1). Remote uses api.deepseek.com/chat/completions (deepseek-chat).
Both require OpenAI-compatible responses including usage.total_tokens. No redirects,
environment proxies, SDK retry loop or automatic fallback. Neither endpoint is assumed
to support billing idempotency. Do not put credentials in prompts, model names or URLs.

## Adapter for downstream planning

- GET /api/me returns policy. POST /api/matters/{mid}/runs?policy_revision=N with
  target_document_id and optional instruction (1–2000 nonblank plain-text characters).
  Use a UUID Idempotency-Key. The revision precondition protects the browser from
  changed consent. No client-selected model or endpoint. No instruction means no call.
- The only disclosed user content is the instruction. Advice has no authority to
  change a fact, assumption, Word document or workbook. The replay fixture returns
  a constant verification reminder. Leads can read advisory and inputs via the private
  run report. SSE and operational errors contain neither prompt nor answer.
- Keep the two outer steps. Use backend/workflows/journal.py inside planning, with
  jobs.guard on the same transaction as dispatch. Bind new task and prompt versions
  in identity; digest **all** inputs used. Bump the planner version on incompatible
  changes. Never call the benchmark LiteLLM adapter directly from durable work.
- Each run reserves at most two attempts, 10,000 tokens and 100,000 micro-USD,
  with a 60-second window from first reservation and 20-second dispatch timeout.
  Budget assumes byte-fallback tokenization, 256 framing tokens and 128 output tokens.
  Reservations persist even on interruption. Configure DB_LIMIT with room for two
  connections per concurrent advisory. Claims serialize using PostgreSQL transaction
  locks. Lost network answers surface unknown cost; only replay may automatically
  repeat. POST /api/runs/{rid}/retry creates a separately budgeted run with current
  evidence and the same request and authorization. A policy change requires fresh intent.
