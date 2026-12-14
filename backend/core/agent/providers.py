import asyncio
import os
from copy import deepcopy

from dotenv import load_dotenv

load_dotenv(override=False)

NVIDIA_NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_NIM_MODEL = "moonshotai/kimi-k3.1-pro"
DEFAULT_DEEPSEEK_MODEL = "deepseek/deepseek-chat"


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
    def __init__(self, model=None):
        load_dotenv(override=False)
        self.deepseek_key = os.getenv("DEEPSEEK_API_KEY")
        self.nim_key = os.getenv("NVIDIA_NIM_API_KEY")
        self.model = model or os.getenv("LLM_MODEL") or (
            DEFAULT_DEEPSEEK_MODEL
            if self.deepseek_key
            else (DEFAULT_NIM_MODEL if self.nim_key else "")
        )
        if not self.model:
            raise KeyError("Set LLM_MODEL (or DEEPSEEK_API_KEY / NVIDIA_NIM_API_KEY)")

    async def complete_with_tools(self, *, messages, tools, temperature=0.0):
        from litellm import acompletion
        from litellm.exceptions import (
            APIConnectionError,
            InternalServerError,
            RateLimitError,
            ServiceUnavailableError,
            Timeout,
        )

        api_base = os.getenv("LLM_API_BASE")
        model = self.model
        is_deepseek = model.startswith("deepseek/")
        is_nim = model.startswith("nvidia_nim/") or model.startswith("moonshotai/")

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
            kwargs["api_base"] = NVIDIA_NIM_BASE_URL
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
