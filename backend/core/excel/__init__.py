"""Agent 4 implementation of packages.contracts.ExcelEngine."""

import subprocess
from zipfile import BadZipFile

from lxml.etree import XMLSyntaxError
from openpyxl.formula.tokenizer import TokenizerError

from packages.contracts import (
    GateDecision,
    ProposeExcelInputInput,
    WorkbookCellValue,
)
from packages.contracts import GateErrorCode as Code

from .office import run_office
from .oracle import DecimalMismatch, Oracle
from .workbook import Workbook, X, numeric, refs, set_value


class Rejected(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def check_links(book):
    formulas = (f for s in book.sheets.values() for f in s.formulas.values())
    if book.external or any("[" in f or "://" in f for f in formulas):
        raise Rejected(
            Code.FORMULA_CELL_PROTECTED,
            "External or structured references are not supported",
        )


def patch(book, proposal):
    name, ref = proposal.sheet, proposal.cell_ref
    if name not in book.sheets:
        raise Rejected(Code.ANCHOR_NOT_FOUND, "Unknown worksheet")
    sheet = book.sheets[name]
    if not sheet.editable(ref):
        raise Rejected(
            Code.FORMULA_CELL_PROTECTED, "Not an existing editable input cell"
        )
    old = book.value(name, ref)
    new = proposal.new_value
    if any(isinstance(v, str) and v.lstrip().startswith("=") for v in (old, new)):
        raise Rejected(Code.FORMULA_CELL_PROTECTED, "Formula-like input")
    expected = proposal.expected_old_value
    if isinstance(expected, (int, float)):
        expected = numeric(expected)
    if old != expected or isinstance(old, bool):
        raise Rejected(
            Code.ANCHOR_STALE_CONFLICT, "Input no longer matches expected value"
        )
    set_value(sheet.cells[ref], new)


def recalculate(book, changed):
    check_links(book)
    targets = {
        name: list(sheet.formulas)
        for name, sheet in book.sheets.items()
        if sheet.formulas
    }
    if not targets:
        return book.save(changed), {}
    # Reject unsupported expressions before allowing Calc to execute them.
    oracle = Oracle(book)
    oracle.evaluate()
    results = run_office(
        book.save(changed) if changed else book.data, "xlsx", formulas=targets
    )
    for name, cells in targets.items():
        for ref in cells:
            set_value(book.sheets[name].cells[ref], results[name][ref], cache=True)
    lineage = oracle.verify()
    # Only remove binary float noise when Excel's 15 significant digits
    # reproduce the exact independent result. Never round before verification.
    for (name, ref), expected in oracle.values.items():
        raw = results[name][ref]
        if isinstance(raw, float) and numeric(format(raw, ".15g")) == expected:
            set_value(book.sheets[name].cells[ref], expected, cache=True)
    return book.save(changed | targets.keys()), lineage


class ExcelEngine:
    def pre_ingest_recalc(self, xlsx_bytes: bytes) -> tuple[bytes, bool]:
        book = Workbook(xlsx_bytes)
        check_links(book)
        for sheet in book.sheets.values():
            for ref in sheet.formulas:
                cell = sheet.cells[ref]
                if (
                    book.full_calc
                    or not (cell.findtext(X + "v") or "").strip()
                    or cell.get("t") == "e"
                ):
                    return recalculate(book, set())[0], True
        Oracle(book).verify()
        return xlsx_bytes, False

    def lineage(self, xlsx_bytes: bytes) -> dict:
        return Oracle(Workbook(xlsx_bytes)).verify()

    def read_range(
        self, xlsx_bytes: bytes, *, sheet: str, cell_range: str
    ) -> list[WorkbookCellValue]:
        book = Workbook(xlsx_bytes)
        return [book.read(sheet, ref) for ref in refs(cell_range)]

    def patch_and_recalc(
        self, xlsx_bytes: bytes, proposal: ProposeExcelInputInput
    ) -> tuple[bytes, GateDecision]:
        try:
            book = Workbook(xlsx_bytes)
            patch(book, proposal)
            result, lineage = recalculate(book, {proposal.sheet})
            return result, GateDecision(
                allowed=True,
                message="Verified input patch",
                details={"lineage": lineage},
            )
        except Rejected as exc:
            code, message = exc.code, str(exc)
        except DecimalMismatch as exc:
            code, message = Code.DECIMAL_MISMATCH, str(exc)
        except (
            ArithmeticError,
            LookupError,
            ValueError,
            RuntimeError,
            TypeError,
            OSError,
            BadZipFile,
            XMLSyntaxError,
            TokenizerError,
            subprocess.TimeoutExpired,
        ) as exc:
            code, message = Code.FORMULA_EVAL_ERROR, str(exc)
        return xlsx_bytes, GateDecision(allowed=False, error_code=code, message=message)
