"""Opt-in real PostgreSQL tests: run pytest on this file with Docker."""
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
        port = command("port", pg, "5432/tcp").decode().strip().split(":")[-1]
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
