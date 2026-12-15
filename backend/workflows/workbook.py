"""One explicit approval = one cell. Never restore executable agent state."""

from backend.core.agent.workbook import InvalidInput
from packages.contracts.api import WorkbookInput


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


def restore_input(plan, approved):
    if plan.get("kind") != "xlsx-v1" or len(plan.get("pending", [])) != 1:
        raise InvalidInput("Invalid workbook checkpoint")
    op = WorkbookInput.model_validate(plan["pending"][0])
    if op != approved:
        raise InvalidInput("Input outside approved scope")
    return op
