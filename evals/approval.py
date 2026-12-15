"""Synthetic only. Run against the isolated local recovery stack."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app import create_integrated_app
from evals.benchmark import register
from evals.lifecycle import save_branch, word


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

    def preview():
        request = dict(fingerprint=checklist()["fingerprint"])
        url = doc + "/distribution-preview"
        assert client.post(url, json=request).status_code == 422
        request.update(disposition="accept_all_inline_revisions")
        response = client.post(url, json=request).raise_for_status()
        key = sha256(response.content).hexdigest()
        assert key == response.headers["X-SHA256"]
        return dict(preview=response.headers["X-Preview"], digest=key)

    selection = preview()
    assert not checklist()["history"]
    assert client.post(doc + "/approve", json={**selection, "digest": stale["digest"]}).status_code == 409
    client.post(doc + "/approve", json=selection).raise_for_status()
    assert client.post(doc + "/approve", json=selection).status_code == 409
    assert checklist()["status"] == "approved"
    assert checklist()["version"] == initial["version"]
    print("wrong digest and duplicate 409; approved", selection)

    def download(who, selected):
        return who.get(doc + "/approved/" + selected["preview"])

    def confirm(selected):
        response = download(viewer, selected).raise_for_status()
        assert 'filename="approved-' in response.headers["Content-Disposition"]
        key = sha256(response.content).hexdigest()
        assert key == selected["digest"]
        print("download SHA-256:", key)

    confirm(selection)
    outsider = TestClient(app, headers={"x-local-user": "joint"})
    assert download(outsider, selection).status_code == 404
    save_branch(client, app, target["id"], word("Review alternative."))
    assert checklist()["status"] == "superseded"
    assert download(viewer, selection).status_code == 409
    assert checklist()["blockers"][0]["reason"] == "open_branch"

    history = client.get(doc + "/history").json()
    branch = "/api/branches/" + history["versions"][-1]["id"]
    decision = dict(head=history["head"], dependencies=history["dependencies"],
                    author="Counsel", action="reject")
    client.post(branch, json=decision).raise_for_status()
    assert not checklist()["blockers"]
    assert client.post(doc + "/approve", json=selection).status_code == 409
    replacement = preview()
    assert replacement["preview"] != selection["preview"]
    client.post(doc + "/approve", json=replacement).raise_for_status()
    confirm(replacement)
    assert [r["status"] for r in checklist()["history"]] == ["approved", "superseded"]
    assert download(client, selection).status_code == 409
    print("open branch blocked; stale 409; corrected and reapproved; historical 409")


if __name__ == "__main__":
    run()
