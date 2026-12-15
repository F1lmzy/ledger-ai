"""In-process offline application, with no shared persistence or live inference."""

import os
from contextlib import contextmanager
from unittest.mock import patch
from uuid import UUID

from evals.benchmark import register

from .findings import finding
from .mapping import observe
from .score import score
from .word import read_word


@contextmanager
def offline():
    from fastapi.testclient import TestClient

    with patch.dict(os.environ, EVAL_MODE="offline", OCR_BACKEND="replay", OCR_REPLAY_DIR="",
                    LLM_PROVIDER="replay", STORAGE_MODE="local", BLOB_ROOT="",
                    USE_DURABLE_WORKFLOWS="0", DATABASE_URL="", LEDGER_ENV=""):
        from backend.app import create_integrated_app

        with TestClient(create_integrated_app()) as client:
            yield client


def draft(client, target, sources):
    matter = client.post("/api/matters", json={"name": "Financing"}).raise_for_status()
    base = "/api/matters/" + matter.json()["matter"]["id"]
    did = register(client, base, target)["id"]
    for source in sources:
        register(client, base, source, "source_" + source.suffix[1:])

    job = client.post(base + "/runs", json=dict(target_document_id=did, mode="full"))
    rid = job.raise_for_status().json()["run"]["id"]
    run = client.get("/api/runs/" + rid).raise_for_status().json()["run"]
    if run["status"] != "COMPLETED":
        raise RuntimeError(f"Draft run: {run['status']}")

    url = "/api/documents/" + did
    head = client.app.state.db.docs[UUID(did)].head_version_id
    review = client.get(f"{url}/versions/{head}/review")
    output = client.get(review.raise_for_status().json()["download_url"])
    ledger = client.get(base + "/ledger").raise_for_status().json()
    return output.raise_for_status().content, ledger


def evaluate(case, folder):
    files = {p.name: p for p in folder.rglob("*") if p.is_file()}
    target = files[case.target]
    original = read_word(target.read_bytes())
    with offline() as client:
        output, ledger = draft(client, target, [files[name] for name in case.sources])
        readings, changes = observe(case, original, read_word(output))

        def lookup(version, span):
            url = f"/api/sources/{version}/spans/{span}"
            return client.get(url).raise_for_status().json()

        for d in case.decisions:
            if d.subject:
                readings[d.subject] = finding(d.subject, ledger, lookup)
    return score(case, readings, changes)
