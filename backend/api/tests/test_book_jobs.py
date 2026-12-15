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
