"""Bind private acceptance evidence to a particular live release."""
import re

import httpx
import psycopg

from backend.pooler import secure
from evals.candidate import require
from evals.inventory import record
from evals.pool import inspect


def release(env):
    keys = ("WORKER", "PROJECT", "BUCKET", "PUBLIC_URL", "WORKFLOW", "VERSION", "DIGEST", "MESSAGE")
    return {key: env[key] for key in keys}


def control(env):
    return httpx.Client(
        base_url="https://api.cloudflare.com/client/v4/accounts/" + env["CLOUDFLARE_ACCOUNT_ID"],
        headers={"Authorization": "Bearer " + env["CLOUDFLARE_API_TOKEN"]},
        trust_env=False, timeout=30,
    )


def history(env):
    url = secure(env["DATABASE_URL"], env["PROJECT"])
    with psycopg.connect(url, connect_timeout=8, prepare_threshold=None) as db:
        db.execute("SET TRANSACTION READ ONLY")
        active = db.execute("SELECT 1 FROM workflow_runs WHERE status IN ('QUEUED','RUNNING') LIMIT 1")
        require(not active.fetchone(), "drain pending work")
        grants = db.execute("SELECT grant_id FROM assignments ORDER BY grant_id").fetchall()
        versions = db.execute("SELECT id, blob_sha256 FROM document_versions ORDER BY id").fetchall()
        require(grants and versions, "empty or wrong database")
        return grants, versions


def acceptance(env):
    from evals.staging import hosted_suite

    require(re.fullmatch("candidate [0-9a-f]{40}", env["MESSAGE"]), "release annotation")
    database = inspect(env["DATABASE_URL"])
    require(all(database["schema"].values()), "database capabilities")
    results = hosted_suite(env)
    with control(env) as api:
        path = "/workflows/" + env["WORKFLOW"] + "/instances/" + results["workflow"]
        instance = api.get(path).raise_for_status().json()["result"]
        require(instance["status"] == "complete", "actual workflow completion")
    history(env)
    record(env["ACCEPTANCE_RECORD"], dict(release=release(env), database=database,
                                           checks=results, workflow_complete=True))
    print("PASS: control plane confirmed workflow completion; private evidence saved")
