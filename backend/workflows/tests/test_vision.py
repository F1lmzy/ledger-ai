import pytest

from backend.workflows.gateway import Denied
from backend.workflows.policy import Policy
from backend.workflows.vision import LiveUnavailable, infer


@pytest.mark.asyncio
async def test_vision(monkeypatch):
    for suffix in ("KEY", "REVISION", "MICROS_PER_TOKEN"):
        monkeypatch.setenv("DURABLE_OCR_PRIVATE_" + suffix, "1")
    current = policy = Policy(ocr="private")
    calls = []

    async def authorize():
        return current

    async def send(host, key, payload):
        calls.append(host)
        assert key == "1"
        assert payload["temperature"] == 0 and not payload["skip_special_tokens"]
        assert payload["messages"][0]["content"] == [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,YWJj"}},
            {"type": "text", "text": "<doclang>"},
        ]
        return {"choices": [{"message": {"content": "raw"}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 123}}

    async def unavailable(*args):
        raise ConnectionError("private details")

    assert await infer(policy, b"abc", authorize, send) == ("raw", 123)
    with pytest.raises(LiveUnavailable):
        await infer(policy, b"abc", authorize, unavailable)
    current = Policy()
    for requested in (policy, current):
        with pytest.raises(Denied):
            await infer(requested, b"abc", authorize, send)
    assert calls == ["inference.internal"]
