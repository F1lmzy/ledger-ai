import os
from dataclasses import asdict
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.workflows.gateway import Denied, advise
from backend.workflows.runner import connect

from backend.workflows.policy import Policy, intent, pinned, require_current, resolve


def test_legacy_offline_identity():
    legacy = {"request": {"target_document_id": str(uuid4())}}
    assert pinned(legacy).text == "replay"
    request, policy = intent(legacy)
    current = dict(request=request.model_dump(mode="json"), policy=asdict(policy))
    assert intent(current) == intent(legacy)
    current["request"]["instruction"] = "Check dates"
    assert intent(current) != intent(legacy)


@pytest.mark.parametrize("key", ["revision", "text", "model", "planner", "ocr"])
def test_idempotency_includes_authorization(key):
    original = dict(request=dict(target_document_id=uuid4()), policy=asdict(Policy()))
    changed = dict(original, policy={**original["policy"], key: 2})
    assert intent(original) != intent(changed)


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Needs PostgreSQL")
async def test_firm_policy(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    a, b = uuid4().hex, uuid4().hex
    async with connect() as conn:
        with pytest.raises(HTTPException):
            await resolve(conn, a)
        await conn.execute("INSERT INTO organizations(org) VALUES (%s),(%s)", (a, b))
        await conn.execute("UPDATE organizations SET provider='remote' WHERE org=%s", (a,))
        allowed = await resolve(conn, a)
        assert allowed.text == "remote" and allowed.ocr == "replay"
        assert (await resolve(conn, b)).text == "replay"
        await conn.execute(
            "UPDATE organizations SET provider='offline',ocr_provider='private' WHERE org=%s",
            (a,),
        )
        revoked = await resolve(conn, a)
        assert revoked.revision > allowed.revision
        assert revoked.text == "replay" and revoked.ocr == "private"
        await conn.rollback()


def test_retry_never_upgrades_consent():
    old = Policy(org="A", text="remote", revision=2)
    inputs = {"policy": asdict(old)}
    require_current(inputs, old)
    require_current({}, Policy(org="A"))
    with pytest.raises(HTTPException):
        require_current({}, old)
    for changed in [Policy(org="B", text="remote", revision=2), Policy(org="A")]:
        with pytest.raises(HTTPException):
            require_current(inputs, changed)


@pytest.mark.asyncio
async def test_disclosure_gate():
    sent = []

    async def transport(policy, messages):
        sent.append(messages)
        return {"choices": [{"message": {"content": "Verify"}}], "usage": {"total_tokens": 3}}

    async def current():
        return Policy(org="A", text="private")

    for stale in [Policy(org="B", text="private"), Policy(org="A", text="remote")]:
        with pytest.raises(Denied):
            await advise(stale, "private", current, transport)
    assert sent == []
    answer = await advise(await current(), "private", current, transport)
    assert answer.tokens == 3 and len(sent) == 1

    async def offline():
        return Policy()

    assert await advise(Policy(), "test", offline) == await advise(Policy(), "test", offline)
