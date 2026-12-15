"""Tests for legal workflow metrics: redlines, Excel recalc, stale proposals, approvals, refusals."""

from __future__ import annotations

from contextlib import asynccontextmanager
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException

from backend import processing, telemetry as tel
from backend.api import approval, review
from backend.core.excel.batch import Unverified


def test_stale_proposal_selection_metric():
    tel.metrics.reset()
    db = SimpleNamespace(reviews=[])
    ps = SimpleNamespace(proposal_set_id=uuid4(), stale=True, status="STALE")
    with pytest.raises(HTTPException) as exc:
        review.current(db, ps, 0)
    assert exc.value.status_code == 409
    assert tel.metrics.counter("ledger_legal_gate_total", op="legal.proposal", gate="stale_proposal") == 1.0


@pytest.mark.asyncio
async def test_excel_recalc_error_metric(monkeypatch):
    tel.metrics.reset()

    async def fail_request(*_a, **_kw):
        raise HTTPException(422, "calc failed")

    monkeypatch.setattr(processing, "request", fail_request)
    op = SimpleNamespace(model_dump_json=lambda: "{}", model_dump=lambda mode=None: {})
    with pytest.raises(Unverified):
        await processing.workbook(SimpleNamespace(), b"xlsx", op)
    assert tel.metrics.counter("ledger_legal_gate_total", op="legal.excel", gate="excel_recalc_error") == 1.0


@pytest.mark.asyncio
async def test_approval_superseded_download_and_complex_refusal_vs_crash(monkeypatch):
    tel.metrics.reset()
    app = FastAPI()
    did, pid = uuid4(), uuid4()
    pdf = b"%PDF-1.4 ok"
    pdf_sha = sha256(pdf).hexdigest()
    state = {"pin": {"v": 1}, "blockers": [], "approved": False}

    @asynccontextmanager
    async def fake_current(_store, _did, *, lead=False):
        doc = SimpleNamespace(head_version_id=uuid4(), role="target_docx")
        ver = SimpleNamespace(id=doc.head_version_id, blob_sha256=sha256(b"docx").hexdigest())
        db = SimpleNamespace(versions={ver.id: ver}, read=lambda _v: _ret(b"docx"))
        yield SimpleNamespace(), db, doc, state["pin"], state["blockers"]

    monkeypatch.setattr(approval, "current", fake_current)
    monkeypatch.setattr(approval, "selected", lambda *_a: _ret(pdf))
    monkeypatch.setattr(approval, "actor", lambda: SimpleNamespace(principal=uuid4(), role="lead"))
    monkeypatch.setattr(approval, "audit", lambda *_a: _ret(None))
    monkeypatch.setattr(
        approval, "one",
        lambda _c, sql, *_a: _ret({"digest": pdf_sha} if "SELECT digest" in sql else {"preview_id": pid, "approved_at": "now"}),
    )
    approval.routes(app, SimpleNamespace())
    routes = {r.name: r.endpoint for r in app.routes if hasattr(r, "endpoint")}

    # 1. Successful approval.
    res = await routes["approve"](did, approval.Selection(preview=pid, digest=pdf_sha))
    assert res["status"] == approval.Status.APPROVED
    assert tel.metrics.counter("ledger_legal_gate_total", op="legal.approval", gate="approved") == 1.0

    # 2. Superseded download after blockers / workspace change.
    state["blockers"] = ["unreviewed_change"]
    with pytest.raises(HTTPException) as exc:
        await routes["download_approved"](did, pid)
    assert exc.value.status_code == 409
    assert tel.metrics.counter("ledger_legal_gate_total", op="legal.approval", gate="superseded_download") == 1.0

    # 3. Expected complex-document refusal (422) vs conversion crash (503).
    state["blockers"] = []
    fp = approval.digest(state["pin"])
    monkeypatch.setattr(processing, "distribution", lambda *_a: _raise(HTTPException(422, "complex")))
    with pytest.raises(HTTPException) as exc422:
        await routes["preview"](did, approval.Preview(fingerprint=fp, disposition="accept_all_inline_revisions"))
    assert exc422.value.status_code == 422
    assert tel.metrics.counter("ledger_legal_gate_total", op="legal.export", gate="complex_doc_refusal") == 1.0

    monkeypatch.setattr(processing, "distribution", lambda *_a: _raise(HTTPException(503, "crashed")))
    with pytest.raises(HTTPException) as exc503:
        await routes["preview"](did, approval.Preview(fingerprint=fp, disposition="accept_all_inline_revisions"))
    assert exc503.value.status_code == 503
    assert tel.metrics.counter("ledger_legal_gate_total", op="legal.export", gate="conversion_crash") == 1.0


async def _ret(val): return val
async def _raise(err): raise err
