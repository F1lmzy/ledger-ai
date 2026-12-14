"""Export frozen JSON Schema bundle for API DTOs and LLM tool definitions."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pydantic import BaseModel

from packages.contracts import api, domain, tools

OUTPUT_PATH = Path(__file__).resolve().parents[1] / "schemas" / "contracts.schema.json"


def build_schema_bundle() -> dict[str, Any]:
    api_models: dict[str, Any] = {}
    for name in sorted(dir(api)):
        obj = getattr(api, name)
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseModel)
            and obj is not BaseModel
            and obj.__module__ == api.__name__
        ):
            api_models[name] = obj.model_json_schema(by_alias=True)

    domain_models: dict[str, Any] = {}
    for name in sorted(dir(domain)):
        obj = getattr(domain, name)
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseModel)
            and obj is not BaseModel
            and obj.__module__ == domain.__name__
            and obj is not domain.ContractModel
        ):
            domain_models[name] = obj.model_json_schema(by_alias=True)

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "ledger-ai Frozen Hour-1 Contracts",
        "version": "0.1.0",
        "agent_tools": tools.export_openai_tool_schemas(include_mutations=True),
        "api_models": api_models,
        "domain_models": domain_models,
    }


def main() -> None:
    bundle = build_schema_bundle()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH} ({len(bundle['agent_tools'])} tools, {len(bundle['api_models'])} API models)")


if __name__ == "__main__":
    main()
