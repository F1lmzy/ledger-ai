# Historical test record: local application

**Release decision: Do not use this build for client data.** The team could not verify the hosted environment.
This record covers local changes on top of `6c60972`. It does not certify the current revision.

| Question | Result |
| --- | --- |
| Did the engineering cases pass? | All 30 passed in the local environment. |
| Did the application recover after a restart? | Two runs each produced one Word update. The checks found no duplicate decisions. |
| Did the team verify the hosted services? | No. The team lacked staging credentials. |

The team used Linux x86-64, Python 3.12, Node 22.22.3, Docker 29.5.3, PostgreSQL 16 with pgvector, Temporal, Chromium, and ONLYOFFICE CE 9.0.
The tests used separate local services. The team did not send the documents to a remote service.
The commands below identify historical tests. For current instructions, refer to the [evaluation guide](../../evals/README.md).

## What ran

| Environment / command | Result | Evidence and qualification |
|---|---|---|
| Host `.venv/bin/python -m pytest -q backend packages/contracts/tests` | PASS | 77 passed, 10 skipped. Not all host integration prerequisites were present. Includes fail-closed startup, package rejection and denied network socket creation in the Linux processor. |
| Local `make test-phase3` (`python -m evals.phase3`) | PASS | Disposable PostgreSQL, ASGI HTTP, real RSA signature with substituted key lookup, local storage plus botocore-stubbed R2 PUT/conditional duplicate/read/registration/retry/download. Alder has two matters, Birch one. Tested admin without assignment, contributor, viewer, lead and dual membership. Direct reads, changed role, denied writes with no extra job/version/event, authenticated resolution, signed editor source and denied delayed callback, restricted reports and replay. No live IdP or R2. |
| Local UI and service | PASS | Frontend build, two mocked browser cases and real Chromium tenant selector/list/denial/revocation case. The first tenant test overlapped API recreation and failed setup. It passed against the stable peer on port 28001. No claim of a remote browser session. |
| Local `make eval-docker` | PASS | 30 passed, 0 failed, 0 blocked on both initial baseline and candidate run. The later 38-file E16 took 205.727 s. Includes Calc/Writer, document checks and infrastructure concurrency/crash cases. |
| Local `make eval-reliability` | PASS | All five targets in sequence in the dedicated `ledger-p3` project. Real worker kills after planning and publication, Temporal acknowledgement, API/DB restart, SSE cursor replay, two API writers, stale input rejection, duplicate callback, rollback of failed transaction, dispatcher outage, cancellation/retry, Chromium native save, text reconciliation and PDF. [Sanitized recovery aggregates](recovery.json). |
| Local cross-image rehearsal `python -m evals.rollback` | PASS | Candidate `sha256:7f4430478a3a509ef7f8756e09ba30586df97332fbabc2c69ad6738d2bd63f9d` wrote an issue decision and checkpoint. Earlier Phase 3 image `sha256:85057009481077ee44c36354a3b6433cf399235d6dab0f68b3d3d245284f0bc9` reopened the original, preserved the decision and completed the same run under repeat delivery. Shared additive schema, manual step delivery, not a Worker rollback. |
| `make check-cf` | PASS (build only) | TypeScript, frontend assets, Wrangler dry run, engine and editor image builds. No production command used. |
| `make preflight-cf ENVIRONMENT=staging` / live staging | BLOCKED | `wrangler whoami` reported unauthenticated. No staging account ID or API token supplied. Managed DSN, Access app, R2 credentials, domains and deployed bindings remain unverified. Resume with the [staging preflight](../../infra/cloudflare/README.md). |

These are development runs, not a single immutable release attestation. Reliability ran before final hardening of logging, credentials, stream polling and operator helpers. The image rollback pair represents intermediate builds. A later `make test-editor` rerun passed with the expiring configuration JWT, signed source, callback, authenticated attribution, reconciliation and PDF on image `sha256:ca980f2668d8f3d0021b4a58d4fa448c2db6dffe92876388e847c2eb10e7a981`. Re-run all gates on the frozen release commit. The new hosted CI workflow, secret/dependency scans and protected runner have not been certified here.

## Measurements

- Both durable matters ingested all 38 files from zero. Each published exactly one canonical Word update. All eight semantic comparisons matched. There were 292 decision rows, no lost or extra decisions, 58 committed edits and 67 ordered events per run. All 32 distinct URL/quote lookups resolved after restart. Cached PDF and historical Word bytes survived. The job still requires legal review.
- Last synthetic run: revocation through SSE closure **0.369 s** including grant update. Reconnect and existing editor source access failed immediately after commit. Reassignment did not revive the old job. No measurement of eviction from Document Server buffers or IdP session termination.
- Mixed synthetic ASGI run: one Birch DOCX registration alongside one Alder audit-only job and 40 serial citation/version reads. Read p50 **181.8 ms**, p95 **292.4 ms**, zero failed reads. Process high-water RSS 170,940 KiB; three concurrent database connections observed. RSS excludes child processes. Small local sample, not a throughput or full-draft load guarantee.
- Synthetic recovery: actual custom-format `pg_dump`, separate empty database on the same disposable PostgreSQL server, independent object root, manifest and hash checks. **6.43 s** from database creation through replay, citation and new PDF-to-DOCX export. No missing checked records from the snapshot. Applied later revocation and erasure from a separate control snapshot. Verified completed, queued and planned work, preserved review and pending branch. A simulated stale checkpoint triggered the operator alert and replay cleared it. These results meet the fixture's 60-minute RTO and 24-hour snapshot RPO, not a measured disaster SLA. No real backup schedule or key-loss drill.
- The populated upgrade case removed assignment metadata from an existing branch and active job, reapplied migration 004 and verified deny-by-default plus explicit sponsorship. This was not an untouched historical production dump. GC ran during publication, retained leased bytes and held data, then removed five eligible hashes after simulated lease expiry. Birch still downloaded the same original. The application log canary check covered the ASGI layer, not external proxies.

Run `RECOVERY_DIR=<private-report-directory> .venv/bin/python -m evals.evidence` to regenerate the sanitized recovery comparison. Do not upload the underlying room, SQL dump, traces, identifiers, screenshots, snapshots or raw reports to shared CI.

## Release blockers at the time of the tests

1. Provision authenticated staging. Exercise the real gateway, R2, TLS, Access, Workflow duplicate delivery and cold start. Rehearse rollback with pinned images and active jobs. Build success does not demonstrate these boundaries.
2. Verify editor WebSocket, signed source, cache, callback and revocation on both deployed origins. Resolve CE distribution and retention obligations. Keep editing disabled if those checks fail.
3. Complete independent sandboxing of drafting/verification and cloud resource limits. Validate network, identity, runtime DB privileges and canary redaction end to end. Keep inference offline.
4. Automate encrypted backup expiry, current control-state replication and restore fencing. Test a full-size cross-host restore with keys and an actual populated historical upgrade. Approve retention periods and run protected CI on one immutable revision.

[Operator guide](../../docs/phase-3.md) · [Cloudflare preflight](../../infra/cloudflare/README.md)
