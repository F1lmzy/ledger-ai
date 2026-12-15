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


def test_release_evidence_excludes_secrets():
    from evals.proof import release

    env = {key: "pin" for key in
           "WORKER PROJECT BUCKET PUBLIC_URL WORKFLOW VERSION DIGEST MESSAGE".split()}
    assert release({**env, "DATABASE_URL": "secret", "LEAD_SESSION": "cookie"}) == env


def test_rollback_requires_current_evidence():
    from evals.revert import target
    from evals.proof import release

    env = {key: "pin" for key in
           "WORKER PROJECT BUCKET PUBLIC_URL WORKFLOW VERSION DIGEST MESSAGE DRAINED_PROJECT".split()}
    env.update(PREVIOUS_VERSION="a" * 32, PREVIOUS_DIGEST="sha256:" + "b" * 64)
    proof = dict(release=release(env), workflow_complete=True)
    assert target(env, proof)["DIGEST"] == env["PREVIOUS_DIGEST"]
    for key in ("VERSION", "PROJECT", "WORKER", "DRAINED_PROJECT"):
        with pytest.raises(ValueError):
            target({**env, key: "changed"}, proof)


def test_pool_identity():
    from evals.candidate import check_pool

    result = dict(restricted=True, transaction=True, version=170012)
    check_pool(result)
    for change in (dict(restricted=False), dict(transaction=False), dict(version=160000)):
        with pytest.raises(ValueError):
            check_pool({**result, **change})


def test_mutable():
    cfg, env = fixture()
    env["ENGINE_IMAGE"] = "engine:latest"
    with pytest.raises(ValueError):
        pin(cfg, env)


if __name__ == "__main__":
    wrangler(*fixture(), "fixture", dry=True)
