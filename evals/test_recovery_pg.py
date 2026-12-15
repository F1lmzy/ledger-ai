"""Opt-in real PostgreSQL tests: run pytest on this file with Docker."""
from cryptography.exceptions import InvalidTag

from backend import backup, vault
import os
import time
from pathlib import Path

import psycopg
import pytest

from evals.phase3 import command, op, ops, sql


@pytest.fixture(scope="module")
def cluster():
    pg = command("run", "--rm", "-d", "-e", "POSTGRES_USER=ledger", "-e",
                 "POSTGRES_PASSWORD=ledger", "-p", "127.0.0.1::5432",
                 "pgvector/pgvector:pg16").decode().strip()
    try:
        address = command("port", pg, "5432/tcp")
        port = address.decode().strip().split(":")[-1]
        with pytest.MonkeyPatch.context() as env:
            env.setenv("DATABASE_URL", f"postgresql://ledger:ledger@127.0.0.1:{port}/ledger")
            for _ in range(60):
                try:
                    sql("SELECT 1")
                    break
                except psycopg.OperationalError:
                    time.sleep(0.25)
            for path in sorted(Path("migrations").glob("*.sql")):
                with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
                    db.execute(path.read_text())
            yield pg
    finally:
        command("stop", pg)


def test_control_head(cluster):
    head = op(ops.control)["head"]
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute("INSERT INTO organizations(org) VALUES ('rollback')")
        db.rollback()
    assert head == op(ops.control)["head"]
    for table in ("memberships", "assignments", "ownership", "principals", "organizations"):
        sql(f"DELETE FROM {table} WHERE false")
        new = op(ops.control)["head"]
        assert new["revision"] == head["revision"] + 1
        assert new["stamp"] != head["stamp"]
        head = new
    sql("""INSERT INTO audit_log(service,action,outcome,correlation)
           VALUES ('test','erased','ok',gen_random_uuid())""")
    assert op(ops.control)["head"]["revision"] > head["revision"]


def test_freshness(cluster, tmp_path, monkeypatch):
    path = tmp_path / "controls"
    secret = tmp_path / "key"
    secret.write_bytes(os.urandom(32))
    secret.chmod(0o600)
    monkeypatch.setenv("LEDGER_CONTROL_KEY", str(secret))
    monkeypatch.setenv("LEDGER_WITNESS_DSN", os.environ["DATABASE_URL"])
    head = vault.latest()
    op(vault.export, path)
    assert vault.current(path, head)["head"] == head
    sql("INSERT INTO organizations(org) VALUES ('new')")
    with pytest.raises(ValueError, match="stale"):
        vault.current(path, head)
    monkeypatch.delenv("LEDGER_WITNESS_DSN")
    with pytest.raises(KeyError):
        vault.current(path, head)
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(InvalidTag):
        vault.current(path, head)


@pytest.fixture
def media(cluster, tmp_path, monkeypatch):
    secret = tmp_path / "key"
    secret.write_bytes(os.urandom(32))
    secret.chmod(0o600)
    monkeypatch.setenv("LEDGER_BACKUP_KEY", str(secret))
    dest = tmp_path / "sets"
    dest.mkdir()

    def dump(snapshot):
        return command("exec", cluster, "pg_dump", "-U", "ledger", "-Fc",
                       "--snapshot", snapshot, "ledger")

    return dest, dump


def test_complete_only(media):
    dest, dump = media
    images = ["sha256:" + "1" * 64]

    def interrupt(snapshot):
        raise InterruptedError

    with pytest.raises(InterruptedError):
        op(backup.capture, None, dest, images, 1, interrupt)
    assert not list(dest.glob("*/complete"))
    folder = op(backup.capture, None, dest, images, 1, dump)
    cipher = vault.key("BACKUP")
    meta = backup.manifest(folder, cipher)
    assert meta["schema"] == backup.schema() and meta["images"] == images
    assert meta["database"] == backup.digest(backup.read(folder, cipher, "database"))
    assert b"PGDMP" not in (folder / "database").read_bytes()


def test_monitor(media, monkeypatch):
    dest, dump = media
    with pytest.raises(ValueError, match="RPO"):
        backup.monitor(dest)
    folder = op(backup.capture, None, dest, ["sha256:" + "2" * 64], 1, dump)
    assert backup.monitor(dest)["verified"] == 1
    with monkeypatch.context() as patch:
        future = time.time() + 86401
        patch.setattr(backup.time, "time", lambda: future)
        with pytest.raises(ValueError, match="RPO"):
            backup.monitor(dest)
    cipher = vault.key("BACKUP")
    meta = backup.manifest(folder, cipher)
    meta["objects"] = ["a" * 64]
    with pytest.raises(FileNotFoundError):
        backup.verify(folder, cipher, meta)
    Path(os.environ["LEDGER_BACKUP_KEY"]).write_bytes(os.urandom(32))
    with pytest.raises(InvalidTag):
        backup.monitor(dest)


def test_batch(cluster):
    from backend.retention import batch

    sql("INSERT INTO organizations(org,retention_days) VALUES ('test',1)")
    for held in (False, False, True):
        [(mid,)] = sql("INSERT INTO matters(name) VALUES ('fixture') RETURNING id")
        sql("""INSERT INTO workspaces(matter_id,ledger,audit_ids,issue_ids,updated_at)
               VALUES (%s,'','{}','{}',now()-interval '2 days')""", (mid,))
        sql("INSERT INTO ownership VALUES (%s,'test',%s)", (mid, held))
    with pytest.raises(ValueError):
        op(batch, "test", 0)
    assert len(op(batch, "test", 1)["preview"]) == 2
    sql("INSERT INTO blob_leases VALUES ('pending',now()+interval '1 hour')")
    assert op(batch, "test", 1, 1, True)["erased"] == 0
    sql("DELETE FROM blob_leases")
    assert op(batch, "test", 1, 1, True)["erased"] == 1
    assert op(batch, "test", 1, 1, True)["erased"] == 1
    assert op(batch, "test", 1, 1, True)["erased"] == 0
    assert sql("SELECT held FROM ownership") == [(True,)]


def test_reject_occupied_target(cluster, tmp_path):
    import asyncio
    from backend.restore import empty

    store = ops.LocalBlobStore(tmp_path)
    with pytest.raises(ValueError, match="database"):
        asyncio.run(empty(store))
    (tmp_path / "staging").touch()
    with pytest.raises(ValueError, match="bucket"):
        asyncio.run(empty(store))


def test_reopen_requires_current_receipt(cluster, monkeypatch):
    from backend.restore import clearance

    monkeypatch.setenv("LEDGER_WITNESS_DSN", os.environ["DATABASE_URL"])
    with pytest.raises(ValueError):
        op(clearance)
    sql("UPDATE recovery_head SET restored_from=%s::jsonb", (vault.encode(vault.latest()).decode(),))
    assert op(clearance)["fresh"]
    sql("UPDATE ownership SET held=true")
    with pytest.raises(ValueError):
        op(clearance)
