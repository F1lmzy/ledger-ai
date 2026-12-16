"""Single-attempt advisory transport. Never pass worker exceptions to orchestration."""

import os
from collections.abc import Awaitable, Callable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.core.agent.llm_providers import (
    PROVIDERS,
    complete_with_provider,
    env_api_key_for,
    get_runtime_config,
    infer_provider_from_model,
    make_opencode_session_id,
)
from backend.core.agent.providers import LiteLLMProvider, ReplayProvider

from backend.provider_defaults import DEFAULTS

from .policy import Policy

ENDPOINTS = {
    "private": f"https://{DEFAULTS.private_host}/v1/chat/completions",
    "remote": f"https://{DEFAULTS.deepseek_host}/chat/completions",
}
OUTPUT_LIMIT = 128
WORD_OUTPUT_LIMIT = 6144


class Denied(Exception):
    pass


async def word_turn(policy, authorize, provider, messages, tools):
    # Advisory consent never authorizes exporting matter text unless org/live policy permits.
    replay = policy.text == "replay" and isinstance(provider, ReplayProvider)
    benchmark = (
        policy.text == "benchmark" and not policy.org
        and isinstance(provider, LiteLLMProvider) and provider.model == policy.model
        and os.getenv("EVAL_MODE") == "live"
        and os.getenv("WORD_BENCHMARK_DISCLOSURE") == "authorized"
        and os.getenv("USE_DURABLE_WORKFLOWS", "0") == "0"
    )
    online = policy.text in ("remote", "private")
    if not (replay or benchmark or online) or await authorize() != policy:
        raise Denied
    if online and provider is None:
        response = await complete(policy, messages, tools=tools)
    else:
        response = await provider.complete_with_tools(messages=messages, tools=tools)
    return response["choices"][0]["message"] if "choices" in response else response


class Advice(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    answer: str = Field(min_length=1, max_length=1024, pattern=r"\S")
    tokens: int = Field(gt=0)


async def _resolve_remote_config(policy: Policy) -> tuple[str, str, str, str]:
    """Resolve (provider_id, model, api_key, api_base) for a remote policy."""
    provider_id, model = infer_provider_from_model(policy.model)
    api_key = ""
    api_base = ""

    if policy.org and os.getenv("DATABASE_URL"):
        try:
            from backend.core.storage.ledger import one
            from .runner import connect

            async with connect() as conn:
                cfg = await one(
                    conn,
                    "SELECT provider,model,api_key,api_base FROM organization_llm_config WHERE org=%s",
                    policy.org,
                )
            if cfg:
                if cfg.get("provider") in PROVIDERS:
                    provider_id = cfg["provider"]
                if cfg.get("model"):
                    model = cfg["model"]
                api_key = (cfg.get("api_key") or "").strip()
                api_base = (cfg.get("api_base") or "").strip()
        except Exception:
            pass

    if not api_key:
        runtime = get_runtime_config(policy.org or "default")
        if runtime:
            if runtime.provider in PROVIDERS:
                provider_id = runtime.provider
            if runtime.model:
                model = runtime.model
            api_key = runtime.api_key
            api_base = api_base or runtime.api_base

    if not api_key:
        api_key = env_api_key_for(provider_id)
    if not api_key and provider_id == "deepseek":
        api_key = os.getenv("ADVISORY_REMOTE_KEY") or os.getenv("DEEPSEEK_API_KEY") or ""
    if not api_key:
        raise KeyError(f"API key not configured for provider '{provider_id}'")

    return provider_id, model, api_key, api_base


async def complete(policy: Policy, messages: list[dict], tools: list[dict] | None = None) -> dict:
    if policy.text == "replay":
        answer = "Check the instruction against the source record before accepting changes."
        fixture = {
            "choices": [{"message": {"content": answer}}],
            "usage": {"total_tokens": 32},
        }
        return await ReplayProvider([fixture]).complete_with_tools(messages=messages, tools=tools or [])

    if policy.text == "remote":
        provider_id, model, api_key, api_base = await _resolve_remote_config(policy)
        session_seed = f"{policy.org}:{policy.revision}:{provider_id}:{model}"
        return await complete_with_provider(
            provider=provider_id,
            model=model,
            api_key=api_key,
            messages=messages,
            tools=tools,
            temperature=0,
            max_tokens=WORD_OUTPUT_LIMIT if tools else 4096,
            api_base=api_base,
            session_id=make_opencode_session_id(session_seed),
            timeout=90.0 if tools else 60.0,
        )

    # Private / internal inference endpoint
    key = os.environ["ADVISORY_" + policy.text.upper() + "_KEY"]
    payload = dict(
        model=policy.model,
        messages=messages,
        temperature=0,
        max_tokens=WORD_OUTPUT_LIMIT if tools else OUTPUT_LIMIT,
    )
    if tools:
        payload["tools"] = tools
    async with httpx.AsyncClient(trust_env=False, timeout=60 if tools else 15) as client:
        response = await client.post(
            ENDPOINTS[policy.text],
            headers={"Authorization": "Bearer " + key},
            json=payload,
        )
        response.raise_for_status()
        return response.json()


async def advise(
    policy: Policy,
    instruction: str,
    authorize: Callable[[], Awaitable[Policy]],
    send: Callable[[Policy, list[dict]], Awaitable[dict]] = complete,
) -> Advice:
    messages = [
        {"role": "system", "content": "Suggest one verification step. Do not assert facts."},
        {"role": "user", "content": instruction},
    ]
    if policy.text not in ("replay", *ENDPOINTS) or await authorize() != policy:
        raise Denied
    result = await send(policy, messages)
    return Advice(
        answer=result["choices"][0]["message"]["content"],
        tokens=result["usage"]["total_tokens"],
    )
