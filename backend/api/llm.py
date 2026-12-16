"""API routes for selecting LLM provider, model, and API key from the frontend UI."""

from __future__ import annotations

import os
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.core.agent.llm_providers import (
    PROVIDERS,
    RuntimeLLMConfig,
    env_api_key_for,
    fetch_opencode_go_models,
    get_runtime_config,
    mask_api_key,
    provider_catalog,
    set_runtime_config,
)

ENSURE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS organization_llm_config (
    org text PRIMARY KEY REFERENCES organizations(org) ON DELETE CASCADE,
    provider text NOT NULL DEFAULT 'deepseek',
    model text NOT NULL DEFAULT 'deepseek-chat',
    api_key text NOT NULL DEFAULT '',
    api_base text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
)
"""


class SaveLLMConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["deepseek", "openai", "anthropic", "gemini", "opencode_go"]
    model: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, max_length=500)
    api_base: str | None = Field(default=None, max_length=500)
    clear_api_key: bool = False


class DiscoverModelsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["deepseek", "openai", "anthropic", "gemini", "opencode_go"]
    api_key: str | None = Field(default=None, max_length=500)
    api_base: str | None = Field(default=None, max_length=500)


def _format_response(provider: str, model: str, api_key: str, api_base: str, policy=None) -> dict:
    env_key = env_api_key_for(provider)
    effective_key = api_key or env_key
    source = "ui" if api_key else ("env" if env_key else "none")
    result = {
        "provider": provider,
        "model": model,
        "api_base": api_base,
        "has_api_key": bool(effective_key),
        "key_hint": mask_api_key(effective_key),
        "key_source": source,
        "providers": provider_catalog(),
    }
    if policy is not None:
        result["policy"] = policy
    return result


def llm_routes(app, store) -> None:
    durable = bool(getattr(store.services.workflows, "persistent", False))

    async def _load_config(org: str) -> tuple[str, str, str, str]:
        if durable:
            from backend.core.storage.ledger import one
            from backend.workflows.runner import connect

            async with connect() as conn:
                await conn.execute(ENSURE_TABLE_SQL)
                row = await one(
                    conn,
                    "SELECT provider,model,api_key,api_base FROM organization_llm_config WHERE org=%s",
                    org,
                )
            if row and row.get("provider") in PROVIDERS:
                return (
                    row["provider"],
                    row.get("model") or PROVIDERS[row["provider"]].default_model,
                    (row.get("api_key") or "").strip(),
                    (row.get("api_base") or "").strip(),
                )
        runtime = get_runtime_config(org)
        if runtime:
            return runtime.provider, runtime.model, runtime.api_key, runtime.api_base
        default_provider = "deepseek"
        if not env_api_key_for("deepseek"):
            for pid in ("opencode_go", "openai", "anthropic", "gemini"):
                if env_api_key_for(pid):
                    default_provider = pid
                    break
        return default_provider, PROVIDERS[default_provider].default_model, "", ""

    @app.get("/api/llm/config", name="llm_config_get")
    async def llm_config_get():
        org = "default"
        policy = None
        if durable:
            from backend.access import actor
            from backend.workflows.policy import resolve
            from backend.workflows.runner import connect

            org = actor().org
            async with connect() as conn:
                policy = await resolve(conn, org)
        provider, model, api_key, api_base = await _load_config(org)
        return _format_response(provider, model, api_key, api_base, policy=policy)

    @app.post("/api/llm/config", name="llm_config_set")
    async def llm_config_set(body: SaveLLMConfigRequest):
        org = "default"
        if durable:
            from backend.access import actor

            who = actor()
            if os.getenv("LEDGER_ENV") != "local" and not who.administrator:
                raise HTTPException(403, "Administrator access required to update model settings")
            org = who.org

        prev_provider, _prev_model, prev_key, prev_base = await _load_config(org)
        if body.clear_api_key:
            next_key = ""
        elif body.api_key is not None and body.api_key.strip():
            next_key = body.api_key.strip()
        elif body.provider == prev_provider:
            next_key = prev_key
        else:
            next_key = ""

        next_base = body.api_base.strip() if body.api_base is not None else (
            prev_base if body.provider == prev_provider else ""
        )
        norm = RuntimeLLMConfig(
            provider=body.provider,
            model=body.model,
            api_key=next_key,
            api_base=next_base,
        ).normalized()

        # Also update process-local runtime store for immediate non-durable / fallback access.
        set_runtime_config(norm, org=org)
        if org != "default":
            set_runtime_config(norm, org="default")

        policy = None
        if durable:
            from backend.access import audit
            from backend.workflows.policy import resolve
            from backend.workflows.runner import connect

            async with connect() as conn:
                await conn.execute(ENSURE_TABLE_SQL)
                await conn.execute(
                    """INSERT INTO organization_llm_config(org, provider, model, api_key, api_base, updated_at)
                    VALUES (%s, %s, %s, %s, %s, now())
                    ON CONFLICT (org) DO UPDATE
                    SET provider = EXCLUDED.provider,
                        model = EXCLUDED.model,
                        api_key = EXCLUDED.api_key,
                        api_base = EXCLUDED.api_base,
                        updated_at = now()""",
                    (org, norm.provider, norm.model, norm.api_key, norm.api_base),
                )
                # Ensure remote inference is enabled and policy_revision advances.
                await conn.execute(
                    """UPDATE organizations
                    SET provider = 'remote',
                        policy_revision = nextval('policy_revisions')
                    WHERE org = %s""",
                    (org,),
                )
                await audit(conn, "llm.config.updated", f"{norm.provider}/{norm.model}")
                policy = await resolve(conn, org)

        return _format_response(
            norm.provider, norm.model, norm.api_key, norm.api_base, policy=policy
        )

    @app.post("/api/llm/models", name="llm_models")
    async def llm_models(body: DiscoverModelsRequest):
        org = "default"
        if durable:
            from backend.access import actor

            org = actor().org
        spec = PROVIDERS[body.provider]
        if body.provider != "opencode_go":
            return {"provider": body.provider, "models": list(spec.models)}

        _prev_p, _prev_m, prev_key, prev_base = await _load_config(org)
        key = (
            (body.api_key or "").strip()
            or (prev_key if _prev_p == "opencode_go" else "")
            or env_api_key_for("opencode_go")
        )
        base = (body.api_base or "").strip() or (prev_base if _prev_p == "opencode_go" else "")
        if not key:
            return {"provider": body.provider, "models": list(spec.models)}
        models = await fetch_opencode_go_models(key, api_base=base)
        return {"provider": body.provider, "models": models}
