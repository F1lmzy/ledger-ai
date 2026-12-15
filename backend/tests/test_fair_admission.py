"""Tests for fair per-tenant admission control and round-robin dispatch scheduling."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi import HTTPException

from backend import admission, telemetry as tel


@pytest.mark.asyncio
async def test_noisy_tenant_cannot_starve_second_firm():
    tel.metrics.reset()
    gate = admission.FairGate(total_limit=4, per_tenant_limit=2, wait_timeout=0.05)
    hold = asyncio.Event()
    entered = asyncio.Event()
    held = 0

    async def noisy_request():
        nonlocal held
        async with gate.acquire("Alder"):
            held += 1
            if held == 2:
                entered.set()
            await hold.wait()

    tasks = [asyncio.create_task(noisy_request()), asyncio.create_task(noisy_request())]
    await entered.wait()

    # Third concurrent request from noisy Alder is refused with 429 + Retry-After.
    with pytest.raises(HTTPException) as exc:
        async with gate.acquire("Alder"):
            pass
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "1"

    # Second firm Birch reads immediately without waiting for Alder.
    t0 = time.monotonic()
    async with gate.acquire("Birch"):
        birch_wait_ms = (time.monotonic() - t0) * 1000.0
    assert birch_wait_ms < 40.0

    hold.set()
    await asyncio.gather(*tasks)
    assert tel.metrics.counter("ledger_admission_refusals_total", reason="fair_queue") == 1.0
    # Verify tenant name never leaked into metrics.
    prom = tel.metrics.prometheus()
    assert "Alder" not in prom and "Birch" not in prom


def test_fair_dispatch_order_interleaves_noisy_burst_and_preserves_fifo():
    burst = [{"org": "Alder", "id": f"a{i}"} for i in range(6)] + [
        {"org": "Birch", "id": "b0"}, {"org": "Birch", "id": "b1"},
    ]
    ordered = admission.fair_order(burst)
    ids = [r["id"] for r in ordered]
    assert ids[:4] == ["a0", "b0", "a1", "b1"]
    assert ids[4:] == ["a2", "a3", "a4", "a5"]
