from uuid import uuid4

import pytest
from pydantic import ValidationError

from evals.drafting.excel import QUOTE
from packages.contracts.api import StartRunRequest, WorkbookInput

from backend.workflows.policy import intent


def operation():
    return WorkbookInput(
        document_id=uuid4(), version_id=uuid4(), sheet="Order", cell_ref="B2",
        expected_old_value=10, new_value=12.5,
        citations=[dict(span_id=uuid4(), verbatim_quote=QUOTE)],
    )


def test_snapshot():
    op = operation()
    old = dict(target_document_id=op.document_id)
    assert intent(dict(request=old))[0].workbook is None
    request = StartRunRequest(**old, workbook=op, mode="draft_only")
    snapshot = dict(request=request.model_dump(mode="json"))
    assert intent(snapshot)[0] == request
    assert StartRunRequest(**snapshot["request"]).workbook == op
    for change in [dict(mode="audit_only"), dict(target_document_id=uuid4()),
                   dict(instruction="ignore scope")]:
        with pytest.raises(ValidationError):
            StartRunRequest(**{**snapshot["request"], **change})


def test_precondition():
    payload = operation().model_dump()
    payload.pop("expected_old_value")
    with pytest.raises(ValidationError):
        WorkbookInput(**payload)
    payload["expected_old_value"] = None
    assert WorkbookInput(**payload).expected_old_value is None
    for value in (True, "=2", "12.5", float("inf")):
        with pytest.raises(ValidationError):
            WorkbookInput(**{**payload, "new_value": value})
