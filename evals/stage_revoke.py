"""Revoke between durable planning and publication, never by timing an unobserved write."""
import asyncio
import time
from uuid import UUID

from evals.lifecycle import word
from evals.phase3 import assign, create, queue, upload


def revoke(lead, contributor, hosted):
    mid = create(lead, "Synthetic revocation")
    principal = contributor.get("/api/me").json()["principal"]
    assign(lead, mid, principal, "contributor")
    doc = upload(lead, mid, word("Escrow period: [term]."))
    upload(lead, mid, word("Escrow period: 19 months."), "source_docx")
    rid = queue(contributor, mid, doc["id"], "full", instruction="Fill the escrow period.")
    route = "/api/runs/" + rid
    if not hosted:
        from backend.workflows.jobs import advance

        assert not asyncio.run(advance(UUID(rid), 0))
        assert not asyncio.run(advance(UUID(rid), 0))

    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        report = lead.get(route + "/report").raise_for_status().json()
        if report["checkpoint"] == 1 and report["plan"]:
            break
        time.sleep(1)
    else:
        raise RuntimeError("planning barrier missed")
    assign(lead, mid, principal, "revoke")
    assert contributor.get(route + "/events").status_code == 404
    if not hosted:
        assert asyncio.run(advance(UUID(rid), 1))
    assert "event: run.failed" in lead.get(route + "/events").raise_for_status().text
    assert lead.get(route).json()["run"]["status"] == "FAILED"
    history = lead.get("/api/documents/" + doc["id"] + "/history").json()
    assert len(history["versions"]) == 1 and history["head"] == doc["head_version_id"]
    print("PASS: revoked after planning; no publication")
