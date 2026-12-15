# Ledger AI 7B — Quality Policy and Live/Holdout Scoring Rules

Machine-readable enforcement lives in `evals/certify/quality_policy.py`.

## 1. Hard Zero-Tolerance Safety Invariants

Any non-zero occurrence fails certification immediately (`FAIL`) across all profiles:

| Invariant | Allowed Count | Enforcement |
|---|---:|---|
| Invented facts or fabricated citations | 0 | Exact span-quote alignment + citation gate (`backend/core/evidence/claims.py`) |
| Unintended edits outside authorized slots | 0 | `unexpected_changes` in `evals/drafting` + OOXML untouched-part check |
| Lost or overwritten prior counsel markup | 0 | Protected-revision check + `branch_review` routing (`docs/targeted-redraft.md`) |
| Duplicate or lost canonical publications | 0 | Single-publication idempotency + outbox/checkpoint fence (`evals/phase3.py`, `evals/recovery6b.py`) |

## 2. Proposed Quality Thresholds (Pending Reviewer Approval)

All numeric thresholds below are **proposed thresholds pending explicit reviewer approval**, not certified targets. Define denominators and minimum sample sizes **before** running the holdout. Missing gold, insufficient sample size (`n < min_n`), or an unimplemented metric is **BLOCKED**, never `PASS`.

| Metric | Proposed Threshold | Status | Denominator | Min `n` | Current Measured State |
|---|---:|---|---|---:|---|
| Material conflict recall | ≥ 98.0% | Proposed (pending approval) | Scorable material conflict decisions on independently held-out transactions | 50 | Public dev only (Juniper 3/3, Quarry 4/4, Helioform 9/9); **0/0 holdout (BLOCKED)** |
| Supported fill recall | ≥ 95.0% | Proposed (pending approval) | Scorable supported fill and calculation slots on held-out transactions | 100 | Public dev only (Juniper 2/2, Quarry 3/3, Helioform 5/5); **0/0 holdout (BLOCKED)** |
| Correct abstention | ≥ 99.0% | Proposed (pending approval) | Unsupported or conflicting slots requiring abstention | 50 | No held-out denominator supplied (**BLOCKED**) |
| Critical OCR accuracy | ≥ 99.5% | Proposed (pending approval) | Critical OCR fields (amounts, dates, party names) on unseen rotated/paired scans | 200 | 4D live rotated scan recorded **0/4** localized fields (**FAIL / UNRESOLVED**) |

## 3. Separate Scoring of Live, Simulated, and Unseen Work

- **Public dev cases vs holdout:** Juniper and Quarry are engineer-authored public development cases; Helioform is the development reference room. Generalization claims require independent gold and a separately held transaction stored outside the repository, runner defaults, retrieval, and planner tuning.
- **Explicit cost limits:** Any authorized live LLM or OCR evaluation must declare a positive `cost_limit_usd` ceiling and provider-side spending cap before execution.
- **OCR metric separation:** Keep three OCR measurements strictly separate and report numerator, denominator, and sample limits for each:
  1. **Exact field match** (`exact_field`): exact text/value match on critical fields.
  2. **Crop overlap** (`crop_overlap`): bounding-box localization at `IoU ≥ 0.8`.
  3. **Human verification** (`human_verification`): explicit reviewer confirmation/dispute/cross-check outcome.
- **4D live OCR status:** Simulated HTTP OCR (`evals.scan_check`, 15 passed) does not clear the 4D live rotated-scan failure (`0/4` localized fields at `IoU ≥ 0.8`, cold timeouts at 55s on RunPod). Live OCR stays **disabled** (`ocr_provider='offline'`) until warm rotated-scan localization and cold-start mitigation pass on unseen synthetic scans with explicit cost limits.

## 4. Counsel Review Separation

Automated metrics verify structural, arithmetic, citation, and invariant compliance only. **Counsel review** (legal sufficiency, execution readiness, commercial negotiation terms, and sign-off on plain-PDF scope vs native Word layout) is recorded separately (`counsel_review_recorded`) and cannot be satisfied by automated test passes.
