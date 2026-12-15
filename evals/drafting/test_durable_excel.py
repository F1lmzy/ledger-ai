"""Run in the Linux API image with Calc and an isolated migrated PostgreSQL."""

import asyncio
import os
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4

import pytest

from backend.processing import workbook
from packages.contracts.api import WorkbookInput
from packages.contracts.domain import DocumentRecord

from .excel import CASE, TOTAL, build
from .test_excel import proposal

pytestmark = pytest.mark.skipif(
    os.getenv("EXCEL_REHEARSAL") != "1", reason="Requires disposable durable stack"
)


def test_isolated(tmp_path):
    build(tmp_path)
    data = (tmp_path / CASE.target).read_bytes()
    op = WorkbookInput(**proposal().model_dump(), version_id=uuid4())
    doc = DocumentRecord(
        id=op.document_id, matter_id=uuid4(), filename=CASE.target,
        role="target_xlsx", head_version_id=op.version_id,
        original_blob_sha256=sha256(data).hexdigest(), created_at=datetime.now(timezone.utc),
    )
    _, metadata = asyncio.run(workbook(doc, data, op))
    assert float(metadata["lineage"]["Order!C2"]["decimal"]) == float(TOTAL)
