"""Word layout without exporting XML nodes to the policy engine."""

from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from backend.core.financing.layout import Grid, locate_grid
from backend.core.ledger import IndexedDocument
from backend.processing import request
from packages.contracts.api import ClauseReviewItem

Clauses = TypeAdapter(list[ClauseReviewItem])


class Paragraph(BaseModel):
    section: str
    cell: dict[str, str | int] | None
    protected: list[list[int]]


Rows = TypeAdapter(list[Paragraph])
Table = TypeAdapter(Grid)


def inspect_layout(doc, data, action):
    from backend.core.agent.structure import structure

    clauses = Clauses.validate_json(Path("operation").read_bytes())
    item = IndexedDocument(doc, clauses=clauses)
    if action == "grid":
        grid = locate_grid(data, item)
        grid.table = None
        return Table.dump_json(grid)
    rows = Rows.validate_python(list(structure(data, item)))
    return Rows.dump_json(rows)


async def layout(data, target, action="layout"):
    result, _ = await request(action, target.document, data, Clauses.dump_json(target.clauses))
    if action == "grid":
        return Table.validate_json(result)
    rows = Rows.validate_json(result)
    if len(rows) != len(target.clauses):
        raise ValueError("Missing paragraphs")
    return Rows.dump_python(rows)
