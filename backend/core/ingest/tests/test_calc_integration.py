"""Runs in a merged checkout with Agent 4 and LibreOffice Calc installed."""

import asyncio
import os
from decimal import Decimal
from pathlib import Path
from shutil import which
from uuid import uuid4

import pytest

from backend.core.ingest import ingest_document


@pytest.mark.skipif(not which("soffice"), reason="LibreOffice UNO runtime unavailable")
def test_e17_live_calc():
    pytest.importorskip("backend.core.excel")
    room = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
    path = next(room.rglob("*Cap Table*.xlsx"), None)
    if not path:
        pytest.skip("Reference workbook absent")
    result = asyncio.run(
        ingest_document(path.read_bytes(), filename=path.name, version_id=uuid4())
    )
    assert result.inventory["recalculated"]
    cells = {
        s.locator.cell_ref: s for s in result.spans if s.locator.sheet == "Summary"
    }
    assert Decimal(cells["D15"].text) == Decimal(9_080_000)
    assert cells["D15"].locator.formula == "=SUM(D4:D14)"
    assert all(s.text not in ("", "NaN", "None") for s in result.spans)
