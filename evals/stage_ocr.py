"""A raster page without replay evidence must remain unresolved."""
from backend.core.ingest.tests.test_scans import mixed
from evals.phase3 import create, upload


def review(client):
    mid = create(client, "Synthetic scan")
    doc = upload(client, mid, mixed(), "source_pdf")
    base = f"/api/matters/{mid}"
    inventory = client.get(base + "/inventory").raise_for_status().json()
    warnings = inventory["missing_sources"]
    assert any("p.2: OCR unavailable (ReplayMiss)" in w for w in warnings)
    original = client.get("/api/download/" + doc["head_version_id"])
    assert original.raise_for_status().content == mixed()
    print("PASS: offline OCR miss requires review; original retained")
