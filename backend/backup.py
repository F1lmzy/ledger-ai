"""Fenced, bounded-size backup sets on private POSIX storage."""
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from backend import ops, telemetry as tel, vault
from backend.core.storage.ledger import one


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def schema():
    return {p.name: digest(p.read_bytes()) for p in sorted(Path("migrations").glob("*.sql"))}


def dump(snapshot):
    # libpq environment, not a password-bearing argument. A foreign DB cannot import the snapshot.
    return subprocess.check_output(["pg_dump", "-Fc", "--snapshot", snapshot])


def sync(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(folder, cipher, name, raw):
    with (folder / name).open("xb") as out:
        out.write(vault.seal(cipher, folder.name + "/" + name, raw))
        out.flush()
        os.fsync(out.fileno())


def read(folder, cipher, name):
    raw = (folder / name).read_bytes()
    return vault.decrypt(cipher, folder.name + "/" + name, raw)


async def capture(db, store, destination, images, days, dumper=dump):
    if not images or not all(re.fullmatch("sha256:[0-9a-f]{64}", v) for v in images):
        raise ValueError("Pin all release images")
    if not schema() or not 1 <= days <= 3650:
        raise ValueError("Check release directory and expiry")
    cipher = vault.key("BACKUP")
    folder = destination / uuid4().hex
    folder.mkdir(mode=0o700)
    started = time.time()
    await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    await db.execute("SELECT pg_advisory_xact_lock_shared(38004)")
    snapshot = await one(db, "SELECT pg_export_snapshot() AS id")
    head = await one(db, "SELECT lineage,revision,stamp FROM recovery_head")
    raw = dumper(snapshot["id"])
    if not raw.startswith(b"PGDMP") or not head:
        raise ValueError("Invalid snapshot")
    write(folder, cipher, "database", raw)
    inventory = sorted(await ops.references(db))
    for name in inventory:
        data = await store.get_bytes(name)
        write(folder, cipher, name, ops.verify(data, name))

    manifest = dict(version=1, started=started, expires=started + days * 86400,
                    schema=schema(), images=images, head=head, database=digest(raw),
                    objects=inventory)
    sync(folder)
    write(folder, cipher, "pending", vault.encode(manifest))
    os.rename(folder / "pending", folder / "complete")
    sync(folder)
    sync(destination)
    return folder


def manifest(folder, cipher):
    # The completion marker is written under the pending AAD before atomic publication.
    data = (folder / "complete").read_bytes()
    result = json.loads(vault.decrypt(cipher, folder.name + "/pending", data))
    if result["version"] != 1:
        raise ValueError("Unsupported format")
    return result


def verify(folder, cipher, meta):
    raw = read(folder, cipher, "database")
    if digest(raw) != meta["database"]:
        raise ValueError("Database digest mismatch")
    for name in meta["objects"]:
        if not re.fullmatch("[0-9a-f]{64}", name):
            raise ValueError("Invalid inventory")
        ops.verify(read(folder, cipher, name), name)
    return raw


def monitor(destination):
    started = time.monotonic()
    try:
        cipher = vault.key("BACKUP")
        now = time.time()
        newest = None
        expired = 0
        verified = 0
        for marker in destination.glob("*/complete"):
            meta = manifest(marker.parent, cipher)
            if meta["expires"] <= now:
                expired += 1
                continue
            verify(marker.parent, cipher, meta)
            verified += 1
            age = now - meta["started"]
            if age < 0:
                raise ValueError("Clock mismatch")
            newest = age if newest is None else min(newest, age)
        if newest is None or newest > 86400:
            raise ValueError("No verified unexpired backup within RPO")
        result = dict(verified=verified, expired=expired, age_s=round(newest, 2), verified_at=round(now, 3))
        if hb := os.getenv("LEDGER_VERIFY_HEARTBEAT"):
            hb_path = Path(hb)
            tmp = hb_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result, sort_keys=True))
            os.replace(tmp, hb_path)
        tel.metrics.gauge("ledger_backup_age_seconds", round(newest, 2))
        tel.metrics.gauge("ledger_backup_verified_sets", verified)
        tel.emit("recovery.verify", "ok", duration_ms=(time.monotonic() - started) * 1000.0,
                 fields={"age_s": round(newest, 2), "verified": verified, "expired": expired})
        return dict(verified=verified, expired=expired, age_s=round(newest, 2))
    except Exception:
        tel.metrics.gauge("ledger_backup_age_seconds", None)
        tel.metrics.inc("ledger_recovery_verify_failures_total")
        tel.emit("recovery.verify", "dependency_error", duration_ms=(time.monotonic() - started) * 1000.0)
        raise
