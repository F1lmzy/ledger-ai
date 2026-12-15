from decimal import Decimal
from shutil import which
from uuid import uuid4

import pytest

from backend.core.excel import ExcelEngine, Workbook, X
from backend.core.excel.batch import Unverified, stage, verify_package
from packages.contracts import CitationRef, ProposeExcelInputInput

from .excel import CASE, QUOTE, TOTAL, build


def proposal():
    return ProposeExcelInputInput(
        document_id=uuid4(), sheet="Order", cell_ref="B2",
        expected_old_value=10, new_value=12.5,
        citations=[CitationRef(span_id=uuid4(), verbatim_quote=QUOTE)],
    )


@pytest.mark.skipif(not which("soffice"), reason="Requires Calc")
def test_direct(tmp_path):
    build(tmp_path)
    data = (tmp_path / CASE.target).read_bytes()
    assert Workbook(data).value("Order", "C2") is None
    result, gate = ExcelEngine().patch_and_recalc(data, proposal())
    assert gate.allowed
    assert Workbook(result).value("Order", "C2") == Decimal(TOTAL)
    assert data == (tmp_path / CASE.sources[1]).read_bytes()


def test_staging(tmp_path, monkeypatch):
    build(tmp_path)
    data = (tmp_path / CASE.target).read_bytes()

    def calc(*args, **kwargs):
        return {"Order": {"C2": 37.5}}

    monkeypatch.setattr("backend.core.excel.run_office", calc)
    op = proposal()
    after, metadata = stage(ExcelEngine(), data, op)
    assert metadata["lineage"]["Order!C2"]["inputs"] == ["Order!A2", "Order!B2"]
    book = Workbook(after)
    assert book.read("Order", "B2").number_format == "$0.00"
    book.sheets["Order"].cells["C2"].find(X + "f").text = "37.5"
    with pytest.raises(Unverified):
        verify_package(data, book.save({"Order"}), op)

    def failed(*args, **kwargs):
        raise RuntimeError("Calc unavailable")

    monkeypatch.setattr("backend.core.excel.run_office", failed)
    with pytest.raises(Unverified):
        stage(ExcelEngine(), data, op)
    assert data == (tmp_path / CASE.target).read_bytes()
