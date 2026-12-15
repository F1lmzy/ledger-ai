"""Page reservations survive request cancellation; publication stays atomic."""

import asyncio
import json
import os
import time
from hashlib import sha256

from backend import telemetry as tel
from backend.core.ingest.ocr import MODEL
from backend.core.storage.ledger import one
from backend.raster import DPI
from .budget import Exhausted, Limits, UnknownCost
from .runner import connect
from .vision import TOKENS, infer, settings

LIMIT = Limits(seconds=600, calls=16, tokens=16 * TOKENS, micros=2_000_000)
OCR_HTTP_LIMIT_MS = 55_000.0
_warm_hosts: set[str] = set()
_ocr_semaphores: dict[int, asyncio.Semaphore] = {}


def _ocr_slots() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _ocr_semaphores.get(loop_id)
    if sem is None:
        limit = max(1, min(16, int(os.getenv("OCR_CONCURRENCY", "6"))))
        sem = asyncio.Semaphore(limit)
        _ocr_semaphores[loop_id] = sem
    return sem


def identity(token, policy, digest, host, revision):
    parts = [str(token), policy.org, policy.revision, policy.ocr, digest,
             host, MODEL, revision, DPI, "render-v1", "doclang-v1"]
    return sha256(json.dumps(parts).encode()).hexdigest()


async def reserve(conn, token, key, rate):
    await conn.execute("SELECT token FROM upload_tickets WHERE token=%s FOR UPDATE", (token,))
    prior = await one(conn, "SELECT raw FROM ocr_calls WHERE token=%s AND request_id=%s",
                      token, key)
    if prior:
        if prior["raw"] is None:
            tel.metrics.inc("ledger_inference_unknown_cost_total", work_kind="ocr_page")
            raise UnknownCost
        return prior["raw"].decode(), 0
    totals = await one(
        conn,
        """SELECT count(*) attempts, coalesce(sum(reserved_micros),0) micros,
        coalesce(extract(epoch FROM clock_timestamp()-min(started)),0) elapsed
        FROM ocr_calls WHERE token=%s""", token,
    )
    cost = TOKENS * rate
    remaining = LIMIT.seconds - float(totals["elapsed"])
    if totals["attempts"] >= LIMIT.calls or totals["micros"] + cost > LIMIT.micros or remaining <= 0:
        tel.metrics.inc("ledger_inference_budget_exhausted_total", work_kind="ocr_page")
        raise Exhausted
    await conn.execute(
        """INSERT INTO ocr_calls(token,request_id,reserved_tokens,reserved_micros)
        VALUES (%s,%s,%s,%s)""", (token, key, TOKENS, cost),
    )
    tel.metrics.inc("ledger_inference_reserved_micros_total", cost, work_kind="ocr_page")
    tel.metrics.inc("ledger_inference_billable_attempts_total", work_kind="ocr_page")
    call_limit = max(10, min(250, int(os.getenv("DURABLE_OCR_CALL_TIMEOUT", "60"))))
    return None, min(call_limit, remaining)


async def transcribe(token, policy, digest, png, check, dispatch=infer):
    host, revision, _, rate = settings(policy.ocr)
    key = identity(token, policy, digest, host, revision)

    async def authorize():
        async with connect() as auth_conn:
            return await check(auth_conn)

    # Reserve billing in a short transaction; never hold a DB connection across remote OCR I/O.
    async with connect() as billing:
        cached, timeout = await reserve(billing, token, key, rate)

    if cached is not None:
        if await authorize() != policy:
            raise PermissionError
        tel.emit("ocr.page", "ok", work_kind="ocr_page", reason="duplicate")
        return cached

    warmth = "warm" if host in _warm_hosts else "cold"
    started = time.monotonic()
    try:
        async with _ocr_slots():
            async with asyncio.timeout(timeout):
                raw, usage = await dispatch(policy, png, authorize)
    except TimeoutError:
        elapsed_ms = (time.monotonic() - started) * 1000.0
        tel.metrics.observe("ledger_ocr_page_latency_ms", elapsed_ms, work_kind="ocr_page", warmth=warmth)
        tel.metrics.inc("ledger_ocr_over_http_limit_total", work_kind="ocr_page", warmth=warmth)
        tel.emit("ocr.page", "timeout", duration_ms=elapsed_ms, work_kind="ocr_page", warmth=warmth)
        raise
    elapsed_ms = (time.monotonic() - started) * 1000.0
    _warm_hosts.add(host)
    settled = usage * rate
    tel.metrics.observe("ledger_ocr_page_latency_ms", elapsed_ms, work_kind="ocr_page", warmth=warmth)
    tel.metrics.gauge("ledger_ocr_http_limit_ratio", round(elapsed_ms / OCR_HTTP_LIMIT_MS, 4), warmth=warmth)
    if elapsed_ms >= OCR_HTTP_LIMIT_MS:
        tel.metrics.inc("ledger_ocr_over_http_limit_total", work_kind="ocr_page", warmth=warmth)
    tel.metrics.inc("ledger_inference_tokens_total", usage, work_kind="ocr_page")
    tel.metrics.inc("ledger_inference_settled_micros_total", settled, work_kind="ocr_page")
    tel.emit("ocr.page", "ok", duration_ms=elapsed_ms, work_kind="ocr_page", warmth=warmth,
             fields={"tokens": usage, "settled_micros": settled, "over_http_limit": elapsed_ms >= OCR_HTTP_LIMIT_MS})
    async with connect() as conn:
        await conn.execute(
            """UPDATE ocr_calls SET raw=%s, usage_tokens=%s
            WHERE token=%s AND request_id=%s""", (raw.encode(), usage, token, key),
        )
    return raw
