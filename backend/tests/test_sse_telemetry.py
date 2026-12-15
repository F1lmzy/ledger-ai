"""Tests for engine request correlation, SSE disconnect tracking, and collector isolation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import access, telemetry as tel
from backend.api import Services, State, create_app
from packages.contracts import domain as d
from packages.contracts.enums import EventType, RunStatus


def test_boundary_propagates_valid_uuid_and_rejects_canary():
    tel.metrics.reset()
    app = FastAPI()
    app.add_middleware(access.Boundary)

    @app.get("/_ping")
    async def ping():
        return {"ok": True}

    client = TestClient(app)
    cid = str(uuid4())
    res = client.get("/_ping", headers={"X-Request-ID": cid})
    assert res.status_code == 200
    assert res.headers["X-Request-ID"] == cid

    bad = client.get("/_ping", headers={"X-Request-ID": "CANARY_CORRELATION_HEADER"})
    assert bad.status_code == 200
    assert bad.headers["X-Request-ID"] != "CANARY_CORRELATION_HEADER"
    assert "CANARY_CORRELATION_HEADER" not in tel.metrics.prometheus()


@pytest.mark.asyncio
async def test_sse_streams_without_buffering_and_records_disconnect():
    tel.metrics.reset()
    state = State(Services(ingest=lambda *_: None))
    rid = uuid4()
    now = datetime.now(timezone.utc)
    state.runs[rid] = d.WorkflowRun(
        id=rid, workflow_id="wf-1", matter_id=uuid4(), target_document_id=uuid4(),
        status=RunStatus.RUNNING, created_at=now, updated_at=now,
    )
    state.events[rid] = [
        d.RunEvent(id=1, workflow_id="wf-1", event_type=EventType.RUN_STARTED,
                   redacted_payload_json={"phase": "init"}, created_at=now)
    ]
    app = create_app(state=state)
    endpoint = next(r.endpoint for r in app.routes if getattr(r, "path", "") == "/api/runs/{rid}/events")
    resp = await endpoint(rid, last_event_id=0)
    gen = resp.body_iterator
    first = await anext(gen)
    assert "event: run.started" in first
    with pytest.raises(asyncio.CancelledError):
        await gen.athrow(asyncio.CancelledError())
    assert tel.metrics.counter("ledger_op_total", op="http.sse", outcome="client_error", route="events", status_class="disconnect") == 1.0
