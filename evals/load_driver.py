"""Origin-guarded synthetic multi-firm load driver with stop conditions."""

from __future__ import annotations

import asyncio
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

WORKLOAD_OPS = (
    "cached_read", "uncached_read", "upload", "drafting",
    "workbook_edit", "proposal", "pdf_download",
)


class OriginGuardError(ValueError):
    pass


def _origin(url: str) -> str:
    p = urlsplit(url.strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        raise OriginGuardError("Invalid target URL")
    return f"{p.scheme}://{p.netloc}".lower()


def validate_target(
    target_url: str,
    confirm_url: str,
    *,
    serving_url: str | None = None,
    serving_env: Path | str | None = None,
    duration_s: float = 10.0,
    concurrency: int = 2,
    allow_live_inference: bool = False,
    inference_budget_micros: int = 0,
) -> str:
    target = _origin(target_url)
    if target != _origin(confirm_url):
        raise OriginGuardError("Target origin does not match CONFIRM_CANDIDATE_URL")
    forbidden: set[str] = set()
    if serving_url:
        forbidden.add(_origin(serving_url))
    if serving_env and Path(serving_env).is_file():
        pub = dotenv_values(serving_env, interpolate=False).get("PUBLIC_URL")
        if pub:
            forbidden.add(_origin(pub))
    host = urlsplit(target).hostname or ""
    if target in forbidden or "ledger-ai-staging" in host:
        raise OriginGuardError("Refusing to send synthetic load to serving origin")
    if not (0 < duration_s <= 300):
        raise OriginGuardError("Duration must be bounded to (0, 300] seconds")
    if not (1 <= concurrency <= 32):
        raise OriginGuardError("Concurrency must be bounded to [1, 32]")
    if allow_live_inference and not (0 < inference_budget_micros <= 500_000):
        raise OriginGuardError("Live inference requires an explicit micro-USD budget <= 500000")
    if not allow_live_inference and inference_budget_micros != 0:
        raise OriginGuardError("Inference budget set without opt-in allow_live_inference")
    return target


def percentiles(samples: list[float]) -> dict[str, object]:
    n = len(samples)
    if n == 0:
        return {"n": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None, "provisional": True}
    ordered = sorted(samples)
    def pct(p: float) -> float:
        idx = min(n - 1, max(0, math.ceil(p * n) - 1))
        return round(ordered[idx], 2)
    return {
        "n": n, "p50_ms": pct(0.50), "p95_ms": pct(0.95), "p99_ms": pct(0.99),
        "provisional": n < 100, "p95_provisional": n < 30, "p99_provisional": n < 100,
    }


@dataclass
class LoadConfig:
    target_url: str
    confirm_url: str
    duration_s: float = 5.0
    concurrency: int = 2
    max_error_rate: float = 0.05
    max_p99_ms: float = 5000.0
    allow_live_inference: bool = False
    inference_budget_micros: int = 0
    serving_url: str | None = None
    serving_env: Path | str | None = None
    firms: tuple[str, str] = ("Alder", "Birch")
    ops: tuple[str, ...] = WORKLOAD_OPS
    max_iterations: int | None = None


async def run_load(cfg: LoadConfig, executor) -> dict[str, object]:
    """Run bounded two-firm synthetic workload through async executor(firm, op) -> (status, extra)."""
    origin = validate_target(
        cfg.target_url, cfg.confirm_url,
        serving_url=cfg.serving_url, serving_env=cfg.serving_env,
        duration_s=cfg.duration_s, concurrency=cfg.concurrency,
        allow_live_inference=cfg.allow_live_inference,
        inference_budget_micros=cfg.inference_budget_micros,
    )
    started = time.monotonic()
    deadline = started + cfg.duration_s
    all_ms: list[float] = []
    by_firm: dict[str, list[float]] = defaultdict(list)
    by_op: dict[str, list[float]] = defaultdict(list)
    counts = {"total": 0, "ok": 0, "refusals": 0, "errors": 0, "inference_micros": 0}
    stopped_reason: str | None = None
    step_idx = 0
    lock = asyncio.Lock()

    async def worker(wid: int) -> None:
        nonlocal stopped_reason, step_idx
        while time.monotonic() < deadline and stopped_reason is None:
            async with lock:
                if cfg.max_iterations is not None and step_idx >= cfg.max_iterations:
                    return
                idx = step_idx
                step_idx += 1
            firm = cfg.firms[idx % len(cfg.firms)]
            op = cfg.ops[(idx // len(cfg.firms) + wid) % len(cfg.ops)]
            t0 = time.monotonic()
            try:
                status, extra = await executor(firm, op)
            except Exception:
                status, extra = 500, {}
            ms = (time.monotonic() - t0) * 1000.0
            async with lock:
                all_ms.append(ms)
                by_firm[firm].append(ms)
                by_op[op].append(ms)
                counts["total"] += 1
                counts["inference_micros"] += int(extra.get("micros", 0))
                if status in (429, 503):
                    counts["refusals"] += 1
                elif status >= 500 or status < 200:
                    counts["errors"] += 1
                else:
                    counts["ok"] += 1
                if cfg.allow_live_inference and counts["inference_micros"] > cfg.inference_budget_micros:
                    stopped_reason = "inference_budget_exceeded"
                elif counts["total"] >= 10:
                    err_rate = counts["errors"] / counts["total"]
                    if err_rate > cfg.max_error_rate:
                        stopped_reason = f"error_rate:{err_rate:.3f}"
                    elif (percentiles(all_ms)["p99_ms"] or 0.0) > cfg.max_p99_ms:
                        stopped_reason = "p99_exceeded"

    await asyncio.gather(*(worker(i) for i in range(cfg.concurrency)))
    elapsed = max(0.001, time.monotonic() - started)
    return {
        "origin": origin,
        "duration_s": round(elapsed, 3),
        "concurrency": cfg.concurrency,
        "rps": round(counts["total"] / elapsed, 2),
        "stopped_reason": stopped_reason,
        "counts": counts,
        "overall": percentiles(all_ms),
        "by_firm": {k: percentiles(v) for k, v in sorted(by_firm.items())},
        "by_op": {k: percentiles(v) for k, v in sorted(by_op.items())},
    }
