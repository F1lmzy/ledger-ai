"""Read-only aggregate PostgreSQL/Supabase metrics. Never read raw query text."""

from __future__ import annotations

from backend import telemetry as tel

PG_DB_SQL = (
    "SELECT numbackends, xact_commit, xact_rollback, deadlocks, conflicts, "
    "blks_read, blks_hit FROM pg_stat_database WHERE datname = current_database()"
)
PG_ACT_SQL = (
    "SELECT coalesce(state, 'other') AS state, count(*) AS cnt "
    "FROM pg_stat_activity WHERE datname = current_database() GROUP BY state"
)


async def collect_pg_stats(conn) -> dict[str, object]:
    """Collect read-only aggregate PG counters without inspecting any query text."""
    cur = await conn.execute(PG_DB_SQL)
    row = await cur.fetchone()
    if not row:
        tel.metrics.gauge("ledger_pg_backends", None, backend="postgres")
        return {"status": "unknown"}
    if isinstance(row, dict):
        backends, commits, rollbacks, deadlocks, conflicts, blks_read, blks_hit = (
            row["numbackends"], row["xact_commit"], row["xact_rollback"],
            row["deadlocks"], row["conflicts"], row["blks_read"], row["blks_hit"],
        )
    else:
        backends, commits, rollbacks, deadlocks, conflicts, blks_read, blks_hit = row
    total_blks = (blks_read or 0) + (blks_hit or 0)
    hit_ratio = round((blks_hit or 0) / total_blks, 4) if total_blks else 1.0
    tel.metrics.gauge("ledger_pg_backends", backends, backend="postgres")
    tel.metrics.gauge("ledger_pg_deadlocks", deadlocks, backend="postgres")
    tel.metrics.gauge("ledger_pg_conflicts", conflicts, backend="postgres")
    tel.metrics.gauge("ledger_pg_cache_hit_ratio", hit_ratio, backend="postgres")
    states = {}
    for srow in await (await conn.execute(PG_ACT_SQL)).fetchall():
        st = srow["state"] if isinstance(srow, dict) else srow[0]
        cnt = srow["cnt"] if isinstance(srow, dict) else srow[1]
        states[str(st)] = int(cnt)
    tel.emit("db.pool_stats", "ok", backend="postgres", fields={
        "backends": int(backends), "deadlocks": int(deadlocks), "conflicts": int(conflicts),
    })
    return {
        "status": "known", "backends": int(backends), "commits": int(commits),
        "rollbacks": int(rollbacks), "deadlocks": int(deadlocks),
        "conflicts": int(conflicts), "cache_hit_ratio": hit_ratio, "states": states,
    }


def classify_bottleneck(*, pool_wait_ms: float, pool_timeouts: int, boot_changed: bool, first_byte_ms: float) -> str:
    """Distinguish local DB pool saturation from a cold engine container wake."""
    if pool_timeouts > 0 or (pool_wait_ms >= 50.0 and not boot_changed):
        return "db_pool_saturation"
    if boot_changed and first_byte_ms >= 500.0 and pool_wait_ms < 50.0:
        return "cold_engine_wake"
    return "normal"
