import asyncio
import os
from uuid import uuid4

import pytest
import pytest_asyncio

from backend.workflows.budget import UnknownCost
from backend.workflows.journal import journal
from backend.workflows.policy import Policy
from backend.workflows.runner import connect

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Needs PostgreSQL")


@pytest_asyncio.fixture
async def run(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setenv("ADVISORY_PRIVATE_MICROS_PER_TOKEN", "1")
    rid = uuid4()
    async with connect() as conn:
        await conn.execute("INSERT INTO matters(id,name) VALUES (%s,'test')", (rid,))
        await conn.execute(
            "INSERT INTO workflow_runs(id,matter_id,workflow_id) VALUES (%s,%s,%s)",
            (rid, rid, str(rid)),
        )
        await conn.execute("INSERT INTO run_snapshots(run_id,inputs) VALUES (%s,'{}')", (rid,))
    return rid


async def check(conn):
    return Policy(text="private")


@pytest.mark.asyncio
async def test_concurrent_restart(run):
    sent = []

    async def send(*args):
        sent.append(args)
        await asyncio.sleep(0.05)
        return {"choices": [{"message": {"content": "Check"}}], "usage": {"total_tokens": 3}}

    args = run, await check(None), "Dates", check, send
    a, b = await asyncio.gather(journal(*args), journal(*args))
    assert a == b == await journal(*args)
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_word_section_restart(run):
    from backend.workflows.gateway import Denied
    from backend.workflows.journal import word_section

    calls = []
    current = Policy()

    async def guard(conn):
        return current

    async def research(authorize):
        assert await authorize() == Policy()
        calls.append(1)
        return {"accepted": len(calls)}

    async def section(name):
        return await word_section(run, Policy(), name, guard, research)

    assert await section("terms") == {"accepted": 1}
    assert await section("terms") == {"accepted": 1}
    assert await section("schedule") == {"accepted": 2}
    current = Policy(revision=2)
    with pytest.raises(Denied):
        await section("terms")
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_interrupted_charge(run):
    sent = []

    async def lost(*args):
        sent.append(args)
        raise TimeoutError

    for _ in range(2):
        with pytest.raises(UnknownCost):
            await journal(run, await check(None), "Dates", check, lost)
    assert len(sent) == 1
