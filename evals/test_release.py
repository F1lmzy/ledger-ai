import json

import pytest

from evals.inventory import CONFIG
from evals.release import pin, wrangler


def fixture():
    account = "0" * 32
    image = f"registry.cloudflare.com/{account}/candidate@sha256:" + "a" * 64
    cfg = json.loads(CONFIG.read_text())
    cfg["name"] = "synthetic-test"
    return cfg, dict(CLOUDFLARE_ACCOUNT_ID=account, CLOUDFLARE_API_TOKEN="test",
                     ENGINE_IMAGE=image, OFFICE_IMAGE=image)


def test_mutable():
    cfg, env = fixture()
    env["ENGINE_IMAGE"] = "engine:latest"
    with pytest.raises(ValueError):
        pin(cfg, env)


if __name__ == "__main__":
    wrangler(*fixture(), "fixture", dry=True)
