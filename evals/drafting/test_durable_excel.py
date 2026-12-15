"""Run in the Linux API image with Calc and an isolated migrated PostgreSQL."""

import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.core.excel import Workbook
from backend.processing import workbook
from backend.workflows.jobs import advance
from packages.contracts.api import WorkbookInput
from packages.contracts.domain import DocumentRecord

from .excel import CASE, QUOTE, TOTAL, build
from .test_excel import proposal

pytestmark = pytest.mark.skipif(
    os.getenv("EXCEL_REHEARSAL") != "1", reason="Requires disposable durable stack"
)


def _upload(client, mid, path, role):
    data = path.read_bytes()
    meta = dict(filename=path.name, role=role, sha256=sha256(data).hexdigest(), byte_size=len(data))
    ticket = client.post(f"/api/matters/{mid}/upload-url", json=meta).raise_for_status().json()
    client.put(ticket["upload_url"], headers=ticket["required_headers"], content=data).raise_for_status()
    body = dict(meta, storage_uri=ticket["storage_uri"])
    return client.post(f"/api/matters/{mid}/documents", json=body).raise_for_status().json()


def _setup(client, tmp_path, name):
    tmp_path.mkdir(parents=True, exist_ok=True)
    build(tmp_path)
    mid = client.post("/api/matters", json={"name": name}).raise_for_status().json()["matter"]["id"]
    target = _upload(client, mid, tmp_path / CASE.target, "target_xlsx")
    pdf = _upload(client, mid, tmp_path / CASE.sources[0], "source_pdf")
    source = _upload(client, mid, tmp_path / CASE.sources[1], "source_xlsx")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        row = conn.execute(
            "SELECT projection FROM version_indexes WHERE version_id=%s",
            (pdf["version"]["id"],),
        ).fetchone()
    import json
    sid = json.loads(row[0])["spans"][0]["id"]
    op = WorkbookInput(
        document_id=target["document"]["id"],
        version_id=target["version"]["id"],
        sheet="Order",
        cell_ref="B2",
        expected_old_value=10,
        new_value=12.5,
        citations=[dict(span_id=sid, verbatim_quote=QUOTE)],
    )
    return mid, target, source, op


def test_isolated(tmp_path):
    build(tmp_path)
    data = (tmp_path / CASE.target).read_bytes()
    op = WorkbookInput(**proposal().model_dump(), version_id=uuid4())
    doc = DocumentRecord(
        id=op.document_id, matter_id=uuid4(), filename=CASE.target,
        role="target_xlsx", head_version_id=op.version_id,
        original_blob_sha256=sha256(data).hexdigest(), created_at=datetime.now(timezone.utc),
    )
    _, metadata = asyncio.run(workbook(doc, data, op))
    assert float(metadata["lineage"]["Order!C2"]["decimal"]) == float(TOTAL)


def test_durable_publish_replay_drift_cancel(tmp_path):
    from backend.app import app

    with TestClient(app) as client:
        mid, target, source, op = _setup(client, tmp_path, "Cedar Publish")
        did, v1 = target["document"]["id"], target["version"]["id"]
        orig_bytes = (tmp_path / CASE.target).read_bytes()
        assert client.post(f"/api/matters/{mid}/runs", json={"target_document_id": did, "mode": "full"}).status_code == 422
        assert client.post(f"/api/matters/{mid}/runs", json={"target_document_id": did, "mode": "draft_only"}).status_code == 422
        body = {"target_document_id": did, "mode": "draft_only", "workbook": op.model_dump(mode="json")}
        rid = client.post(f"/api/matters/{mid}/runs", json=body, headers={"Idempotency-Key": str(uuid4())}).raise_for_status().json()["run"]["id"]
        assert client.portal.call(advance, rid, 0) is False
        assert client.portal.call(advance, rid, 0) is False
        assert client.portal.call(advance, rid, 1) is True
        assert client.portal.call(advance, rid, 1) is True

        run = client.get(f"/api/runs/{rid}").raise_for_status().json()["run"]
        assert run["status"] == "COMPLETED"
        v2 = run["progress_json"]["version_id"]
        assert v2 != v1
        history = client.get(f"/api/documents/{did}/history").raise_for_status().json()
        assert len(history["versions"]) == 2 and history["head"] == v2
        review = client.get(f"/api/documents/{did}/versions/{v2}/review").raise_for_status().json()
        assert Decimal(review["version"]["metadata_json"]["lineage"]["Order!C2"]["decimal"]) == Decimal(TOTAL)
        assert review["version"]["metadata_json"]["citations"][0]["filename"] == CASE.sources[0]
        assert client.get(f"/api/download/{v1}").content == orig_bytes
        assert client.get(f"/api/download/{source['version']['id']}").content == orig_bytes
        book = Workbook(client.get(f"/api/download/{v2}").content)
        assert book.value("Order", "B2") == Decimal("12.5")
        assert book.value("Order", "C2") == Decimal(TOTAL)
        assert book.read("Order", "C2").number_format == "$0.00"
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            pubs = conn.execute("SELECT count(*) FROM audit_log WHERE action='published' AND resource=%s", (rid,)).fetchone()[0]
            events = [r[0] for r in conn.execute("SELECT event_type FROM run_events WHERE workflow_id=%s", (rid,)).fetchall()]
            idx = conn.execute("SELECT projection FROM version_indexes WHERE version_id=%s", (v2,)).fetchone()[0]
        import json
        cells = {(s["locator"]["sheet"], s["locator"]["cell_ref"]): s["locator"] for s in json.loads(idx)["spans"]}
        assert Decimal(cells[("Order", "C2")]["cached_value"]) == Decimal(TOTAL)
        assert pubs == 1 and {"edit.proposed", "edit.committed", "run.completed"} <= set(events)

        mid2, t2, _, op2 = _setup(client, tmp_path / "drift", "Cedar Drift")
        r2 = client.post(f"/api/matters/{mid2}/runs", json={"target_document_id": t2["document"]["id"], "mode": "draft_only", "workbook": op2.model_dump(mode="json")}).raise_for_status().json()["run"]["id"]
        assert client.portal.call(advance, r2, 0) is False
        _upload(client, mid2, tmp_path / "drift" / CASE.sources[0], "source_pdf")
        assert client.portal.call(advance, r2, 1) is True
        assert client.get(f"/api/runs/{r2}").json()["run"]["status"] == "FAILED"
        assert client.get(f"/api/documents/{t2['document']['id']}/history").json()["head"] == t2["version"]["id"]

        mid3, t3, _, op3 = _setup(client, tmp_path / "cancel", "Cedar Cancel")
        r3 = client.post(f"/api/matters/{mid3}/runs", json={"target_document_id": t3["document"]["id"], "mode": "draft_only", "workbook": op3.model_dump(mode="json")}).raise_for_status().json()["run"]["id"]
        assert client.portal.call(advance, r3, 0) is False
        assert client.post(f"/api/runs/{r3}/cancel").raise_for_status().json()["status"] == "CANCELLED"
        assert client.portal.call(advance, r3, 1) is True
        assert client.get(f"/api/runs/{r3}").json()["run"]["status"] == "CANCELLED"
        assert client.get(f"/api/documents/{t3['document']['id']}/history").json()["head"] == t3["version"]["id"]
