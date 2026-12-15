# Option B: existing synthetic editor pilot only

This is a separate, one-time 010 → 011 release for `ledger-ai-cand`. It does not
change `candidate-preflight`, `candidate-deploy`, certification, or serving.
The default release still rejects native editing. No confidential documents,
new editor enablement, new providers, queue reuse, or promotion. Do not run the
ordinary candidate rollback against this profile: that targets a different
baseline and requires editing disabled.

## Prepare a review (read-only Cloudflare and runtime database)

Use the clean release root, Node 22, installed dependencies, and a trusted
operator account. The manifest must still pin the *current* version, message,
engine digest and all three current image URLs. Do not replace them with
target pins. Do not source dotenv files. Use the independently checked digest
of the same new image in both existing candidate repositories. `EDITOR_REVIEW`
must be a **new** file in a private directory outside the checkout.

```sh
umask 077
export SERVING_ENV="$HOME/private/serving.env"
export CANDIDATE_ENV="$HOME/private/candidate.env"
export EDITOR_REVIEW="$HOME/private/editor-review-$(date +%s).json"
# Set EDITOR_DIGEST=sha256:... from the registry verification record and export it.
(cd frontend && npm run build)
make editor-review
```

The review command checks the serving/candidate separation, private bucket,
Access audience, exact main and editor domains, preview settings, all three
live image pins by namespace, runtime role, and existing editor, Cloudflare
processor, OCR, crosscheck and advisory secret **names**. It runs Wrangler in
dry-run mode. It never creates a queue or opens a database owner connection.
The output pins the two routes, candidate-only queue, `weur` hint, unchanged
editor image, both proposed images, rollback images, Worker bindings by type,
revision, frontend files and migration. Every approval starts blank or false.
Changes to these inputs require a new review. `weur` is not a residency guarantee.

## External decisions, not automatic checks

The checklist is a private operator attestation, not cryptographic proof of
identity or a replacement for independent review. Keep signed review evidence
in the team's change record. Record distinct named operator and security
reviewer identities only after their decisions. Keep `scope` unchanged. Use
JSON boolean `true` only for completed checks. Set `expires_unix` to the end
of the approved maintenance window, at most 24 hours away. A valid file alone
does not establish a fence or authorize new infrastructure spending.

| Review field | Required evidence |
| --- | --- |
| synthetic_only | Owner confirms all files, fixtures and generated text are synthetic. Stop on unknown data. |
| access_source_socket_callback | Check Access policies, unauthorized socket rejection, signed version-bound source reads and authenticated editor callbacks. |
| cache_revocation | Verify cache isolation, session expiry and revoked-grant denial for reads and saves. |
| licensing | Review the actual editor image and pilot concurrency against the applicable license. |
| provider_disclosure_and_cost | Approve provider destinations, payload policy, retention, and spending limits for OCR, crosscheck and LLM. Do not send real documents. |
| secret_values | Verify values at their source, especially both origins, audience, JWT/fetch tokens, provider policy and callback destinations. Inventory cannot read opaque secrets. |
| region | Approve the routing hint, storage jurisdiction and actual provider locations. |
| images | Check both target manifests against the build inputs; verify frontend and unchanged editor. |
| rollback | Retain prior Worker and all image pins. Rehearse the fenced rollback below. |
| recovery_and_fence | Verify the recovery set, independent restore, drain and exclusive release control per staging and recovery runbooks. |

## Authorized window only

1. Obtain resource and cost approval first. Separately provision the new private
   `ledger-ai-cand-ingestion` queue. Verify empty backlog and no other bindings.
   The release command checks ownership but does not provision resources.
2. Follow [staging](staging.md) and [recovery](recovery.md). Fence writes,
   editor saves, cron dispatch and GC, then drain. Verify a matching restorable
   backup. In the private candidate manifest only, set `DRAINED_PROJECT` and
   `RESTORE_TESTED_PROJECT` to the candidate reference **after** verification.
   Confirm the owner session pool on 5432, verified TLS, separate runtime role
   on 6543. The owner password must be URI-encoded. Never paste credentials.
3. `make editor-preflight` validates the reviewed release, empty queue ownership,
   drain, role privileges, and either complete 010 or 011. For 010 only, run
   `make editor-migrate`. It locks upload tickets, checks pending work, applies
   only 011 in one transaction and rechecks schema and grants before commit.
4. `make editor-deploy` requires 011. It repeats the checks and runs Wrangler
   using only the approved candidate configuration. If any operation fails,
   **keep fenced**. Inspect current Worker, container rollout, bindings and
   queue before retrying. A submitted deployment can precede a failed check.
5. Verify deployed pins, actual placement, isolation, queue delivery and health,
   then signed-in acceptance, revocation, editor open/save, synthetic 30-file
   timings and billing per [7B](7b-cloudflare-performance.md). Refresh private
   pins. Release the fence only on operator clearance. Do not reuse the draft.

**Rollback:** stop new admissions. Let the existing consumer and recovery cron
finish accepted tickets, confirm zero queued/running work, then pause delivery.
Restore the recorded prior Worker and **all** prior application image pins and
routes under operator control. Verify authenticated health and editor behavior.
Leave additive 011 in place. Never drop the database, delete a queue with
outstanding work, or switch the serving environment.
