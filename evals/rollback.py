"""Run two compatible authenticated images against one *isolated* schema and volume."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID


def inside():
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.workflows.jobs import advance
    from evals.benchmark import register
    from evals.lifecycle import word

    client = TestClient(
        app
    )  # no lifespan dispatcher; simulate delivery with the real checkpoints
    if len(sys.argv) == 2:
        body = {
            "name": "Rollback rehearsal",
            "metadata_json": {"expected_sources": ["unavailable.pdf"]},
        }
        mid = (
            client.post("/api/matters", json=body)
            .raise_for_status()
            .json()["matter"]["id"]
        )
        base = "/api/matters/" + mid
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Notice.docx"
            path.write_bytes(word("Synthetic notice."))
            target = register(client, base, path)
        issue = client.get(base + "/ledger").json()["issues"][0]["id"]
        client.post(
            "/api/issues/" + issue + "/resolve", json={"resolution_note": "Test"}
        ).raise_for_status()
        rid = (
            client.post(base + "/runs", json={"target_document_id": target["id"]})
            .raise_for_status()
            .json()["run"]["id"]
        )
        assert not asyncio.run(advance(UUID(rid), 0))
        print(json.dumps([mid, target["id"], target["head_version_id"], rid]))
        return

    mid, did, vid, rid = sys.argv[2:]
    assert (
        client.get("/api/download/" + vid).raise_for_status().content.startswith(b"PK")
    )
    ledger = client.get("/api/matters/" + mid + "/ledger").raise_for_status().json()
    assert ledger["issues"][0]["state"] == "RESOLVED"
    assert not asyncio.run(advance(UUID(rid), 0))
    assert asyncio.run(advance(UUID(rid), 1))
    assert asyncio.run(advance(UUID(rid), 1))
    assert client.get("/api/runs/" + rid).json()["run"]["status"] == "COMPLETED"
    assert (
        client.get("/api/documents/" + did + "/history").json()["versions"][0]["id"]
        == vid
    )


def main():
    project = os.environ["REHEARSAL_PROJECT"]
    if not project.startswith("ledger-p3"):
        raise RuntimeError(
            "Use a dedicated ledger-p3* project with dispatchers stopped"
        )

    def image(name, *args):
        image_id = subprocess.check_output(
            ["docker", "image", "inspect", name, "--format", "{{.Id}}"], text=True
        ).strip()
        print(image_id, flush=True)
        return subprocess.check_output(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                project + "_default",
                "-v",
                project + "_blobs:/data",
                "-v",
                str(Path("evals").resolve()) + ":/app/evals:ro",
                "-e",
                "LEDGER_ENV=local",
                "-e",
                "DATABASE_URL=postgresql://ledger:ledger@postgres/ledger",
                "-e",
                "BLOB_ROOT=/data/blobs",
                "-e",
                "USE_DURABLE_WORKFLOWS=1",
                "-e",
                "OCR_BACKEND=replay",
                "-e",
                "EVAL_MODE=offline",
                image_id,
                "python",
                "-m",
                "evals.rollback",
                "inside",
                *args,
            ],
            text=True,
        )

    ids = json.loads(image(os.environ["CANDIDATE_IMAGE"]))
    image(os.environ["PREVIOUS_IMAGE"], *ids)
    print(
        "PASS: committed decision, original, checkpoint replay and completion on rollback"
    )


if __name__ == "__main__":
    inside() if len(sys.argv) > 1 else main()
