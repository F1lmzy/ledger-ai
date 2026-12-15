"""Tests for synthetic load driver origin guard, budget limits, stop conditions, and local smoke."""

from __future__ import annotations

from pathlib import Path

import pytest

from evals.load_driver import LoadConfig, OriginGuardError, WORKLOAD_OPS, run_load, validate_target


def test_rejects_serving_origin_and_mismatch(tmp_path: Path):
    serving = tmp_path / "serving.env"
    serving.write_text("PUBLIC_URL=https://app.example.legal\n")
    with pytest.raises(OriginGuardError, match="serving"):
        validate_target("https://app.example.legal", "https://app.example.legal", serving_env=serving)
    with pytest.raises(OriginGuardError, match="serving"):
        validate_target("https://ledger-ai-staging.workers.dev", "https://ledger-ai-staging.workers.dev")
    with pytest.raises(OriginGuardError, match="CONFIRM_CANDIDATE_URL"):
        validate_target("https://cand.example.legal", "https://other.example.legal")
    with pytest.raises(OriginGuardError, match="budget"):
        validate_target("http://127.0.0.1:8000", "http://127.0.0.1:8000",
                        allow_live_inference=True, inference_budget_micros=0)
    assert validate_target("http://127.0.0.1:8000", "http://127.0.0.1:8000", serving_env=serving) == "http://127.0.0.1:8000"


@pytest.mark.asyncio
async def test_local_two_firm_smoke_covers_all_seven_ops():
    seen: list[tuple[str, str]] = []

    async def fake_exec(firm: str, op: str):
        seen.append((firm, op))
        return 200, {}

    cfg = LoadConfig(
        target_url="http://127.0.0.1:8000", confirm_url="http://127.0.0.1:8000",
        duration_s=5.0, concurrency=2, max_iterations=14,
    )
    report = await run_load(cfg, fake_exec)
    assert report["stopped_reason"] is None
    assert report["counts"]["ok"] == 14
    assert set(report["by_firm"]) == {"Alder", "Birch"}
    assert set(report["by_op"]) == set(WORKLOAD_OPS)
    assert report["overall"]["provisional"] is True  # n=14 < 100


@pytest.mark.asyncio
async def test_stop_condition_halts_on_error_burst():
    async def failing(_firm: str, _op: str):
        return 500, {}

    cfg = LoadConfig(
        target_url="http://127.0.0.1:8000", confirm_url="http://127.0.0.1:8000",
        duration_s=5.0, concurrency=1, max_error_rate=0.05, max_iterations=50,
    )
    report = await run_load(cfg, failing)
    assert report["stopped_reason"] and report["stopped_reason"].startswith("error_rate:")
    assert report["counts"]["total"] == 10
