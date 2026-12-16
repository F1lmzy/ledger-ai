# Cloudflare staging

The [Worker configuration](wrangler.jsonc) targets a serving application.
**Do not deploy or roll back that application for a test.**
Use a separate candidate environment for deployment tests.

## Check the build locally

Use Node.js 22.22 or later and npm. Run these commands from the repository root:

```sh
npm --prefix frontend ci
make check-cf
```

The target builds the web interface, installs Worker dependencies, checks TypeScript, and runs Wrangler with `--dry-run`.
It does not deploy the Worker or test a signed-in session.

## Check an isolated candidate

1. Read the [staging procedure](../../docs/staging.md). Identify the serving environment before you create a candidate.
2. Set `SERVING_ENV` to the private environment file for the serving application. Run `make inventory-cf`.
3. Set `CANDIDATE_ENV` to the separate candidate file. Run `make candidate-preflight`.
4. Verify the database restore, private file storage, authentication, workflow execution, and rollback on the candidate.

Keep buckets private. Disable public preview addresses. Do not bypass processor verification.
Test the editor separately with the [editor procedure](../../docs/editor-pilot.md).
A build check does not verify editor callbacks, access revocation, or saved versions.
