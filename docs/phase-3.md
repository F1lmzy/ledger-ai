# Phase 3 operations — isolated release candidate

**Decision: local synthetic use only. No customer traffic.** Read the [measurements and limits](../outputs/phase-3/README.md) before treating a check as evidence. [Phase 2](phase-2.md) describes the drafting protocol. This guide supersedes its identity, object URL, recovery and deployment instructions.

## Run and reproduce

Use Linux, Docker Compose v2, uv, Python 3.12, Node 22 and Chromium. Allow about 2 minutes for the synthetic rehearsal after installation and 15–25 minutes for private regression. Use a dedicated host or project. Do not attach a test harness to an existing customer stack.

```sh
uv venv --python 3.12
uv pip install -r backend/requirements.txt pytest pytest-asyncio reportlab
(cd frontend && npm ci && npx playwright install chromium)
make test-phase3
make up
make doctor
(cd frontend && TENANT_API=1 npx playwright test tests/tenants.spec.ts)
```

The synthetic test starts a disposable pgvector container on a random loopback port. It uses the actual ASGI routes and PostgreSQL, local blobs, RSA-signed assertions with a test public key, a substituted editor save and in-process checkpoint delivery. The Playwright case uses the running API. Use `http://localhost:5173`, not the API port, for the workbench. The selector is local impersonation. Do not expose these ports, the development signing keys or Temporal dev UI on the internet.

## Access

| Action | Unassigned administrator | Viewer | Contributor | Lead |
|---|---|---|---|---|
| Create matter; grant, replace or revoke assignments in own organization | Yes | No | No | No |
| List/open assigned matters, ledger, issues, versions, evidence, download, closing list, branch compare, SSE, editor view | No | Yes | Yes | Yes |
| Private run report | No | ID/checkpoint | Plus initiating principal and dispatch time | Full inputs, plan and result |
| Stage/register, export, edit, resolve, start, retry, cancel, keep current | No | No | Yes | Yes |
| Promote, reject or reconcile native branch | No | No | No | Yes |

Administrator is a separate membership bit. Creation assigns the administrator lead on the new matter. Administrators can grant themselves access, with an audit record. This is not a two-person approval scheme. The operator provisions memberships, holds and retention through a separate owner connection. Users cannot choose their reviewer identities. Human display names are directory labels, not unique identifiers. Reconstruct decisions with the durable principal UUID and transaction audit. Embedded historical Office author strings are document content, not proof of identity.

### Local example

`make up` applies numbered migrations and `infra/local.sql`. Partner and Admin manage Alder. Birch manages Birch. Counsel and Viewer are Alder members. Joint belongs to both firms. No assignment follows from membership alone. Use the home page selector or `X-Local-User` and `X-Organization` on loopback only. Create two matters as Partner, copy one ID from the URL and assign only that one:

```sh
BASE=http://localhost:8000/api
COUNSEL=$(curl -fsS -H 'X-Local-User: counsel' "$BASE/me" | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["principal"])')
# Set MID to the assigned UUID. Replace contributor with viewer, lead or revoke to change access.
curl -fsS -X PUT -H 'X-Local-User: admin' "$BASE/admin/$MID/assignments/$COUNSEL?role=contributor"
curl -fsS -H 'X-Local-User: counsel' "$BASE/matters"
```

For deployed requests use the same endpoints with Access authentication, never local headers. The active organization only narrows verified memberships. Choose another organization from Home. The Worker and service verify the Access assertion independently. No application refresh token is stored. The staging entrypoint rejects missing identity settings, local storage, dev passwords, insecure TLS, weak service secrets, test barriers and nonpersistent mode. The preview adapters are not deployment entrypoints.

### Install or upgrade

1. Back up and freeze Phase 2. Stop **all** old APIs, dispatchers, workers and editor ingress. Never overlap an unauthenticated publisher with this release. Inventory workspaces and in-flight jobs privately. The old database did not identify firms; no inference from filenames or names is safe.
2. Provide owner `PG*` settings to libpq/psql and an equivalent `DATABASE_URL` to the CLI via the secret manager. Use a separate non-owner runtime role. Run the numbered SQL only, not the local seed. The additive migration leaves historical reviews and snapshots in place. Unknown owners have no assignments. Historical tickets and sessions have no grant and cannot be reused.
3. Provision the first administrator and members. Use the exact verified issuer and stable subject, not an email or client-supplied display claim. Record the returned UUIDs. Repeating `member` without `--admin` removes administrator authority. Review all existing assignments separately.
4. Reconcile each entry of an approved ownership map with the source inventory. `adopt` assigns the specified lead and makes that person sponsor of active legacy work. Review those inputs first. The operation is one transaction and refuses already-owned or previously erased IDs. Do not start services until the mapping is reviewed.

```sh
for f in migrations/*.sql; do psql -X -v ON_ERROR_STOP=1 -f "$f" || exit 1; done
psql -X -v ON_ERROR_STOP=1 -v runtime=ledger_app -f infra/runtime.sql
export ACCESS_ISSUER=https://your-team.cloudflareaccess.com
.venv/bin/python -m backend.ops member Alder "$ADMIN_SUB" 'Firm administrator' --admin
.venv/bin/python -m backend.ops member Alder "$LEAD_SUB" 'Matter partner'
.venv/bin/python -m backend.ops adopt Alder "$MID" "$LEAD_UUID"
psql -X -c 'SELECT w.matter_id FROM workspaces w LEFT JOIN ownership o USING(matter_id) WHERE o.org IS NULL'
```

For local adoption use `docker compose exec -T api python -m backend.ops adopt Alder "$MID" "$LEAD_UUID"` after migration. Match the existing blobs, durable DSN and provider settings. A mismatch stops a resumed job instead of reinterpreting old evidence. Reject unexpected legacy active runs and start new reviews. Only logs and operators with an authorized database role can read the audit table; runtime uses INSERT only. `infra/runtime.sql` assumes fresh roles without inherited ownership, not the default Compose superuser. Verify grants with the actual managed service.

### Revocation policy

- Each replacement creates a new grant UUID. A stale grant cannot revive after reassignment. Direct resource IDs resolve to a matter before use. Out-of-scope resources return 404. A viewer write returns 403. Commit transactions take shared locks on grants. Revocation waits for an earlier commit, not for document processing. An already authorized HTTP response may finish. Download and crop URLs require a new authenticated request each time.
- SSE checks membership, grant generation and assertion expiry when subscribing, polling every 250 ms and during long replays. The synthetic test fails if the stream does not close in 2 seconds. This is a healthy-service objective, not a hard network delivery guarantee. A disconnected IdP user can retain an already issued JWT until expiry unless the matter grant is revoked. Set short Access sessions. Remove the local grant for urgent revocations.
- Upload tickets expire in 15 minutes. Editor source tickets last 5 minutes. Source reads and signed callbacks require a live assignment and a session no older than 30 minutes. Replayed final saves do not duplicate versions. Existing editor buffers, downloaded bytes and browser state cannot be recalled. Revoke the Access session and terminate the Document Server session operationally if needed. Do not promise active socket eviction.
- Runs keep the initiating principal, grant, correlation ID, heads and input policy. The execution service checks the pinned grant at claim and commit. Revoked work fails without publishing. A retry is a new request by a currently authorized person against current evidence, including the prior assumptions. Reusing a start key is scoped to actor, matter and retry source. Cancellation closes the publication gate. Dispatchers have no public document endpoint. Workflow steps require their own token and run/matter/generation. The editor uses a third trust domain. The service identity in audit is distinct from the initiating human.

## Data lifecycle

The browser sends a filename, role, MIME, byte count and SHA-256. Same-origin PUT verifies the ticket and raw bytes. Registration re-reads and verifies the immutable object, checks signatures and indexes it. The API stages private local or R2 hashes; no anonymous presigned read or Worker-side legal projection exists. Postgres contains names, legal projections, version ancestry, reviews, plans, events and indexes. A hash is not a permission. API reads address a version or a span, never a caller-selected hash.

Durable ingestion, replay OCR and export run in disposable Linux child processes. The processor receives document bytes and metadata, not environment credentials. It runs as an unprivileged UID in the root-started image. Seccomp allows Unix sockets for UNO and denies IP sockets. Default budgets: two child slots, 180 CPU seconds, 240 seconds elapsed, 3 GiB address space, 512 MiB per output, 100 MiB input, 256 MiB expanded OOXML, 4,096 members. Compose caps each engine at 4 GiB, 256 processes and 1,200 MiB shared temporary storage. Check the actual runtime supports these controls. Macros, ActiveX, embedded packages and external data relationships fail. Ordinary HTTP(S) and mail hyperlinks are retained, not fetched. Correct the document and retry. Failed conversions do not create valid exports.

This is not a full parser sandbox. Drafting, comparison and accepted/rejected verification still parse previously indexed packages in trusted processes. In particular, the workbook engine can invoke Calc during drafting. Child processes share the container filesystem and UID. Do not use hostile client files until independent filesystem and egress isolation, PDF active content review and enforced cloud disk limits are verified. Native editing sends a full copy to the configured editor. Define cache eviction and backup treatment with that operator. Never log input names, queries, bearer headers, cookies, callback bodies, JWTs, snapshots or text. Proxy and vendor logging controls require separate verification.

The only allowed durable provider policy is `offline` in `organizations`. API and worker reject live mode. Credentials for live inference are not passed by normal Compose. Replay misses use local evidence or warnings, not a network fallback. Run snapshots record offline policy. No live disclosure path is authorized. The standalone `benchmark-live` is a separate explicit disclosure decision. Do not point it at a tenant workspace.

### Hold and erase

Use the operator role and a dedicated database/storage pair. No age-based purge is enabled by default. `retain` uses days since last workspace update, **not** matter close date. Omitting days disables expiry. The following are alternatives, not an automatic deletion script:

```sh
.venv/bin/python -m backend.ops hold "$MID" on
.venv/bin/python -m backend.ops retain Alder "$APPROVED_DAYS"
.venv/bin/python -m backend.ops preview
# Only after authorization, with no hold, active run or unexpired pending upload:
.venv/bin/python -m backend.ops erase "$ELIGIBLE_MID"
.venv/bin/python -m backend.ops gc
# Review the preview and verify the bucket contains only this database's objects.
.venv/bin/python -m backend.ops gc --apply
```

Use `hold "$MID" off` only after release approval. Erasure is atomic per matter. Resume by previewing remaining IDs. GC removes expired tickets, leases, rolled-back hashes and unreferenced originals, branches, exports, raw OCR and crops. It scans all versions including held and unmapped work. A one-hour write lease and shared/exclusive PostgreSQL advisory locks protect concurrent staging/publication. Do not use multiple databases against one bucket. Stop legacy writers before first collection. Re-run after the grace period or a storage failure. No physical erasure of shared content while another reference survives. Audit tombstones remain. Set backup expiration, immutable copy retention and legal periods with counsel. Purging primary storage does not purge a backup or third-party cache.

## Incident procedure

1. Check `curl -fsS http://localhost:8000/_live`, then `curl -fsS http://localhost:8000/_health` and `make doctor`. Liveness needs no dependencies. Readiness checks schema and storage (not a write test). Test the editor and workflow separately. For staging use authenticated HTTPS. The connection limit defaults to 12 per process. Alert on sustained use above 9 or processing slots full for 60 seconds. Keep initial concurrency to one ingest and one draft per engine pending larger tests.
2. Use `docker compose exec -T api python -m backend.ops status` or `.venv/bin/python -m backend.ops status` on the owner connection. Use a run UUID from Activity. Alert on an undelivered queue over 60 seconds, no Temporal pulse for 45 seconds or no run update for 12 minutes. During cloud sleep allow one cron interval plus cold start. Investigate every failed job. A generation is an orchestration attempt, not a new draft.
3. Check worker availability, failed requests, dispatch lag and last checkpoint. Use the queries below as an operator. Checkpoint 0 means no plan committed. Checkpoint 1 on a running Word job means planning committed. A completed run is authoritative even before acknowledgement. Use `X-Request-ID` and correlation, not the original URL. Alert on repeat conversion errors or publication retries. Do not print `inputs`, `plan` or `result_ledger`.
4. Correct dependency problems and restart the worker. Do not enqueue another job for a lost acknowledgement. For lost orchestration use the fenced recovery procedure below. For changed evidence or revoked access, arrange a fresh authorized review instead. Legal issues can remain after successful completion.

```sql
SELECT r.id,r.status,s.checkpoint,s.generation,s.correlation,
       s.dispatched_at-r.created_at AS dispatch_lag,r.updated_at-r.created_at AS elapsed
FROM workflow_runs r JOIN run_snapshots s ON s.run_id=r.id WHERE r.id=:'run';
SELECT id,event_type,created_at,redacted_payload_json->>'attempt' AS attempt
FROM run_events WHERE workflow_id=:'run' ORDER BY id;
SELECT service,action,outcome,logged_at FROM audit_log
WHERE correlation=:'trace' ORDER BY seq;
SELECT action,outcome,count(*) FROM audit_log WHERE logged_at>now()-interval '15 minutes'
AND action IN ('export','register','published','callback') GROUP BY action,outcome;
```

## Backup, restore and reconciliation

Initial staging objectives: **RPO 24 hours** for document data, **RTO 60 minutes** after access to keys and replacement infrastructure. No stale grants or erased access may be restored. Archive the latest access/hold/deletion control state separately after each policy change. Fence the service if freshness cannot be established. This is a manual control, not an automatic cross-region journal.

1. Freeze writes, dispatch and GC. Drain in-flight publications. Use owner credentials, an encrypted restricted destination and protected libpq settings targeting the **same** DB as `DATABASE_URL`. Keep database and object encryption keys, CA material and secret versions available separately. With `umask 077`, use `pg_dump -Fc -f "$BACKUP/ledger.dump"` and `.venv/bin/python -m backend.ops archive "$BACKUP/objects"`. The destination subdirectory must be new. Require a complete manifest and an authenticated backup system. Capture `.venv/bin/python -m backend.ops control "$CONTROL_NEW"` on separately protected, versioned storage. Do not substitute a stale file from the dump. Keep the release image digests and schema revision.
2. Restore into an empty private database and a **different** empty bucket or volume. Block public entry, stale workers, callbacks and provider traffic. Restore secrets for the new environment, never production dispatch credentials. Run `pg_restore --exit-on-error --no-owner -d "$PGDATABASE" "$BACKUP/ledger.dump"` with the new owner. Apply any compatible migrations and runtime grants. Repoint `DATABASE_URL`, storage and CLI credentials. Do not run local seeds on a restored deployment.
3. Apply `.venv/bin/python -m backend.ops guard "$LATEST_CONTROL"`. It removes obsolete grants, reduces admin rights, unions holds, quarantines deleted matters, invalidates upload/editor sessions and preserves tombstones. Quarantined backups still contain bytes; keep them isolated and schedule destruction. Check identities and ACLs against the current directory. Do not open service if an owner, hold or deletion is uncertain.
4. Run `.venv/bin/python -m backend.ops recover "$BACKUP/objects"` then `.venv/bin/python -m backend.ops verify`. Both check hashes. Do not regenerate prior decisions, indexes or packages. Current projections are rebuildable in principle; the immutable bytes, dependencies, grants, reviews, audit, run events, plan and checkpoint are irreplaceable. Use a fresh Temporal namespace/queue or isolated Cloudflare workflow. Keep the original dispatchers fenced.
5. Run `.venv/bin/python -m backend.ops reconcile` **once while stopped** if orchestration history was lost. This increments the delivery generation and clears the delivery marker only for active mapped offline jobs. A new execution starts at step 0, skips committed checkpoints and retains the original logical run. Completed publications are not scheduled again. Start the matching worker and API privately. Verify a citation, historical download, hold, denied grant, branch comparison, event sequence, pending work and fresh export before enabling ingress. Record elapsed time and compare against backup inventory. A service restart is not this drill.

## Release gates

Use [the staging runbook](../infra/cloudflare/README.md). Keep private results off shared runners. `.github/workflows/phase3.yml` separates synthetic checks from the protected manual regression. Require a protected environment, trusted main branch and disposable private runner. Run `make eval-docker` then `make eval-reliability` serially. These overwrite reports. Use a separate checkout. `RECOVERY_PROJECT`, `RECOVERY_DIR`, `PG_PORT`, `API_PORT`, `PEER_PORT`, `SECOND_API`, `OFFICE_PORT`, `TEMPORAL_PORT` and `TEMPORAL_UI_PORT` can isolate recovery. Playwright still reserves 5176. Disable inherited forwarding overrides.

For local rollback use two compatible authenticated image IDs on an isolated `ledger-p3*` Compose project. Start PostgreSQL and migrate, stop API, peer and worker and leave the project database and blob volume attached. Run `REHEARSAL_PROJECT=ledger-p3 CANDIDATE_IMAGE=<new-id> PREVIOUS_IMAGE=<old-id> .venv/bin/python -m evals.rollback`. The candidate records a decision and a plan. The earlier image verifies the original, replays and finishes the job. For real releases pin both versions and preserve the additive schema. Do not drop columns during rollback. If schema or checkpoint formats are incompatible, keep ingress closed and forward-fix or restore to isolation and account for subsequent writes. Reverting a snapshot in place would discard newer work.
