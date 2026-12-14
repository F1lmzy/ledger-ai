"""Isolated service outage, cancel/retry, HTTP replay and stale-input checks."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from docx import Document

from evals.benchmark import register
from evals.recovery import ROOT, URL, compose, get, save, wait


def run(client, directory):
    wait(lambda: client.get("/_health").is_success)
    mid = (
        client.post("/api/matters", json={"name": "Dispatch outage"})
        .raise_for_status()
        .json()["matter"]["id"]
    )
    base = "/api/matters/" + mid
    path = Path(directory) / "Notice.docx"
    doc = Document()
    doc.add_paragraph("Notice must be delivered within ten days.")
    doc.save(path)
    target = register(client, base, path)
    headers = {"Idempotency-Key": str(uuid4())}
    body = {"target_document_id": target["id"], "mode": "audit_only"}

    def start():
        return (
            client.post(base + "/runs", json=body, headers=headers)
            .raise_for_status()
            .json()["run"]["id"]
        )

    try:
        compose("stop", "temporal")
        rid = start()
        assert rid == start()
        assert (
            client.post(
                base + "/runs", json={**body, "mode": "full"}, headers=headers
            ).status_code
            == 409
        )
        cancel = "/api/runs/" + rid
        assert (
            client.post(cancel + "/cancel").raise_for_status().json()["status"]
            == "CANCELLED"
        )
        headers["Idempotency-Key"] = str(uuid4())
        stale = start()
        register(client, base, path, "source_docx")
        retry = client.post(cancel + "/retry").raise_for_status().json()["id"]
        compose("restart", "api")
        wait(lambda: client.get("/_health").is_success)
        assert get(client, "/api/runs/" + retry)["run"]["status"] == "QUEUED"
    finally:
        compose("start", "temporal")

    def status(key):
        return get(client, "/api/runs/" + key)["run"]["status"]

    wait(lambda: status(retry) == "COMPLETED")
    wait(lambda: status(stale) == "FAILED")
    assert "Inputs changed" in get(client, "/api/runs/" + stale)["run"]["error_message"]
    assert status(rid) == "CANCELLED"
    runs = get(client, base + "/runs")
    assert len(runs) == 3
    save(
        ROOT / "Dispatch_Report.json",
        dict(
            status="PASS",
            failure="Temporal stopped before dispatch; API restarted",
            runs=runs,
        ),
    )


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, httpx.Client(base_url=URL, timeout=60) as client:
        run(client, tmp)
