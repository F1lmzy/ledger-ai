"""Disposable PostgreSQL 17 upgrade. No external DSN, network volume or dispatchers."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg

PHASE3 = "4a6224a87a0d84352bc7e418542c376d6727dfe2"
PG = "pgvector/pgvector:pg17@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061"
MIGRATIONS = sorted(Path("migrations").glob("*.sql"))


def docker(*args, data=None):
    return subprocess.check_output(["docker", *args], input=data)


def migrate(url, files):
    with psycopg.connect(url, autocommit=True) as db:
        for path in files:
            db.execute(path.read_text())


def seed(root, url):
    archive = subprocess.check_output(["git", "archive", PHASE3, "backend", "packages", "evals", "infra"])
    subprocess.run(["tar", "xf", "-"], input=archive, cwd=root, check=True)
    shutil.copy("evals/seed004.py", root / "seed.py")
    migrate(url, [*MIGRATIONS[:4], root / "infra/local.sql"])
    # Process exit drains the only publisher. No lifespan or Temporal dispatcher.
    subprocess.run([sys.executable, "seed.py"], cwd=root, check=True,
                   env={**os.environ, "PYTHONPATH": str(root), "DATABASE_URL": url})


def summary(url):
    with psycopg.connect(url) as db:
        return db.execute("""
            SELECT (SELECT array_agg(role ORDER BY role) FROM assignments),
                   (SELECT count(*) FROM document_versions),
                   (SELECT count(*) FROM workflow_runs WHERE status='COMPLETED'),
                   (SELECT count(*) FROM run_snapshots WHERE checkpoint=1 AND plan IS NOT NULL),
                   (SELECT array_agg(grant_id ORDER BY grant_id) FROM assignments)
        """).fetchone()


def restore(pg, root, url):
    before = summary(url)
    assert before[:4] == (["lead", "viewer"], 2, 1, 1), before[:4]
    cmd = ("exec", "-i", pg)
    dump = docker(*cmd, "pg_dump", "-Fc", "-U", "ledger", "ledger")
    (root / "baseline.dump").write_bytes(dump)
    shutil.copytree(root / "blobs", root / "backup")
    docker(*cmd, "createdb", "-U", "ledger", "-T", "template0", "restored")
    docker(*cmd, "pg_restore", "--exit-on-error", "-U", "ledger", "-d", "restored", data=dump)
    restored = url.rsplit("/", 1)[0] + "/restored"
    assert summary(restored) == before
    shutil.copytree(root / "backup", root / "restored")
    os.environ["BLOB_ROOT"] = str(root / "restored")
    print("PASS: populated 004, PG17 archive and restore", before[:4])
    return restored


def check_grants(url):
    with psycopg.connect(url) as db:
        assert db.execute("SELECT policy_revision FROM organizations FOR SHARE").fetchall()
        db.execute("""INSERT INTO inference_calls(run_id,request_id,attempt,reserved_tokens,reserved_micros)
                   SELECT run_id,'synthetic',1,1,0 FROM run_snapshots""")
        assert db.execute("UPDATE inference_calls SET result='{}' WHERE request_id='synthetic'").rowcount == 2
        for table in ("distribution_previews", "distribution_approvals"):
            row = db.execute("""SELECT has_table_privilege(%s,'INSERT'),
                has_any_column_privilege(%s,'UPDATE'), has_table_privilege(%s,'DELETE,TRUNCATE')""",
                             (table, table, table)).fetchone()
            assert row == (True, False, False)
        db.rollback()


def upgrade(pg, owner):
    import asyncio
    from fastapi import HTTPException
    from backend.workflows.server import health
    from backend.workflows.jobs import advance

    before = summary(owner)
    assert [p.name[:3] for p in MIGRATIONS] == [f"{i:03}" for i in range(1, 11)]
    migrate(owner, MIGRATIONS[4:8])
    try:
        asyncio.run(health())
    except HTTPException as exc:
        assert exc.status_code == 503 and "database" in exc.detail
    else:
        raise AssertionError("008 accepted")
    migrate(owner, MIGRATIONS[8:])
    with psycopg.connect(owner) as db:
        db.execute("CREATE ROLE runtime LOGIN PASSWORD 'synthetic'")
    docker("exec", "-i", pg, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-v", "runtime=runtime",
           "-U", "ledger", "restored", data=Path("infra/runtime.sql").read_bytes())
    runtime = owner.replace("ledger:ledger@", "runtime:synthetic@")
    os.environ["DATABASE_URL"] = runtime
    assert summary(runtime) == before
    check_grants(runtime)
    assert asyncio.run(health())["ok"]
    with psycopg.connect(runtime) as db:
        rid, = db.execute("SELECT run_id FROM run_snapshots WHERE checkpoint=1 AND plan IS NOT NULL").fetchone()
    assert not asyncio.run(advance(rid, 0))
    assert asyncio.run(advance(rid, 1))
    assert asyncio.run(advance(rid, 1))
    assert summary(runtime)[2] == 2
    print("PASS: 008 not ready, 010 grants, legacy plan replay and completion")


def rehearse(pg, root):
    port = docker("port", pg, "5432/tcp").decode().strip().split(":")[-1]
    url = f"postgresql://ledger:ledger@127.0.0.1:{port}/ledger"
    os.environ.update(LEDGER_ENV="local", USE_DURABLE_WORKFLOWS="1", EVAL_MODE="offline",
                      STORAGE_MODE="local", BLOB_ROOT=str(root / "blobs"))
    for _ in range(60):
        try:
            with psycopg.connect(url):
                break
        except psycopg.OperationalError:
            time.sleep(0.5)
    seed(root, url)
    owner = restore(pg, root, url)
    os.environ["DATABASE_URL"] = owner
    upgrade(pg, owner)
    from evals.staging import local_suite

    local_suite()


def main():
    if not __debug__:
        raise RuntimeError("assertions required")
    pg = docker("run", "--rm", "-d", "-e", "POSTGRES_USER=ledger", "-e",
                "POSTGRES_PASSWORD=ledger", "-p", "127.0.0.1::5432", PG).decode().strip()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            rehearse(pg, Path(tmp))
    finally:
        docker("stop", pg)


if __name__ == "__main__":
    main()
