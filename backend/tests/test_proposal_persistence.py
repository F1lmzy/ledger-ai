"""Tests for proposal persistence, dedup, canonical immutability and source invalidation."""

from uuid import UUID

from backend.tests.test_app_integration import _make_pdf
from backend.tests.test_product import arrange, matter
from evals.benchmark import register


def test_proposal_dedup_canonical_unchanged_and_source_invalidation(matter):
    db, client, base, root = matter
    _, target, _ = arrange(
        matter,
        "Additional closings: [___ days] after Initial Closing.",
        "Additional closings within 90 days of the Initial Closing.",
    )
    second = root / "TermSheet.pdf"
    second.write_bytes(_make_pdf(["Additional closings within 120 days of the Lead Investor's closing."]))
    src_b = register(client, base, second)
    span_b = db.index[UUID(src_b["head_version_id"])].spans[0]
    conflict = next(i for i in client.get(base + "/ledger").json()["issues"] if i["issue_type"] == "CROSS_DOCUMENT_CONFLICT")
    head_before = db.docs[target.document.id].head_version_id
    bytes_before = client.get(f"/api/download/{head_before}").content

    opts = client.get(f"/api/issues/{conflict['id']}/options").raise_for_status().json()
    assert len(opts["options"]) == 2 and opts["fact_key"] == "additional_closing_days"
    client.post(f"/api/issues/{conflict['id']}/resolve", json={
        "resolution_note": "Use 120 days", "evidence_span_ids": [str(span_b.id)],
        "dependency_fingerprint": opts["dependency_fingerprint"],
    }).raise_for_status()

    req = {"document_id": str(target.document.id), "issue_id": conflict["id"]}
    p1 = client.post(base + "/proposals", json=req).raise_for_status().json()
    p2 = client.post(base + "/proposals", json=req).raise_for_status().json()
    assert p1["proposal_set_id"] == p2["proposal_set_id"]
    assert p1["items"][0]["status"] == "ready" and p1["items"][0]["proposed_value"] == "120 days"
    # Canonical bytes and head version remain untouched.
    assert db.docs[target.document.id].head_version_id == head_before
    assert client.get(f"/api/download/{head_before}").content == bytes_before
    assert client.get(f"/api/proposals/{p1['proposal_set_id']}?require_fresh=1").status_code == 200
    assert len(client.get(base + "/proposals").raise_for_status().json()["proposals"]) == 1

    # Adding a new source invalidates the pinned proposal set.
    third = root / "Addendum.pdf"
    third.write_bytes(_make_pdf(["Additional closings within 150 days of the Initial Closing."]))
    register(client, base, third)
    stale_view = client.get(f"/api/proposals/{p1['proposal_set_id']}").raise_for_status().json()
    assert stale_view["stale"] is True and stale_view["status"] == "STALE"
    assert any(r.startswith("SOURCE_ADDED:") for r in stale_view["stale_reasons"])
    stale_409 = client.get(f"/api/proposals/{p1['proposal_set_id']}?require_fresh=1")
    assert stale_409.status_code == 409 and stale_409.json()["detail"]["error_code"] == "PROPOSAL_STALE"
