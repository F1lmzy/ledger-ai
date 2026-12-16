"""Unit and API tests for multi-provider LLM support and the OpenCode Go wrapper."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import create_integrated_app
from backend.core.agent.llm_providers import (
    RuntimeLLMConfig,
    anthropic_to_openai_response,
    build_provider_request,
    clear_runtime_config,
    complete_with_provider,
    openai_to_anthropic_payload,
    set_runtime_config,
)
from backend.workflows.gateway import complete
from backend.workflows.policy import Policy


@pytest.fixture(autouse=True)
def _clean_runtime_config():
    clear_runtime_config()
    yield
    clear_runtime_config()


def test_build_requests_for_standard_providers():
    msgs = [{"role": "user", "content": "Hello"}]

    # DeepSeek
    url, headers, payload, wire = build_provider_request(
        provider="deepseek", model="deepseek-chat", api_key="ds-key", messages=msgs
    )
    assert url == "https://api.deepseek.com/chat/completions"
    assert headers["Authorization"] == "Bearer ds-key"
    assert payload["model"] == "deepseek-chat"
    assert wire == "openai"

    # OpenAI
    url, headers, payload, wire = build_provider_request(
        provider="openai", model="gpt-4o", api_key="oa-key", messages=msgs
    )
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer oa-key"
    assert payload["model"] == "gpt-4o"
    assert wire == "openai"

    # Gemini (OpenAI-compatible endpoint)
    url, headers, payload, wire = build_provider_request(
        provider="gemini", model="gemini-2.5-flash", api_key="gm-key", messages=msgs
    )
    assert url == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert headers["Authorization"] == "Bearer gm-key"
    assert payload["model"] == "gemini-2.5-flash"
    assert wire == "openai"

    # Anthropic (Messages API)
    url, headers, payload, wire = build_provider_request(
        provider="anthropic", model="claude-sonnet-4-20250514", api_key="ant-key", messages=msgs
    )
    assert url == "https://api.anthropic.com/v1/messages"
    assert headers["x-api-key"] == "ant-key"
    assert headers["anthropic-version"] == "2023-06-01"
    assert wire == "anthropic"


def test_opencode_go_wrapper_openai_and_anthropic_routing():
    msgs = [
        {"role": "system", "content": "Draft carefully."},
        {"role": "user", "content": "Fill jurisdiction."},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search_evidence",
                "description": "Search sources",
                "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
            },
        }
    ]

    # OpenAI-compatible model on OpenCode Go (glm-5)
    url, headers, payload, wire = build_provider_request(
        provider="opencode_go",
        model="glm-5",
        api_key="oc_sk_test123",
        messages=msgs,
        tools=tools,
        session_id="ses_fixed123",
    )
    assert url == "https://opencode.ai/zen/go/v1/chat/completions"
    assert headers["Authorization"] == "Bearer oc_sk_test123"
    assert headers["x-opencode-session"] == "ses_fixed123"
    assert wire == "openai"
    assert payload["model"] == "glm-5"
    assert payload["tools"] == tools

    # Anthropic-protocol model on OpenCode Go (minimax-m2.5)
    url, headers, payload, wire = build_provider_request(
        provider="opencode_go",
        model="minimax-m2.5",
        api_key="oc_sk_test123",
        messages=msgs,
        tools=tools,
        session_id="ses_fixed123",
    )
    assert url == "https://opencode.ai/zen/go/v1/messages"
    assert headers["x-api-key"] == "oc_sk_test123"
    assert headers["Authorization"] == "Bearer oc_sk_test123"
    assert headers["anthropic-version"] == "2023-06-01"
    assert headers["x-opencode-session"] == "ses_fixed123"
    assert wire == "anthropic"
    assert payload["system"] == "Draft carefully."
    assert payload["tools"][0]["name"] == "search_evidence"
    assert "input_schema" in payload["tools"][0]


def test_anthropic_tool_roundtrip_translation():
    messages = [
        {"role": "system", "content": "Be exact."},
        {"role": "user", "content": "Find amount."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "search_evidence", "arguments": json.dumps({"query": "$5M"})},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "Found $5,000,000"},
    ]
    req = openai_to_anthropic_payload(model="claude-sonnet-4-20250514", messages=messages)
    assert req["system"] == "Be exact."
    assert req["messages"][1]["role"] == "assistant"
    assert req["messages"][1]["content"][0]["type"] == "tool_use"
    assert req["messages"][1]["content"][0]["input"] == {"query": "$5M"}
    assert req["messages"][2]["role"] == "user"
    assert req["messages"][2]["content"][0]["type"] == "tool_result"

    normalized = anthropic_to_openai_response(
        {
            "id": "msg_1",
            "model": "minimax-m2.5",
            "content": [
                {"type": "text", "text": "Checking."},
                {"type": "tool_use", "id": "tu_1", "name": "flag_open_item", "input": {"reason": "missing"}},
            ],
            "usage": {"input_tokens": 120, "output_tokens": 45},
        }
    )
    msg = normalized["choices"][0]["message"]
    assert msg["content"] == "Checking."
    assert msg["tool_calls"][0]["function"]["name"] == "flag_open_item"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"reason": "missing"}
    assert normalized["usage"]["total_tokens"] == 165


@pytest.mark.asyncio
async def test_gateway_complete_uses_opencode_go_wrapper(monkeypatch):
    captured = {}

    class _FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "id": "msg_oc_1",
                "model": "minimax-m2.5",
                "content": [{"type": "text", "text": "Verify signature date."}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, headers, json):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return _FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    set_runtime_config(
        RuntimeLLMConfig(provider="opencode_go", model="minimax-m2.5", api_key="oc_sk_secret9999"),
        org="Alder",
    )

    policy = Policy(org="Alder", revision=3, text="remote", model="opencode_go/minimax-m2.5")
    res = await complete(policy, [{"role": "user", "content": "Check date"}])
    assert captured["url"] == "https://opencode.ai/zen/go/v1/messages"
    assert captured["headers"]["x-opencode-session"].startswith("ses_")
    assert captured["headers"]["x-api-key"] == "oc_sk_secret9999"
    assert res["choices"][0]["message"]["content"] == "Verify signature date."
    assert res["usage"]["total_tokens"] == 15


def test_llm_config_api_roundtrip(monkeypatch):
    monkeypatch.setenv("USE_DURABLE_WORKFLOWS", "0")
    monkeypatch.delenv("STORAGE_MODE", raising=False)
    monkeypatch.delenv("BLOB_ROOT", raising=False)
    monkeypatch.delenv("LEDGER_ENV", raising=False)

    app = create_integrated_app()
    with TestClient(app) as client:
        r0 = client.get("/api/llm/config")
        assert r0.status_code == 200
        body0 = r0.json()
        ids = [p["id"] for p in body0["providers"]]
        assert ids == ["deepseek", "openai", "anthropic", "gemini", "opencode_go"]

        # Save OpenCode Go config with API key; response must mask key and never echo plaintext.
        r1 = client.post(
            "/api/llm/config",
            json={
                "provider": "opencode_go",
                "model": "kimi-k2.5",
                "api_key": "oc_sk_1234567890abcd",
            },
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["provider"] == "opencode_go"
        assert body1["model"] == "kimi-k2.5"
        assert body1["has_api_key"] is True
        assert body1["key_source"] == "ui"
        assert "1234567890" not in json.dumps(body1)
        assert body1["key_hint"].endswith("abcd")

        # Updating model for the same provider without sending api_key preserves the saved key.
        r2 = client.post(
            "/api/llm/config",
            json={"provider": "opencode_go", "model": "glm-5"},
        )
        assert r2.status_code == 200
        assert r2.json()["model"] == "glm-5"
        assert r2.json()["key_source"] == "ui"

        # Clear saved key.
        r3 = client.post(
            "/api/llm/config",
            json={"provider": "opencode_go", "model": "glm-5", "clear_api_key": True},
        )
        assert r3.status_code == 200
        assert r3.json()["key_source"] != "ui"
