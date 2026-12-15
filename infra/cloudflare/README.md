# Cloudflare staging

The checked-in Wrangler file describes a **serving** Worker. Do not deploy or
roll it back for a rehearsal. Follow the [6C operator procedure](../../docs/staging.md)
for discovery, isolated provisioning, PG17 restore, candidate verification and rollback.

From the repository root, use `make check-cf` for a build and dry run only.
`make inventory-cf` requires SERVING_ENV. `make candidate-preflight` requires
both SERVING_ENV and CANDIDATE_ENV. The equivalent preflight.mjs modes are
`inventory` and `candidate`. These are not signed-in acceptance tests.

No public bucket, Worker preview URL, interactive redirect on the authenticated
start route, or unverified processor fallback is acceptable. Native editing is
disabled for this release. An editor rollout needs separate source, socket,
callback, cache, revocation and licensing review.
