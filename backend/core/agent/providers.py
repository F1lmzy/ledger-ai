import asyncio
import os
from copy import deepcopy

import httpx
from dotenv import load_dotenv

from backend.provider_defaults import DEFAULTS

from .llm_providers import (
    PROVIDERS,
    complete_with_provider,
    env_api_key_for,
    get_runtime_config,
    infer_provider_from_model,
    make_opencode_session_id,
)

load_dotenv(override=False)


class ReplayProvider:
    """One fixture per turn, in OpenAI assistant message or completion format."""

    def __init__(self, responses):
        self.responses = iter(deepcopy(list(responses)))
        self.calls = []

    async def complete_with_tools(self, *, messages, tools, temperature=0.0):
        self.calls.append(deepcopy(messages))
        response = next(self.responses, None)
        if response is None:
            raise RuntimeError("Replay exhausted before end of section")
        return response


class LiteLLMProvider:
    def __init__(self, model=None, *, provider=None, api_key=None, api_base=None, org="default"):
        load_dotenv(override=False)
        runtime = get_runtime_config(org)
        self.provider = provider or (runtime.provider if runtime else None)
        self.api_key = api_key or (runtime.api_key if runtime else None)
        self.api_base = api_base or (runtime.api_base if runtime else None)
        self.session_id = make_opencode_session_id()
        self.deepseek_key = os.getenv("DEEPSEEK_API_KEY")
        self.nim_key = os.getenv("NVIDIA_NIM_API_KEY")

        resolved_model = model or (runtime.model if runtime else None) or os.getenv("LLM_MODEL")
        if not resolved_model:
            if self.provider and self.provider in PROVIDERS:
                resolved_model = PROVIDERS[self.provider].default_model
            elif os.getenv("OPENCODE_GO_API_KEY") or os.getenv("OPENCODE_API_KEY"):
                self.provider = "opencode_go"
                resolved_model = PROVIDERS["opencode_go"].default_model
            elif self.deepseek_key:
                self.provider = "deepseek"
                resolved_model = "deepseek/" + PROVIDERS[self.provider].default_model
            elif os.getenv("OPENAI_API_KEY"):
                self.provider = "openai"
                resolved_model = PROVIDERS["openai"].default_model
            elif os.getenv("ANTHROPIC_API_KEY"):
                self.provider = "anthropic"
                resolved_model = PROVIDERS["anthropic"].default_model
            elif os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
                self.provider = "gemini"
                resolved_model = PROVIDERS["gemini"].default_model
            elif self.nim_key:
                resolved_model = DEFAULTS.nim_model
                if not resolved_model.startswith(("nvidia_nim/", "moonshotai/")):
                    resolved_model = "nvidia_nim/" + resolved_model
            else:
                resolved_model = ""

        self.model = resolved_model
        if not self.provider and self.model and not (
            self.model.startswith("nvidia_nim/") or self.model.startswith("moonshotai/")
        ):
            inferred, _ = infer_provider_from_model(self.model)
            if inferred in PROVIDERS:
                self.provider = inferred
        if not self.model:
            raise KeyError(
                "Set LLM_MODEL or configure a provider API key (DeepSeek, OpenAI, Anthropic, Gemini, OpenCode Go)"
            )

    async def complete_with_tools(self, *, messages, tools, temperature=0.0):
        # Use our direct multi-provider wrapper (handles OpenCode Go, Anthropic, Gemini, OpenAI, DeepSeek)
        provider_id = getattr(self, "provider", None)
        explicit_key = getattr(self, "api_key", None)
        explicit_base = getattr(self, "api_base", None) or os.getenv("LLM_API_BASE") or ""
        model = self.model
        is_nim = model.startswith("nvidia_nim/") or model.startswith("moonshotai/")

        if not is_nim and (provider_id in PROVIDERS or explicit_key):
            inferred_provider, bare_model = infer_provider_from_model(model)
            target_provider = provider_id if provider_id in PROVIDERS else inferred_provider
            key = explicit_key or os.getenv("LLM_API_KEY") or env_api_key_for(target_provider)
            if not key:
                raise KeyError(f"Missing API key for provider '{target_provider}'")
            delay = 4.0
            timeout = float(os.getenv("LLM_TIMEOUT", "120"))
            for attempt in range(5):
                try:
                    return await complete_with_provider(
                        provider=target_provider,
                        model=bare_model,
                        api_key=key,
                        messages=messages,
                        tools=tools,
                        temperature=temperature,
                        max_tokens=6144 if tools else 4096,
                        api_base=explicit_base,
                        session_id=getattr(self, "session_id", None) or make_opencode_session_id(),
                        timeout=timeout,
                    )
                except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                    retryable = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code in (
                        429,
                        500,
                        502,
                        503,
                        504,
                    )
                    if attempt == 4 or not retryable:
                        raise
                    await asyncio.sleep(delay)
                    delay *= 2

        from litellm import acompletion
        from litellm.exceptions import (
            APIConnectionError,
            InternalServerError,
            RateLimitError,
            ServiceUnavailableError,
            Timeout,
        )

        api_base = explicit_base or None
        is_deepseek = model.startswith("deepseek/")

        if is_deepseek:
            api_key = os.getenv("LLM_API_KEY") or self.deepseek_key
        elif is_nim:
            api_key = os.getenv("LLM_API_KEY") or self.nim_key
        else:
            api_key = os.getenv("LLM_API_KEY") or self.deepseek_key or self.nim_key

        kwargs = {
            "messages": messages,
            "temperature": temperature,
            "api_key": api_key,
            "timeout": int(os.getenv("LLM_TIMEOUT", "120")),
        }
        if tools:
            kwargs["tools"] = tools
        if is_nim and self.nim_key and not api_base:
            bare = model.removeprefix("nvidia_nim/")
            kwargs["model"] = f"openai/{bare}"
            kwargs["api_base"] = DEFAULTS.nim_base
        else:
            kwargs["model"] = model
            if api_base:
                kwargs["api_base"] = api_base

        delay = 4.0
        for attempt in range(5):
            try:
                result = await acompletion(**kwargs)
                return result.model_dump()
            except (
                RateLimitError,
                ServiceUnavailableError,
                APIConnectionError,
                InternalServerError,
                Timeout,
            ):
                if attempt == 4:
                    raise
                await asyncio.sleep(delay)
                delay *= 2
