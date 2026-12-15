# Ledger AI 7A — Observability, Measured Operating Limits, and 7B Handoff

Operational telemetry is strictly separated from PostgreSQL `audit_log`. Every metric label uses a bounded allowlist independent of tenant, user, run, document, and object IDs. Correlation accepts validated UUIDs only.

## 1. Environment Separation

| Scope | Status | Evidence |
|---|---|---|
| **Local (ephemeral PG17 + ASGI + 6A Docker + 6B vault)** | **Measured** | `python -m evals.observability_demo --mode local` |
| **Hosted serving (`ledger-ai-staging`)** | **Read-only inventory only** | `python -m evals.inventory` + aggregate `pg_stat_database` |
| **Hosted isolated candidate (`ledger-ai-cand`)** | **Measured (100% Cloudflare)** | Deployed `ledger-cand.srirajkavin.com` + Supabase PG17 `hegvprmkhtvgqhscmrwx` + R2 `ledger-ai-cand` + `LedgerProcessorContainer` (4 disjoint DO namespaces, Workers Observability `enabled: true`). |

Never interpret local loopback ASGI timings as hosted Cloudflare–Supabase capacity.

## 2. Hosted Serving Inventory (Read-Only)

Observed against serving stack without writes or synthetic traffic:
- Cloudflare Worker `ledger-ai-staging`: active version annotated `8d6c90a`, `observability` disabled (`None`/`false`), Access redirect `match`, secrets `match`, editor `disabled`, R2 `ledger-ai-staging` managed/custom public domains disabled (`match`), cron `*/10 * * * *` `match`.
- Serving Supabase PostgreSQL `17.12` (`170012`) via port `6543` transaction pooler: restricted non-owner role, `004` schema only (`005`–`010` not applied). Read-only aggregate `pg_stat_database` succeeded (`numbackends=7`, `deadlocks=0`, `conflicts=0`, `blks_hit=635331`, `blks_read=1552`) without reading query text.
- Account inventory: only 1 Ledger Worker (`ledger-ai-staging`), 1 R2 bucket (`ledger-ai-staging`), and 1 Supabase project exist.

## 3. Local Measured Operating Limits

Runtime configuration: `DB_LIMIT=12`, `ADMISSION_LIMIT=12`, `TENANT_CONCURRENCY_LIMIT=6`, `PROCESS_LIMIT=2`, ephemeral `pgvector/pgvector:pg17`, 6A disposable container probe (`memory=3221225472`, `tasks=64`, `tmp=1258291200`, `cpu=1.0`), process peak RSS `339,812 KiB`.
Workload mix: two firms (`Alder`, `Birch`) across `cached_read`, `uncached_read`, `upload`, `drafting`, `workbook_edit`, `proposal`, and `pdf_download` (`EVAL_MODE=offline`, live inference disabled and budgeted separately).

| Scenario | Concurrency | Samples (`n`) | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Refusals | Errors | Notes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Cold `/_health` | 1 | 1 | — | 24.34 | — | — | 0 | 0 | Provisional (`n=1`) |
| Stepped ramp `c2` | 2 | 40 | 16.95 | 102.20 | 208.38 | 219.70* | 0 | 0 | *p99 provisional (`n<100`) |
| Stepped ramp `c4` | 4 | 80 | 22.68 | 178.47 | 252.99 | 289.83* | 0 | 0 | *p99 provisional (`n<100`) |
| Stepped ramp `c8` | 8 | 122 | 23.34 | 341.27 | 467.39 | 512.45 | 0 | 0 | Non-provisional (`n=122`); throughput knee |
| Noisy neighbor (`Alder` burst) | 2+4 | 5 | — | 64.45 (`Birch`) | — | — | 4 (`429` on `Alder`) | 0 | `Birch` read `200 OK` without starvation |

Low-count rule: `p95` is marked provisional for `n < 30`; `p99` is marked provisional for `n < 100`.

### Behavioral Proofs (Local)

- **Delayed job alert + real webhook recovery:** aged undispatched job (`90s > 60s` active threshold) fired `ActiveDispatchDelay` and cleared with `resolved` over loopback HTTP, carrying `docs/observability-runbook.md#active-dispatch-delay`.
- **DB saturation vs cold engine wake:** saturated `Capacity(limit=2)` timed out at `60.3 ms` with unchanged boot ID (`db_pool_saturation`), distinct from `cold_engine_wake` (boot change + high wake latency + low reserve wait).
- **Dispatch invariants:** repeat checkpoint delivery produced `1` canonical publication; revoked grant produced `0` publications and recorded `outcome="business_denied"` (not `internal_error`); cancel + retry succeeded.
- **Recovery trace without reading document data:** disposable 6B encrypted backup verified (`age_s=30.0`, `heartbeat_age_s=0.0`, `control_revision_lag=0`); missing proof reported `"unknown"`, never `0`.

## 4. Hosted Candidate Measured Results (`ledger-cand.srirajkavin.com`)

Deployed on Cloudflare Workers + Containers (`LedgerAIEngineContainer`, `OnlyOfficeContainer`, `LedgerProcessorContainer` with `enableInternet=false` and zero secrets) + bucket-scoped R2 `ledger-ai-cand` + Supabase PG `17.12` (`hegvprmkhtvgqhscmrwx`, `001`–`010` migrated, restricted `ledger_app` on port `6543` `verify-full`).

- **Inventory & separation:** 4 DO namespaces disjoint from serving's 3; `secrets=match`, `launcher=match`, `editor=disabled`, `redirect=match`, `observability.enabled=true`.
- **Live 6A Cloudflare microVM probe:** 2 overlapping `LedgerProcessorContainer` microVMs passed (`runtime=cloudflare`, `seccomp=true`, `uid=65534`, `memory=3221225472`, `tasks=64`, `cpu=1.0`, `isolation.job` max `15.6 s` cold start + 6 s overlap hold).
- **Hosted latency & DB stage breakdown (`c4`, `n=40`, `4.0 rps`, `0` errors, `0` refusals; p95 non-provisional, p99 provisional):**
  - Warm `/_live` (no DB): `p50 142.8 ms`, `p95 177.5 ms` (`n=6`, provisional).
  - Warm `/_internal/metrics` (`STEP_TOKEN`): `p50 107.0 ms`, `p95 511.9 ms` (`n=17`, provisional).
  - Warm `/_health` (PG17 `6543` TLS + R2 `head_object`): `p50 1805.3 ms`, `p95 2208.5 ms` (`n=17`, provisional).
  - Live engine DB histograms (`n=29`): `ledger_db_reserve_wait_ms` max `0.078 ms` (headroom `11/12`), `ledger_db_connect_ms` avg `850 ms` / max `958.9 ms`, `ledger_db_tx_ms` avg `533 ms` / max `579.4 ms`. **Key finding for 7B:** per-request TLS connect to Supabase `eu-west-1` dominates hosted latency (~`850 ms`/call), not local slot wait.
  - Candidate PG17 aggregate (`pg_stat_database`, no query text): `backends=10`, `commits=4238`, `deadlocks=0`, `conflicts=0`, `cache_hit_ratio=0.996`.
- **Security & canary checks (hosted):** unauthenticated `/_internal/metrics` and `/_internal/process/*` returned `403`; canary `X-Request-ID` was replaced with a fresh UUID and `0` canaries leaked into `/_internal/metrics`.
- **Unverified on hosted candidate:** 4-role interactive browser cookie workflows (`LEAD`/`CONTRIBUTOR`/`VIEWER`/`OUTSIDE`) and opt-in paid live LLM/OCR inference.

## 5. Canary Redaction Results by Collector

Six canaries (`instruction`, `quote`, `filename`, `query`, `cookie`, `provider_error`) plus entity IDs (`tenant`, `user`, `run_id`, `document_id`, `object_id`) were tested:

| Collector | Test / Evidence | Leaked Canaries | Result |
|---|---|---:|---|
| Cloudflare Worker (`infra/cloudflare/src/telemetry.ts`) | `node --experimental-strip-types --test infra/cloudflare/src/telemetry.test.mjs` | 0 | PASS |
| Python structured event sink + JSON logs (`backend/telemetry.py`) | `pytest backend/tests/test_telemetry_canaries.py` + `demo-7a-local` | 0 | PASS |
| Prometheus exposition (`/_internal/metrics`) | `pytest backend/tests/test_telemetry_canaries.py` + `demo-7a-local` | 0 | PASS |
| JSON metrics snapshot (`/_internal/metrics?format=json`) | `pytest backend/tests/test_telemetry_canaries.py` + `demo-7a-local` | 0 | PASS |

## 6. Sustainable Envelope & Alert Thresholds for 7B

- **Local single-process sustainable envelope:** `<= 4` concurrent active API requests per process (~`22.7 rps`, p95 `<= 253 ms`, `0` errors), with `TENANT_CONCURRENCY_LIMIT=6` (`DB_LIMIT // 2`) capping noisy tenants via `429 Retry-After: 1` and `fair_order` interleaving dispatch outbox rows by org.
- **Alert thresholds (`infra/observability/alerts.yml` & `backend/alerts.py`):**
  - `ActiveDispatchDelay`: `> 60s` when engine awake, `> 660s` (`10m` cron wake + `60s`) when idle/sleeping.
  - `WorkflowNoProgress`: `> 720s` (12 minutes) without checkpoint progress.
  - `TemporalPulseMissing`: `> 45s` or `unknown` on `runtime="temporal"` only (never on Cloudflare Workflows).
  - `BackupAgeApproachingRPO` / `BackupProofMissing`: warning at `18h`, critical at `22h` (before `24h` RPO), or missing/stale verification heartbeat (`> 4500s` or `unknown`).
  - `DbPoolSaturation`: any `ledger_db_pool_timeouts_total` increase or `ledger_db_pool_headroom == 0` on warm engine.
- **Dashboards:** `infra/observability/dashboards/{edge_storage,workflow,processing,recovery}.json`. Runbook: `docs/observability-runbook.md`.

## 7. Hosted Telemetry Changes Requiring Separate Operator Activation

Checked-in `infra/cloudflare/wrangler.jsonc` keeps `"observability": {"enabled": false}` to match the read-only serving baseline. Activating hosted telemetry on a candidate requires operator action:
1. Set `OBSERVABILITY_ENABLED=1` and `PROCESSOR_MODE=cloudflare` in `CANDIDATE_ENV` so `evals.candidate` enables Workers Observability and binds the secret-free, internet-disabled `LedgerProcessorContainer` on the candidate only.
2. Provision isolated candidate Worker, 4 DO namespaces (`MATTER_COORDINATOR`, `ENGINE_CONTAINER`, `ONLYOFFICE_CONTAINER`, `PROCESSOR_CONTAINER`), R2 bucket, Access app, and Supabase PG17 project (migrated `001`–`010`) per `docs/staging.md`.
3. Configure Prometheus/collector scrape against `/_internal/metrics` with `Authorization: Bearer $STEP_TOKEN` (private internal path only) and import `infra/observability/alerts.yml` + the four dashboard JSON views.
4. Set `LEDGER_VERIFY_HEARTBEAT` in `infra/recovery.cron` so 6B verification publishes heartbeat age without document data.

## 8. Acceptance Commands

```sh
# Local full proof (ephemeral PG17 + 6A probe + 6B backup + webhook + ramp + canary audit)
PYTHON=/home/kavin/Documents/Projects/ledger-ai/.venv/bin/python make demo-7a-local

# Explicitly targeted isolated candidate (refuses serving origin)
SERVING_ENV="$HOME/private/serving.env" \
CANDIDATE_URL="https://candidate.example.legal" \
CONFIRM_CANDIDATE_URL="https://candidate.example.legal" \
PYTHON=/home/kavin/Documents/Projects/ledger-ai/.venv/bin/python make demo-7a-candidate
```
