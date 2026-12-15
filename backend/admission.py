"""Bounded per-organization admission control and fair round-robin dispatch ordering."""

from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request

from backend import access, telemetry as tel


class FairGate:
    """Bounds global and per-org concurrency so one noisy firm cannot starve another."""

    def __init__(self, total_limit: int, per_tenant_limit: int, wait_timeout: float = 0.25) -> None:
        self.total_limit = max(1, total_limit)
        self.per_tenant_limit = max(1, min(per_tenant_limit, self.total_limit))
        self.wait_timeout = wait_timeout
        self._total = asyncio.Semaphore(self.total_limit)
        self._tenants: dict[str, asyncio.Semaphore] = {}

    def _bucket(self, tenant: str) -> asyncio.Semaphore:
        sem = self._tenants.get(tenant)
        if sem is None:
            sem = asyncio.Semaphore(self.per_tenant_limit)
            self._tenants[tenant] = sem
        return sem

    @asynccontextmanager
    async def acquire(self, tenant: str):
        started = time.monotonic()
        bucket = self._bucket(tenant)
        try:
            await asyncio.wait_for(bucket.acquire(), self.wait_timeout)
        except TimeoutError:
            wait_ms = (time.monotonic() - started) * 1000.0
            tel.metrics.inc("ledger_admission_refusals_total", reason="fair_queue")
            tel.metrics.observe("ledger_admission_wait_ms", wait_ms, outcome="saturation")
            tel.emit("admission.gate", "saturation", duration_ms=wait_ms, reason="fair_queue")
            raise HTTPException(429, "Organization concurrency limit reached", headers={"Retry-After": "1"}) from None
        try:
            try:
                await asyncio.wait_for(self._total.acquire(), self.wait_timeout)
            except TimeoutError:
                wait_ms = (time.monotonic() - started) * 1000.0
                tel.metrics.inc("ledger_admission_refusals_total", reason="pool_timeout")
                tel.metrics.observe("ledger_admission_wait_ms", wait_ms, outcome="saturation")
                tel.emit("admission.gate", "saturation", duration_ms=wait_ms, reason="pool_timeout")
                raise HTTPException(503, "Service concurrency limit reached", headers={"Retry-After": "1"}) from None
            wait_ms = (time.monotonic() - started) * 1000.0
            tel.metrics.observe("ledger_admission_wait_ms", wait_ms, outcome="ok")
            try:
                yield
            finally:
                self._total.release()
        finally:
            bucket.release()


def fair_order(rows: list[dict], key: str = "org") -> list[dict]:
    """Round-robin interleave rows across organizations while preserving FIFO per org."""
    queues: dict[str, deque[dict]] = defaultdict(deque)
    order: list[str] = []
    for row in rows:
        org = str(row.get(key) or "")
        if org not in queues:
            order.append(org)
        queues[org].append(row)
    result: list[dict] = []
    while order:
        nxt: list[str] = []
        for org in order:
            result.append(queues[org].popleft())
            if queues[org]:
                nxt.append(org)
        order = nxt
    return result


_db_lim = int(os.getenv("DB_LIMIT", "12"))
tenant_gate = FairGate(
    total_limit=int(os.getenv("ADMISSION_LIMIT", str(_db_lim))),
    per_tenant_limit=int(os.getenv("TENANT_CONCURRENCY_LIMIT", str(max(2, _db_lim // 2)))),
)


async def admit(request: Request):
    route = request.scope.get("route")
    name = getattr(route, "name", "")
    if not getattr(route, "path", "").startswith("/api/") or name in ("events", "callback", "editor_source"):
        yield
        return
    who = access.identity.get()
    if who is None:
        yield
        return
    async with tenant_gate.acquire(who.org):
        yield
