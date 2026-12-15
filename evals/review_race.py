"""Disposable recovery stack only. Real SQL and callback, substituted editor bytes."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import review
from backend.app import create_integrated_app
from backend.core.word.links import LINKS
from backend.core.word.package import parse, unpack
from evals.benchmark import register
from evals.lifecycle import save_branch, word


def run(mid, pid, did):
    app = create_integrated_app()
    client = TestClient(app)
    path = "/api/proposals/" + pid
    doc = "/api/documents/" + did
    page = client.get(path + "/queue").raise_for_status().json()
    assert page["total"] == 4 and not page["history"]
    header = {"X-Local-User": "counsel"}
    actor = client.get("/api/me", headers=header).raise_for_status().json()["principal"]
    assignment = f"/api/admin/{mid}/assignments/{actor}"
    client.put(assignment + "?role=contributor").raise_for_status()

    def vote(action):
        data = dict(item=page["items"][0]["item_id"], reason="Race", revision=0, action=action)
        return client.post(path + "/recommend", json=data, headers=header if action == "reject" else {})

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(vote, ["accept", "reject"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    winner = next(r.json() for r in responses if r.is_success)
    revision = 1
    if winner["action"] == "reject":
        client.post(path + "/recommend", json=dict(
            item=winner["item"], reason="Lead override", revision=1, action="accept",
        )).raise_for_status()
        revision += 1

    compiled, resume = Event(), Event()
    compile_original = review.compile_selection

    def pause(*args):
        result = compile_original(*args)
        compiled.set()
        assert resume.wait(60)
        return result

    body = dict(revision=revision)
    def interrupt(change, headers=None):
        compiled.clear()
        resume.clear()
        with patch.object(review, "compile_selection", pause), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(client.post, path + "/apply", json=body, headers=headers)
            try:
                assert compiled.wait(20)
                change()
            finally:
                resume.set()
            return pending.result().status_code

    client.put(assignment + "?role=lead").raise_for_status()
    revoke = lambda: client.put(assignment + "?role=revoke").raise_for_status()
    assert interrupt(revoke, header) in (403, 404)
    assert client.get(doc + "/history").json()["head"] == page["base"]

    if os.getenv("RACE_SOURCE"):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "Replacement terms.docx"
            file.write_bytes(word("Additional closings within 45 days of the Initial Closing."))
            upload = lambda: register(client, f"/api/matters/{mid}", file, "source_docx")
            assert interrupt(upload) == 409
        assert client.post(path + "/apply", json=body).status_code == 409
        assert client.get(path + "/queue").json()["stale"]
        assert len(client.get(doc + "/history").json()["versions"]) == 1
        print("PASS: grant revoked and evidence changed between compilation and commit")
        return

    assert interrupt(lambda: save_branch(client, app, did, word("Counsel native branch"))) == 409
    history = client.get(doc + "/history").json()
    assert history["head"] == page["base"] and len(history["versions"]) == 2
    branch = "/api/branches/" + history["versions"][-1]["id"]
    client.get(branch).raise_for_status()

    receipt = client.post(path + "/apply", json=body).raise_for_status().json()
    data = client.get("/api/download/" + receipt["version"]).raise_for_status().content
    key = parse(unpack(data)[LINKS])[0].get("Target").split("evidence=")[1]
    fresh = TestClient(create_integrated_app())
    assert fresh.post(path + "/apply", json=body).json() == receipt
    assert fresh.get(branch).raise_for_status().json()["head"] == receipt["version"]
    fresh.get(f"/api/matters/{mid}/evidence/{key}").raise_for_status()
    assert len(fresh.get(doc + "/history").json()["versions"]) == 3
    print("PASS: competing recommendations, native save fence, replay, comparison and evidence")


if __name__ == "__main__":
    run(**json.loads(os.environ["REVIEW_SEED"]))
