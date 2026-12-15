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
    restore(pg, root, url)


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
