"""Hold a transaction lock through delivery, but commit charges independently."""

import asyncio
import hashlib
import json
from dataclasses import asdict

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from backend.core.storage.ledger import one

from .budget import Exhausted, UnknownCost, reserve
from .gateway import Advice, Denied, advise, complete
from .runner import connect


async def word_section(rid, policy, task, check, process):
    """Journal local work under the same run lock, not as billable inference.

    The worker replaces this temporary map with the complete plan at checkpoint 1.
    Never hold a workspace lock across external I/O.
    """
    if policy.text != "replay":
        raise Denied
    key = identity(rid, policy, "word-v1:" + task)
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
            return saved[key]

        async def authorize():
            return await check(conn)

        saved[key] = await process(authorize)
        await conn.execute(
            "UPDATE run_snapshots SET plan=%s WHERE run_id=%s",
            (Jsonb({"word_sections": saved}), rid),
        )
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
            return Advice.model_validate(last["result"])
        if last and policy.text != "replay":
            raise UnknownCost

        attempt = last["attempt"] + 1 if last else 1
        async with connect() as billing:
            tokens, timeout = await reserve(
                billing, rid, key, instruction, policy.text, attempt
            )

        async def authorize():
            return await check(conn)

        try:
            async with asyncio.timeout(timeout):
                result = await advise(policy, instruction, authorize, send)
        except (Denied, HTTPException):
            raise
        except Exception:
            raise UnknownCost from None
        if result.tokens > tokens:
            raise Exhausted
        await conn.execute(
            """UPDATE inference_calls SET result=%s
            WHERE run_id=%s AND request_id=%s AND attempt=%s""",
            (Jsonb(result.model_dump()), rid, key, attempt),
        )
        return result
