"""Serializable authorization identity, never provider credentials."""

import os
from dataclasses import dataclass

from fastapi import HTTPException

from backend.core.storage.ledger import one
from backend.provider_defaults import DEFAULTS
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
    "remote": DEFAULTS.deepseek_model,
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
    model = MODELS[mode]
    if mode == "remote":
        env_model = os.getenv("LLM_MODEL", "").strip()
        if env_model:
            model = env_model
        elif os.getenv("OPENCODE_GO_API_KEY") or os.getenv("OPENCODE_API_KEY"):
            model = f"opencode_go/{DEFAULTS.opencode_model}"
        try:
            cfg = await one(
                conn,
                "SELECT provider,model FROM organization_llm_config WHERE org=%s",
                org,
            )
            if cfg and cfg.get("model"):
                llm_provider = cfg.get("provider") or "deepseek"
                llm_model = cfg["model"]
                model = (
                    llm_model
                    if llm_provider == "deepseek" and "/" not in llm_model
                    else f"{llm_provider}/{llm_model}"
                )
        except Exception:
            pass
    return Policy(
        org=org,
        revision=row["policy_revision"],
        text="replay" if mode == "offline" else mode,
        model=model,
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
