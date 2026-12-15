import asyncio
import os
from uuid import uuid4

import pytest

from backend.workflows.policy import Policy
from backend.workflows.runner import connect
from backend.workflows.scan_journal import transcribe
from backend.workflows.budget import UnknownCost


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Needs PostgreSQL")
@pytest.mark.asyncio
async def test_restart(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    for suffix in ("KEY", "REVISION", "MICROS_PER_TOKEN"):
        monkeypatch.setenv("DURABLE_OCR_PRIVATE_" + suffix, "1")
    token = uuid4()
    async with connect() as conn:
        await conn.execute("INSERT INTO matters(id,name) VALUES (%s,'test')", (token,))
        await conn.execute(
            """INSERT INTO upload_tickets(token,matter_id,uri,expires,spec)
            VALUES (%s,%s,'test',now()+interval '1 hour','{}')""", (token, token),
        )
    calls = []

    async def check(conn):
        return Policy(ocr="private")

    async def dispatch(policy, png, authorize):
        calls.append(png)
        if png == b"lost":
            raise asyncio.CancelledError
        return "raw", 3

    def page(digest):
        return transcribe(token, Policy(ocr="private"), digest, digest.encode(), check, dispatch)

    assert await asyncio.gather(page("one"), page("one")) == ["raw", "raw"]
    with pytest.raises(asyncio.CancelledError):
        await page("lost")
    assert await page("one") == "raw"
    with pytest.raises(UnknownCost):
        await page("lost")
    monkeypatch.setenv("DURABLE_OCR_PRIVATE_REVISION", "2")
    assert await page("one") == "raw"
    assert calls == [b"one", b"lost", b"one"]
