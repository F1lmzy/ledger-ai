# Ledger AI 7B — Release Certification Report and Promotion Checklist

This report records the reproducible release evaluation for upgrading from hosted Phase 3 to the integrated 4A–7B candidate. No cutover over serving `ledger-ai-staging` was performed.

## 1. Serving Main-Line vs Integrated Candidate

| Dimension | Serving Main-Line (`main`) | Integrated Candidate (`release-7b` from `dev`) |
|---|---|---|
| Git ancestry | `4a6224a` (ancestor of `dev`); serving Worker annotation `8d6c90a` | Base `dev` `2b5e3c4` + 7B certification commits (see manifest) |
| Database catalog | Supabase PG `17.12`, schema `004` only (`005`–`010` absent), restricted role | Candidate PG `17.12`, schema `001`–`010` applied, restricted role |
| Cloudflare topology | `ledger-ai-staging`, 3 DO namespaces, observability disabled, editor disabled | `ledger-ai-cand`, 4 disjoint DO namespaces (+ `LedgerProcessorContainer`), observability enabled on candidate, editor disabled |
| Document processing (6A) | No isolated processor container | Linux OCI broker (`ledger-processor:6a`) locally; Cloudflare secret-free, internet-disabled microVM verified on 7A candidate deploy |
| Recovery (6B) | Legacy Phase 3 archive | Encrypted 010 backup/control/witness driver verified locally (`restore_s=4.75s`); independent-host + separate-bucket hosted restore **not yet run** |
| Drafting quality (dev) | Phase 3 baseline (`4a6224a`): Juniper `0/3`, Quarry `1/4`, Helioform `9/9` | Candidate offline replay: Juniper `3/3` (`2/2`), Quarry `4/4` (`3/3`), Helioform `9/9` (`5/5`), `0` unscored, `0` unexpected |
| Deployed identity pin | Serving `version`/`digest` unpinned in local env; `historical annotation: match` | Candidate `version`/`annotation`/`digest` currently `unknown` until frozen revision is deployed and pinned |

## 2. Three Release Decisions

Evaluated via `python -m evals.certify.decision` against fresh evidence stored outside Git.

| Profile | Decision | Intentionally Disabled Capabilities | Remaining Owners | Smallest Unblocking Action |
|---|---|---|---|---|
| **1. Pearson delivery package** (`pearson_package`) | **PASS** | Hosted cutover, live remote LLM/OCR, hosted native editor | Engineering (done) | None for local package reproducibility. Re-record `Review_Walkthrough.mp4` only if updated UI video is requested. |
| **2. Supervised synthetic pilot** (`supervised_synthetic_pilot`) | **BLOCKED** | Native editor (ONLYOFFICE), live remote OCR, live remote LLM, client data ingestion | Release operator + Security | (1) Deploy frozen revision to isolated `ledger-ai-cand` and pin `VERSION`/`MESSAGE`/`DIGEST` in `candidate.env`; (2) run `make candidate-preflight && make candidate-verify` (4-role signed-in checks + 6A hosted overlap probe) and `candidate-rollback`; (3) assign a named pilot operator. |
| **3. Confidential client data** (`confidential_client_data`) | **BLOCKED** | Native editor (ONLYOFFICE) until session/cache/callback/revocation/licensing pass; live OCR until rotated-scan localization passes | Release operator + Backup custodian + Independent reviewer + Counsel | Complete all pilot actions, then: (1) execute 6B independent-host + separate-bucket restore with witness clearance (`RPO ≤ 24h`, `RTO ≤ 60m`); (2) approve thresholds in [quality-policy.md](quality-policy.md) and score an independently held-out transaction (`min_n` met); (3) record counsel sign-off. |

## 3. Measured Verification Summary (Actual Runs)

| Gate | Mode | Observed Result |
|---|---|---|
| `pytest evals/certify` | Offline unit | **24 passed** (manifest, CI lanes, ref pin/dotenv, drafting gate, ops gates, quality policy, decision engine, Pearson links) |
| Focused 4A–7B synthetic suite | Offline + local OCI | **176 passed, 7 skipped** (bare-host Calc tests skipped; Calc covered in container/durable runs) |
| `evals.drafting` (public) | Offline replay | **PASS** (exit 0): Juniper `3/3` mat / `2/2` inst; Quarry `4/4` mat / `3/3` inst; `0` unscored, `0` unexpected |
| `backend.probe` (6A local) | Real OCI containers | **PASS**: 2 overlapping containers, `memory=3 GiB`, `tasks=64`, `tmp=1200 MiB`, `cpu=1.0` |
| `make test-phase3` | Ephemeral PG17 + ASGI | **PASS**: `sse_stop_s=0.243`, `restore_s=4.98`, `p95_ms=243.6`, `gc applied=true` |
| `evals.scan_check` | **Simulated HTTP OCR** + PG17 | **15 passed** (does **not** clear 4D live rotated-scan `0/4` failure) |
| `EXCEL_REHEARSAL=1 test_durable_excel.py` | Ephemeral PG17 + 6A Calc | **2 passed** (`57.38s`): immutable v1/source, Calc+Decimal lineage, drift fail, cancel |
| `evals.financing` + 5A–5D tests | Synthetic + unit | **PASS** (Solstice reconciled/revised + **78 passed**) |
| `evals.approval` + `approval.spec.ts` | Isolated Compose + Chromium | **PASS**: preview/download SHA-256 identical, role/stale/branch `403`/`409`, **2/2** browser tests |
| `evals.review_race` + `review.spec.ts` | Isolated Compose + Chromium | **PASS**: grant-revocation & source-drift races passed; **1/1** browser queue/alternative/link test |
| `frontend` build + mocked Playwright + `check-cf` | **Mocked HTTP browser** + dry-run | **PASS**: Vite/TS build, **3 passed / 1 skipped** (`instruction`, `reading`, `workbook`), `wrangler --dry-run` |
| `make test-recovery6b` | Same-host PG simulation | **PASS** (10 passed + `evals.recovery6b` `restore_s=4.75s`, `10/10` versions, `revision=47`) |
| `make demo-7a-local` + CF telemetry | Ephemeral PG17 + Node | **PASS**: `c8` `n=124` `23.44 rps` `p95=469.07ms`, `0` errors, `0/6` canary leaks, webhook alert/resolve; **4/4** CF tests |
| Clean-clone private regressions | Disposable clean clone | `evals/product.py` **18 passed**; `make eval-docker` **30/30 PASS**; `--helioform` (`network=none`) **PASS** (`9/9`, `5/5`, `0` unscored/unexpected); `test-concurrency`/`test-lifecycle`/`test-dispatch` **PASS** (`benchmark-recovery` & `test-editor` not re-run; ONLYOFFICE disabled) |
| Serving & candidate discovery | Read-only GET + SQL | Serving PG17 `004` (`editor=disabled`); candidate PG17 `001`–`010` + 4 disjoint DOs (`version`/`annotation`/`digest` `unknown` for frozen 7B SHA) |

## 4. Supervised Fictional-Matter Pilot Exercise and Stop Conditions

Run the supervised pilot **only** on isolated `ledger-ai-cand` with `REHEARSE_DELIVERY=synthetic`, `ocr_provider='offline'`, `provider='offline'`, and `editor='disabled'`:
1. Onboard two fictional firms (`Alder`, `Birch`) and verify cross-tenant `404`/`403` isolation across all 4 Cloudflare Access roles.
2. Upload Juniper and Quarry synthetic drafts/sources; execute full review, conflict resolution, targeted proposal queue, and `plain-word-v1` distribution approval comparing preview vs download SHA-256.
3. Upload Cedar synthetic workbook + supporting PDF; preview and apply one numeric input change through `LedgerProcessorContainer` and verify Calc/Decimal lineage.
4. Exercise revocation of a contributor grant mid-review and confirm zero unauthorized publications.
5. Verify `/_internal/metrics` shows zero canary leaks, `ledger_db_pool_headroom > 0`, and zero `ActiveDispatchDelay` alerts.

**Immediate Stop Conditions (halt pilot and fence ingress):**
- Any invented fact/citation, unintended edit, lost prior markup, or duplicate/lost canonical publication.
- Any cross-tenant read/write or revoked-grant publication.
- `ActiveDispatchDelay > 60s` (awake) or `DbPoolSaturation` (`headroom == 0`) on a warm engine.
- Missing backup verification heartbeat (`> 4500s`) or backup age `> 22h`.
- Unresolved per-request DB TLS connect latency degradation (`> 3s` p95 on `/_health` under `c4`).

## 5. Operator Promotion and Rollback Checklist

Do **not** deploy over `ledger-ai-staging` to obtain a passing report.
1. **Freeze & attest:** Verify clean Git tree (`git status --porcelain` empty), build immutable container images (`@sha256:...`), and record `EvidenceManifest` outside Git.
2. **Candidate preflight & deploy:** Pin `REVISION`, `ENGINE_IMAGE`, `OFFICE_IMAGE`, `PROCESSOR_IMAGE`, `OBSERVABILITY_ENABLED=1`, `PROCESSOR_MODE=cloudflare` in private `CANDIDATE_ENV`; run `make candidate-preflight && make candidate-deploy`. Refresh `VERSION`, `MESSAGE`, and `DIGEST`.
3. **Candidate verify:** Run `make candidate-preflight`, `make candidate-verify` (4-role Access sessions), hosted 6A overlap probe inside the deployed engine, and `make demo-7a-candidate`.
4. **Independent restore (required before client data):** Execute [docs/recovery.md](recovery.md) against an independent host and separate R2 bucket with witness clearance (`python -m backend.recovery clearance`); record actual RPO and RTO.
5. **Rollback procedure:** Fence new starts, drain pending workflows, verify `DRAINED_PROJECT`, pin `PREVIOUS_VERSION` and `PREVIOUS_DIGEST` from this candidate, and execute `make candidate-rollback`. Never down-migrate PostgreSQL or revert R2/audit history.
