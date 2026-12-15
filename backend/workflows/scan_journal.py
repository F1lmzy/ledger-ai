"""Page reservations survive request cancellation; publication stays atomic."""

import asyncio
import json
from hashlib import sha256

from backend.core.ingest.ocr import MODEL
from backend.core.storage.ledger import one
from backend.raster import DPI
from .budget import Exhausted, Limits, UnknownCost
from .runner import connect
from .vision import TOKENS, infer, settings

LIMIT = Limits(seconds=600, calls=16, tokens=16 * TOKENS, micros=2_000_000)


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
        raise Exhausted
    await conn.execute(
        """INSERT INTO ocr_calls(token,request_id,reserved_tokens,reserved_micros)
        VALUES (%s,%s,%s,%s)""", (token, key, TOKENS, cost),
    )
    return None, min(60, remaining)


async def transcribe(token, policy, digest, png, check, dispatch=infer):
    host, revision, _, rate = settings(policy.ocr)
    key = identity(token, policy, digest, host, revision)
    async with connect() as conn:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
        async with connect() as billing:
            cached, timeout = await reserve(billing, token, key, rate)

        async def authorize():
            return await check(conn)

        if cached is not None:
            if await authorize() != policy:
                raise PermissionError
            return cached
        async with asyncio.timeout(timeout):
            raw, usage = await dispatch(policy, png, authorize)
        await conn.execute(
            """UPDATE ocr_calls SET raw=%s, usage_tokens=%s
            WHERE token=%s AND request_id=%s""", (raw.encode(), usage, token, key),
        )
        return raw
