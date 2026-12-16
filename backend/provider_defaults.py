"""Non-secret, operator-controlled inference defaults shared by API and workers."""

import os
import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Host = Annotated[str, Field(pattern=r"^[A-Za-z0-9.-]+$")]
Model = Annotated[str, Field(pattern=r"^[A-Za-z0-9._/:-]{1,128}$")]


class ProviderDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nim_model: Model
    nim_base: str = Field(pattern=r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[\w-]+)*$")
    deepseek_model: Model
    deepseek_host: Host
    opencode_model: Model
    opencode_host: Host
    opencode_path: str = Field(pattern=r"^(?:/[A-Za-z0-9_-]+)*$")
    private_host: Host
    runpod_host: Host
    runpod_revision: str
    runpod_micros_per_token: int = Field(gt=0)
    crosscheck_model: Model
    crosscheck_revision: str


def load_defaults():
    path = os.getenv("LEDGER_PROVIDERS_PATH") or Path(__file__).parent / "config/providers.toml"
    with Path(path).open("rb") as source:
        return ProviderDefaults.model_validate(tomllib.load(source))


DEFAULTS = load_defaults()
