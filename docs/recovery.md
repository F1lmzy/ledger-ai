# Recovery inventory (through 009)

| Owner | Data and disposition |
|---|---|
| Database owner | Dump all application tables, including immutable versions and dependencies, workspaces (ledger, scan readings, reviews), spans, indexes, plans, snapshots, workflow events, proposals, inference journals, exact distribution PDFs and approvals. Derived indexes and projections stay pinned, never re-infer decisions. |
| Storage owner | Copy all versions (including branches, exports), originals, raw scanned documents, raw DocLang, crops and inventory artifacts. Page image hashes identify rendered evidence, not separate objects. Preserve live upload digests; staging keys and active write leases are temporary GC exclusions, not committed documents. |
| Security | Preserve identity, assignments, ownership, policy and append-only audit including erasure tombstones. Maintain current controls independently of the document dump. |
| Operations | Invalidate editor sessions and upload tickets (including ticket-scoped OCR calls); committed OCR evidence lives with versions. Discard pulses, replace orchestration and reconcile from checkpoints. |
| Editor/provider administrators | Terminate sessions, expire vendor caches, logs and replicas under separate approved schedules. Confirm deletion; primary GC cannot recall downloads. |
| Backup custodian | Approve encrypted-set expiry and offsite replica destruction subject to holds. Isolate obsolete sets until destruction. |


## Operator runbook (010)

Use Python 3.12 with backend requirements and matching PostgreSQL 16 clients.
Run from the immutable release root, with all numbered SQL installed. Use
`python -m backend.recovery` below. This supersedes plaintext control/guard and
the manual Phase 3 restore. Never substitute the legacy archive for a complete set.

### Before a failure

1. Security maintains an authoritative control primary and a separate read-only
   witness login (SELECT on public.recovery_head). Protect that primary against
   rollback, including synchronous replication and promotion fencing if used.
   Set LEDGER_WITNESS_DSN only on recovery and clearance hosts. Require verified
   TLS. Never point it at the replacement, an asynchronous replica or a dump.
   If the latest head cannot be proven, **remain offline**. A rollback of both
   the authority and its copies cannot be detected here.
2. Custodians provision two independent raw 32-byte random files, mode 0400,
   via separate secret mounts. LEDGER_BACKUP_KEY and LEDGER_CONTROL_KEY contain
   paths only. Grant each writer only its own key and destination. Grant both
   temporarily to the isolated recovery process. Never log DSNs or key bytes.
   Use dedicated private mounted POSIX directories on separate failure domains
   with atomic rename, fsync and protected immutable replicas. Never use the
   object root as the archive. Keep escrowed old key versions until all their
   sets and holds expire. On compromise rotate credentials, issue fresh keys,
   recapture controls and data, verify and revoke compromised access.
3. Database owner configures DATABASE_URL and equivalent libpq PG* settings
   for pg_dump. Use owner access, not runtime. Configure the matching object
   store and LEDGER_IMAGES (ordered comma-separated sha256:... release digests).
   Capture after draining API, workers, editor writes and GC. Keep migrations
   fixed. Schedule at least every 12 hours with the deployment's drain hook.
   Budget a write outage for the whole copy. The driver imports an exported
   database snapshot and holds the shared GC lock. Size RAM for the whole dump
   plus encryption copies and the largest object. Do not use for unbounded sets.

```sh
umask 077
python -m backend.recovery backup /mnt/ledger-sets --days "$APPROVED_DAYS"
python -m backend.recovery verify /mnt/ledger-sets
```

4. Security exports controls after every policy, approval or approved-workspace
   change, and once more under the final fence. Use a new immutable path:
   `python -m backend.recovery control "$NEW_PATH"`. A successful export
   is not proof of freshness. Verify independent access before releasing the fence.
5. Install `infra/recovery.cron` with the verifier's read-only mount and backup
   key. Page on nonzero, missing heartbeat or rising age before 24h. Verification
   authenticates all unexpired sets and reads every object. Schedule regular
   full restores too. Expiry rejects restore but does not shred media. Custodian
   removes expired sets, incomplete attempts, snapshots and replicas only after
   hold clearance. Extend protection before expiry with a new verified set;
   never edit signed timestamps. Record provider destruction receipts.

### Retention window

Counsel approves days since last workspace update. Set once via
`python -m backend.ops retain "$ORG" "$DAYS"`. Schedule:

```sh
python -m backend.recovery retain "$ORG" --days "$DAYS" --limit 10
# Only after review and after explicitly revoking assignments:
python -m backend.recovery retain "$ORG" --days "$DAYS" --limit 10 --apply
```

Restrict preview output to the operator. Each invocation selects current
candidates, not a frozen list. Repeat until zero. Any live write lease defers
the whole batch. Reserve a quiet hour after the last write; investigate
pending proposals, editors and jobs rather than clearing protections.
Maintenance locks can block writers; retry lock timeouts. Check retention.batch
and erased audit records. Preview `python -m backend.ops gc` before adding
`--apply` on the exclusive database/bucket pair. Shared hashes survive.

### Replacement and cutover

1. Incident commander blocks all ingress, stops and fences old dispatchers,
   publishers, editors, callbacks and GC. Freeze the source authority through
   cutover. Deny provider and editor egress. Revoke old credentials. Prepare
   a private independent host, empty database and new empty R2 bucket or
   volume. Use fresh keys scoped only to this bucket. No runtime logins,
   seeds, workers or application access during load. The fence is external;
   --fenced is an operator assertion, not a firewall.
2. Point DATABASE_URL at the new owner database. Set STORAGE_MODE=r2 with
   R2_ENDPOINT, R2_BUCKET, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY, or use
   STORAGE_MODE=local with a new BLOB_ROOT. Match the release and images.
   Mount the selected complete directory under its original set ID. Run:

```sh
python -m backend.recovery restore "$SET_DIR" "$LATEST_CONTROL" --fenced
```

3. Fail closed on **any** error. Never serve a partial load: pg_restore can
   commit before the guard. Destroy only disposable targets and start again
   with empty resources. Never repeat reconcile by hand. The driver invalidates
   sessions and tickets, disables external inference and retention, quarantines
   erased matters, unions holds and advances offline work once. Lost changes
   to approved workspaces supersede prior approvals. Quarantine is not physical
   erasure. Review stale provider charges and unmapped or disabled jobs manually.
4. Restore least-privilege grants from infra/runtime.sql after owner checks.
   Use fresh service secrets and an isolated queue. Privately test citation,
   old versions, denial, hold, pending and completed runs, approval and export.
   Security compares directory, assignments, ownership, holds and tombstones.
   Immediately before switching ingress require a successful
   `python -m backend.recovery clearance` against the still-fenced authority.
   This rechecks the applied receipt, not network policy. No command opens
   traffic. Require operator sign-off, establish the new witness and export
   the new lineage before accepting writes.
5. Record outage, loss, counts and unresolved actions without matter data.
   Rotate temporary credentials. For a drill, stop the replacement, destroy
   its database, bucket versions, editor cache, temporary keys and snapshots.
   Confirm destruction independently. Never point cleanup at the source.

## Synthetic acceptance record

Run `make test-phase3 && make test-recovery6b` with Docker, pgvector/pgvector:pg16
and the Phase 3 Python environment. **Same-host simulation only.** Real PostgreSQL
containers and independent local directories, Docker PostgreSQL clients, in-process
HTTP, offline replay and direct workflow advancement. No live R2, external model,
editor, independent host, DNS switch or production key vault. The drill pins the
PostgreSQL image only; deployment must pin all images.

| Measurement | Observed |
|---|---|
| Phase 3 baseline / focused tests | PASS, 4.02 s restore / 10 passed |
| Snapshot start to simulated source write stop (observed recovery point gap) | 2.688 s; 10/10 snapshot versions restored, 1 later version lost |
| Snapshot age at driver completion | 3.704 s |
| Preflight / database / guard and objects / reconcile and commit | 0.028 / 0.562 / 0.307 / 0.045 s |
| Recovery attempt with infrastructure and keys ready through private HTTP checks and clearance | 3.45 s, including driver, excluding provisioning and negative tests |
| Inventory and dispatch | 8 objects verified; 2 jobs reconciled; completed publication remained single |
| Controls | Revision 47; stale and missing-key attempts stopped; grant denied, deleted matter inaccessible, hold retained |
| Data checks | Citation, prior download, fresh export and approved PDF passed. Superseded approval returned 409. Shared tenant download survived purge and GC. |

Ingress remained closed. No evidence yet for the 24 h / 60 min objectives at
deployment scale. Obtain an independent-host and distinct-bucket report including
provisioning downtime, release digests, replication freshness, directory and hold
sign-off, queue isolation, real traffic cutover, alert delivery and cleanup receipts.
