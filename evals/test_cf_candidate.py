"""Tests for Cloudflare-native 6A candidate config, pinning, inventory, and isolation evidence."""

from __future__ import annotations

import os

import pytest

from evals.candidate import configure, separate
from evals.inventory import discover
from evals.release import pin
from evals.staging import isolation


def _candidate_env():
    dsn = "postgresql://role.{}@region.pooler.supabase.com:6543/postgres"
    base = dict(PUBLIC_URL="https://serving.example", ACCESS_AUD="old", DATABASE_URL=dsn.format("a" * 20))
    env = dict(
        WORKER="ledger-cand", WORKFLOW="ledger-cand-wf", BUCKET="ledger-cand-bkt",
        PROJECT="b" * 20, PUBLIC_URL="https://cand.example", CONFIRM_STAGING_URL="https://cand.example",
        ACCESS_AUD="new", DATABASE_URL=dsn.format("b" * 20),
        PROCESSOR_MODE="cloudflare", OBSERVABILITY_ENABLED="1",
    )
    return base, env


def test_cloudflare_processor_candidate_config_and_pinning():
    base, env = _candidate_env()
    cfg = configure(base, env)
    assert len(cfg["containers"]) == 3
    assert cfg["containers"][2]["class_name"] == "LedgerProcessorContainer"
    assert any(b["name"] == "PROCESSOR_CONTAINER" for b in cfg["durable_objects"]["bindings"])
    assert cfg["observability"] == {"enabled": True}

    account = "0" * 32
    img = f"registry.cloudflare.com/{account}/backend@sha256:" + "a" * 64
    pinned = pin(cfg, dict(CLOUDFLARE_ACCOUNT_ID=account, ENGINE_IMAGE=img, OFFICE_IMAGE=img))
    assert pinned["containers"][2]["image"] == img
    separate({"namespaces": dict(a=1, b=2, c=3)}, {"namespaces": dict(a=4, b=5, c=6, d=7)})


def test_ingestion_is_opt_in_and_scoped_to_candidate():
    base, env = _candidate_env()
    assert "queues" not in configure(base, env)
    env.update(ENGINE_LOCATION_HINT="weur", INGESTION_QUEUE="ledger-cand-ingestion")
    cfg = configure(base, env)
    assert cfg["vars"]["ENGINE_LOCATION_HINT"] == "weur"
    consumer, = cfg["queues"]["consumers"]
    assert consumer["max_batch_size"] == 1 and consumer["max_concurrency"] == 6
    assert consumer["queue"] == cfg["queues"]["producers"][0]["queue"]
    with pytest.raises(ValueError):
        configure(base, dict(env, INGESTION_QUEUE="serving-ingestion"))


@pytest.mark.skipif(os.getenv("TEST_INGESTION_DRY_RUN") != "1", reason="requires frontend build and Wrangler")
def test_ingestion_worker_dry_run():
    from evals.release import wrangler

    base, env = _candidate_env()
    account = "0" * 32
    image = f"registry.cloudflare.com/{account}/backend@sha256:" + "a" * 64
    env.update(
        CLOUDFLARE_ACCOUNT_ID=account, CLOUDFLARE_API_TOKEN="synthetic",
        ENGINE_IMAGE=image, OFFICE_IMAGE=image, ENGINE_LOCATION_HINT="weur",
        INGESTION_QUEUE="ledger-cand-ingestion",
    )
    wrangler(configure(base, env), env, "synthetic queue check", dry=True)


def test_inventory_accepts_cloudflare_processor_launcher():
    base, env = _candidate_env()
    cfg = configure(base, env)

    def get(path):
        if path.endswith("/deployments"):
            return {"deployments": [{"versions": [{"version_id": "v1", "percentage": 100}]}]}
        if path.endswith("/v1"):
            return {"annotations": {"workers/message": "ok"}, "resources": {"bindings": [
                {"type": "secret_text", "name": "PROCESSOR_TOKEN"},
                {"type": "durable_object_namespace", "name": "PROCESSOR_CONTAINER",
                 "class_name": "LedgerProcessorContainer", "namespace_id": "ns4"},
                {"type": "plain_text", "name": "EXPECTED_PROJECT", "text": env["PROJECT"]},
            ]}}
        return None

    report, _ = discover(get, cfg, env)
    assert report["launcher"] == "match"
    assert report["PROCESSOR_CONTAINER"] == "match"


def test_cloudflare_isolation_evidence_validation():
    row = dict(runtime="cloudflare", seccomp=True, uid=65534, memory=3 << 30, tmp=512 << 20,
               tasks=64, cpu=1.0, start=1.0, end=3.0)
    assert isolation(dict(isolation=[row, {**row, "start": 1.5, "end": 3.2}]))
    with pytest.raises(AssertionError):
        isolation(dict(isolation=[row, {**row, "uid": 0}]))
    with pytest.raises(AssertionError):
        isolation(dict(isolation=[row, {**row, "seccomp": False}]))
