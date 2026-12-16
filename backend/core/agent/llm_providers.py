"""Multi-provider LLM transport with dedicated OpenCode Go and Anthropic wrappers.

Normalizes all providers (DeepSeek, OpenAI, Anthropic, Google Gemini, OpenCode Go)
to the OpenAI Chat Completions wire format expected by the Ledger AI agent pipeline:
    {"choices": [{"message": {"role": "assistant", "content": ..., "tool_calls": [...]}}],
     "usage": {"prompt_tokens": ..., "completion_tokens": ..., "total_tokens": ...}}
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx

from backend.provider_defaults import DEFAULTS

ANTHROPIC_VERSION = "2023-06-01"
OPENCODE_GO_BASE_URL = f"https://{DEFAULTS.opencode_host}{DEFAULTS.opencode_path}/v1"

# Models on OpenCode Go that speak Anthropic's /v1/messages protocol instead of
# OpenAI's /v1/chat/completions protocol.
OPENCODE_GO_ANTHROPIC_PREFIXES = ("minimax-", "claude-", "qwen3.7-max")


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    default_model: str
    models: tuple[str, ...]
    env_vars: tuple[str, ...]
    api_base: str
    protocol: str  # "openai" | "anthropic" | "opencode_go"
    key_placeholder: str
    requires_wrapper: bool = False
    description: str = ""


PROVIDERS: dict[str, ProviderSpec] = {
    "deepseek": ProviderSpec(
        id="deepseek",
        label="DeepSeek",
        default_model=DEFAULTS.deepseek_model,
        models=("deepseek-chat", "deepseek-reasoner"),
        env_vars=("DEEPSEEK_API_KEY", "ADVISORY_REMOTE_KEY"),
        api_base=f"https://{DEFAULTS.deepseek_host}",
        protocol="openai",
        key_placeholder="sk-...",
        description="Standard DeepSeek API",
    ),
    "openai": ProviderSpec(
        id="openai",
        label="OpenAI",
        default_model="gpt-4o",
        models=("gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "o3-mini"),
        env_vars=("OPENAI_API_KEY",),
        api_base="https://api.openai.com/v1",
        protocol="openai",
        key_placeholder="sk-proj-...",
        description="Standard OpenAI Chat Completions API",
    ),
    "anthropic": ProviderSpec(
        id="anthropic",
        label="Anthropic",
        default_model="claude-sonnet-4-20250514",
        models=(
            "claude-sonnet-4-20250514",
            "claude-3-7-sonnet-latest",
            "claude-3-5-sonnet-latest",
            "claude-3-5-haiku-latest",
        ),
        env_vars=("ANTHROPIC_API_KEY",),
        api_base="https://api.anthropic.com/v1",
        protocol="anthropic",
        key_placeholder="sk-ant-...",
        description="Anthropic Messages API (translated to tool-calling format)",
    ),
    "gemini": ProviderSpec(
        id="gemini",
        label="Google Gemini",
        default_model="gemini-2.5-flash",
        models=("gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"),
        env_vars=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        api_base="https://generativelanguage.googleapis.com/v1beta/openai",
        protocol="openai",
        key_placeholder="AIza...",
        description="Google Gemini OpenAI-compatible API",
    ),
    "opencode_go": ProviderSpec(
        id="opencode_go",
        label="OpenCode Go",
        default_model=DEFAULTS.opencode_model,
        models=(
            "deepseek-v4.1-flash",
            "deepseek-v4.1-flash-fast",
            "deepseek-v4-pro",
            "glm-5",
            "glm-5.1",
            "kimi-k2.5",
            "minimax-m2.5",
            "minimax-m2.7",
            "mimo-v2-pro",
        ),
        env_vars=("OPENCODE_GO_API_KEY", "OPENCODE_API_KEY"),
        api_base=OPENCODE_GO_BASE_URL,
        protocol="opencode_go",
        key_placeholder="oc_sk_... or sk-...",
        requires_wrapper=True,
        description="OpenCode Go gateway wrapper (session headers + dual OpenAI/Anthropic routing)",
    ),
}


@dataclass(frozen=True)
class RuntimeLLMConfig:
    provider: str = "deepseek"
    model: str = DEFAULTS.deepseek_model
    api_key: str = ""
    api_base: str = ""

    def normalized(self) -> "RuntimeLLMConfig":
        provider = self.provider.strip().lower() if self.provider else "deepseek"
        if provider not in PROVIDERS:
            raise ValueError(f"Unsupported LLM provider: {provider}")
        spec = PROVIDERS[provider]
        model = self.model.strip() if self.model else spec.default_model
        return RuntimeLLMConfig(
            provider=provider,
            model=model,
            api_key=(self.api_key or "").strip(),
            api_base=(self.api_base or "").strip(),
        )


# Process-local config store used in non-durable mode and as a fallback in tests.
_runtime_configs: dict[str, RuntimeLLMConfig] = {}


def set_runtime_config(config: RuntimeLLMConfig, org: str = "default") -> RuntimeLLMConfig:
    norm = config.normalized()
    _runtime_configs[org] = norm
    return norm


def get_runtime_config(org: str = "default") -> RuntimeLLMConfig | None:
    return _runtime_configs.get(org) or _runtime_configs.get("default")


def clear_runtime_config(org: str | None = None) -> None:
    if org is None:
        _runtime_configs.clear()
    else:
        _runtime_configs.pop(org, None)


def mask_api_key(key: str) -> str:
    clean = (key or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "*" * len(clean)
    return f"{clean[:4]}…{clean[-4:]}"


def env_api_key_for(provider: str) -> str:
    spec = PROVIDERS.get(provider)
    if not spec:
        return ""
    for var in spec.env_vars:
        val = os.getenv(var, "").strip()
        if val:
            return val
    return ""


def infer_provider_from_model(model: str) -> tuple[str, str]:
    """Infer (provider_id, bare_model) from a possibly prefixed model string."""
    raw = (model or "").strip()
    if "/" in raw:
        prefix, rest = raw.split("/", 1)
        p = prefix.lower().replace("-", "_")
        if p in PROVIDERS:
            return p, rest
        if p in ("google", "vertex_ai"):
            return "gemini", rest
        if p == "opencode":
            return "opencode_go", rest
    low = raw.lower()
    if low.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-")):
        return "openai", raw
    if low.startswith("claude-"):
        return "anthropic", raw
    if low.startswith("gemini-"):
        return "gemini", raw
    if low.startswith(("glm-", "kimi-", "minimax-", "mimo-", "hy3-")):
        return "opencode_go", raw
    return "deepseek", raw or PROVIDERS["deepseek"].default_model


def is_opencode_go_anthropic_model(model: str) -> bool:
    """Return True when an OpenCode Go model requires the Anthropic /v1/messages endpoint."""
    bare = model.strip().lower()
    if "/" in bare:
        bare = bare.split("/", 1)[1]
    return bare.startswith(OPENCODE_GO_ANTHROPIC_PREFIXES)


def make_opencode_session_id(seed: str | None = None) -> str:
    """Create a stable `ses_<hex>` session ID required by OpenCode Go."""
    if seed:
        digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
        return f"ses_{digest}"
    return f"ses_{uuid4().hex[:24]}"


def openai_to_anthropic_payload(
    *,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
) -> dict[str, Any]:
    """Convert OpenAI chat completion request payload into Anthropic Messages API format."""
    system_parts: list[str] = []
    anth_messages: list[dict[str, Any]] = []

    def _append(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if anth_messages and anth_messages[-1]["role"] == role:
            anth_messages[-1]["content"].extend(blocks)
        else:
            anth_messages.append({"role": role, "content": blocks})

    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content")
        if role == "system":
            if isinstance(content, str) and content.strip():
                system_parts.append(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        system_parts.append(str(part.get("text", "")))
            continue

        if role == "tool":
            tool_use_id = msg.get("tool_call_id") or msg.get("name") or "tool_call"
            text = content if isinstance(content, str) else json.dumps(content or "")
            _append(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": str(tool_use_id),
                        "content": text,
                    }
                ],
            )
            continue

        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if isinstance(content, str) and content:
                blocks.append({"type": "text", "text": content})
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        blocks.append({"type": "text", "text": str(part.get("text", ""))})
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments", "{}")
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = {"raw": raw_args}
                elif isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    parsed_args = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(tc.get("id") or f"call_{uuid4().hex[:12]}"),
                        "name": str(fn.get("name") or ""),
                        "input": parsed_args,
                    }
                )
            _append("assistant", blocks or [{"type": "text", "text": ""}])
            continue

        # Standard user message
        blocks = []
        if isinstance(content, str):
            blocks.append({"type": "text", "text": content})
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    blocks.append({"type": "text", "text": str(part.get("text", ""))})
        else:
            blocks.append({"type": "text", "text": str(content or "")})
        _append("user", blocks)

    payload: dict[str, Any] = {
        "model": model,
        "messages": anth_messages or [{"role": "user", "content": [{"type": "text", "text": ""}]}],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)

    if tools:
        anth_tools = []
        for tool in tools:
            fn = tool.get("function") if tool.get("type") == "function" else tool
            if not isinstance(fn, dict) or not fn.get("name"):
                continue
            anth_tools.append(
                {
                    "name": fn["name"],
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                }
            )
        if anth_tools:
            payload["tools"] = anth_tools

    return payload


def anthropic_to_openai_response(data: dict[str, Any]) -> dict[str, Any]:
    """Convert Anthropic Messages API JSON response into OpenAI Chat Completions format."""
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for block in data.get("content") or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_parts.append(str(block.get("text", "")))
        elif btype == "tool_use":
            tool_calls.append(
                {
                    "id": str(block.get("id") or f"call_{uuid4().hex[:12]}"),
                    "type": "function",
                    "function": {
                        "name": str(block.get("name") or ""),
                        "arguments": json.dumps(block.get("input") or {}),
                    },
                }
            )

    message: dict[str, Any] = {
        "role": "assistant",
        "content": "\n".join(text_parts) if text_parts else ("" if not tool_calls else None),
    }
    if tool_calls:
        message["tool_calls"] = tool_calls

    usage = data.get("usage") or {}
    prompt_tokens = int(usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("output_tokens") or 0)
    total_tokens = prompt_tokens + completion_tokens or int(usage.get("total_tokens") or 0)

    return {
        "id": data.get("id", ""),
        "object": "chat.completion",
        "model": data.get("model", ""),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else (data.get("stop_reason") or "stop"),
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        },
    }


def build_provider_request(
    *,
    provider: str,
    model: str,
    api_key: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    api_base: str = "",
    session_id: str | None = None,
) -> tuple[str, dict[str, str], dict[str, Any], str]:
    """Build (url, headers, json_payload, wire_protocol) for a provider request.

    wire_protocol is either "openai" or "anthropic".
    """
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise ValueError(f"Unsupported LLM provider: {provider}")

    # Strip optional provider prefix from model ID (e.g. "openai/gpt-4o" -> "gpt-4o")
    bare_model = model.split("/", 1)[1] if "/" in model and model.split("/", 1)[0].lower().replace("-", "_") in (*PROVIDERS, "opencode", "google") else model

    base = (api_base or "").rstrip("/")

    if provider == "opencode_go":
        base = base or os.getenv("OPENCODE_GO_BASE_URL", OPENCODE_GO_BASE_URL).rstrip("/")
        sid = session_id or make_opencode_session_id()
        if is_opencode_go_anthropic_model(bare_model):
            url = f"{base}/messages"
            headers = {
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "Authorization": f"Bearer {api_key}",
                "anthropic-version": ANTHROPIC_VERSION,
                "x-opencode-session": sid,
            }
            payload = openai_to_anthropic_payload(
                model=bare_model,
                messages=messages,
                tools=tools,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return url, headers, payload, "anthropic"

        url = f"{base}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "x-opencode-session": sid,
        }
        payload: dict[str, Any] = {
            "model": bare_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
        return url, headers, payload, "openai"

    if spec.protocol == "anthropic":
        base = base or spec.api_base
        url = f"{base}/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }
        payload = openai_to_anthropic_payload(
            model=bare_model,
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return url, headers, payload, "anthropic"

    # Standard OpenAI-compatible providers (DeepSeek, OpenAI, Gemini)
    base = base or spec.api_base
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "model": bare_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
    return url, headers, payload, "openai"


async def complete_with_provider(
    *,
    provider: str,
    model: str,
    api_key: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    api_base: str = "",
    session_id: str | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Execute a single completion request against any supported provider and normalize the result."""
    url, headers, payload, wire = build_provider_request(
        provider=provider,
        model=model,
        api_key=api_key,
        messages=messages,
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
        api_base=api_base,
        session_id=session_id,
    )
    async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    if wire == "anthropic":
        return anthropic_to_openai_response(data)
    return data


async def fetch_opencode_go_models(api_key: str, api_base: str = "") -> list[str]:
    """Fetch live model IDs from OpenCode Go's /models endpoint, falling back to defaults."""
    base = (api_base or os.getenv("OPENCODE_GO_BASE_URL", OPENCODE_GO_BASE_URL)).rstrip("/")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "x-opencode-session": make_opencode_session_id("model-discovery"),
    }
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=8.0) as client:
            res = await client.get(f"{base}/models", headers=headers)
            res.raise_for_status()
            payload = res.json()
        items = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(items, list):
            ids = [str(m["id"]) for m in items if isinstance(m, dict) and m.get("id")]
            if ids:
                return ids
    except Exception:
        pass
    return list(PROVIDERS["opencode_go"].models)


def provider_catalog() -> list[dict[str, Any]]:
    """Return frontend-safe metadata for all supported LLM providers."""
    return [
        {
            "id": spec.id,
            "label": spec.label,
            "default_model": spec.default_model,
            "models": list(dict.fromkeys((spec.default_model, *spec.models))),
            "key_placeholder": spec.key_placeholder,
            "requires_wrapper": spec.requires_wrapper,
            "description": spec.description,
            "env_configured": bool(env_api_key_for(spec.id)),
        }
        for spec in PROVIDERS.values()
    ]
