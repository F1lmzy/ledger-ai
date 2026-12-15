"""Bounded per-organization admission control and fair round-robin dispatch ordering."""

from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import HTTPException, Request

from backend import access, telemetry as tel


class FairGate:
    """Bounds global and per-org concurrency across loops so one noisy firm cannot starve another."""

    def __init__(self, total_limit: int, per_tenant_limit: int, wait_timeout: float = 0.25) -> None:
        self.total_limit = max(1, total_limit)
        self.per_tenant_limit = max(1, min(per_tenant_limit, self.total_limit))
        self.wait_timeout = wait_timeout
        self._lock = Lock()
        self._active = 0
        self._by_tenant: dict[str, int] = defaultdict(int)

    def _try_acquire(self, tenant: str) -> str | None:
        with self._lock:
            if self._by_tenant[tenant] >= self.per_tenant_limit:
                return "fair_queue"
            if self._active >= self.total_limit:
                return "pool_timeout"
            self._by_tenant[tenant] += 1
            self._active += 1
            return None

    def _release(self, tenant: str) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)
            if self._by_tenant[tenant] <= 1:
                self._by_tenant.pop(tenant, None)
            else:
                self._by_tenant[tenant] -= 1

    @asynccontextmanager
    async def acquire(self, tenant: str):
        started = time.monotonic()
        deadline = started + self.wait_timeout
        blocked = self._try_acquire(tenant)
        while blocked is not None:
            if time.monotonic() >= deadline:
                wait_ms = (time.monotonic() - started) * 1000.0
                tel.metrics.inc("ledger_admission_refusals_total", reason=blocked)
                tel.metrics.observe("ledger_admission_wait_ms", wait_ms, outcome="saturation")
                tel.emit("admission.gate", "saturation", duration_ms=wait_ms, reason=blocked)
                code = 429 if blocked == "fair_queue" else 503
                msg = "Organization concurrency limit reached" if code == 429 else "Service concurrency limit reached"
                raise HTTPException(code, msg, headers={"Retry-After": "1"}) from None
            await asyncio.sleep(0.01)
            blocked = self._try_acquire(tenant)
        tel.metrics.observe("ledger_admission_wait_ms", (time.monotonic() - started) * 1000.0, outcome="ok")
        try:
            yield
        finally:
            self._release(tenant)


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
