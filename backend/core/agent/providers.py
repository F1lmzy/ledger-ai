import os
from copy import deepcopy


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
        self.model = model or os.environ["LLM_MODEL"]

    async def complete_with_tools(self, *, messages, tools, temperature=0.0):
        from litellm import acompletion

        result = await acompletion(
            model=self.model,
            messages=messages,
            tools=tools,
            temperature=temperature,
            api_key=os.getenv("LLM_API_KEY"),
            timeout=90,
        )
        return result.model_dump()
