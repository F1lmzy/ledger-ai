"""Candidate-only synthetic sessions. Enter hosted mode via evals.candidate."""
import asyncio
import re
from contextlib import ExitStack
from time import monotonic, sleep
from uuid import UUID

import httpx

from evals.phase3 import assign, create, queue, upload

ROLES = ("lead", "contributor", "viewer", "outside")


def identity(clients, hosted):
    actors = [client.get("/api/me").raise_for_status().json() for client in clients]
    assert len({a["principal"] for a in actors}) == 4
    assert actors[0]["administrator"]
    assert all(a["local"] != hosted for a in actors)
    assert all(a["policy"]["text"] == a["policy"]["ocr"] == "replay" for a in actors)
    assert len({a["organization"] for a in actors[:3]}) == 1
    assert actors[3]["organization"] != actors[0]["organization"]
    return actors


def complete(client, rid, hosted):
    if not hosted:
        from backend.workflows.jobs import advance

        if not asyncio.run(advance(UUID(rid), 0)):
            assert asyncio.run(advance(UUID(rid), 1))
            assert asyncio.run(advance(UUID(rid), 1))
    route = "/api/runs/" + rid
    events = client.get(route + "/events").raise_for_status().text
    assert events.count("event: run.completed") == 1
    ids = re.findall(r"^id: (\d+)", events, re.M)
    assert len(ids) >= 2
    again = client.get(route + "/events", headers={"Last-Event-ID": ids[0]}).raise_for_status()
    assert re.findall(r"^id: (\d+)", again.text, re.M) == ids[1:]
    assert client.get(route).json()["run"]["status"] == "COMPLETED"


def smoke(clients, hosted):
    from evals.lifecycle import word

    lead, contributor, viewer, outside = clients
    actors = identity(clients, hosted)
    mid = create(lead, "Synthetic 6C")
    for actor, role in zip(actors[1:3], ROLES[1:3]):
        assign(lead, mid, actor["principal"], role)
    data = word("Synthetic notice.")
    doc = upload(contributor, mid, data, other=outside)
    assert actors[0]["native_editor"] is False
    assert lead.post("/api/editor/config", json={"document_id": doc["id"]}).status_code == 503
    assert lead.get("/api/editor/source?ticket=synthetic").status_code == 404
    callback = lead.post("/api/editor/callback", json={"key": "synthetic", "status": 2})
    assert callback.status_code == 503
    path = "/api/download/" + doc["head_version_id"]
    assert viewer.get(path).raise_for_status().content == data
    assert outside.get(path).status_code == 404
    body = {"target_document_id": doc["id"]}
    assert viewer.post(f"/api/matters/{mid}/runs", json=body).status_code == 403
    rid = queue(lead, mid, doc["id"])
    complete(lead, rid, hosted)
    print("PASS: role boundaries, duplicate registration, audit and event resume")
    return dict(id=rid, matter=mid, generation=0)


def product(clients, hosted):
    lead, contributor, viewer, _ = clients
    from evals import stage_word as word

    word.verify(lead, hosted, *word.plan(lead))
    from evals import stage_excel as excel

    excel.verify(lead, hosted, *excel.plan(lead))
    from evals import stage_ocr as ocr

    ocr.review(lead)
    from evals import stage_proposal as proposal

    proposal.review(lead, contributor)
    from evals import stage_approval as approval

    receipt = approval.verify(lead, viewer)
    from evals.stage_revoke import revoke

    revoke(lead, contributor, hosted)
    return receipt


def isolation(health):
    left, right = health["isolation"]
    assert max(left["start"], right["start"]) < min(left["end"], right["end"])
    for row in (left, right):
        if row.get("runtime") == "cloudflare":
            assert row.get("seccomp") is True and row.get("uid", 0) != 0
            assert 0 < row["memory"] <= 3 << 30 and row["tmp"] > 0
        else:
            assert 0 < row["tasks"] <= 64 and 0 < row["cpu"] <= 1
            assert 0 < row["memory"] <= 3 << 30 and 0 < row["tmp"] <= 1200 << 20
    return [left, right]


def cold_wake(client):
    before = client.get("/_health").raise_for_status().json()
    isolation(before)
    # Start just after the ten-minute cron. A warm hit is not a wake.
    sleep(330)
    start = monotonic()
    health = client.get("/_health").raise_for_status().json()
    latency = round(monotonic() - start, 2)
    assert before["boot"] and health["boot"] and before["boot"] != health["boot"]
    assert health["durable"] and not health["editor_callback"]
    return latency, isolation(health)


def hosted_suite(env):
    origin = env["PUBLIC_URL"]
    with ExitStack() as stack:
        clients = [
            stack.enter_context(httpx.Client(base_url=origin, timeout=600, trust_env=False,
                                cookies={"CF_Authorization": env[k.upper() + "_SESSION"]}))
            for k in ROLES
        ]
        latency, challenge = cold_wake(clients[0])
        print("Cold health seconds:", latency)
        root = clients[0].get("/").raise_for_status()
        assert root.headers["content-type"].startswith("text/html")
        plan = smoke(clients, True)
        with httpx.Client(base_url=origin, timeout=30, trust_env=False) as service:
            auth = {"Authorization": "Bearer " + env["WORKFLOW_TOKEN"]}
            for _ in range(2):
                assert service.post("/_internal/start", json=plan, headers=auth).status_code == 202
        print("PASS: noninteractive idempotent dispatch")
        receipt = product(clients, True)
        return dict(isolation=challenge, cold_health_seconds=latency, receipt=receipt,
                    workflow=plan["id"] + "-0")


def local_suite():
    from fastapi.testclient import TestClient
    from backend.app import app

    clients = [TestClient(app, headers={"x-local-user": user})
               for user in ("partner", "counsel", "viewer", "birch")]
    smoke(clients, False)
    from evals.compatible import rollback

    receipt = product(clients, False)
    rollback(clients[0], receipt)
