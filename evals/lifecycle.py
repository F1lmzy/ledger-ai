"""Use the real recovery database & volume; substitute only the editor download."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import jwt
from docx import Document
from fastapi.testclient import TestClient
from psycopg.errors import UniqueViolation

from backend.app import create_integrated_app
from evals.benchmark import register


def word(*paragraphs):
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


async def failure(store, did):
    from backend.access import Actor, identity
    from backend.core.storage.ledger import one
    from backend.workflows.runner import connect

    async with connect() as conn:
        principal = await one(
            conn, "SELECT * FROM principals WHERE issuer='local' AND subject='partner'"
        )
    identity.set(
        Actor(principal["principal"], principal["display_name"], "Alder", write=True)
    )
    db = await store.workspace(did=did, heads=True)
    doc = db.docs[did]
    original = db.versions[doc.head_version_id]
    _, branch = await db.save(
        db.mid,
        doc.filename,
        doc.role,
        doc.mime_type,
        word("Invalid publication"),
        original,
    )
    branch.op_batch_id = original.op_batch_id
    try:
        await db.flush()
    except UniqueViolation:
        pass
    else:
        raise AssertionError("Duplicate logical publication committed")
    reopened = await store.workspace(did=did)
    assert reopened.revision == db.revision and list(reopened.versions) == [original.id]


def save_branch(client, app, did, content):
    async def download(url):
        return content

    service = app.state.db.services
    service.fetch_editor = download
    config = (
        client.post("/api/editor/config", json={"document_id": did, "mode": "edit"})
        .raise_for_status()
        .json()
    )
    payload = {
        "key": config["config"]["document"]["key"],
        "status": 2,
        "url": service.editor_url + "/cache/test",
    }
    token = jwt.encode({"payload": payload}, service.editor_secret, algorithm="HS256")
    for _ in range(2):
        response = client.post(
            "/api/editor/callback",
            json=payload,
            headers={"Authorization": "Bearer " + token},
        )
        assert response.raise_for_status().json() == {"error": 0}


def run():
    app = create_integrated_app()
    client = TestClient(app)
    expected = {"expected_sources": ["missing.pdf"]}
    matter = client.post(
        "/api/matters", json={"name": "Review lifecycle", "metadata_json": expected}
    ).json()["matter"]
    base = "/api/matters/" + matter["id"]
    notice = "Notice must be written."
    with TemporaryDirectory() as directory:
        path = Path(directory) / "Opening.docx"
        path.write_bytes(word("General terms", notice))
        did = register(client, base, path)["id"]
    doc = "/api/documents/" + did
    asyncio.run(failure(app.state.db, UUID(did)))
    issue = client.get(base + "/ledger").json()["issues"][0]
    client.post(
        "/api/issues/" + issue["id"] + "/resolve", json={"resolution_note": "Reviewed"}
    ).raise_for_status()
    history = client.get(doc + "/history").raise_for_status().json()
    clause = client.get(doc + "/versions/1/review").json()["clauses"][1]
    save_branch(client, app, did, word("New paragraph", "General terms", notice))
    client = TestClient(create_integrated_app())
    pending = client.get(doc + "/history").json()
    assert len(pending["versions"]) == 2 and pending["head"] == history["head"]
    branch = "/api/branches/" + pending["versions"][-1]["id"]
    review = {
        "head": history["head"],
        "author": "Counsel",
        "dependencies": history["dependencies"],
    }
    # Structural changes need manual native inspection, not text-only reconciliation.
    report = client.get(branch).json()
    assert not report["reconcilable"]
    if not report["warnings"]:
        raise AssertionError("Missing structural warning")
    client.post(branch, json={**review, "action": "reject"}).raise_for_status()
    assert client.get(doc + "/history").json()["head"] == history["head"]
    client = TestClient(app)
    save_branch(
        client, app, did, word("New paragraph", "Amended general terms", notice)
    )
    branch = (
        "/api/branches/" + client.get(doc + "/history").json()["versions"][-1]["id"]
    )
    client.post(branch, json={**review, "action": "promote"}).raise_for_status()
    edit = dict(
        operation_id=str(uuid4()),
        base=history["head"],
        anchor=clause["anchor"]["id"],
        expected="written",
        replacement="delivered",
        author="B",
        dependencies=history["dependencies"],
    )
    assert (
        client.post(doc + "/edits", json=edit)
        .raise_for_status()
        .json()["metadata_json"]["rebased"]
    )
    findings = {r["id"]: r for r in client.get(base + "/ledger").json()["issues"]}
    assert findings[issue["id"]]["state"] == "RESOLVED"
    latest = client.get(doc + "/history").json()
    assert len(latest["versions"]) == 5
    after = client.get(doc + "/versions/5/review").json()
    assert after["clauses"][0]["accepted_text"] == "New paragraph"
    assert after["clauses"][2]["accepted_text"] == "Notice must be delivered."
    return {
        "status": "PASS",
        "matter": matter["id"],
        "checks": [
            "transaction rollback",
            "duplicate callback",
            "reopen pending branch",
            "reject structural change",
            "promote native file",
            "rebase after insertion",
            "resolution refresh",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
