"""Verify citation links and approvals remain stable when target or source documents change."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from backend.core.word.links import token
from backend.core.word.tests.test_word import para
from backend.tests.test_app_integration import _make_docx, _make_pdf
from backend.tests.test_product import matter
from evals.benchmark import register


def _setup_drafted_matter(matter):
    db, client, base, root = matter
    mid = base.rsplit("/", 1)[-1]
    docx_path = root / "Agreement.docx"
    docx_path.write_bytes(
        _make_docx(
            para("City: [name]", "AAAA0001")
            + para("Term: [___]", "AAAA0002")
            + para("Amount: [amount]", "AAAA0003")
        )
    )
    did = register(client, base, docx_path, "target_docx")["id"]
    pdf_v1 = root / "Terms_v1.pdf"
    pdf_v1.write_bytes(_make_pdf(["City: Boulder", "Amount: $50,000"]))
    src_v1 = register(client, base, pdf_v1)
    client.post(base + "/runs", json={"target_document_id": did}).raise_for_status()
    docs = client.get(base + "/inventory").json()["documents"]
    head = next(doc["head_version_id"] for doc in docs if doc["id"] == did)
    return db, client, base, root, mid, did, head, src_v1


def test_citations_survive_subsequent_drafting_and_counsel_edits(matter):
    db, client, base, root, mid, did, head_v2, src_v1 = _setup_drafted_matter(matter)
    ver_url = f"/api/documents/{did}/versions/"
    rev_v2 = client.get(ver_url + head_v2 + "/review").raise_for_status().json()
    city_v2, term_v2, amount_v2 = rev_v2["clauses"]
    assert city_v2["cited_span_ids"]
    city_span_id = city_v2["cited_span_ids"][0]
    city_anchor_id = city_v2["anchor"]["id"]

    # Approve City fill on v2.
    client.post(
        ver_url + head_v2 + "/fill-review",
        json={"anchor": city_anchor_id, "approved": True},
    ).raise_for_status()

    # Upload an additional source document and run a second drafting pass (v2 -> v3).
    pdf_extra = root / "Addendum.pdf"
    pdf_extra.write_bytes(_make_pdf(["Term: 90 days"]))
    register(client, base, pdf_extra)
    client.post(base + "/runs", json={"target_document_id": did}).raise_for_status()

    docs = client.get(base + "/inventory").json()["documents"]
    head_v3 = next(doc["head_version_id"] for doc in docs if doc["id"] == did)
    assert head_v3 != head_v2

    rev_v3 = client.get(ver_url + head_v3 + "/review").raise_for_status().json()
    city_v3 = rev_v3["clauses"][0]
    assert city_v3["anchor"]["id"] == city_anchor_id
    assert city_span_id in city_v3["cited_span_ids"]
    assert city_anchor_id in rev_v3["approved_fill_anchors"]
    links_v3 = rev_v3["version"]["metadata_json"]["review_links"]
    assert links_v3[city_anchor_id]["fill"][0]["span_id"] == city_span_id

    # Verify /api/matters/{mid}/evidence/{key} resolves carried agent citations.
    ev_key = token(src_v1["head_version_id"], city_span_id)
    ev = client.get(f"{base}/evidence/{ev_key}").raise_for_status().json()
    assert ev == {"version": src_v1["head_version_id"], "span": city_span_id}

    # Verify counsel term edit on v3 -> v4 preserves v2/v3 citations without duplicating.
    term_v3 = rev_v3["clauses"][1]
    if "[___]" in term_v3["accepted_text"]:
        body = dict(
            operation_id=str(uuid4()),
            author="Counsel",
            anchor=term_v3["anchor"]["id"],
            base=head_v3,
            expected=term_v3["accepted_text"],
            replacement="Term: 120 days",
            terms=[dict(start=6, expected="[___]", value="120 days")],
            dependencies=rev_v3["edit_dependencies"],
        )
        res_v4 = client.post(f"/api/documents/{did}/edits", json=body).raise_for_status().json()
        rev_v4 = client.get(ver_url + res_v4["id"] + "/review").raise_for_status().json()
        city_links_v4 = rev_v4["version"]["metadata_json"]["review_links"][city_anchor_id]["fill"]
        assert len(city_links_v4) == len(links_v3[city_anchor_id]["fill"])
        assert city_span_id in rev_v4["clauses"][0]["cited_span_ids"]


@pytest.mark.asyncio
async def test_citations_survive_structural_promote_and_source_change(matter):
    db, client, base, root, mid, did, head_v2, src_v1 = _setup_drafted_matter(matter)
    ver_url = f"/api/documents/{did}/versions/"
    rev_v2 = client.get(ver_url + head_v2 + "/review").raise_for_status().json()
    city_v2 = rev_v2["clauses"][0]
    city_anchor_id = city_v2["anchor"]["id"]
    city_span_id = city_v2["cited_span_ids"][0]

    client.post(
        ver_url + head_v2 + "/fill-review",
        json={"anchor": city_anchor_id, "approved": True},
    ).raise_for_status()

    # Simulate an ONLYOFFICE structural edit (new preamble paragraph inserted,
    # keeping City unchanged and dropping Amount).
    before = await db.read(db.versions[UUID(head_v2)])
    promoted_docx = _make_docx(
        para("PREAMBLE: Amended agreement.", "AAAA0000")
        + para(city_v2["accepted_text"], "AAAA0001")
        + para("Term: 60 days", "AAAA0002")
    )
    run = SimpleNamespace(target_document_id=UUID(did), workflow_id="merge:promote-test")
    decision = await db.publish(run, before, promoted_docx, {"origin": "promote"})
    assert decision.allowed
    head_v3 = decision.details["version_id"]

    rev_v3 = client.get(ver_url + head_v3 + "/review").raise_for_status().json()
    city_v3 = next(c for c in rev_v3["clauses"] if "Boulder" in c["accepted_text"])
    assert city_v3["anchor"]["id"] == city_anchor_id
    assert city_span_id in city_v3["cited_span_ids"]
    assert city_anchor_id in rev_v3["approved_fill_anchors"]
    links_v3 = rev_v3["version"]["metadata_json"]["review_links"]
    assert city_anchor_id in links_v3
    assert len(links_v3) == 1  # Deleted Amount paragraph pruned.

    # Upload a changed replacement source PDF; original pinned citation must still resolve.
    pdf_v2 = root / "Terms_v2.pdf"
    pdf_v2.write_bytes(_make_pdf(["City: Denver", "Amount: $75,000"]))
    src_v2 = register(client, base, pdf_v2)
    assert src_v2["head_version_id"] != src_v1["head_version_id"]

    pinned_quote = links_v3[city_anchor_id]["fill"][0]["verbatim_quote"]
    pinned = client.get(
        f"/api/sources/{src_v1['head_version_id']}/spans/{city_span_id}",
        params={"quote": pinned_quote},
    ).raise_for_status().json()
    assert "Boulder" in pinned["span"]["text"]
    assert pinned["span"]["version_id"] == src_v1["head_version_id"]
