from uuid import UUID, uuid4

from backend.tests.test_product import arrange, matter
from backend.tests.test_review_queue import setup
from evals.benchmark import ROOM, register


def test_approve_and_reopen_are_version_bound_and_do_not_rewrite_word(matter):
    db = matter[0]
    ps, client, url = setup(matter)
    base = f"/api/documents/{ps.document_id}/versions/"
    old = base + str(ps.base_version_id)
    anchor = str(ps.items[0].anchor_id)
    decision = dict(anchor=anchor, approved=True)
    assert client.post(old + "/fill-review", json=decision).status_code == 422
    client.post(url + "/recommend", json=dict(
        revision=0, item=str(ps.items[0].item_id), action="accept", reason="Confirmed",
    )).raise_for_status()
    vid = client.post(url + "/apply", json={"revision": 1}).raise_for_status().json()["version"]
    assert client.post(old + "/fill-review", json=decision).status_code == 409
    current = base + vid
    before = client.get(current + "/review").raise_for_status().json()
    anchor = before["clauses"][0]["anchor"]["id"]
    n = len(db.reviews)
    for approved in (True, True, False):
        response = client.post(current + "/fill-review", json=dict(anchor=anchor, approved=approved))
        assert response.raise_for_status().json()["approved_fill_anchors"] == ([anchor] if approved else [])
        review = client.get(current + "/review").json()
        assert review["approved_fill_anchors"] == response.json()["approved_fill_anchors"]
        assert review["clauses"] == before["clauses"]
        assert review["version"] == before["version"]
    assert len(db.reviews) == n + 2


def test_repeated_terms_are_one_verified_edit_or_no_edit(matter):
    db, client, *_ = matter
    original = "Fiscal year 20[_]; interim period 20[_]; unfilled 20[_]."
    _, target, _ = arrange(matter, original, "Summary")
    doc = target.document
    base = f"/api/documents/{doc.id}"
    review = client.get(base + f"/versions/{doc.head_version_id}/review").json()
    terms = [
        dict(start=original.index("[_]"), expected="[_]", value="24"),
        dict(start=original.rindex("[_]"), expected="[_]", value="26"),
    ]
    body = dict(
        operation_id=str(uuid4()), author="Counsel", anchor=review["clauses"][0]["anchor"]["id"],
        base=str(doc.head_version_id), expected=original, terms=terms,
        replacement="Fiscal year 2024; interim period 20[_]; unfilled 2026.",
        dependencies=review["edit_dependencies"],
    )
    for invalid in (dict(terms=[terms[0]] * 2), dict(replacement="Other")):
        assert client.post(base + "/edits", json={**body, **invalid}).status_code == 422
        assert db.docs[doc.id].head_version_id == doc.head_version_id
    version = client.post(base + "/edits", json=body).raise_for_status().json()
    result = client.get(base + f"/versions/{version['id']}/review").json()["clauses"][0]
    assert result["accepted_text"] == body["replacement"]
    assert result["rejected_text"] == original
    assert result["has_prior_revisions"] and not result["has_agent_revisions"]
    assert result["linked_issue_ids"]
    assert client.post(base + "/edits", json=body).status_code == 409


def test_terms_preserve_approved_links_on_other_paragraphs(matter):
    from backend.core.word.tests.test_word import para
    from backend.tests.test_app_integration import _make_docx, _make_pdf

    _, client, base, root = matter
    path = root / "Agreement.docx"
    path.write_bytes(_make_docx(para("City: [name]") + para("Term: [___]", "AAAA0002")))
    did = register(client, base, path, "target_docx")["id"]
    pdf = root / "Terms.pdf"
    pdf.write_bytes(_make_pdf(["City: Boulder"]))
    register(client, base, pdf)
    client.post(base + "/runs", json=dict(target_document_id=did)).raise_for_status()
    docs = client.get(base + "/inventory").json()["documents"]
    head = next(doc["head_version_id"] for doc in docs if doc["id"] == did)
    path = f"/api/documents/{did}/versions/"
    review = client.get(path + head + "/review").json()
    city, term = review["clauses"]
    decision = dict(anchor=city["anchor"]["id"], approved=True)
    client.post(path + head + "/fill-review", json=decision).raise_for_status()
    body = dict(
        operation_id=str(uuid4()), author="Counsel", anchor=term["anchor"]["id"],
        base=head, expected=term["accepted_text"], replacement="Term: 45 days",
        terms=[dict(start=6, expected="[___]", value="45 days")],
        dependencies=review["edit_dependencies"],
    )
    result = client.post(f"/api/documents/{did}/edits", json=body).raise_for_status().json()
    updated = client.get(path + result["id"] + "/review").json()
    assert updated["approved_fill_anchors"] == [decision["anchor"]]
    links = updated["version"]["metadata_json"]["review_links"]
    assert links[decision["anchor"]]["fill"][0]["span_id"] == city["cited_span_ids"][0]


def test_sheet_preview_uses_indexed_values_and_rejects_wrong_document(matter):
    db, client, base, _ = matter
    book = register(client, base, next(ROOM.rglob("*.xlsx")))
    vid = book["head_version_id"]
    path = f"/api/documents/{book['id']}/versions/{vid}/workbook?sheet=Summary"
    snapshot = client.get(path).raise_for_status().json()
    assert snapshot["version_id"] == vid
    cells = {c["cell_ref"]: c for c in snapshot["cells"]}
    span = next(s for s in db.index[UUID(vid)].spans if s.locator.formula)
    assert cells[span.locator.cell_ref]["value"] == span.text
    assert cells[span.locator.cell_ref]["formula"] == span.locator.formula
    assert client.get(path.replace(book["id"], str(uuid4()))).status_code == 404
