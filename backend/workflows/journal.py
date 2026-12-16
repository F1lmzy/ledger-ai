"""Hold a transaction lock through delivery, but commit charges independently."""

import asyncio
import hashlib
import json
import time
from dataclasses import asdict

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from backend import telemetry as tel
from backend.core.storage.ledger import one

from .budget import Exhausted, UnknownCost, price, reserve
from .gateway import Advice, Denied, advise, complete
from .runner import connect


async def word_section(rid, policy, task, check, process):
    """Journal Word slot drafting work. Never hold a workspace lock across external I/O."""
    if policy.text not in ("replay", "remote", "private"):
        raise Denied
    key = identity(rid, policy, "word-v1:" + task)
    if policy.text == "replay":
        async with connect() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
            if await check(conn) != policy:
                raise Denied
            row = await one(
                conn, "SELECT checkpoint,plan FROM run_snapshots WHERE run_id=%s FOR UPDATE", rid
            )
            if not row or row["checkpoint"]:
                raise Denied
            saved = (row["plan"] or {}).get("word_sections", {})
            if key in saved:
                tel.emit("inference.call", "ok", work_kind="word_replay", reason="duplicate")
                return saved[key]

            async def authorize():
                return await check(conn)

            started = time.monotonic()
            saved[key] = await process(authorize)
            await conn.execute(
                "UPDATE run_snapshots SET plan=%s WHERE run_id=%s",
                (Jsonb({"word_sections": saved}), rid),
            )
            tel.emit("inference.call", "ok", duration_ms=(time.monotonic() - started) * 1000.0,
                     work_kind="word_replay")
            return saved[key]

    # Online remote/private inference: never hold DB locks across external HTTP calls.
    async with connect() as conn:
        if await check(conn) != policy:
            raise Denied
        row = await one(
            conn, "SELECT checkpoint,plan FROM run_snapshots WHERE run_id=%s", rid
        )
        if not row or row["checkpoint"]:
            raise Denied
        saved = (row["plan"] or {}).get("word_sections", {})
        if key in saved:
            tel.emit("inference.call", "ok", work_kind="word_model", reason="duplicate")
            return saved[key]

    async def authorize():
        async with connect() as conn:
            return await check(conn)

    started = time.monotonic()
    result = await process(authorize)
    async with connect() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
        if await check(conn) != policy:
            raise Denied
        row = await one(
            conn, "SELECT checkpoint,plan FROM run_snapshots WHERE run_id=%s FOR UPDATE", rid
        )
        if not row or row["checkpoint"]:
            raise Denied
        saved = (row["plan"] or {}).get("word_sections", {})
        saved[key] = result
        await conn.execute(
            "UPDATE run_snapshots SET plan=%s WHERE run_id=%s",
            (Jsonb({"word_sections": saved}), rid),
        )
        tel.emit("inference.call", "ok", duration_ms=(time.monotonic() - started) * 1000.0,
                 work_kind="word_model")
        return saved[key]


def identity(rid, policy, instruction):
    digest = hashlib.sha256(instruction.encode()).hexdigest()
    parts = [str(rid), "advice-v1", digest, asdict(policy)]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


async def journal(rid, policy, instruction, check, send=complete):
    key = identity(rid, policy, instruction)
    async with connect() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
        last = await one(
            conn,
            """SELECT attempt,result FROM inference_calls WHERE run_id=%s AND request_id=%s
            ORDER BY attempt DESC LIMIT 1""",
            rid,
            key,
        )
        if last and last["result"]:
            tel.emit("inference.call", "ok", work_kind="advisory", reason="duplicate")
            return Advice.model_validate(last["result"])
        if last and policy.text != "replay":
            tel.metrics.inc("ledger_inference_unknown_cost_total", work_kind="advisory")
            tel.emit("inference.call", "unknown", work_kind="advisory", reason="unknown_cost")
            raise UnknownCost

        attempt = last["attempt"] + 1 if last else 1
        async with connect() as billing:
            tokens, timeout = await reserve(
                billing, rid, key, instruction, policy.text, attempt
            )

        async def authorize():
            return await check(conn)

        started = time.monotonic()
        try:
            async with asyncio.timeout(timeout):
                result = await advise(policy, instruction, authorize, send)
        except (Denied, HTTPException):
            tel.emit("inference.call", "business_denied",
                     duration_ms=(time.monotonic() - started) * 1000.0, work_kind="advisory")
            raise
        except Exception:
            tel.metrics.inc("ledger_inference_unknown_cost_total", work_kind="advisory")
            tel.emit("inference.call", "unknown",
                     duration_ms=(time.monotonic() - started) * 1000.0,
                     work_kind="advisory", reason="unknown_cost")
            raise UnknownCost from None
        if result.tokens > tokens:
            tel.metrics.inc("ledger_inference_budget_exhausted_total", work_kind="advisory")
            tel.emit("inference.call", "business_denied", work_kind="advisory", reason="budget_exhausted")
            raise Exhausted
        await conn.execute(
            """UPDATE inference_calls SET result=%s
            WHERE run_id=%s AND request_id=%s AND attempt=%s""",
            (Jsonb(result.model_dump()), rid, key, attempt),
        )
        settled = result.tokens * price(policy.text)
        tel.metrics.inc("ledger_inference_tokens_total", result.tokens, work_kind="advisory")
        tel.metrics.inc("ledger_inference_settled_micros_total", settled, work_kind="advisory")
        tel.emit("inference.call", "ok", duration_ms=(time.monotonic() - started) * 1000.0,
                 work_kind="advisory", fields={"tokens": result.tokens, "settled_micros": settled})
        return result
