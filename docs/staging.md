# 6C · populated upgrade, not a cutover

Run from the repository root. The serving Worker and database are **read only** here.
Never source the serving dotenv file. Do not put credentials in arguments, shell traces,
Wrangler output, tickets or Git. Use separate OS-private files outside the checkout.
Use synthetic matters only. The previous Phase 3 application cannot consume xlsx-v1.

## 1. Discovery and local rehearsal

Use Python 3.12 with backend requirements, pytest, reportlab, Pillow and openpyxl,
Node 22, Docker on Linux with cgroup v2 and OpenSSL. Keep assertions enabled.
Use a clean environment without exported provider, editor or database credentials.

```sh
export PYTHON=.venv/bin/python SERVING_ENV="$HOME/private/serving.env"
umask 077
INVENTORY_RECORD="$HOME/private/baseline.json" make inventory-cf
(cd frontend && npm ci)
make check-cf
docker build -t ledger-6c:engine -f backend/Dockerfile .
export PROCESSOR_IMAGE=ledger-6c:engine
PROCESSOR_CANARY=synthetic "$PYTHON" -m backend.probe
"$PYTHON" -m evals.launcher
"$PYTHON" -m evals.upgrade
```

Inventory selects only Cloudflare account/token, origin, issuer, audience and runtime
DSN. It issues GETs without following redirects and read-only SQL. The version and
digest comparison stays unknown without independent expected pins. A Worker annotation
does not prove image contents. The private file captures provider pins, not secrets.
To check the packaged CA inside the engine without a DSN argument:

```sh
"$PYTHON" -c 'import os; from evals.inventory import serving; print(serving(os.environ["SERVING_ENV"])["DATABASE_URL"])' |
  docker run --rm -i -v "$PWD/evals:/app/evals:ro" ledger-6c:engine python -m evals.pool
```

The local run uses archived 4a6224a, an ephemeral loopback PG17 with matching
dump/restore clients, synthetic file storage, local identities and direct checkpoint
delivery. It restores into an empty database before upgrading. The previous application
runs from archived 8e8ac36 in another process, sharing the restored state and local
processor image. This is not a Cloudflare deployment, R2 test or live model test.

## 2. Bootstrap an isolated candidate

An authorized operator must pre-provision a private Worker, three script-local DO
namespaces, custom HTTPS host, separate Access app/audience, workflow, private bucket
with bucket-only credentials and separate Supabase PG17 project. Disable workers.dev,
previews, public R2 domains and sensitive logs. Keep document ingress and dispatch
fenced. Use the binding names, cron and classes in infra/cloudflare/wrangler.jsonc
but **never deploy that serving file**. Set EXPECTED_PROJECT to the project ref,
R2_BUCKET to the isolated name and REHEARSE_DELIVERY to synthetic on the bootstrap
version. Pin the compatible build 8e8ac36 and its tested image as the fallback on this
candidate only. Record its version before upgrading. Keep Access on all paths except
exact POST /_internal/start (Worker bearer token); never expose the step route.

Supply Worker secrets DATABASE_URL, R2_ENDPOINT, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
STEP_TOKEN, WORKFLOW_TOKEN, ACCESS_ISSUER, ACCESS_AUD and PUBLIC_URL. Use distinct
random tokens of at least 32 characters. No editor or model secrets. Worker secrets
are opaque to management APIs: attest their values from the provisioning system.
Use a percent-encoded Supabase pooler URI (role.project, postgres database, port 6543).
Use a separate owner on the session pooler, port 5432. The engine resolves verify-full
with /app/backend/certs/supabase-ca.crt; a missing CA or project mismatch blocks it.

For Cloudflare-native 6A (no external Linux Docker VM), set `PROCESSOR_MODE=cloudflare` in `CANDIDATE_ENV`, bind `PROCESSOR_CONTAINER` (`LedgerProcessorContainer`) via `v2` migration, and supply a distinct random 32+ character `PROCESSOR_TOKEN` secret. `evals.candidate` pins `PROCESSOR_IMAGE` (or reuses the pinned `ENGINE_IMAGE`).

Alternatively, to run an external private Linux launcher, follow [processor.md](processor.md) on a dedicated private Linux launcher. Pin the
processor image by immutable ID, preload it and supervise the broker. Bind only an
isolated private address via PROCESSOR_BIND, port 9443, firewall to engine egress.
Use TLS 1.3, separate dedicated peer CAs, matching hostname SAN and client/server EKUs.
Set PROCESSOR_IDENTITY (leaf chain and private key PEM) and PROCESSOR_PEER_CA (other
side's CA PEM) separately at each end. Start python -m backend.broker. Set the engine
Worker secrets PROCESSOR_HOST (private DNS), PROCESSOR_IDENTITY and PROCESSOR_PEER_CA.
No Docker socket or public launcher. Private TCP connectivity from Containers is a
prerequisite, not established by loopback. Run PROCESSOR_CANARY=synthetic python -m
backend.probe inside each runtime. Require both overlapping rows and denial checks
in processor.md; startup repeats the challenge before dispatch. No bypass on failure.

## 3. Operator manifest and commands

Export CANDIDATE_ENV pointing at a distinct mode-0600 dotenv file. No interpolation.
Supply CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN, WORKER, WORKFLOW, BUCKET,
PUBLIC_URL, CONFIRM_STAGING_URL (same exact origin), ACCESS_AUD, PROJECT, DATABASE_URL,
REHEARSE_DELIVERY=synthetic and independent **current** VERSION, MESSAGE and DIGEST
(sha256:…). A missing pin, permission, namespace, private route or binding is a stop.
Use a scoped token; require uninterrupted exclusive release control.

For migration add OWNER_URL, DRAINED_PROJECT and RESTORE_TESTED_PROJECT. The last two
must equal PROJECT **only after** independent operator verification. Seed the isolated
004 fixture as in evals/seed004.py with provisioned identities; do not run local.sql
on Supabase. Stop all publishers, new starts and scheduled dispatch. Capture PG17
pg_dump -Fc, roles/grants, manifest and all referenced immutable objects under private
retention. Use a private libpq service or password file. Test PG17 pg_restore
--exit-on-error into an empty, separate recovery project; verify controls, grants,
checkpoints and object hashes before declaring restore tested. See [recovery.md](recovery.md)
for fencing and witness requirements; substitute matching PG17 tools. Do not mix
supplied 004 backups with a live 010 control head. Never restore over serving data.

For deploy set REVISION to clean HEAD and ENGINE_IMAGE and OFFICE_IMAGE to independently
reviewed registry.cloudflare.com/account/repository@sha256:… references. Build and push
outside this harness with release authorization. Record processor digest separately.
For verification add WORKFLOW_TOKEN, LEAD_SESSION, CONTRIBUTOR_SESSION, VIEWER_SESSION
and OUTSIDE_SESSION (short-lived CF_Authorization values). Lead must administer the
first organization; outside belongs to another firm. Set ACCEPTANCE_RECORD to a new
absolute private path. For rollback add PREVIOUS_VERSION, PREVIOUS_DIGEST and a fresh
ROLLBACK_RECORD path. The pins must come from this candidate, never Phase 3.

```sh
export CANDIDATE_ENV="$HOME/private/candidate.env"
make candidate-preflight
make candidate-migrate
make candidate-deploy
# Refresh current VERSION, MESSAGE ("candidate <full SHA>") and DIGEST privately.
make candidate-preflight
# Start just after cron with exclusive test traffic; leave idle for the 330 s wake check.
make candidate-verify
# Stop starts, drain pending work, confirm DRAINED_PROJECT and the fallback pins.
make candidate-rollback
```

Upgrade order: 005 policy, 006 inference, 007 OCR, 008 proposals, 009 distribution,
010 matching recovery, then owner regrants. A partial run requires reconciliation;
do not rerun blindly. Deployment and rollback are not atomic. A failed postcheck
may follow a successful write. Keep fenced, inspect actual Worker and Containers
rollout, restore matching secrets/images independently or forward-fix. Never force
secret drift, down-migrate, or revert R2, grants, control state or workflow history.
Rollback requires previous live bindings, verified candidate evidence and no active
runs. It checks the independent engine digest, preserved history, login and stale PDF.

## 4. Handoff and cleanup

7A: use only the verified candidate manifest and isolated workload origin. Disable
synthetic delivery faults for load via a separate reviewed release; never measure the
30-second revocation window as service latency. 7B: retain the private baseline,
acceptance and rollback records, release SHA, migration hashes, Worker versions, image
digests, launcher rows and observed failures. Never share cookies or management tokens.
Repeat on final integrated HEAD after 7A. No promotion until separately authorized.

Fence the candidate, drain workflows and revoke synthetic grants. Honor holds and
retention; apply the recovery runbook for purge and object reconciliation. Verify
the candidate identities again before retiring its resources. Expire sessions,
broker certificates and scoped credentials. Never clean up the serving stack.
