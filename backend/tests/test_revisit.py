"""Tests for provenance-tracked open items and dependency-warranted revisits."""

from uuid import UUID

from backend.core.proposals import build_proposal_preview, prior_operations
from backend.tests.test_app_integration import _make_docx, _make_pdf
from backend.tests.test_product import matter
from evals.benchmark import register


def test_revisit_previously_commented_missing_term_without_duplicate_comments(matter):
    db, client, base, root = matter
    doc_path = root / "SPA.docx"
    doc_path.write_bytes(_make_docx(
        "<w:p><w:r><w:t>Company: [Company Name].</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Execution date: [date].</w:t></w:r></w:p>"
    ))
    target = register(client, base, doc_path, "target_docx")
    did, mid = UUID(target["id"]), UUID(base.rsplit("/", 1)[-1])

    # Run 1: both terms missing -> open-item comments added and recorded in provenance.
    r1 = client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status().json()["run"]
    assert client.get(f"/api/runs/{r1['id']}").json()["run"]["status"] == "COMPLETED"
    v2 = db.docs[did].head_version_id
    assert len(db.versions[v2].metadata_json["open_items"]) == 2
    by_anchor, _ = prior_operations(db, did, v2)
    assert len(by_anchor) == 2
    comments_after_r1 = [len(c.comments) for c in db.index[v2].clauses]
    assert comments_after_r1 == [1, 1]

    # Run 2 with no new evidence: neither paragraph is revisited; no duplicate comments.
    client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status()
    assert db.docs[did].head_version_id == v2

    # Add source supporting Company Name -> preview shows ready revisit; Run 3 fills ONLY paragraph 1.
    ts = root / "Term Sheet.pdf"
    ts.write_bytes(_make_pdf(["Term Sheet. Company: Helioform, Inc., a Delaware corporation."]))
    register(client, base, ts)
    preview = build_proposal_preview(db, mid, did, fact_keys=["company"])
    assert len(preview.items) == 1 and preview.items[0].status == "ready"
    assert preview.items[0].revisit_reason == "missing_term_now_supported"
    assert preview.items[0].proposed_value == "Helioform, Inc."

    client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status()
    v3 = db.docs[did].head_version_id
    assert v3 != v2
    assert db.index[v3].clauses[0].accepted_text == "Company: Helioform, Inc.."
    assert db.index[v3].clauses[1].accepted_text == "Execution date: [date]."
    assert len(db.index[v3].clauses[1].comments) == 1  # Still 1 comment, never duplicated!

    # Run 4 (repeat cycle): no new version and no duplicate comments.
    client.post(base + "/runs", json={"target_document_id": str(did)}).raise_for_status()
    assert db.docs[did].head_version_id == v3
