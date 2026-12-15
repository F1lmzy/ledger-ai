"""Tests for Cloudflare Container HTTP processor runner: env scrubbing, limits, timeout, round-trip."""

from __future__ import annotations

import json
import sys

import pytest
from fastapi.testclient import TestClient

from backend import processor_http as ph


def test_live_method_guard_and_oversized_rejection(monkeypatch):
    client = TestClient(ph.app)
    assert client.get("/_live").json() == {"ok": True}
    assert client.get("/process").status_code == 405

    monkeypatch.setattr(ph, "MAX_REQUEST", 16)
    assert client.post("/process", content=b"x" * 17).status_code == 413


@pytest.mark.asyncio
async def test_child_env_is_scrubbed_of_all_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    monkeypatch.setenv("PROCESSOR_TOKEN", "secret-token-value")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret-r2")
    monkeypatch.setenv("PROCESSOR_CANARY", "synthetic")

    out = await ph.run_child(
        b"",
        cmd=[sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"],
    )
    seen = json.loads(out)
    assert seen["LEDGER_ENV"] == "processor"
    assert seen["PROCESSOR_RUNTIME"] == "cloudflare"
    for secret in ("DATABASE_URL", "PROCESSOR_TOKEN", "R2_SECRET_ACCESS_KEY", "PROCESSOR_CANARY"):
        assert secret not in seen


@pytest.mark.asyncio
async def test_timeout_kills_child_and_returns_504(monkeypatch):
    with pytest.raises(TimeoutError):
        await ph.run_child(
            b"",
            timeout=0.05,
            cmd=[sys.executable, "-c", "import time; time.sleep(5)"],
        )

    async def slow(_payload):
        raise TimeoutError()

    monkeypatch.setattr(ph, "run_child", slow)
    client = TestClient(ph.app)
    assert client.post("/process", content=b"abc").status_code == 504


def test_process_endpoint_returns_framed_child_output(monkeypatch):
    async def ok(payload):
        return b"framed:" + payload

    monkeypatch.setattr(ph, "run_child", ok)
    client = TestClient(ph.app)
    res = client.post("/process", content=b"job-bytes")
    assert res.status_code == 200
    assert res.content == b"framed:job-bytes"
