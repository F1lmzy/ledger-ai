"""One explicit approval = one cell. Never restore executable agent state."""

import asyncio

from backend import processing
from backend.core.agent.workbook import InvalidInput, enforce_scope, propose_from_model, verify
from packages.contracts.api import WorkbookInput
from packages.contracts.enums import EventType as Event


def freeze_inputs(candidates):
    unique = {}
    for op in candidates:
        key = (op.document_id, op.sheet, op.cell_ref)
        if unique.setdefault(key, op) != op:
            raise InvalidInput("Conflicting proposals")
    if len(unique) != 1:
        raise InvalidInput("Expected one approved input")
    op = next(iter(unique.values()))
    return dict(kind="xlsx-v1", pending=[op.model_dump(mode="json")])


def restore_input(plan, approved=None, scope=None):
    if plan.get("kind") != "xlsx-v1" or len(plan.get("pending", [])) != 1:
        raise InvalidInput("Invalid workbook checkpoint")
    op = WorkbookInput.model_validate(plan["pending"][0])
    if approved is not None and op != approved:
        raise InvalidInput("Input outside approved scope")
    if scope is not None:
        enforce_scope(scope, op)
    if approved is None and scope is None:
        raise InvalidInput("Missing workbook approval scope")
    return op


async def plan_model_workbook(db, run, agent, documents, target, ledger, scope, instruction, provider):
    data = await db.read(db.versions[target.document.head_version_id])
    op = await propose_from_model(
        provider, agent, documents, target, ledger, data, scope, instruction
    )
    db.emit(
        run,
        Event.EDIT_PROPOSED,
        {"tool": "propose_excel_input", "sheet": op.sheet, "cell_ref": op.cell_ref},
    )
    return freeze_inputs([op])


async def plan_workbook(db, run, agent, documents, target, ledger, op):
    data = await db.read(db.versions[target.document.head_version_id])
    await asyncio.to_thread(verify, agent, documents, target, ledger, data, op)
    db.emit(
        run,
        Event.EDIT_PROPOSED,
        {"tool": "propose_excel_input", "sheet": op.sheet, "cell_ref": op.cell_ref},
    )
    return freeze_inputs([op])


async def publish_workbook(
    db, run, agent, documents, target, ledger, plan, approved=None, scope=None
):
    op = restore_input(plan, approved=approved, scope=scope)
    before = await db.read(db.versions[target.document.head_version_id])
    await asyncio.to_thread(verify, agent, documents, target, ledger, before, op)
    after, metadata = await processing.workbook(target.document, before, op)
    metadata["citations"] = [agent.citation(ref) for ref in op.citations]
    metadata["evidence"] = agent.comment(op)
    result = await db.publish(run, before, after, metadata)
    if not result.allowed:
        raise InvalidInput(result.message)
    agent.ledger = db.ledgers[db.mid]
    agent.research.target = db.index[db.docs[run.target_document_id].head_version_id]
    agent.link_usage(op)
    run.progress_json.update(
        edits=1,
        open_comments=0,
        rejected=0,
        sheet=op.sheet,
        cell_ref=op.cell_ref,
        lineage=metadata["lineage"],
    )
    run.current_phase = "Requires counsel review"
    db.emit(
        run,
        Event.EDIT_COMMITTED,
        {
            "tool": "propose_excel_input",
            "sheet": op.sheet,
            "cell_ref": op.cell_ref,
            "version_id": result.details["version_id"],
        },
    )
