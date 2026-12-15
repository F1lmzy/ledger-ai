"""Synthetic only. Run against the isolated local recovery stack."""
from hashlib import sha256
from io import BytesIO

from pypdf import PdfReader
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app import create_integrated_app
from evals.benchmark import register
from evals.lifecycle import save_branch, word


def marked_word():
    from backend.core.word.package import DOC, W, pack, parse, unpack
    from lxml.etree import SubElement

    data = word("Written notice is ")
    root = parse(unpack(data)[DOC])
    p = root.find(".//" + W + "p")
    change = SubElement(p, W + "ins", {W + "author": "Earlier counsel", W + "id": "1"})
    SubElement(SubElement(change, W + "r"), W + "t").text = "required."
    return pack(data, {DOC: root})


def review_export(client, doc):
    response = client.post(doc + "/exports", json={"target_format": "pdf", "approved": True})
    result = response.raise_for_status().json()
    pdf = client.get(result["download_url"]).raise_for_status()
    assert 'filename="review-draft-' in pdf.headers["Content-Disposition"]
    assert "REVIEW DRAFT" in PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
    assert sha256(pdf.content).hexdigest() == result["blob_sha256"]


def reject_branch(client, doc):
    history = client.get(doc + "/history").json()
    branch = "/api/branches/" + history["versions"][-1]["id"]
    decision = dict(head=history["head"], dependencies=history["dependencies"],
                    author="Counsel", action="reject")
    client.post(branch, json=decision).raise_for_status()


def run():
    app = create_integrated_app()
    client = TestClient(app)
    mid = client.post("/api/matters", json={"name": "Synthetic release"}).json()["matter"]["id"]
    base = "/api/matters/" + mid
    with TemporaryDirectory() as directory:
        path = Path(directory) / "Notice.docx"
        path.write_bytes(marked_word())
        target = register(client, base, path)
    doc = "/api/documents/" + target["id"]

    def checklist():
        return client.get(doc + "/readiness").raise_for_status().json()

    unresolved = checklist()
    assert unresolved["status"] == "review", unresolved
    assert unresolved["blockers"][0]["reason"] == "prior_markup"
    request = dict(fingerprint=unresolved["fingerprint"], disposition="accept_all_inline_revisions")
    assert client.post(doc + "/distribution-preview", json=request).status_code == 409
    review_export(client, doc)
    assert not checklist()["history"]
    print("prior counsel unresolved: preview 409; marked review PDF available")
    issue = unresolved["blockers"][0]["evidence"]
    resolve = "/api/issues/" + issue + "/resolve"
    choice = dict(resolution_note="Include the insertion in the accepted-text copy.")
    decision = client.post(resolve, json=choice).raise_for_status().json()["decision"]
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

    before = preview()
    reversal = dict(expected_decision_id=decision["decision_id"], state="DEFERRED",
                    resolution_note="Review with counterparty")
    changed = client.post(resolve, json=reversal).raise_for_status().json()["decision"]
    assert client.post(doc + "/approve", json=before).status_code == 409
    choice.update(expected_decision_id=changed["decision_id"])
    client.post(resolve, json=choice).raise_for_status()
    assert client.post(doc + "/approve", json=before).status_code == 409
    print("decision reversal and restoration: stale 409")

    with TemporaryDirectory() as directory:
        path = Path(directory) / "Source.docx"
        path.write_bytes(word("Initial terms"))
        register(client, base, path, "source_docx")
        before = preview()
        path.write_bytes(word("Replacement terms"))
        register(client, base, path, "source_docx")
        assert not checklist()["blockers"]
        assert client.post(doc + "/approve", json=before).status_code == 409
        print("replacement upload under same name: stale 409")

    before = preview()
    save_branch(client, app, target["id"], word("Proposed branch during preview."))
    assert client.post(doc + "/approve", json=before).status_code == 409
    reject_branch(client, doc)
    assert client.post(doc + "/approve", json=before).status_code == 409
    print("new branch during preview: stale 409")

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

    review_export(client, doc)
    confirm(selection)
    outsider = TestClient(app, headers={"x-local-user": "joint"})
    assert download(outsider, selection).status_code == 404
    save_branch(client, app, target["id"], word("Review alternative."))
    assert checklist()["status"] == "superseded"
    assert download(viewer, selection).status_code == 409
    assert checklist()["blockers"][0]["reason"] == "open_branch"

    reject_branch(client, doc)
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
