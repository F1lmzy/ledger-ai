"""Approved static copies for supplied active PDFs preserve originals and provenance."""

import json
from hashlib import sha256
from pathlib import Path

from fastapi.testclient import TestClient

from backend.pdf_policy import validate_pdf
from backend.static_sources import select_static_copy

ROOT = Path(__file__).resolve().parents[3]
STATIC_DIR = ROOT / "docs" / "static-sources"
ORIGINAL_DIR = ROOT / "AGENT-DEV-DOCS" / "Helioform Data Room" / "Series A Data Room"


def manifest():
    return json.loads((STATIC_DIR / "approved.json").read_text())["entries"]


def test_manifest_copies_are_passive_and_hash_matched():
    entries = manifest()
    assert len(entries) == 4
    for entry in entries:
        name = entry["static_copy"]["filename"]
        data = (STATIC_DIR / name).read_bytes()
        assert sha256(data).hexdigest() == entry["static_copy"]["sha256"]
        assert len(data) == entry["static_copy"]["byte_size"]
        validate_pdf(data)
        original = ORIGINAL_DIR / entry["original"]["filename"]
        if original.is_file():
            raw = original.read_bytes()
            assert sha256(raw).hexdigest() == entry["original"]["sha256"]
            assert len(raw) == entry["original"]["byte_size"]
            assert entry["original"]["sha256"] != entry["static_copy"]["sha256"]


def test_unknown_active_pdf_is_not_substituted():
    from backend.api.tests.test_pdf_policy import exhibit

    assert select_static_copy(exhibit("/Launch"), "unknown.pdf") is None


def test_supplied_active_pdfs_ingest_from_static_copies(monkeypatch):
    monkeypatch.setenv("EVAL_MODE", "offline")
    monkeypatch.delenv("USE_DURABLE_WORKFLOWS", raising=False)
    monkeypatch.delenv("BLOB_ROOT", raising=False)
    from backend.app import create_integrated_app

    app = create_integrated_app()
    with TestClient(app) as client:
        mid = client.post("/api/matters", json={"name": "83(b) sources"}).json()[
            "matter"
        ]["id"]
        base = "/api/matters/" + mid
        for entry in manifest():
            original = ORIGINAL_DIR / entry["original"]["filename"]
            if not original.is_file():
                continue
            raw = original.read_bytes()
            static = (STATIC_DIR / entry["static_copy"]["filename"]).read_bytes()
            metadata = {
                "filename": original.name,
                "role": "source_pdf",
                "sha256": sha256(raw).hexdigest(),
                "byte_size": len(raw),
            }
            ticket = client.post(
                base + "/upload-url",
                json=dict(metadata, content_type="application/pdf"),
            )
            ticket.raise_for_status()
            ticket = ticket.json()
            client.put(
                ticket["upload_url"],
                content=raw,
                headers=ticket["required_headers"],
            ).raise_for_status()
            payload = dict(
                metadata,
                storage_uri=ticket["storage_uri"],
                mime_type="application/pdf",
            )
            response = client.post(base + "/documents", json=payload)
            response.raise_for_status()
            body = response.json()
            doc, version = body["document"], body["version"]
            assert doc["original_blob_sha256"] == entry["original"]["sha256"]
            assert version["blob_sha256"] == entry["static_copy"]["sha256"]
            substitution = version["metadata_json"]["source_substitution"]
            assert substitution["reason"] == "ACTIVE_PDF_CONTENT"
            assert substitution["original"]["sha256"] == entry["original"]["sha256"]
            assert (
                substitution["readable_copy"]["sha256"]
                == entry["static_copy"]["sha256"]
            )
            assert "approved passive static copy" in doc["execution_audit"]["notes"]
            assert app.state.db.data[entry["original"]["sha256"]] == raw
            assert (
                app.state.db.data[entry["static_copy"]["sha256"]] == static
            )
            review = client.get(
                f"/api/documents/{doc['id']}/versions/1/review"
            ).json()
            assert client.get(review["download_url"]).content == static
        inventory = client.get(base + "/inventory").json()
        assert len(inventory["documents"]) == 4
        assert not inventory["missing_sources"]
