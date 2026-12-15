# Isolated staging only

**BLOCKED until verified on Cloudflare.** Workers.dev and preview URLs are off. This is a separate Worker named `ledger-ai-staging`, not an upgrade of an anonymous gateway. Use a dedicated account or environment and synthetic files. Never send the benchmark room to staging without permission.

## Provision

1. Use Node 22, Docker, Wrangler from the lockfile and a paid staging account with Workers, Containers, Durable Objects, Workflows, cron and R2 enabled. Run `(cd frontend && npm ci)` then `make check-cf` at root. This builds the UI and both container images and performs a dry run. No live result is implied.
2. Create an empty PostgreSQL 16 database with pgcrypto, pg_trgm and vector. Follow [migration and access setup](../../docs/phase-3.md#access). Give the engine a dedicated non-owner login. Supply the direct TLS DSN with `sslmode=verify-full&sslrootcert=system` for a public CA, or package the trusted CA and specify its path. Do not use a Worker Hyperdrive DSN. No Worker reads SQL. Verify database reachability from Containers and the CA chain.
3. In `infra/cloudflare`, create the private bucket with `npx wrangler r2 bucket create ledger-ai-staging`. Issue an S3 key restricted to that bucket. Disable public domains. Provide the account S3 origin as R2_ENDPOINT. No browser CORS or public GET is needed. Requests use the authenticated same-origin ticket PUT; the API hashes bytes, uses conditional R2 create, reads by SHA-256 and verifies at registration. The staging URI is an opaque ticket identifier, not an object URL. Keep uploads below both the application and plan request limits.
4. Configure custom domains on the staging Worker for the UI/API and optionally the editor. Set PUBLIC_URL and ONLYOFFICE_PUBLIC_URL to exact HTTPS origins, no trailing slash. Protect both with Cloudflare Access (same audience). Set ACCESS_ISSUER to the team HTTPS issuer and ACCESS_AUD to the application audience. Require interactive login and restrict users. Access injects the assertion; the Worker and API independently verify RS256, audience, issuer and expiry. Use an identity broker that issues stable user subjects. Disable query/header/body logging and caching on all sensitive paths, including the editor proxy and upstream service logs.
5. Exempt only exact service routes from interactive Access: POST `/_internal/start` on the app (WORKFLOW_TOKEN), and, when editing, GET `/api/editor/source` (short signed session ticket), POST `/api/editor/callback` (ONLYOFFICE JWT) and GET `/cache/*` on the editor (OFFICE_FETCH_TOKEN or authenticated browser). Validate the Access rules, including WebSocket upgrades, in staging. Never expose the container origin or step route. STEP_TOKEN is separate. Internal checkpoints verify run, matter, generation, assignment and input versions. The scheduled health wake every ten minutes restarts the outbox loop after sleep. PostgreSQL decides publication, not Coordinator ordering. The single staging engine is a deliberate concurrency limit, not a scale-out test.

## Secrets, release and verification

Export CLOUDFLARE_ACCOUNT_ID and a staging-scoped CLOUDFLARE_API_TOKEN from the deployment secret manager. Permit staging Worker scripts, assets, registry/Containers, Durable Objects, Workflows and R2 inspection. Use a separate bootstrap identity to create resources. Authenticate with `npx wrangler whoami`. In `infra/cloudflare`, use `npx wrangler secret put NAME` for each of:

- `PUBLIC_URL ACCESS_ISSUER ACCESS_AUD DATABASE_URL`
- `R2_ENDPOINT R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY`
- `STEP_TOKEN WORKFLOW_TOKEN` (independent random secrets, at least 32 bytes each)
- Optional group: `ONLYOFFICE_PUBLIC_URL ONLYOFFICE_JWT_SECRET OFFICE_FETCH_TOKEN` (distinct random secrets). If absent, native editing is unavailable. Structured edits still work.

Bootstrap the Worker secret store before attaching any domain. The preflight reads names, not values. If provisioning an empty Worker is required, do so in the isolated account with routes disabled. Do not configure live inference keys. Rotate by draining sessions, pausing starts, replacing secrets in the secret manager and Worker, recycling containers and testing a new session. Revoke old database and R2 keys only after verification. Access JWKS rotation follows the issuer cache.

From a clean, reviewed commit at the repository root:

```sh
make preflight-cf ENVIRONMENT=staging
make deploy-cf ENVIRONMENT=staging
(cd infra/cloudflare && npx wrangler versions list)
# Export STAGING_URL, CONFIRM_STAGING_URL (same origin) and a temporary admin ACCESS_SESSION via the secret manager.
make verify-cf ENVIRONMENT=staging
```

The smoke test writes a synthetic matter, reopens the original, checks the ledger and completes an audit-only workflow over SSE. Record Worker version, image digests, migration set, secret versions and previous version privately. Verify the signed-in UI, real R2 retry, conflicting starts, cold wake, lost dispatch acknowledgement, stream revocation, publication recovery and branch save manually before promotion. Check script, socket, editor source, callback and save download separately. CE distribution and AGPL obligations require legal approval or a commercial license; do not distribute the editor by default.

For rollback, stop new work, retain the additive schema, verify old **authenticated** code understands all active inputs and run `make rollback-cf ENVIRONMENT=staging VERSION=<previous-worker-version>`. Restore the matching secret versions and container images separately if required. Verify a pending job and a newer committed version before resuming starts. Wrangler rollback does not revert a database, Durable Object migration, bucket, workflow history or independent secrets. Never use it to undo grants or deletions.
