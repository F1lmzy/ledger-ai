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


def test_revoked_grant_and_worker_restart_before_visibility(matter, monkeypatch):
    from contextlib import asynccontextmanager
    from uuid import uuid4
    import pytest
    from fastapi import HTTPException
    from backend.access import Actor, identity
    from backend.core.proposals import build_proposal_preview
    from backend.workflows import proposals as wp

    db, client, _, _ = matter
    _, target, _ = arrange(matter, "Company: [Company Name].", "Term Sheet. Company: Acme, Inc., a Delaware corporation.")
    mid = target.document.matter_id
    db.mid, db.revision = mid, 1
    ps = build_proposal_preview(db, mid, target.document.id, fact_keys=["company"])
    rows, revoked = {}, {"flag": False}

    class FakeConn:
        async def execute(self, sql, params=()):
            if "INSERT INTO proposal_sets" in sql:
                pid = params[0]
                rows.setdefault(pid, dict(
                    proposal_set_id=pid, matter_id=params[1], document_id=params[2],
                    base_version_id=params[3], issue_id=params[4], grant_id=params[9],
                    status="PENDING", payload_json=params[10].obj,
                ))
            elif "SET status='FAILED'" in sql:
                rows[params[0]]["status"] = "FAILED"
            elif "SET status='READY'" in sql:
                rows[params[1]]["status"], rows[params[1]]["payload_json"] = "READY", params[0].obj

    @asynccontextmanager
    async def fake_connect():
        yield FakeConn()

    async def fake_one(conn, sql, *params):
        if "FROM workspaces" in sql:
            return {"?column?": 1}
        if "WHERE proposal_set_id=" in sql:
            return rows.get(params[0])
        return next((r for r in rows.values() if r["status"] in ("PENDING", "READY")), None)

    async def fake_check(conn, m, lock=False):
        if revoked["flag"]:
            raise HTTPException(404)

    async def fake_delegated(conn, grant_id, m, service):
        if revoked["flag"]:
            raise HTTPException(404)
        identity.set(Actor(uuid4(), "Partner", "Alder", grant_id=grant_id, mid=m, write=True))

    async def fake_audit(*a, **k):
        return None

    monkeypatch.setattr(wp, "connect", fake_connect)
    monkeypatch.setattr(wp, "one", fake_one)
    monkeypatch.setattr(wp.access, "check", fake_check)
    monkeypatch.setattr(wp.access, "delegated", fake_delegated)
    monkeypatch.setattr(wp.access, "audit", fake_audit)

    tok = identity.set(Actor(uuid4(), "Partner", "Alder", grant_id=uuid4(), mid=mid, write=True))
    try:
        staged, needs = client.portal.call(wp.stage_proposal, db, ps)
        assert needs and rows[staged.proposal_set_id]["status"] == "PENDING"
        revoked["flag"] = True
        with pytest.raises(HTTPException) as exc:
            client.portal.call(wp.finalize_proposal, db, staged.proposal_set_id, ps)
        assert exc.value.status_code == 403 and rows[staged.proposal_set_id]["status"] == "FAILED"

        rows.clear(); revoked["flag"] = False
        staged2, _ = client.portal.call(wp.stage_proposal, db, ps)
        assert rows[staged2.proposal_set_id]["status"] == "PENDING"
        resumed = client.portal.call(wp.resume_pending_proposal, db, staged2.proposal_set_id)
        assert resumed.proposal_set_id == staged2.proposal_set_id and resumed.status == "READY"
        assert len(rows) == 1 and rows[staged2.proposal_set_id]["status"] == "READY"
    finally:
        identity.reset(tok)
