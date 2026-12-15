"""Reserve the worst case for every attempt, including abandoned calls."""

import os
from dataclasses import dataclass

from backend import telemetry as tel
from backend.core.storage.ledger import one

from .gateway import OUTPUT_LIMIT


class Exhausted(Exception):
    pass


class UnknownCost(Exception):
    pass


@dataclass(frozen=True)
class Limits:
    seconds: int = 60
    calls: int = 2
    tokens: int = 10000
    micros: int = 100000


def price(mode):
    if mode == "replay":
        return 0
    ceiling = os.getenv(f"ADVISORY_{mode.upper()}_MICROS_PER_TOKEN", "")
    if not ceiling.isascii() or not ceiling.isdigit() or len(ceiling) > 8:
        tel.metrics.inc("ledger_inference_unknown_cost_total", work_kind="advisory")
        raise UnknownCost
    return int(ceiling)


def estimate(text, rate, totals, limits=Limits()):
    # Byte fallback tokenizers plus a fixed system/message framing allowance.
    tokens = len(text.encode()) + 256 + OUTPUT_LIMIT
    cost = tokens * rate
    if (
        totals["attempts"] >= limits.calls
        or totals["elapsed"] >= limits.seconds
        or totals["tokens"] + tokens > limits.tokens
        or totals["micros"] + cost > limits.micros
    ):
        tel.metrics.inc("ledger_inference_budget_exhausted_total", work_kind="advisory")
        raise Exhausted
    return tokens, cost


async def reserve(conn, rid, key, instruction, mode, attempt):
    # Serialize the aggregate and insert even for distinct tasks on the same run.
    await conn.execute("SELECT id FROM workflow_runs WHERE id=%s FOR UPDATE", (rid,))
    totals = await one(
        conn,
        """SELECT count(*) attempts, coalesce(sum(reserved_tokens),0) tokens,
        coalesce(sum(reserved_micros),0) micros,
        coalesce(extract(epoch FROM clock_timestamp()-min(started)),0) elapsed
        FROM inference_calls WHERE run_id=%s""",
        rid,
    )
    tokens, cost = estimate(instruction, price(mode), totals)
    await conn.execute(
        """INSERT INTO inference_calls
        (run_id,request_id,attempt,reserved_tokens,reserved_micros) VALUES (%s,%s,%s,%s,%s)""",
        (rid, key, attempt, tokens, cost),
    )
    tel.metrics.inc("ledger_inference_reserved_micros_total", cost, work_kind="advisory")
    if mode != "replay":
        tel.metrics.inc("ledger_inference_billable_attempts_total", work_kind="advisory")
    if attempt > 1:
        tel.metrics.inc("ledger_inference_retries_total", work_kind="advisory")
    return tokens, min(20, Limits().seconds - float(totals["elapsed"]))
