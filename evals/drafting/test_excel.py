from decimal import Decimal
from shutil import which
from uuid import uuid4

import pytest

from backend.core.excel import ExcelEngine, Workbook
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
