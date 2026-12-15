# Ledger AI Observability Runbook

Never inspect legal document text, filenames, or prompts to triage infrastructure alerts. Use correlation UUIDs and bounded metrics only.

## Active Dispatch Delay {#active-dispatch-delay}

1. Check `/_health` boot UUID and `ledger_dispatch_outbox_max_age_s`.
2. If the engine slept after 5 minutes of idle time, allow one 10-minute cron wake cycle (`600s + 60s`).
3. If active and >60s, check `ledger_db_pool_headroom` and Cloudflare Workflows start acceptance (`dispatch.send`).

## Workflow No Progress {#workflow-no-progress}

1. Inspect `ledger_dispatch_checkpoint_ms` and `ledger_dispatch_attempts_total` vs `ledger_dispatch_committed_effects_total`.
2. Distinguish business denials (`outcome="business_denied"`, revoked grant or stale evidence) from retries (`outcome="dependency_error"`).
3. Run `python -m backend.ops status` without reading document content; reconcile only after fencing.

## Temporal Pulse Missing {#temporal-pulse-missing}

1. Applies only to local/Temporal workers (`runtime="temporal"`), never to Cloudflare Workflows.
2. Check worker container health and `worker_pulse` table; verify `backend.probe` passes before reopening.

## Backup Age and Verification RPO {#backup-age-rpo}

1. Treat `unknown` backup age or missing heartbeat (`ledger_backup_verify_heartbeat_age_s`) as critical, never as zero.
2. Check `infra/recovery.cron` logs and `ledger_recovery_verify_failures_total` before 24h RPO expires.
3. Run `python -m backend.recovery verify <sets>` and check `ledger_control_revision_lag` before clearance.

## Database Pool Saturation {#db-pool-saturation}

1. Compare `ledger_db_reserve_wait_ms` and `ledger_db_pool_timeouts_total` against `/_health` boot UUID.
2. High reserve wait with unchanged boot UUID indicates DB slot saturation (`DB_LIMIT`), not a cold engine wake.
3. Check aggregate `pg_stat_database` (`ledger_pg_backends`, `ledger_pg_deadlocks`) without reading raw query text.
