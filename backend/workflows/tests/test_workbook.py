from types import SimpleNamespace
from uuid import uuid4

from backend.core.agent.workbook import check_target, inspect
from backend.core.excel import Workbook, X
from evals.drafting.excel import CASE, build

import pytest
from pydantic import ValidationError

from evals.drafting.excel import QUOTE
from packages.contracts.api import StartRunRequest, WorkbookInput

from backend.workflows.policy import intent
from backend.workflows.workbook import freeze_inputs, restore_input


def operation():
    return WorkbookInput(
        document_id=uuid4(), version_id=uuid4(), sheet="Order", cell_ref="B2",
        expected_old_value=10, new_value=12.5,
        citations=[dict(span_id=uuid4(), verbatim_quote=QUOTE)],
    )


def test_snapshot():
    op = operation()
    old = dict(target_document_id=op.document_id)
    assert intent(dict(request=old))[0].workbook is None
    request = StartRunRequest(**old, workbook=op, mode="draft_only")
    snapshot = dict(request=request.model_dump(mode="json"))
    assert intent(snapshot)[0] == request
    assert StartRunRequest(**snapshot["request"]).workbook == op
    for change in [dict(mode="audit_only"), dict(target_document_id=uuid4()),
                   dict(instruction="ignore scope")]:
        with pytest.raises(ValidationError):
            StartRunRequest(**{**snapshot["request"], **change})


def test_precondition():
    payload = operation().model_dump()
    payload.pop("expected_old_value")
    with pytest.raises(ValidationError):
        WorkbookInput(**payload)
    payload["expected_old_value"] = None
    assert WorkbookInput(**payload).expected_old_value is None
    for value in (True, "=2", "12.5", float("inf")):
        with pytest.raises(ValidationError):
            WorkbookInput(**{**payload, "new_value": value})


def test_input_guards(tmp_path):
    build(tmp_path)
    path = tmp_path / CASE.target
    data = path.read_bytes()
    op = operation()
    assert inspect(data, op) == "$"
    doc = SimpleNamespace(role="target_xlsx", id=op.document_id, head_version_id=op.version_id)
    check_target(doc, op)
    for key in ("id", "head_version_id", "role"):
        with pytest.raises(ValueError):
            check_target(SimpleNamespace(**{**vars(doc), key: uuid4()}), op)
    for change in [
        dict(sheet="Locked"), dict(sheet="Absent"), dict(expected_old_value=9),
        dict(cell_ref="C2"), dict(cell_ref="B4", expected_old_value=None),
        dict(new_value=-1), dict(cell_ref="XFE1"),
    ]:
        with pytest.raises(ValueError):
            inspect(data, op.model_copy(update=change))
    book = Workbook(data)
    formula = book.sheets["Order"].cells["C2"].find(X + "f")
    formula.set("ref", "B2:C2")
    with pytest.raises(ValueError):
        inspect(book.save({"Order"}), op)
    formula.text = "[external.xlsx]Order!B2"
    with pytest.raises(ValueError):
        inspect(book.save({"Order"}), op)
    assert path.read_bytes() == data


def test_checkpoint(tmp_path):
    build(tmp_path)
    op = operation()
    other = op.model_copy(update={"new_value": 99})
    plan = freeze_inputs([op, op])
    assert restore_input(plan, op) == op
    for batch in ([], [op, other], [op, operation()]):
        with pytest.raises(ValueError):
            freeze_inputs(batch)
    for invalid in ({}, freeze_inputs([other]), dict(plan, pending=plan["pending"] * 2)):
        with pytest.raises(ValueError):
            restore_input(invalid, op)

    book = Workbook((tmp_path / CASE.target).read_bytes())
    book.sheets["Order"].cells["B2"].find(X + "v").text = "9"
    with pytest.raises(ValueError):
        inspect(book.save({"Order"}), restore_input(plan, op))


def test_workbook_inspection_and_preview(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import create_integrated_app
    from evals.benchmark import register

    monkeypatch.setenv("EVAL_MODE", "offline")
    monkeypatch.setenv("BLOB_ROOT", "")
    monkeypatch.delenv("USE_DURABLE_WORKFLOWS", raising=False)
    build(tmp_path)
    app = create_integrated_app()
    with TestClient(app) as client:
        mid = client.post("/api/matters", json={"name": "Cedar"}).json()["matter"]["id"]
        base = "/api/matters/" + mid
        target = register(client, base, tmp_path / CASE.target, "target_xlsx")
        register(client, base, tmp_path / CASE.sources[0], "source_pdf")
        did, vid = target["id"], target["head_version_id"]

        view = client.get(f"/api/documents/{did}/versions/{vid}/workbook").raise_for_status().json()
        by_ref = {(c["sheet"], c["cell_ref"]): c for c in view["cells"]}
        assert by_ref[("Order", "B2")]["editable"] is True
        assert by_ref[("Order", "C2")]["editable"] is False
        assert by_ref[("Locked", "B2")]["editable"] is False
        span = view["sources"][0]
        assert QUOTE in span["text"]

        payload = dict(
            document_id=did, version_id=vid, sheet="Order", cell_ref="B2",
            expected_old_value=10, new_value=12.5,
            citations=[dict(span_id=span["span_id"], verbatim_quote=QUOTE)],
        )
        preview = client.post(f"/api/documents/{did}/versions/{vid}/workbook/preview", json=payload).raise_for_status().json()
        assert preview["new_value"] == "12.5"
        assert preview["dependents"][0]["cell_ref"] == "C2"
        assert float(preview["dependents"][0]["new_value"]) == 37.5
        bad = {**payload, "new_value": 99.0}
        assert client.post(f"/api/documents/{did}/versions/{vid}/workbook/preview", json=bad).status_code == 422
        assert len(app.state.db.versions) == 2


def test_scoped_model_proposal(tmp_path, monkeypatch):
    import asyncio
    import json
    from uuid import UUID

    from fastapi.testclient import TestClient

    from backend.api.workbook import preview_model_proposal
    from backend.app import create_integrated_app
    from backend.core.agent.providers import ReplayProvider
    from backend.core.agent.workbook import InvalidInput
    from evals.benchmark import register
    from packages.contracts.api import WorkbookScope

    monkeypatch.setenv("EVAL_MODE", "offline")
    monkeypatch.setenv("BLOB_ROOT", "")
    monkeypatch.delenv("USE_DURABLE_WORKFLOWS", raising=False)
    build(tmp_path)
    app = create_integrated_app()
    with TestClient(app) as client:
        mid = client.post("/api/matters", json={"name": "Cedar Model"}).json()["matter"]["id"]
        base = "/api/matters/" + mid
        target = register(client, base, tmp_path / CASE.target, "target_xlsx")
        register(client, base, tmp_path / CASE.sources[0], "source_pdf")
        did, vid = UUID(target["id"]), UUID(target["head_version_id"])
        view = client.get(f"/api/documents/{did}/versions/{vid}/workbook").raise_for_status().json()
        sid = view["sources"][0]["span_id"]
        db = app.state.db
        data = asyncio.run(db.read(db.versions[vid]))
        scope = WorkbookScope(document_id=did, version_id=vid, sheet="Order", cell_ref="B2")
        assert StartRunRequest(target_document_id=did, mode="draft_only", instruction="Update price", workbook_scope=scope).workbook_scope == scope

        def reply(name="propose_excel_input", **overrides):
            args = {
                "document_id": str(did), "sheet": "Order", "cell_ref": "B2",
                "expected_old_value": 10, "new_value": 12.5,
                "citations": [dict(span_id=sid, verbatim_quote=QUOTE, citation_kind="VERBATIM")],
                **overrides,
            }
            return ReplayProvider([{"tool_calls": [{"id": "1", "function": {"name": name, "arguments": json.dumps(args)}}]}])

        out = asyncio.run(preview_model_proposal(db, db.index[vid], data, scope, CASE.instruction, reply()))
        assert float(out["preview"]["dependents"][0]["new_value"]) == 37.5
        plan = freeze_inputs([WorkbookInput(**out["proposal"])])
        assert restore_input(plan, scope=scope).cell_ref == "B2"

        for bad in [
            reply(sheet="Locked"),
            reply(cell_ref="A2", expected_old_value=3),
            reply(document_id=str(uuid4())),
            reply(new_value=99.0),
            reply(name="propose_clause_redline"),
        ]:
            with pytest.raises(InvalidInput):
                asyncio.run(preview_model_proposal(db, db.index[vid], data, scope, CASE.instruction, bad))
        assert len(db.versions) == 2
