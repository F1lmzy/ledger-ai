"""Internal task seam: only verified local results leave the journal callback."""

import json
import os
import re

from .plan import Plan
from .processor import REDLINE, flag_open, propose, research, review
from .providers import LiteLLMProvider, ReplayProvider
from .subscription import duration, payment_slot


def constrained(instruction):
    return re.search(
        r"\b(do not|don't|don’t|never|except|only|exclude|without|leave unchanged)\b",
        instruction, re.I,
    )


def respect_limits(plan, instruction):
    """A full draft cannot safely interpret exclusions. Do not silently draft anyway."""
    if not instruction or not constrained(instruction):
        return
    plan.pending.clear()
    plan.agent.run.progress_json["draft_warning"] = (
        "No changes: restricted instructions need counsel to specify a full drafting scope."
    )


async def standalone(plan, instruction):
    """In-process drafting runner. Durable workers use process with word_section."""
    from backend.workflows.policy import Policy

    provider = plan.agent.provider
    factory = local_replay
    policy = Policy()
    if isinstance(provider, LiteLLMProvider):
        if os.getenv("EVAL_MODE") == "live":
            policy = Policy(text="remote", model=provider.model)
            factory = lambda *_: provider
        elif os.getenv("WORD_BENCHMARK_DISCLOSURE") == "authorized":
            policy = Policy(text="benchmark", model=provider.model)
            factory = lambda *_: provider
        else:
            return

    async def authorize():
        return policy

    async def checkpoint(key, run):
        return await run(authorize)

    await process(plan, instruction or "", policy, checkpoint, factory)


def tool(name, **payload):
    function = dict(name=name, arguments=json.dumps(payload))
    return dict(tool_calls=[dict(id=name, type="function", function=function)])


def local_replay(plan, row):
    clause = plan.target.clauses[row["paragraph"] - 1]
    before = clause.accepted_text[:row["offset"]]
    binding = payment_slot(plan.agent, clause.accepted_text, row["original"], row["offset"])
    binding = binding or duration(plan.agent, clause.accepted_text, row["original"])
    if not binding:
        return ReplayProvider([tool("search_evidence", query="investment"), {}])
    value, refs = binding
    return ReplayProvider([
        tool("get_span", span_id=str(refs[0].span_id)),
        tool(REDLINE, anchor_id=row["anchor"], expected_substring=row["original"],
             prefix_ctx=before[-56:], replacement_text=value, reason="Source-bound value",
             citations=[r.model_dump(mode="json") for r in refs]),
        {},
    ])


async def task(plan, row, instruction, policy, authorize, provider):
    scratch = Plan(plan.agent, plan.target)
    slot = row.copy()
    await research(scratch, slot, instruction, policy, authorize, provider)
    for q, _, accepted in scratch.pending:
        if accepted:
            return {"proposal": q.model_dump_json()}
    for q, _, accepted in scratch.pending:
        if accepted is None:
            return {"open_item": q.model_dump_json()}
    if scratch.rejected:
        return {"rejection": scratch.rejected[-1]["code"], "cascade": slot.get("cascade")}
    return {"rejection": "MISSING_CITATION"}


async def process(plan, instruction, policy, checkpoint, provider_factory=local_replay):
    instruction = instruction or ""
    if instruction and constrained(instruction):
        return
    if policy.text == "replay":
        if not re.search(r"\b(draft|fill|complete|calculate)\b", instruction, re.I):
            return
        slots = [
            r for r in plan.rows
            if r.get("kind") in ("slot", "optional")
            and ("$" in r["context"] or re.search(r"period|term|window", r["context"], re.I))
        ][:12]
    else:
        effective = (
            instruction.strip()
            or "Draft all supported bracketed slots from operative evidence and flag unsupported slots as open items."
        )
        instruction = effective
        queued = {(r["paragraph"], r["offset"]) for _, _, r in plan.pending if r is not None}
        max_slots = int(os.getenv("WORD_MAX_MODEL_SLOTS", "24"))
        slots = [
            r for r in plan.rows
            if (r.get("disposition") == "OPEN_ITEM" or r.get("kind") == "optional")
            and r.get("kind") != "optional_block"
            and r.get("original")
            and r["original"].startswith("[")
            and r["original"].endswith("]")
            and len(r["original"]) <= 60
            and r.get("fact") not in ("prior revision", "previously reviewed")
            and (r["paragraph"], r["offset"]) not in queued
        ][:max_slots]

    for row in slots:
        key = json.dumps([instruction, row.get("section", ""), row["anchor"], row["offset"]])

        async def run(authorize):
            provider = provider_factory(plan, row)
            return await task(plan, row, instruction, policy, authorize, provider)

        result = await checkpoint(key, run)
        if "proposal" in result:
            error = propose(plan, row, result["proposal"])
            if error:
                if result.get("cascade"):
                    row["cascade"] = result["cascade"]
                review(plan, row, error)
        elif "open_item" in result:
            flag_open(plan, row, result["open_item"])
        else:
            error = result.get("rejection")
            if error and (policy.text == "replay" or error != "MISSING_CITATION"):
                if result.get("cascade"):
                    row["cascade"] = result["cascade"]
                review(plan, row, error)
