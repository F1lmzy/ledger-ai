import pytest

from backend.workflows.crosscheck import PNG_MAGIC, settings, verify_crop
from backend.workflows.gateway import Denied
from backend.workflows.policy import Policy
from backend.workflows.vision import LiveUnavailable

PNG = PNG_MAGIC + b"crop"


@pytest.mark.asyncio
async def test_crosscheck_match_and_mismatch(monkeypatch):
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "secret")
    policy = Policy(ocr="remote")
    calls = []

    async def authorize():
        return policy

    async def send(endpoint, key, body):
        calls.append((endpoint, body["model"]))
        assert key == "secret" and body["temperature"] == 0.0
        return {"usage": {"total_tokens": 90},
                "choices": [{"message": {"content": " $18,520 \n"}, "finish_reason": "stop"}]}

    res = await verify_crop(policy, PNG, "$18,250", authorize, send)
    assert res == dict(status="mismatch", text="$18,520", model="deepseek-flash", revision="v1", tokens=90)
    ok = await verify_crop(policy, PNG, "$18,520", authorize, send)
    assert ok["status"] == "match"
    assert calls == [("api.deepseek.com", "deepseek-flash")] * 2


@pytest.mark.asyncio
async def test_crosscheck_guards(monkeypatch):
    monkeypatch.delenv("DURABLE_OCR_CROSSCHECK_KEY", raising=False)
    policy = Policy(ocr="remote")

    async def authorize():
        return policy

    with pytest.raises(LiveUnavailable):
        await verify_crop(policy, PNG, "$1", authorize)

    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "secret")
    for mode in ("replay", "disabled"):
        with pytest.raises(Denied):
            await verify_crop(Policy(ocr=mode), PNG, "$1", authorize)

    async def changed():
        return Policy(ocr="replay")

    with pytest.raises(Denied):
        await verify_crop(policy, PNG, "$1", changed)

    with pytest.raises(LiveUnavailable):
        await verify_crop(policy, b"not-a-png", "$1", authorize)

    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_PATH", "/../bad")
    with pytest.raises(LiveUnavailable):
        settings("remote")
