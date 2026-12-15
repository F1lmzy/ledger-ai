"""Synthetic only. Run against the isolated local recovery stack."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app import create_integrated_app
from evals.benchmark import register
from evals.lifecycle import word


def run():
    app = create_integrated_app()
    client = TestClient(app)
    mid = client.post("/api/matters", json={"name": "Synthetic release"}).json()["matter"]["id"]
    base = "/api/matters/" + mid
    with TemporaryDirectory() as directory:
        path = Path(directory) / "Notice.docx"
        path.write_bytes(word("Written notice is required."))
        target = register(client, base, path)
    doc = "/api/documents/" + target["id"]

    def checklist():
        return client.get(doc + "/readiness").raise_for_status().json()

    initial = checklist()
    assert initial["status"] == "ready_for_approval", initial
    stale = dict(preview=str(uuid4()), digest="a" * 64)
    assert client.post(doc + "/approve", json=stale).status_code == 409
    viewer = TestClient(app, headers={"x-local-user": "viewer"})
    pid = viewer.get("/api/me").json()["principal"]
    client.put(f"/api/admin/{mid}/assignments/{pid}?role=viewer").raise_for_status()
    assert viewer.post(doc + "/approve", json=stale).status_code == 403
    assert not viewer.get(doc + "/readiness").json()["lead"]
    print("viewer 403; unknown preview 409")


if __name__ == "__main__":
    run()
