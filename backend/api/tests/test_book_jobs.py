import asyncio
from decimal import Decimal
from hashlib import sha256

import pytest

from backend.api.tests.test_isolation import sample
from backend.book_jobs import stage
from backend.workflows.tests.test_workbook import operation
from evals.drafting.excel import CASE, build


@pytest.fixture
def order(tmp_path):
    build(tmp_path)
    data = (tmp_path / CASE.target).read_bytes()
    doc, _ = sample()
    op = operation()
    doc = doc.model_copy(update=dict(
        filename="order.xlsx", role="target_xlsx", id=op.document_id,
        head_version_id=op.version_id, original_blob_sha256=sha256(data).hexdigest(),
    ))
    return doc, data, op


def test_calc_ranges(order):
    doc, data, _ = order
    book = asyncio.run(stage(doc, data))
    amount, total = book.read("Order", "B2:C2")
    assert amount.value == Decimal(10)
    assert amount.number_format.startswith("$")
    assert total.formula and total.value == Decimal(30)
    assert book.read("Order", "Z7")[0].value is None


def test_mutation_and_lineage(order):
    from backend.processing import workbook
    from backend.core.excel import Workbook

    doc, data, op = order
    result, meta = asyncio.run(workbook(doc, data, op))
    assert Decimal(meta["lineage"]["Order!C2"]["decimal"]) == Decimal("37.5")
    before, after = Workbook(data), Workbook(result)
    for ref in ["B2", "C2"]:
        a, b = before.read("Order", ref), after.read("Order", ref)
        assert (a.formula, a.number_format) == (b.formula, b.number_format)


def test_failed_calc_has_no_result(order, monkeypatch):
    from backend import sandbox
    from backend.core.excel.batch import Unverified
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from backend.workflows import workbook as workflow

    doc, data, op = order
    db = SimpleNamespace(
        read=AsyncMock(return_value=data), publish=AsyncMock(),
        versions={op.version_id: object()},
    )
    # Isolate the Calc failure after the independent citation gate.
    monkeypatch.setattr(workflow, "verify", AsyncMock())
    command = sandbox.command

    def broken(name):
        args = command(name)
        args.insert(-3, "UNO_PYTHON=/bin/false")
        return args

    monkeypatch.setattr(sandbox, "command", broken)
    with pytest.raises(Unverified):
        asyncio.run(workflow.publish_workbook(
            db, None, None, [], SimpleNamespace(document=doc), None,
            workflow.freeze_inputs([op]), approved=op,
        ))
    db.publish.assert_not_awaited()
    assert list(db.versions) == [op.version_id]
    assert doc.head_version_id == op.version_id
