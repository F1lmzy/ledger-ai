"""Run a pinned previous authenticated application against the upgraded local database."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

PREVIOUS = "8e8ac362771647b5746cf42608d4299579e3edda"


def prepare(client, receipt):
    from backend.workflows.jobs import advance
    from evals import stage_word, stage_excel
    from evals.phase3 import sql

    plans = [stage_word.plan(client), stage_excel.plan(client)]
    for args in plans:
        assert not asyncio.run(advance(UUID(args[0]), 0))
    grants = sql("SELECT grant_id FROM assignments ORDER BY grant_id")
    versions = sql("SELECT id FROM document_versions ORDER BY id")
    return json.dumps(dict(plans=plans, receipt=receipt, grants=grants, versions=versions),
                      default=str)


def resume():
    from fastapi.testclient import TestClient
    from backend.app import app
    from evals import stage_word, stage_excel
    from evals.phase3 import sql

    source = Path(sys.modules["backend.app"].__file__)
    assert Path("backend").resolve() in source.parents
    saved = json.load(sys.stdin)
    client = TestClient(app)
    for case, args in zip((stage_word, stage_excel), saved["plans"], strict=True):
        case.verify(client, False, *args)
    assert client.get(saved["receipt"]).status_code == 409
    grants = sql("SELECT grant_id::text FROM assignments ORDER BY grant_id")
    assert [list(row) for row in grants] == saved["grants"]
    versions = {str(v) for v, in sql("SELECT id FROM document_versions")}
    assert {v for v, in saved["versions"]} < versions
    assert len(versions) == len(saved["versions"]) + 2
    counsel = TestClient(app, headers={"x-local-user": "counsel"})
    mid, = sql("SELECT id FROM matters WHERE name='Synthetic 004'")[0]
    assert counsel.get(f"/api/matters/{mid}/inventory").status_code == 404
    print("PASS: previous application resumed both plans, grants/history and invalidation survived")


def rollback(client, receipt):
    payload = prepare(client, receipt)
    with TemporaryDirectory() as folder:
        archive = subprocess.check_output(["git", "archive", PREVIOUS, "backend", "packages", "migrations"])
        subprocess.run(["tar", "xf", "-"], input=archive, cwd=folder, check=True)
        # Resolve backend and packages from the archive, test harness from this checkout.
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([folder, str(Path.cwd())]))
        subprocess.run([sys.executable, "-m", "evals.compatible"], cwd=folder, env=env,
                       input=payload, text=True, check=True)


if __name__ == "__main__":
    if os.environ.get("LEDGER_ENV") != "local" or not __debug__:
        raise RuntimeError("local rehearsal only")
    resume()
