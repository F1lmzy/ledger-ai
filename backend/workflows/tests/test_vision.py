import pytest

from backend.workflows.gateway import Denied
from backend.workflows.policy import Policy
from backend.workflows.vision import LiveUnavailable, infer, settings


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


def test_remote_path(monkeypatch):
    for name, value in dict(
        DURABLE_OCR_REMOTE_HOST="api.runpod.ai",
        DURABLE_OCR_REMOTE_PATH="/v2/ep123/openai/",
        DURABLE_OCR_REMOTE_KEY="k",
        DURABLE_OCR_REMOTE_REVISION="rev-1",
        DURABLE_OCR_REMOTE_MICROS_PER_TOKEN="2",
    ).items():
        monkeypatch.setenv(name, value)
    assert settings("remote") == ("api.runpod.ai/v2/ep123/openai", "rev-1", "k", 2)
    for bad in ("v2/ep123", "/../x", "/a//b", "/a?x=1", "/a#b"):
        monkeypatch.setenv("DURABLE_OCR_REMOTE_PATH", bad)
        with pytest.raises(LiveUnavailable):
            settings("remote")


def test_runpod_fallback(monkeypatch):
    for key in (
        "DURABLE_OCR_REMOTE_HOST",
        "DURABLE_OCR_REMOTE_PATH",
        "DURABLE_OCR_REMOTE_KEY",
        "DURABLE_OCR_REMOTE_REVISION",
        "DURABLE_OCR_REMOTE_MICROS_PER_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RUNPOD_ENDPOINT_ID", "ep999xyz")
    monkeypatch.setenv("RUNPOD_API_KEY", "rpa_test_key")
    assert settings("remote") == (
        "api.runpod.ai/v2/ep999xyz/openai",
        "runpod-v1",
        "rpa_test_key",
        2,
    )
    monkeypatch.setenv("DURABLE_OCR_REMOTE_REVISION", "custom-rev")
    assert settings("remote")[1] == "custom-rev"
