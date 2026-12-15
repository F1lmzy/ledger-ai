"""Serializable authorization identity, never provider credentials."""

from dataclasses import dataclass

from fastapi import HTTPException

from backend.core.storage.ledger import one
from packages.contracts.api import StartRunRequest


@dataclass(frozen=True)
class Policy:
    org: str = ""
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


MODELS = {
    "offline": "advisory-v1",
    "disabled": "",
    "private": "local-advisor-v1",
    "remote": "deepseek-chat",
}


async def resolve(conn, org):
    row = await one(
        conn,
        """SELECT provider,ocr_provider,policy_revision FROM organizations
        WHERE org=%s FOR SHARE""",
        org,
    )
    if not row:
        raise HTTPException(403)
    mode = row["provider"]
    return Policy(
        org=org,
        revision=row["policy_revision"],
        text="replay" if mode == "offline" else mode,
        model=MODELS[mode],
        ocr=row["ocr_provider"].replace("offline", "replay"),
    )


def require_current(inputs, current):
    # Pre-policy snapshots can never authorize disclosure.
    if "policy" not in inputs:
        if current.text == current.ocr == "replay":
            return
    elif pinned(inputs) == current:
        return
    raise HTTPException(409, "Authorization changed. Start a new run.")
