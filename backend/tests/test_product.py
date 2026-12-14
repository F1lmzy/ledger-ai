"""Application regressions: provider-independent gates, atomic writes and range tools."""

import shutil
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.state import now
from backend.app import create_integrated_app
from backend.core.agent.research import Research
from backend.core.word.tests.test_word import para
from backend.tests.test_app_integration import _make_docx, _make_pdf
from evals.benchmark import ROOM, register
from packages.contracts import WorkflowRun
from packages.contracts import tools as t


@pytest.fixture
def matter(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_MODE", "offline")
    monkeypatch.setenv("BLOB_ROOT", "")
    app = create_integrated_app()
    with TestClient(app) as client:
        mid = client.post("/api/matters", json={"name": "new client"}).json()["matter"][
            "id"
        ]
        yield app.state.db, client, "/api/matters/" + mid, tmp_path


def arrange(matter, template, source, book=False):
    db, client, base, root = matter
    if book:
        path = next(ROOM.rglob("*.xlsx"))
    else:
        path = root / "Contract.docx"
        path.write_bytes(_make_docx(para(template)))
    target = register(client, base, path, "target_xlsx" if book else "target_docx")
    record = root / "Terms.pdf"
    record.write_bytes(_make_pdf([source]))
    src = register(client, base, record)
    did = UUID(target["id"])
    mid = db.docs[did].matter_id
    run = WorkflowRun(
        id=uuid4(),
        workflow_id="test",
        matter_id=mid,
        target_document_id=did,
        created_at=now(),
        updated_at=now(),
    )
    target = db.index[db.docs[did].head_version_id]
    agent = db.services.agent_factory(db, run)
    agent.ledger = db.ledgers[mid]
    agent.research = Research(db.current(mid), target, agent.ledger, agent.read_range)
    agent.scope = agent.research.clauses
    agent.seen = set()
    agent.emit = lambda *_: None
    return agent, target, db.index[UUID(src["head_version_id"])].spans[0]


def test_integrated_claim_failure_and_rollback(matter, monkeypatch):
    db, client, *_ = matter
    agent, target, span = arrange(
        matter, "Investment amount: [amount]", "Investment amount: $12 million"
    )
    q = t.ProposeClauseRedlineInput(
        anchor_id=target.clauses[0].anchor.id,
        expected_substring="[amount]",
        replacement_text="$99 million",
        reason="test",
        citations=[dict(span_id=span.id, verbatim_quote="$12 million")],
    )
    initial = set(db.versions)
    assert not client.portal.call(agent.propose, q).allowed
    assert set(db.versions) == initial
    q.replacement_text = "$12,000,000"

    def fail(mid):
        raise ValueError("refresh failed")

    monkeypatch.setattr(db, "refresh", fail)
    with pytest.raises(ValueError, match="refresh failed"):
        client.portal.call(agent.propose, q)
    assert set(db.versions) == initial and set(db.index) == initial
    assert (
        db.docs[target.document.id].head_version_id == target.document.head_version_id
    )


def test_new_matter_multi_slot(matter):
    db, client, base, _ = matter
    agent, target, _ = arrange(
        matter,
        "City: [name]; Term: [___]; Authorized: [price]",
        "City: Boulder; Term: 45 days",
    )
    result = client.post(
        base + "/runs",
        json={
            "target_document_id": str(target.document.id),
            "authorized_assumptions": {"[price]": "$25"},
        },
    ).json()
    run = db.runs[UUID(result["run"]["id"])]
    assert run.status == "COMPLETED", run.error_message
    version = db.docs[target.document.id].head_version_id
    c = db.index[version].clauses[0]
    assert c.accepted_text == "City: Boulder; Term: 45 days; Authorized: $25"
    assert len(c.comments) == 3 and any(
        "Agent Assumption" in m["text"] for m in c.comments
    )


@pytest.mark.skipif(not shutil.which("soffice"), reason="Requires LibreOffice")
def test_workbook_tools(matter):
    db, client, *_ = matter
    agent, target, span = arrange(matter, None, "Corrected holding: 4000001", True)
    client.portal.call(agent.load_books, [target])

    def read():
        query = t.GetWorkbookRangeInput(sheet="Summary", range="B15:D15")
        return agent.research.get_workbook_range(query).cells

    before = read()
    assert before[-1].value == 9080000
    q = t.ProposeExcelInputInput(
        document_id=target.document.id,
        sheet="Summary",
        cell_ref="B4",
        expected_old_value=4000000,
        new_value=4000001,
        citations=[dict(span_id=span.id, verbatim_quote="4000001")],
    )
    decision = client.portal.call(agent.propose, q)
    assert decision.allowed, decision
    after = read()
    assert after[-1].value == 9080001
    assert [(c.formula, c.number_format) for c in before] == [
        (c.formula, c.number_format) for c in after
    ]
    head = db.docs[target.document.id].head_version_id
    assert (
        db.versions[head].metadata_json["lineage"]["Summary!D15"]["decimal"]
        == "9080001"
    )
