"""Apply the additive upgrade only after an isolated restore and drain."""
import os
import re
import subprocess

import psycopg
from psycopg.conninfo import conninfo_to_dict

from backend.catalog import capabilities, COLUMNS
from backend.pooler import secure
from evals.candidate import require
from evals.upgrade import MIGRATIONS, migrate


def credentials(env):
    ref = env["PROJECT"]
    owner = secure(env["OWNER_URL"], ref)
    db = conninfo_to_dict(owner)
    runtime = conninfo_to_dict(secure(env["DATABASE_URL"], ref))
    role = runtime["user"].split(".")[0]
    require(db.get("port") == "5432" and db["user"] != runtime["user"], "session owner")
    require(re.fullmatch("[a-z_][a-z_0-9]{0,62}", role), "runtime role")
    return owner, role


def client_environment(url):
    # Avoid both argv disclosure and ambient libpq connection overrides.
    options = conninfo_to_dict(url)
    database = options.pop("dbname")
    return {"PATH": os.environ["PATH"], "PGDATABASE": database,
            **{"PG" + k.upper(): v for k, v in options.items()}}


def preconditions(db):
    require(db.info.server_version // 10000 == 17, "PostgreSQL 17")
    found = capabilities({x for x, in db.execute(COLUMNS)})
    require([k for k, present in found.items() if present] == ["004"], "004 only")
    require(db.execute("""SELECT EXISTS(SELECT FROM assignments)
        AND EXISTS(SELECT FROM document_versions)
        AND EXISTS(SELECT FROM workflow_runs WHERE status='COMPLETED')
        AND EXISTS(SELECT FROM run_snapshots WHERE checkpoint=1 AND plan IS NOT NULL)
        AND NOT EXISTS(SELECT FROM organizations WHERE provider <> 'offline')""").fetchone()[0],
            "populated offline baseline")


def apply(env):
    from evals.pool import inspect

    owner, role = credentials(env)
    require(env["DRAINED_PROJECT"] == env["RESTORE_TESTED_PROJECT"] == env["PROJECT"],
            "drain and tested restore")
    with psycopg.connect(owner) as db:
        preconditions(db)
    require([p.name[:3] for p in MIGRATIONS] == [f"{i:03}" for i in range(1, 11)], "migration set")
    migrate(owner, MIGRATIONS[4:])
    subprocess.run(["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-v", "runtime=" + role,
                    "-f", "infra/runtime.sql"], env=client_environment(owner), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(all(inspect(env["DATABASE_URL"])["schema"].values()), "runtime catalog")
    print("PASS: migrations 005–010 and runtime grants; verify health before ingress")
