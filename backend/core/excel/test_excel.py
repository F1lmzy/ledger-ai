import os
import shutil
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from backend.core import excel
from packages.contracts import (
    CitationRef,
    ExcelEngine,
    GateErrorCode,
    ProposeExcelInputInput,
)

_BASE = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
_CAP_PATH = next(_BASE.rglob("*.xlsx"), None)
CAP = _CAP_PATH.read_bytes() if _CAP_PATH else b""
engine = excel.ExcelEngine()
office = pytest.mark.skipif(
    not shutil.which("soffice"), reason="Requires LibreOffice + PyUNO"
)


def proposal(ref="B4", old=4000000, new=4000001):
    return ProposeExcelInputInput(
        document_id=uuid4(),
        sheet="Summary",
        cell_ref=ref,
        expected_old_value=old,
        new_value=new,
        citations=[CitationRef(span_id=uuid4(), verbatim_quote="source")],
    )


def sample(formula="=SUM(A1:C1)*0.00001"):
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Summary"
    sheet.append([2, None, "n/a", formula])
    sheet.merge_cells("A2:B2")
    sheet["A3"] = ArrayFormula("A3:B3", "=A1:C1")
    sheet["B3"] = 1
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def test_shared_string_patch_is_local():
    wb = Workbook()
    wb.active.title = "Summary"
    wb.active.append([0, 0])
    buf = BytesIO()
    wb.save(buf)
    shared = b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><r><t>Old</t></r></si></sst>'
    source = BytesIO()
    with ZipFile(buf) as src, ZipFile(source, "w") as dst:
        for path in src.namelist():
            part = src.read(path)
            if path == "xl/worksheets/sheet1.xml":
                part = part.replace(b't="n"', b't="s"')
            dst.writestr(path, part)
        dst.writestr("xl/sharedStrings.xml", shared)

    result, gate = engine.patch_and_recalc(
        source.getvalue(), proposal("A1", "Old", " New & <value> ")
    )
    assert gate.allowed
    cells = engine.read_range(result, sheet="Summary", cell_range="A1:B1")
    assert [c.value for c in cells] == [" New & <value> ", "Old"]
    with ZipFile(BytesIO(result)) as archive:
        assert archive.read("xl/sharedStrings.xml") == shared


def test_cross_sheet_cached_lineage():
    wb = Workbook()
    wb.active.title = "Unit price"
    wb.active["A1"] = 0.00001
    wb.create_sheet("Totals")["A1"] = "=ROUND(-'Unit price'!$A$1*100,4)"
    wb.calculation.fullCalcOnLoad = False
    buf = BytesIO()
    wb.save(buf)
    book = excel.Workbook(buf.getvalue())
    excel.set_value(book.sheets["Totals"].cells["A1"], -0.001, cache=True)
    data = book.save({"Totals"})
    assert engine.pre_ingest_recalc(data) == (data, False)
    assert engine.lineage(data)["Totals!A1"]["inputs"] == ["Unit price!A1"]


def test_input_guards():
    assert isinstance(engine, ExcelEngine)
    for ref in ["D4", "E15"]:
        data, decision = engine.patch_and_recalc(CAP, proposal(ref))
        assert (
            data == CAP and decision.error_code == GateErrorCode.FORMULA_CELL_PROTECTED
        )
    _, decision = engine.patch_and_recalc(CAP, proposal(old=123))
    assert decision.error_code == GateErrorCode.ANCHOR_STALE_CONFLICT
    for ref in ["B2", "B3", "A3"]:
        _, decision = engine.patch_and_recalc(sample(), proposal(ref, None))
        assert decision.error_code == GateErrorCode.FORMULA_CELL_PROTECTED
    _, decision = engine.patch_and_recalc(CAP, proposal(new=" =1"))
    assert not decision.allowed


def test_mismatch_rolls_back(monkeypatch):
    def wrong(data, extension, *, formulas):
        return {name: dict.fromkeys(cells, 0) for name, cells in formulas.items()}

    monkeypatch.setattr(excel, "run_office", wrong)
    result, gate = engine.patch_and_recalc(CAP, proposal())
    assert result == CAP and gate.error_code == GateErrorCode.DECIMAL_MISMATCH


@pytest.mark.parametrize(
    "formula",
    [
        "=1/0",
        "=A1/0",
        "=D1",
        '=HYPERLINK("https://example.org")',
        "='[other.xlsx]Sheet'!A1",
    ],
)
def test_reject_errors(formula):
    data = sample(formula)
    result, gate = engine.patch_and_recalc(data, proposal("A1", 2, 3))
    assert result == data and not gate.allowed


@office
def test_e17():
    out, changed = engine.pre_ingest_recalc(CAP)
    assert changed
    row = engine.read_range(out, sheet="Summary", cell_range="B15:G15")
    assert [c.value for c in row] == [9000000, 80000, 9080000, 1, None, 650000]
    assert row[2].formula == "=SUM(D4:D14)"
    assert engine.read_range(out, sheet="Summary", cell_range="G4")[0].value == "n/a"


@office
def test_e08_e10():
    out, gate = engine.patch_and_recalc(CAP, proposal())
    assert gate.allowed, gate
    lineage = gate.details["lineage"]
    assert lineage["Summary!D15"]["decimal"] == "9080001"
    assert lineage["Summary!D4"]["inputs"] == ["Summary!B4", "Summary!C4"]
    assert "Summary!D4" in lineage["Summary!D15"]["inputs"]
    original, patched = [load_workbook(BytesIO(data)).active for data in (CAP, out)]
    for row in original:
        for cell in row:
            after = patched[cell.coordinate]
            assert cell.number_format == after.number_format
            assert after.value == (4000001 if cell.coordinate == "B4" else cell.value)
    with ZipFile(BytesIO(CAP)) as before, ZipFile(BytesIO(out)) as after:
        for name in before.namelist():
            if name != "xl/worksheets/sheet1.xml":
                assert before.read(name) == after.read(name)


@office
def test_micro_decimal():
    wb = Workbook()
    wb.active.title = "Summary"
    wb.active.append([2, None, "n/a", "=SUM(A1:C1)*0.00001"])
    out = BytesIO()
    wb.save(out)
    data, gate = engine.patch_and_recalc(out.getvalue(), proposal("A1", 2, 3))
    assert gate.allowed, gate
    assert engine.read_range(data, sheet="Summary", cell_range="D1")[
        0
    ].value == Decimal("0.00003")
