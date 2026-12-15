"""Candidate-only Worker rollback. No database restore or forced secrets override."""
import json
import re
from pathlib import Path
from uuid import UUID

import httpx

from evals.candidate import require, verify
from evals.compatible import PREVIOUS
from evals.inventory import discover, record
from evals.proof import control, history, release


def target(env, proof):
    require(proof["release"] == release(env) and proof["workflow_complete"], "stale evidence")
    require(env["DRAINED_PROJECT"] == env["PROJECT"], "ingress fence")
    prior = str(UUID(env["PREVIOUS_VERSION"]))
    require(prior != env["VERSION"] and env["MESSAGE"] != "candidate " + PREVIOUS, "same version")
    require(re.fullmatch("sha256:[a-f0-9]{64}", env["PREVIOUS_DIGEST"]), "rollback image")
    return {**env, "VERSION": prior, "MESSAGE": "candidate " + PREVIOUS,
            "DIGEST": env["PREVIOUS_DIGEST"]}


def switch(api, cfg, env, prior):
    script = "/workers/scripts/" + cfg["name"]

    def get(path):
        return api.get(path).raise_for_status().json()["result"]

    current, live = discover(get, cfg, env)
    version = dict(version_id=prior["VERSION"], percentage=100)

    def pinned(path):
        if path == script + "/deployments":
            return {"deployments": [{"versions": [version]}]}
        return get(path)

    old, previous = discover(pinned, cfg, prior)
    # Container configuration is live, not a property of historical Worker metadata.
    old.pop("digest")
    for report in (current, old):
        require(report.pop("editor") == "disabled", "native editor")
        require(all(x == "match" for x in report.values()), "rollback inventory")
    require(previous["namespaces"] == live["namespaces"], "namespace change")
    body = dict(strategy="percentage", versions=[version])
    result = api.post(script + "/deployments", json=body).raise_for_status().json()
    require(result["success"], "Worker rollback")


def revert(base, cfg, env):
    proof = json.loads(Path(env["ACCEPTANCE_RECORD"]).read_text())
    prior = target(env, proof)
    before = history(env)
    with control(env) as api:
        switch(api, cfg, env, prior)
    print("Worker change submitted. Keep fenced until independent engine checks pass.")
    verify(base, prior)
    require(history(env) == before, "grants or versions changed")
    with httpx.Client(base_url=env["PUBLIC_URL"], timeout=240, trust_env=False,
                      cookies={"CF_Authorization": env["LEAD_SESSION"]}) as client:
        require(client.get("/_health").raise_for_status().json()["durable"], "health")
        require(not client.get("/api/me").raise_for_status().json()["local"], "identity")
        receipt = proof["checks"]["receipt"]
        require(re.fullmatch(r"/api/documents/[a-f0-9-]+/approved/[a-f0-9-]+", receipt), "receipt")
        require(client.get(receipt).status_code == 409, "approval invalidation")
    record(env["ROLLBACK_RECORD"], dict(release=release(prior), preserved=True))
    print("PASS: previous release, authenticated health, grants, history and stale receipt")
