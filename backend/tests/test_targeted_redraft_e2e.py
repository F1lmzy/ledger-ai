"""End-to-end targeted redraft cycles: missing term -> supported, and Helioform 90/120 conflict."""

import os
from pathlib import Path
from uuid import UUID

import pytest

from backend.core.word.oracle import accept_all, reject_agent_only
from backend.tests.test_app_integration import _make_docx, _make_pdf
from backend.tests.test_product import matter
from evals.benchmark import register

_BASE = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
ROOM = _BASE / "Helioform Data Room" if (_BASE / "Helioform Data Room").is_dir() else _BASE


def test_safe_previously_commented_missing_term_cycle(matter):
    db, client, base, root = matter
    doc_path = root / "Draft.docx"
    doc_path.write_bytes(_make_docx(
        "<w:p><w:r><w:t>Issuer: [Company Name].</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Dated as of [date].</w:t></w:r></w:p>"
    ))
    target = register(client, base, doc_path, "target_docx")
    did = UUID(target["id"])

    # Cycle 1: missing terms receive open-item comments without inventing values.
    r1 = client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status().json()["run"]
    assert client.get(f"/api/runs/{r1['id']}").json()["run"]["status"] == "COMPLETED"
    v2 = db.docs[did].head_version_id
    bytes_v2 = client.get(f"/api/download/{v2}").content
    assert [len(c.comments) for c in db.index[v2].clauses] == [1, 1]

    # Supporting source arrives -> preview proposes ready redraft without mutating canonical bytes.
    ts = root / "Term Sheet.pdf"
    ts.write_bytes(_make_pdf(["Term Sheet. Company: Alder Labs, Inc., a Delaware corporation."]))
    src = register(client, base, ts)
    preview = client.post(base + "/proposals", json={"document_id": str(did), "fact_keys": ["company"]}).raise_for_status().json()
    assert len(preview["items"]) == 1
    item = preview["items"][0]
    assert item["status"] == "ready" and item["revisit_reason"] == "missing_term_now_supported"
    assert item["old_value"] == "[Company Name]" and item["proposed_value"] == "Alder Labs, Inc."
    assert item["citations"][0]["version_id"] == src["head_version_id"]
    assert client.get(f"/api/download/{v2}").content == bytes_v2

    # Targeted revisit fills supported slot; repeat run adds zero duplicate comments.
    r2 = client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status().json()["run"]
    assert client.get(f"/api/runs/{r2['id']}").json()["run"]["status"] == "COMPLETED"
    v3 = db.docs[did].head_version_id
    assert v3 != v2 and "Alder Labs, Inc." in accept_all(client.get(f"/api/download/{v3}").content)
    assert reject_agent_only(client.get(f"/api/download/{v3}").content) == accept_all(doc_path.read_bytes())
    assert [len(c.comments) for c in db.index[v3].clauses][1] == 1

    r3 = client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status().json()["run"]
    assert client.get(f"/api/runs/{r3['id']}").json()["run"]["status"] == "COMPLETED"
    assert db.docs[did].head_version_id == v3
    assert [len(c.comments) for c in db.index[v3].clauses] == [len(c.comments) for c in db.index[db.docs[did].head_version_id].clauses]


@pytest.mark.skipif(not ROOM.exists(), reason="Requires Helioform data room")
def test_helioform_90_120_conflict_branch_review_and_no_duplicate_comments(matter):
    db, client, base, _ = matter
    spa = ROOM / "Helioform - Series A Preferred Stock Purchase Agreement (draft).docx"
    ts = ROOM / "Helioform - Series A Term Sheet.pdf"
    target = register(client, base, spa, "target_docx")
    src = register(client, base, ts)
    did = UUID(target["id"])

    r1 = client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status().json()["run"]
    assert client.get(f"/api/runs/{r1['id']}").json()["run"]["status"] == "COMPLETED"
    head_after_r1 = db.docs[did].head_version_id
    bytes_after_r1 = client.get(f"/api/download/{head_after_r1}").content
    protected_clauses = [
        c for c in db.index[head_after_r1].clauses
        if c.has_prior_revisions and "additional closings" in c.accepted_text.lower()
    ]
    assert protected_clauses, "Expected protected prior revision on additional closings clause"
    comment_counts_before = {c.anchor.para_id: len(c.comments) for c in protected_clauses}

    ledger = client.get(base + "/ledger").raise_for_status().json()
    conflict = next(
        i for i in ledger["issues"]
        if i["issue_type"] == "CROSS_DOCUMENT_CONFLICT" and "additional_closing_days" in i["description"]
    )
    opts = client.get(f"/api/issues/{conflict['id']}/options").raise_for_status().json()
    opt_120 = next(o for o in opts["options"] if o["value"] == "120" and not o["is_target"])
    assert opt_120["version_id"] == src["head_version_id"]

    client.post(f"/api/issues/{conflict['id']}/resolve", json={
        "resolution_note": "Adopt Term Sheet 120-day window via branch review",
        "evidence_span_ids": [opt_120["span_id"]],
        "dependency_fingerprint": opts["dependency_fingerprint"],
    }).raise_for_status()

    preview = client.post(base + "/proposals", json={"document_id": str(did), "issue_id": conflict["id"]}).raise_for_status().json()
    # Canonical bytes preserved; protected prior revision routed to branch review with selected 120-day evidence.
    assert db.docs[did].head_version_id == head_after_r1
    assert client.get(f"/api/download/{head_after_r1}").content == bytes_after_r1
    branch_items = [it for it in preview["items"] if it["status"] == "branch_review"]
    assert branch_items, preview["items"]
    br = branch_items[0]
    assert "PROTECTED_REVISION" in br["blocked_reasons"] and br["proposed_value"] == "120 days"
    assert br["branch_guidance"] and br["citations"][0]["version_id"] == src["head_version_id"]
    assert "120" in br["citations"][0]["verbatim_quote"]

    # Repeating the drafting cycle preserves counsel's 90-day revision and adds zero duplicate comments.
    r2 = client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status().json()["run"]
    assert client.get(f"/api/runs/{r2['id']}").json()["run"]["status"] == "COMPLETED"
    head_after_r2 = db.docs[did].head_version_id
    for c in db.index[head_after_r2].clauses:
        if c.anchor.para_id in comment_counts_before:
            assert c.has_prior_revisions and "90" in c.accepted_text
            assert len(c.comments) == comment_counts_before[c.anchor.para_id]
