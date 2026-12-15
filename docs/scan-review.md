# Durable PDF OCR and image review (4D)

## Reproduce

Use the Phase 3 Linux prerequisites (Python 3.12, requirements, pytest,
pytest-asyncio, reportlab, libseccomp and Docker). From the repository root:

    .venv/bin/python -m evals.scan_check
    .venv/bin/python -m pytest -q backend/core/ingest/tests backend/api/tests/test_boundaries.py
    cd frontend && npm ci && npm run build && npx playwright test reading.spec.ts

The first command uses a disposable loopback pgvector database and local blobs.
It runs the real render and parse children with **simulated HTTP responses**.
It cancels registration before the second eligible page, checks no index is
active, then retries the same ticket with a new app. The offline upload of
identical bytes reports ReplayMiss. The Word check compiles a synthetic redline
after confirmation. A new Python process reads the span and quote from the
OOXML comment, uses the version hint and checks the downloaded PNG digest.
This is not a full drafting run or an Office application test.

| Exercise | Provider / version | Pages | Result |
|---|---|---:|---|
| Synthetic routing and scoring | local injected DocLang, 4A ratios | 4 | 4/4 routes; 4/4 exact fields; 0 missed; 4/4 regions at IoU ≥0.8 |
| Durable dispatch | simulated private Granite revision 1 | 2 of 4 | scan and borderless table only; malformed table uses native glyphs |
| Offline repeat | bundled replay | 4 | missing scan unresolved, no network |
| Real unseen scan (cold) | RunPod Serverless vLLM (`runpod/worker-v1-vllm:v2.33.0`, `ibm-granite/granite-docling-v2-2b`) | 2 of 4 | timed out at 55s per call (106.21s cold start on single-page probe); 2 reservations retained, unresolved warnings emitted |
| Real unseen scan (warm) | RunPod Serverless vLLM (`runpod/worker-v1-vllm:v2.33.0`, `ibm-granite/granite-docling-v2-2b`) | 2 of 4 | 11.48s total; 295 and 294 tokens metered; 4/4 routes; borderless table parsed; rotated scan merged 4 fields into 1 full-page box (0/4 crops at IoU ≥0.8, 0/4 exact localized fields, 3/4 text substrings present, 1 of 2 similar amounts misread); live crop confirm and PNG fetch passed |
| Live crop cross-check (paired) | RunPod Granite crops + DeepSeek API (`deepseek-flash` rev `v1`) | 3 crops | caught real misread on `mixed()` p.2 (`mismatch`, 1.47s, 474 tokens, stayed pending); confirmed 2 tight letter-exhibit amount crops (3.5–4.1 KiB PNG, `match`, 1.06–1.10s, 280–294 tokens; cached repeat 0.06s) |

Gold is public development data. The scoring test also swaps amounts, removes
a name and displaces a date. It reports zero correct and two missed regions.
Do not log raw inputs, transcripts, quotes, corrections, keys or provider errors.

## Operating contract

1. Apply migrations through 007 and reapply infra/runtime.sql as owner.
   Keep EVAL_MODE=offline. No benchmark key enables this path.
2. Only after disclosure approval, configure **API-only** environment variables
   DURABLE_OCR_PRIVATE_KEY, DURABLE_OCR_PRIVATE_REVISION and
   DURABLE_OCR_PRIVATE_MICROS_PER_TOKEN (positive integer upper bound including
   overhead). Private uses inference.internal. Remote uses the analogous
   DURABLE_OCR_REMOTE_* settings plus DURABLE_OCR_REMOTE_HOST (trusted DNS
   hostname only) and optional DURABLE_OCR_REMOTE_PATH (validated path prefix
   such as `/v2/<endpoint-id>/openai` for RunPod Serverless). Pin the served
   revision at the operator-controlled endpoint. Keep scale-to-zero endpoints
   warm or expect cold starts above the 55s HTTP / 60s call ceiling to surface
   as unavailable warnings.
   Use TLS, /v1/chat/completions, ibm-granite/granite-docling-v2-2b,
   a hard 32768-token total context ceiling and usage.total_tokens.
   Enforce spending limits at the provider too.
3. As owner set organizations.ocr_provider to private or remote for the
   approved organization. Use offline to disable. Stage a new ticket after a
   policy change. There is no automatic fallback to a different endpoint.
4. Inspect **Issues → Inspect crop**. Lead or contributor can confirm the
   entire transcript block, dispute it with a proposed reading, or run an
   advisory text-only crop cross-check (`DURABLE_OCR_CROSSCHECK_KEY` plus
   optional `DURABLE_OCR_CROSSCHECK_HOST`, `_PATH`, `_MODEL`, `_REVISION`,
   default `api.deepseek.com` / `deepseek-flash`). A quote match or cross-check
   match alone does not confirm an image. All OCR blocks require review,
   including names, dates and amounts. Pending and disputed blocks stay out
   of durable fact extraction and planner research. Corrections are separate
   review records, not source text or automatic replacement facts.

Registration is synchronous. Retry the same POST with the same staged URI
before expiry. A new ticket has a separate budget and cache. Per ticket:
16 calls, 600 seconds from first reservation, 60 seconds per call, 2 million
micro-USD. A lost answer retains its reservation and is not redispatched.
Unavailable or unpriced OCR leaves review warnings. Unpublished answers expire
with upload ticket collection. Published DocLang and crop digests are in
version_indexes inventory.artifacts for normal blob lifecycle and recovery.
Review events live in workspaces.reviews and invalidate stale run inputs.

## Interfaces for isolation and planning

- 6A: render takes document JSON and input PDF in a private job directory.
  backend/raster.py validates result JSON (128 KiB), document/version/source
  binding, page count (256), RGB PNG files named by page number (64 MiB
  aggregate), 160 DPI, dimensions, CRCs and SHA-256. The index child gets the
  same PDF plus optional digest-keyed transcripts JSON, re-renders to bind
  answers and emits the usual projection and blob-* files. No provider settings
  or network access in either child. This does not replace filesystem isolation.
- GET or POST /api/sources/{vid}/spans/{sid}/reading. GET accepts optional
  quote; POST requires the returned fingerprint, previous timestamp (at),
  action confirmed or disputed, and optionally correction on dispute.
  POST /api/sources/{vid}/spans/{sid}/reading/crosscheck accepts fingerprint
  for contributor/lead when org ocr_provider allows network, sends only the
  stored crop PNG, caches per (pin, model, revision) in workspaces.reviews,
  and never auto-confirms the span.
  A stale write returns 409. Follow resolution_json.reading and version from
  a review item. Keep the original span, version hint and quote on Word links.
