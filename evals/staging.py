"""Synthetic smoke only; requires a short-lived authenticated Access session."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from docx import Document

from evals.benchmark import register


def main():
    origin = os.environ["STAGING_URL"]
    if not origin.startswith("https://") or origin != os.environ["CONFIRM_STAGING_URL"]:
        raise ValueError("Confirm the isolated HTTPS staging origin")
    with httpx.Client(
        base_url=origin,
        timeout=240,
        cookies={"CF_Authorization": os.environ["ACCESS_SESSION"]},
    ) as client:
        assert client.get("/_health").raise_for_status().json()["durable"]
        assert client.get("/api/me").raise_for_status().json()["administrator"]
        mid = (
            client.post("/api/matters", json={"name": "Synthetic smoke"})
            .raise_for_status()
            .json()["matter"]["id"]
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Smoke.docx"
            document = Document()
            document.add_paragraph("Synthetic notice.")
            document.save(path)
            doc = register(client, "/api/matters/" + mid, path)
            assert (
                client.get("/api/download/" + doc["head_version_id"]).content
                == path.read_bytes()
            )
        assert (
            client.get(f"/api/matters/{mid}/ledger")
            .raise_for_status()
            .json()["matter_id"]
            == mid
        )
        rid = (
            client.post(
                f"/api/matters/{mid}/runs",
                json={"target_document_id": doc["id"], "mode": "audit_only"},
            )
            .raise_for_status()
            .json()["run"]["id"]
        )
        assert (
            "run.completed"
            in client.get(f"/api/runs/{rid}/events").raise_for_status().text
        )
        print("PASS: synthetic upload, read, ledger and workflow")


if __name__ == "__main__":
    main()
