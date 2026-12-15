"""Materialize a bounded range index once, not an Office package per lookup."""

from decimal import Decimal

from pydantic import BaseModel

from backend.core.excel import ExcelEngine, Workbook, refs
from packages.contracts import WorkbookCellValue


class Ranges(BaseModel):
    sheets: dict[str, dict[str, WorkbookCellValue]]
    default_format: str | None

    def read(self, sheet, area):
        cells = self.sheets[sheet]
        result = []
        for ref in refs(area):
            cell = cells.get(ref)
            if not cell:
                cell = WorkbookCellValue(cell_ref=ref, number_format=self.default_format)
            elif cell.data_type == "n" and cell.value is not None:
                cell = cell.model_copy(update={"value": Decimal(cell.value)})
            result.append(cell)
        return result


def stage_ranges(data):
    staged, _ = ExcelEngine().pre_ingest_recalc(data)
    book = Workbook(staged)
    sheets = {
        name: {ref: book.read(name, ref) for ref in sheet.cells}
        for name, sheet in book.sheets.items()
    }
    return Ranges(sheets=sheets, default_format=book.formats[0]).model_dump_json().encode()


async def stage(doc, data):
    from backend.processing import request

    raw, _ = await request("stage", doc, data)
    return Ranges.model_validate_json(raw)
