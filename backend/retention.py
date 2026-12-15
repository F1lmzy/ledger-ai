"""One atomic maintenance-window batch. Repeating skips committed tombstones."""
from backend import ops


CANDIDATES = ops.ELIGIBLE + """
AND org=%s AND retention_days=%s
AND NOT EXISTS (SELECT FROM assignments a WHERE a.matter_id=ownership.matter_id)
AND NOT EXISTS (SELECT FROM proposal_sets p WHERE p.matter_id=ownership.matter_id
                AND p.status='PENDING')
AND NOT EXISTS (SELECT FROM editor_sessions s JOIN document_versions v ON s.base=v.id
                JOIN documents d ON d.id=v.document_id
                WHERE d.matter_id=ownership.matter_id AND s.expires>now())
ORDER BY updated_at, matter_id LIMIT %s"""


async def batch(db, org, days, limit=10, apply=False):
    if days < 0 or not 1 <= limit <= 100:
        raise ValueError("Invalid retention policy or batch size")
    if apply:
        # Exclude phantom grants/jobs as well as updates to existing policy rows.
        await db.execute("SET LOCAL lock_timeout='5s'")
        await db.execute("SELECT pg_advisory_xact_lock(38004)")
        await db.execute("""LOCK organizations, ownership, assignments, workspaces,
            workflow_runs, upload_tickets, editor_sessions, proposal_sets, blob_leases
            IN SHARE ROW EXCLUSIVE MODE""")

    policy = await ops.one(db, "SELECT retention_days FROM organizations WHERE org=%s", org)
    if not policy or policy["retention_days"] != days:
        raise ValueError("Policy not approved")
    # Staged content need not have a matter yet. Defer rather than guess ownership.
    if await ops.one(db, "SELECT 1 FROM blob_leases WHERE expires>now() LIMIT 1"):
        return {"deferred": "active lease", "erased": 0}

    rows = await (await db.execute(CANDIDATES, (org, days, limit))).fetchall()
    if not apply:
        return {"preview": [r["matter_id"] for r in rows], "erased": 0}
    for row in rows:
        if not await ops.purge(db, row["matter_id"]):
            raise ValueError("Eligibility changed")
    await ops.audit(db, "retention.batch", org=org, outcome=f"days={days}; erased={len(rows)}")
    return {"erased": len(rows)}
