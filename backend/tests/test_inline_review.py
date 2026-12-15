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
