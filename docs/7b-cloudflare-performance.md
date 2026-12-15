# 7B: keep transfers, document processing and interactive reads independent

Baseline: release-7b at 50f68fa, isolated candidate, 2026-12-15. Successful
requests sampled during the incident: 30 PUTs (median 5.0 s), 26 registrations
(median 57.2 s, max 348 s); warm OCR averaged 62.4 s/page. One editor open
needed 7.3 s for configuration and 33.8 s for its source. The active engine
was in Singapore; PostgreSQL was in eu-west-1. Samples are not an SLO.

## What the user sees

1. Select a batch. Show file transfer progress, not an OCR spinner described as upload.
2. A file counts as stored only after verified storage and durable admission.
   The user can leave once transfers finish. Opening the matter restores outstanding work.
3. Show queued, processing, ready and failed separately. A failed file must not
   hide successful siblings. Never use a queued document as evidence.
4. Preserve synchronous registration for existing clients and local development.
   Do not expose bucket credentials, add public download URLs or cache legal data at the edge.

## Commit plan and parallel work

Each numbered change is a reviewable commit. A and B can proceed independently.
C needs B for efficient processing. D and E can proceed in parallel after C.
F verifies the integrated change. Land the spec first.

### A — Load one document for ONLYOFFICE and avoid unnecessary workspace reads

Resolve an authorized document/version pair, not all matter indexes, for
configuration and signed source. Keep grant checks, user and version binding,
PDF revalidation, expiry, audits and callback behavior. Pipeline independent
workspace SELECTs within the same authorized read snapshot. Skip index reads
for empty proposal lists. Do not block inventory rendering on proposals.
Check: wrong version or removed grant fails; editor source needs no projection.

### B — Reuse staged originals and bound artifact writes

Use the digest-verified staged object as the immutable original. Keep blob
registration atomic with publication. Keep GC leases and conflict detection.
Store verified artifacts in bounded parallel batches (at most four per job);
do not publish partial results. Do not reserve a processor slot during provider
inference or R2 I/O. Keep OCR authorization, billing and page ordering intact.
Check: no second original PUT, corrupted object rejected, failed artifact
prevents publication, deterministic order independent of completion.

### C — Persist recoverable ingestion jobs on existing upload tickets

Add migration 011. A durable PUT with Prefer: respond-async and the server
feature enabled transitions a valid ticket to queued atomically with the staged
digest. Only that transition extends the GC-protected processing window to
24 hours; duplicate PUTs cannot prolong it. Return HTTP 202 and a ticket ID.
Legacy PUT returns 204 and the client still POSTs /documents. Reject mixing
the two protocols. Reuse existing grant-scoped tickets as the outbox and
publication key, not a second system of record.

State machine: issued -> queued -> running -> ready (result) or failed.
Claim by conditional UPDATE, fence attempts, bound retries, recover abandoned
leases. Recheck delegated write authority and OCR policy before disclosure,
and grant and workspace revision before atomic publication. Use the existing
OCR journal on retry. Keep external work outside the claim transaction.
Expose only own-grant progress via GET /api/matters/{mid}/ingestions.
Only authenticated internal deliveries may claim jobs. No raw errors in status.

### D — Route isolated candidate jobs through Cloudflare Queues

Use one producer and a single-message consumer with concurrency two. Only a
ticket UUID crosses the queue. The Worker dispatches through the existing
private engine gateway, never a public engine route. Queue notification is
best effort after durable staging; scheduled recovery resends due work even
if the client, producer or consumer vanished. PostgreSQL arbitrates duplicates.
Do not retry poison inputs indefinitely. Keep control-plane secrets out of
browser, messages, processor and telemetry.

Opt in only on an isolated candidate. Use a fresh named coordinator/engine
with a Western Europe location hint near the database. A hint is NOT a placement
guarantee. Verify actual container locations. Keep the old default for rollback.
Avoid starting expensive isolation probes on every queue tick.

### E — Separate transfer progress from processing and defer expensive reads

Keep a bounded browser pool independent of queue consumers. Handle both 202
and 204. Poll one grant-scoped list, not one request per file, with no overlap;
stop on completion, recover on reload. Coalesce refreshes. Keep browsing
available while indexing. Prevent accidental drafting on an incomplete local
batch. Do not poll readiness on unrelated tabs or during bulk work. Ignore
stale responses on navigation. Test with legacy and async mocked APIs.

### F — Prove the candidate path and publish the rollout checklist

Use disposable PG17 with synthetic files, not serving credentials. Exercise
ticket replay, racing deliveries, lost notifications, revoked grants, expiry,
malformed input, status isolation, and late attempts. Run browser tests,
TypeScript checks, Worker tests and a dry build. Record measured checks,
not estimates. Never promote, migrate a remote database or run paid inference
as part of the local verification.

## Capacity, safety and acceptance

- Transfer, queue delivery and storage fan-out have separate limits. Do not
  increase global admission or connection limits. Keep interactive capacity.
  Keep processor children isolated and internet-disabled. Do not parallelize
  paid pages within a ticket without a separate billing and revocation review.
- Acknowledgement is not publication. Only a committed version with its
  ticket result is ready. Retention/restore must not resurrect pending jobs.
  A retry after an uncertain provider charge must not bill that page again.
- Candidate benchmark: same 30 synthetic files and network, cold and warm,
  repeat three times. Measure first/last stored and ready, failures, queue age,
  per-route p50/p95 and bytes, DB wait, storage writes, processor/OCR duration,
  and editor onDocumentReady. Sample interactive traffic during the batch.
- Targets to validate, not promises: warm median inventory <1 s, editor
  config + source <5 s for a small DOCX, 30 x 1 MiB stored <60 s on a
  100 Mbps uplink; report processing time separately. Zero duplicate
  publications, unauthorized reads or lost accepted jobs. Compare error rates
  and provider spend before raising concurrency. Stop rollout on regressions.

## Implementation record

| Commit | Change |
| --- | --- |
| 5441034 | Spec and success criteria |
| 941b339 | A: single-version editor reads, snapshot pipelining and empty proposals |
| 703b6d8 | B: verified-original reuse and four artifact writers per job |
| ff1d14c | C: migration, receipt, progress, lease and publication fence |
| 54af04f | D: candidate-only queue and regional placement hint |
| 97cb327 | E: independent transfer pool, progress and inactive-tab deferral |
| 38bf8a8 | Index before opening the workspace snapshot; serialize only publication per matter per process |
| bf012c1 | Short retry path and queue timing metrics |
| d976077 | Incremental file-list updates without rerunning all panels |
| F (this checklist) | Reproducible verification target and rollout procedure |

The new path still streams the original via the authenticated engine for size,
MIME and digest checks. It does not send files, filenames or credentials to
Queues. No new public R2 access, bucket CORS, or paid OCR fan-out is required.
The engine validates the staged object again when reading it. Browser transfer
concurrency is three when enabled and two for the legacy API. The consumer
has two independent invocations, not two reserved or guaranteed VMs.
The existing engine capacity limit also applies to rendering and indexing.
Do not assume that raising any of these numbers improves throughput.

### Delivery and failure behavior

- Successful async PUT: 202 with a token, not a completed document. The
  notification runs under Worker waitUntil. Legacy clients still receive
  204 and register synchronously. The protocol cannot change mid-ticket.
- One backend poll per matter at a time, four seconds after the last response,
  while active. Counts include the caller's current grant over 24 hours.
  No new runs or approval checks from that workbench during processing.
  This is not a cross-user matter lock. Publications still use revision CAS.
- Consumer budget: 12 minutes per attempt, 15-minute claim, up to three
  attempts. Transient errors requeue after 30 seconds; request a Queue retry
  at 35 seconds. Terminal validation or authorization failures surface as
  failed. The existing 10-minute cron sweeps up to 100 eligible tickets,
  excluding notifications younger than five minutes. A lost initial send
  can therefore take about 5–15 minutes to recover, plus backlog. An abandoned
  claim must expire first. Never infer readiness from a queue acknowledgement.
- Alert on oldest active job and failed rows. Investigate before expiry;
  unprocessed tickets expire after 24 hours and are eligible for existing GC.
  Existing restore invalidation clears tickets. Do not replay old queue messages
  into a restored environment. Document data remains in PostgreSQL/R2.
- Monitor ledger_op_duration_ms for ingestion.wait (first claim age) and
  ingestion.attempt (processing including publication). Compare upload_url,
  put_upload, progress, and editor timings, storage retries, 429 and 503 counts.
  Preserve the isolation probe. A failing probe still blocks rollout.

### Local verification (no Cloudflare account required)

Use Python 3.12 with backend/test dependencies, Docker with the pinned PG17
pgvector image, Node 22.22 or compatible, installed frontend and Worker
dependencies, and Playwright Chromium. From ledger-7b on this workstation:

    make check-ingestion PYTHON=../ledger-ai/.venv/bin/python

The target builds the frontend, runs mocked browser checks and Worker tests,
then uses a disposable local database and a synthetic pinned Wrangler dry run.
The ordinary real-API workbench test intentionally skips. It does not deploy.
The 30-file PG check uses real restricted-role SQL, local immutable storage,
synthetic bytes and a stub indexer. It exercises concurrency and publication,
not throughput, document parsers, native rendering, live OCR or real Queue delivery.

Verified locally on 2026-12-15: 30/30 distinct synthetic publications with
two concurrent indexers. Tested duplicate staging, wrong digest, wrong version,
removed grants, unavailable workspace on editor reads, stale attempt rollback,
expiry, retry ceiling, failed sibling, recovery and reload. The wider selected
Python suite passed 93 tests before adding the dry-run test. Worker tests: 7
passed. Full Playwright run: 6 passed, 8 live-stack tests skipped. No hosted
post-change latency measurements or signed-in acceptance are claimed.

## Candidate-only rollout (operator approval required)

1. Confirm a restorable backup and drain the isolated candidate. Check the
   current Worker version, rollback pins, image digests, queue ownership,
   Access policy, database project, and region/residency approval. **Stop if
   the existing editor-disabled release gate rejects this candidate.** The
   checked-in deployment flow requires disabled native editing. An enabled
   ONLYOFFICE pilot needs separate release/security approval and reviewed
   configuration; do not bypass this gate to test performance. For the existing
   synthetic editor pilot only, see [the separate review profile](editor-pilot.md).
2. On an already-upgraded 010 candidate, have the owner apply only
   migrations/011_ingestion.sql before starting the new engine. The 004-only
   restore rehearsal is not an incremental migration command for 010.
   Verify the 011 capability markers and restricted runtime grants. Existing
   table-level SELECT/INSERT/UPDATE cover the new ticket columns. Do not
   grant DELETE, expose audit data or run a down migration.
3. Provision a private queue named exactly <candidate Worker name>-ingestion
   with no unrelated producers or consumers. For ledger-ai-cand set
   INGESTION_QUEUE=ledger-ai-cand-ingestion and PROCESSOR_MODE=cloudflare in
   the isolated candidate manifest. Set ENGINE_LOCATION_HINT=weur only when
   approved. Omit the hint to keep the default routing. Rebuild immutable
   engine/processor images, pin the revision and review the generated config.
   Do not deploy the checked-in serving Wrangler file. Both options default off.
4. After authorized deployment, verify the actual queue binding and consumer
   concurrency, cron, engine location, healthy isolation, and async_ingestion
   in /api/me. Existing containers can retain old environment until replaced.
   Run the synthetic benchmark above. Compare time to last stored versus last
   ready, refresh once mid-batch and test revocation plus native source access
   only within the permitted pilot. Record results before promotion.
5. Rollback: fence uploads, keep the consumer and recovery cron alive until
   queued/running counts reach zero, reconcile failed and expired jobs, then
   pause delivery. Restore the previous pinned candidate config and images
   using the release procedure. Leave additive columns in place. Never
   delete a queue containing outstanding work or roll back over serving.
