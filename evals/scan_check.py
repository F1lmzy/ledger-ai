"""Synthetic 4D rehearsal. Always provision a dedicated loopback database."""

import os
from pathlib import Path
import subprocess
import sys
import time

import psycopg

from evals.phase3 import command


def main():
    pg = command(
        "run", "--rm", "-d", "-e", "POSTGRES_USER=ledger",
        "-e", "POSTGRES_PASSWORD=ledger", "-p", "127.0.0.1::5432",
        "pgvector/pgvector:pg16",
    ).decode().strip()
    try:
        port = command("port", pg, "5432/tcp").decode().strip().split(":")[-1]
        url = f"postgresql://ledger:ledger@127.0.0.1:{port}/ledger"
        for _ in range(60):
            try:
                with psycopg.connect(url):
                    break
            except psycopg.OperationalError:
                time.sleep(0.5)
        with psycopg.connect(url, autocommit=True) as conn:
            for path in [*sorted(Path("migrations").glob("*.sql")), Path("infra/local.sql")]:
                conn.execute(path.read_text())
        env = dict(os.environ, TEST_DATABASE_URL=url, SCAN_CHECK_DB=url,
                   EVAL_MODE="offline", USE_DURABLE_WORKFLOWS="0", LEDGER_ENV="local")
        return subprocess.call([
            sys.executable, "-m", "pytest", "-q", "evals/test_scans.py",
            "evals/drafting/test_scans.py", "backend/core/ingest/tests/test_scans.py",
            "backend/workflows/tests/test_vision.py", "backend/workflows/tests/test_scan_journal.py",
            "backend/workflows/tests/test_crosscheck.py",
        ], env=env)
    finally:
        command("stop", pg)


if __name__ == "__main__":
    sys.exit(main())
