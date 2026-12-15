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
