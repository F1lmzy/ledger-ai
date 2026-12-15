"""Read-only workbook inspection and verified Decimal preview for browser editing."""

from pydantic import TypeAdapter
import re
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException

from backend.core.agent import DraftingAgent
from backend.core.agent.workbook import InvalidInput, propose_from_model, verify
from backend.core.evidence import CitationGate
from backend.core.excel import Workbook, X, check_links, patch
from backend.core.excel.oracle import Oracle
from packages.contracts import api as a

from .state import require

NUMERIC_FORMAT = re.compile(r"[$€£]?(?:#,##)?0(?:\.0+)?")


def _cell_state(book, sheet_name, sheet, protected, ref):
    cell = book.read(sheet_name, ref)
    fmt = cell.number_format or "General"
    reason = ""
    if protected:
        reason = "Protected sheet"
    elif cell.formula:
        reason = "Formula cell"
    elif not sheet.editable(ref):
        reason = "Merged or protected range"
    elif isinstance(cell.value, bool) or (
        cell.value is not None and not isinstance(cell.value, Decimal)
    ):
        reason = "Non-numeric input"
    elif fmt != "General" and not NUMERIC_FORMAT.fullmatch(fmt):
        reason = "Unsupported number format"
    value = str(cell.value) if isinstance(cell.value, Decimal) else cell.value
    return dict(
        sheet=sheet_name,
        cell_ref=ref,
        value=value,
        formula=cell.formula,
        number_format=fmt,
        editable=not reason,
        reason=reason,
    )


def snapshot_cells(data):
    book = Workbook(data)
    cells = []
    for name, sheet in book.sheets.items():
        protected = sheet.root.find(X + "sheetProtection") is not None
        for ref in sheet.cells:
            cells.append(_cell_state(book, name, sheet, protected, ref))
    return cells


async def build_snapshot(db, doc, version, data):
    from backend.processing import request

    pinned = doc.model_copy(update={"head_version_id": version.id})
    raw, _ = await request("snapshot", pinned, data)
    cells = TypeAdapter(list[dict]).validate_json(raw)
    sources = []
    for item in db.current(doc.matter_id):
        if item.document.role != "source_pdf":
            continue
        for span in item.spans:
            sources.append(
                dict(
                    span_id=str(span.id),
                    document_id=str(item.document.id),
                    version_id=str(span.version_id),
                    filename=item.document.filename,
                    page=getattr(span.locator, "page", 1),
                    text=span.text.strip(),
                )
            )
    meta = version.metadata_json
    return dict(
        document_id=str(doc.id),
        version_id=str(version.id),
        version_num=version.version_num,
        cells=cells,
        sources=sources,
        input=meta.get("input"),
        lineage=meta.get("lineage", {}),
        citations=meta.get("citations", []),
    )


async def preview_input(db, target, data, op):
    documents = [
        item for item in db.current(target.document.matter_id)
        if not item.document.role.startswith("export_")
    ]
    ledger = db.ledgers[target.document.matter_id]
    agent = DraftingAgent(None, CitationGate(), None)
    await verify(agent, documents, target, ledger, data, op)
    from backend.processing import request

    raw, _ = await request("preview", target.document, data, op.model_dump_json().encode())
    preview = TypeAdapter(dict).validate_json(raw)
    if preview["sheet"] != op.sheet or preview["cell_ref"] != op.cell_ref:
        raise InvalidInput("Unexpected preview target")
    return preview


def calculate_preview(data, op):
    before = Workbook(data)
    after = Workbook(data)
    patch(after, op)
    check_links(after)
    oracle = Oracle(after)
    oracle.evaluate()
    dependents = []
    for (sheet_name, ref), computed in oracle.values.items():
        prev = before.value(sheet_name, ref)
        meta = after.read(sheet_name, ref)
        dependents.append(
            dict(
                sheet=sheet_name,
                cell_ref=ref,
                formula=meta.formula,
                old_value=str(prev) if isinstance(prev, Decimal) else prev,
                new_value=str(computed),
                number_format=meta.number_format or "General",
                verified=True,
            )
        )
    current = before.read(op.sheet, op.cell_ref)
    return dict(
        sheet=op.sheet,
        cell_ref=op.cell_ref,
        old_value=str(current.value) if isinstance(current.value, Decimal) else current.value,
        new_value=str(op.new_value),
        number_format=current.number_format or "General",
        dependents=dependents,
    )


async def preview_model_proposal(db, target, data, scope, instruction, provider):
    documents = [
        item for item in db.current(target.document.matter_id)
        if not item.document.role.startswith("export_")
    ]
    ledger = db.ledgers[target.document.matter_id]
    agent = DraftingAgent(None, CitationGate(), None)
    op = await propose_from_model(
        provider, agent, documents, target, ledger, data, scope, instruction
    )
    return dict(
        proposal=op.model_dump(mode="json"),
        preview=await preview_input(db, target, data, op),
    )


def workbook_routes(app, store):
    durable = bool(getattr(store.services.workflows, "persistent", False))

    async def load(did: UUID, v: str):
        db = await store.workspace(did=did)
        doc = require(db.docs, did)
        if not doc.role.endswith("_xlsx"):
            raise HTTPException(422, "Expected an Excel document")
        version = next(
            (
                x
                for x in db.versions.values()
                if x.document_id == did and v in (str(x.id), str(x.version_num))
            ),
            None,
        )
        if not version:
            raise HTTPException(404)
        if durable:
            db = await store.workspace(mid=doc.matter_id, heads=True, extra=(version.id,))
            doc = db.docs[did]
            version = db.versions[version.id]
        return db, doc, version

    @app.get("/api/documents/{did}/versions/{v}/workbook")
    async def workbook_view(did: UUID, v: str, sheet: str | None = None):
        if sheet is not None:
            # Show the exact indexed values used for citations, including recalculated
            # formula caches. A read-only preview needs neither Calc nor PDF options.
            try:
                vid = UUID(v)
            except ValueError:
                raise HTTPException(404) from None
            db = await store.workspace(did=did, extra=[vid])
            item = require(db.index, vid)
            if item.document.id != did or not item.document.role.endswith("_xlsx"):
                raise HTTPException(404)
            cells = []
            for span in item.spans:
                loc = span.locator
                if loc.kind == "xlsx" and loc.sheet == sheet:
                    cells.append(dict(
                        sheet=sheet, cell_ref=loc.cell_ref, value=span.text,
                        formula=loc.formula, number_format=loc.number_format,
                    ))
            return dict(document_id=did, version_id=vid, cells=cells)

        db, doc, version = await load(did, v)
        data = await db.read(version)
        return await build_snapshot(db, doc, version, data)

    @app.post("/api/documents/{did}/versions/{v}/workbook/preview")
    async def workbook_preview(did: UUID, v: str, body: a.WorkbookInput):
        db, doc, version = await load(did, v)
        if body.document_id != did or body.version_id != version.id:
            raise HTTPException(422, "Preview target mismatch")
        data = await db.read(version)
        try:
            return await preview_input(db, db.index[version.id], data, body)
        except (InvalidInput, ValueError, ArithmeticError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None
