"""Recovery into a fenced, disposable target; never grants runtime privileges."""
import os
import subprocess
import time

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from backend import backup, ops, telemetry as tel, vault


def load(raw):
    options = conninfo_to_dict(os.environ["DATABASE_URL"])
    env = os.environ.copy()
    if "password" in options:
        env["PGPASSWORD"] = options.pop("password")
    subprocess.run(["pg_restore", "--exit-on-error", "--single-transaction",
                    "--no-owner", "--no-acl", "-d", make_conninfo(**options)],
                   input=raw, env=env, check=True, stderr=subprocess.DEVNULL)


async def empty(store):
    if isinstance(store, ops.LocalBlobStore):
        occupied = store.root.exists() and any(store.root.iterdir())
    else:
        occupied = store.client.list_objects_v2(Bucket=store.bucket, MaxKeys=1).get("Contents")
    if occupied:
        raise ValueError("Use a fresh bucket or volume")
    async with ops.connect() as db:
        if await ops.one(db, """SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE left(n.nspname,3) <> 'pg_' AND n.nspname <> 'information_schema' LIMIT 1"""):
            raise ValueError("Use an empty database")


def preflight(folder, control, images, cipher):
    meta = backup.manifest(folder, cipher)
    now = time.time()
    if not meta["started"] <= now < meta["expires"]:
        raise ValueError("Expired or future set")
    if meta["images"] != images or meta["schema"] != backup.schema():
        raise ValueError("Release mismatch")
    state = vault.current(control, meta["head"])
    return meta, state, backup.verify(folder, cipher, meta)


async def apply(db, state, meta, store, folder, cipher):
    head = await ops.one(db, "SELECT lineage,revision,stamp FROM recovery_head FOR UPDATE")
    if vault.encode(head) != vault.encode(meta["head"]):
        raise ValueError("Database does not match inventory")
    await ops.guard(db, state)
    await db.execute("DELETE FROM worker_pulse")
    await db.execute("UPDATE organizations SET retention_days=NULL")
    keys = await ops.references(db)
    if not keys.issubset(meta["objects"]):
        raise ValueError("Missing retained objects")
    for name in sorted(keys):
        data = ops.verify(backup.read(folder, cipher, name), name)
        await store.put_bytes(data)
        await store.get_bytes(name)
        await db.execute("UPDATE blobs SET storage_uri=%s WHERE sha256=%s",
                         (store.uri(name), name))
    return len(keys)


async def clearance(db):
    receipt = await ops.one(db, "SELECT restored_from FROM recovery_head")
    try:
        latest = vault.latest()
    except Exception:
        tel.metrics.gauge("ledger_control_revision_lag", None)
        tel.metrics.inc("ledger_recovery_clearance_failures_total")
        tel.emit("recovery.clearance", "unknown")
        raise
    applied = receipt["restored_from"] if receipt else None
    if applied and isinstance(applied.get("revision"), int) and isinstance(latest.get("revision"), int):
        lag = max(0, latest["revision"] - applied["revision"])
        tel.metrics.gauge("ledger_control_revision_lag", lag)
    else:
        tel.metrics.gauge("ledger_control_revision_lag", None)
    if not applied or applied != latest:
        tel.metrics.inc("ledger_recovery_clearance_failures_total")
        tel.emit("recovery.clearance", "business_denied")
        raise ValueError("Missing receipt or changed controls; keep fenced")
    tel.emit("recovery.clearance", "ok", fields={"revision": applied["revision"]})
    return {"fresh": True, "ingress": "closed", "revision": applied["revision"]}


async def restore(folder, control, images, store, loader=load):
    start = time.monotonic()
    cipher = vault.key("BACKUP")
    meta, state, raw = preflight(folder, control, images, cipher)
    await empty(store)
    checked = time.monotonic()
    loader(raw)
    loaded = time.monotonic()
    async with ops.connect() as db:
        verified = await apply(db, state, meta, store, folder, cipher)
        copied = time.monotonic()
        pending = await ops.reconcile(db)
        if state["head"] != vault.latest():
            raise ValueError("Control changed during recovery")
        # Independent deployment: never confuse its next change with the old primary.
        await db.execute("""UPDATE recovery_head SET lineage=gen_random_uuid(),
            stamp=gen_random_uuid(), revision=greatest(revision,%s)+1,
            restored_from=%s::jsonb""",
                         (state["head"]["revision"], vault.encode(state["head"]).decode()))
    report = dict(ingress="closed", age_s=time.time() - meta["started"],
                  verified=verified, reconciled=pending, revision=state["head"]["revision"],
                  preflight_s=checked-start, database_s=loaded-checked,
                  objects_guard_s=copied-loaded, reconcile_s=time.monotonic()-copied)
    tel.emit("recovery.restore", "ok", duration_ms=(time.monotonic() - start) * 1000.0,
             fields={"verified": verified, "reconciled": pending, "age_s": round(report["age_s"], 3)})
    return report
