"""Tests for issue resolution validation, idempotency, concurrency and authority."""

from uuid import UUID, uuid4

from backend.core.agent.plan import Plan
from backend.core.decisions import evidence_fingerprint
from backend.tests.test_app_integration import _make_pdf
from backend.tests.test_product import arrange, matter
from evals.benchmark import register


def _setup_conflict(matter):
    db, client, base, root = matter
    agent, target, span_a = arrange(
        matter,
        "Additional closings: [___] days after Initial Closing.",
        "Additional closings within 90 days of the Initial Closing.",
    )
    second = root / "TermSheet.pdf"
    second.write_bytes(_make_pdf(["Additional closings within 120 days of the Lead Investor's closing."]))
    span_b = db.index[UUID(register(client, base, second)["head_version_id"])].spans[0]
    conflict = next(i for i in client.get(base + "/ledger").json()["issues"] if i["issue_type"] == "CROSS_DOCUMENT_CONFLICT")
    return db, client, agent, target, conflict, span_a, span_b


def test_resolve_validation_idempotency_and_stale_concurrency(matter):
    db, client, _, _, conflict, span_a, span_b = _setup_conflict(matter)
    url, fp = f"/api/issues/{conflict['id']}/resolve", evidence_fingerprint(db)
    for bad in (
        {"state": "OPEN", "resolution_note": "x"},
        {"state": "DEFERRED", "resolution_note": "x", "selected_value": "90"},
        {"resolution_note": "x", "selected_value": "999"},
        {"resolution_note": "x", "evidence_span_ids": [str(uuid4())]},
        {"resolution_note": "x", "evidence_span_ids": [str(span_a.id), str(span_b.id)]},
        {"resolution_note": "x", "authorize_assumption": True, "selected_value": "150", "evidence_span_ids": [str(span_b.id)]},
    ):
        assert client.post(url, json=bad).status_code == 422

    r1 = client.post(url, json={"state": "DEFERRED", "resolution_note": "Hold"}).raise_for_status().json()
    assert r1["decision"]["authority"] == "none" and r1["decision"]["state"] == "DEFERRED"
    body = {
        "resolution_note": "Use term sheet", "evidence_span_ids": [str(span_b.id)],
        "expected_decision_id": r1["decision"]["decision_id"], "dependency_fingerprint": fp,
    }
    dec = client.post(url, json=body).raise_for_status().json()["decision"]
    assert dec["authority"] == "evidence" and dec["selected_value"] == "120"
    assert dec["supersedes"] == r1["decision"]["decision_id"] and dec["evidence"][0]["span_id"] == str(span_b.id)
    before = len(db.reviews)
    assert client.post(url, json=body).raise_for_status().json()["decision"]["decision_id"] == dec["decision_id"]
    assert len(db.reviews) == before

    for stale in (
        {"resolution_note": "Other", "evidence_span_ids": [str(span_a.id)]},
        {"resolution_note": "Other", "evidence_span_ids": [str(span_a.id)], "expected_decision_id": r1["decision"]["decision_id"]},
        {"resolution_note": "Other", "authorize_assumption": True, "selected_value": "150",
         "expected_decision_id": dec["decision_id"], "dependency_fingerprint": "0" * 64},
    ):
        assert client.post(url, json=stale).status_code == 409

    r3 = client.post(url, json={
        "resolution_note": "Agreed 150", "authorize_assumption": True,
        "selected_value": "150", "expected_decision_id": dec["decision_id"],
    }).raise_for_status().json()
    assert r3["decision"]["authority"] == "assumption" and r3["decision"]["supersedes"] == dec["decision_id"]


def test_closed_ticket_alone_cannot_authorize_fact(matter):
    db, client, agent, target, conflict, span_a, span_b = _setup_conflict(matter)
    url = f"/api/issues/{conflict['id']}/resolve"
    closed = client.post(url, json={"resolution_note": "Noted on call"}).raise_for_status().json()
    assert closed["issue"]["state"] == "RESOLVED" and closed["decision"]["authority"] == "none"
    agent.ledger = db.ledgers[target.document.matter_id]
    assert {span_a.id, span_b.id} <= agent.blocked_evidence()
    assert Plan(agent, target).get("additional_closing_days") is None
    dismissed = client.post(url, json={
        "state": "DISMISSED", "resolution_note": "Out of scope",
        "expected_decision_id": closed["decision"]["decision_id"],
    }).raise_for_status().json()
    assert dismissed["decision"]["authority"] == "none" and dismissed["issue"]["state"] == "DISMISSED"
