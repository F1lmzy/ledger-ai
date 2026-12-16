"""Single-attempt advisory transport. Never pass worker exceptions to orchestration."""

import os
from collections.abc import Awaitable, Callable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.core.agent.providers import LiteLLMProvider, ReplayProvider

from .policy import Policy

ENDPOINTS = {
    "private": "https://inference.internal/v1/chat/completions",
    "remote": "https://api.deepseek.com/chat/completions",
}
OUTPUT_LIMIT = 128
WORD_OUTPUT_LIMIT = 1024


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


async def complete(policy: Policy, messages: list[dict], tools: list[dict] | None = None) -> dict:
    if policy.text == "replay":
        answer = "Check the instruction against the source record before accepting changes."
        fixture = {
            "choices": [{"message": {"content": answer}}],
            "usage": {"total_tokens": 32},
        }
        return await ReplayProvider([fixture]).complete_with_tools(messages=messages, tools=tools or [])

    # Benchmark LiteLLMProvider retries and accepts ambient routing overrides.
    # Use the same completion wire format with neither behavior here.
    if policy.text == "remote":
        key = os.getenv("ADVISORY_REMOTE_KEY") or os.getenv("DEEPSEEK_API_KEY")
        if not key:
            raise KeyError("ADVISORY_REMOTE_KEY")
    else:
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
