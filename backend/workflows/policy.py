"""Serializable authorization identity, never provider credentials."""

from dataclasses import dataclass

from packages.contracts.api import StartRunRequest


@dataclass(frozen=True)
class Policy:
    revision: int = 0
    text: str = "replay"
    ocr: str = "replay"
    model: str = "advisory-v1"
    planner: str = "draft-v1"


def pinned(inputs):
    return Policy(**inputs.get("policy", {}))


def intent(inputs):
    request = StartRunRequest(**inputs["request"])
    return request, pinned(inputs)
