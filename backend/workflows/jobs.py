"""Temporal transports run IDs only. PostgreSQL owns inputs, checkpoints and effects."""

import asyncio
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4, uuid5

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from backend import access, telemetry as tel
from backend.core.agent.candidate import Candidate
from backend.core.agent.plan import Plan
from backend.core.agent.research import Research
from backend.core.agent.workbook import InvalidInput
from backend.core.excel.batch import Unverified
from backend.core.storage.ledger import one
from backend.core.word.batch import EmptyCell
from packages.contracts import api as a
from packages.contracts import domain as d
from packages.contracts import tools as t
from packages.contracts.enums import EventType as Event

from .budget import Exhausted, UnknownCost
from .gateway import Denied
from .journal import journal, word_section
from .policy import intent, pinned, require_current, resolve
from .runner import Orchestrator, connect
from .workbook import plan_model_workbook, plan_workbook, publish_workbook

ACTIVE = ("QUEUED", "RUNNING")
PROPOSALS = {
    cls.__name__: TypeAdapter(cls)
    for cls in (EmptyCell, t.ProposeClauseRedlineInput, t.FlagOpenItemInput)
}


def freeze(plan):
    positions = {id(row): i for i, row in enumerate(plan.rows)}
    pending = []
    note_refs = {}
    for index, (q, message, row) in enumerate(plan.pending):
        kind = type(q).__name__
        pending.append(
            [
                kind,
                PROPOSALS[kind].dump_python(q, mode="json"),
                message,
                positions[id(row)] if row is not None else None,
            ]
        )
        refs = getattr(plan, "note_refs", {}).get(id(q)) or []
        if refs:
            note_refs[str(index)] = [
                ref.model_dump(mode="json") if hasattr(ref, "model_dump") else ref
                for ref in refs
            ]
    return dict(
        kind="word-v1",
        rows=plan.rows,
        pending=pending,
        note_refs=note_refs,
        rejected=plan.rejected,
        ledger=plan.agent.ledger.model_dump(mode="json"),
    )


def restore(agent, target, documents, data, emit):
    if data.get("kind", "word-v1") != "word-v1":
        raise ValueError("Not a Word checkpoint")
    agent.emit = emit
    agent.ledger = a.MatterLedgerResponse(**data["ledger"])
    agent.research = Research(documents, target, agent.ledger)
    plan = Plan(agent, target)
    plan.rows = data["rows"]
    plan.rejected = data["rejected"]
    saved_refs = data.get("note_refs") or {}
    for index, entry in enumerate(data["pending"]):
        kind, payload, msg, i = entry[:4]
        q = PROPOSALS[kind].validate_python(payload)
        if isinstance(q, EmptyCell):
            q.citations = [t.CitationRef(**ref) for ref in q.citations]
        row = None if i is None else plan.rows[i]
        if row and "candidate" in row:
            candidate = Candidate.model_validate(row["candidate"])
            candidate.check(target, row, q)
            q = candidate.proposal
        plan.pending.append((q, msg, row))
        refs = saved_refs.get(str(index), []) if isinstance(saved_refs, dict) else []
        if refs:
            plan.note_refs[id(q)] = [
                ref if isinstance(ref, t.CitationRef) else t.CitationRef(**ref)
                for ref in refs
            ]
    return plan


def config():
    return {k: os.getenv(k, "") for k in ("EVAL_MODE", "LLM_MODEL", "OCR_BACKEND")}


def decisions(db):
    return [r for r in db.reviews if "issue" in r or "reading" in r]


async def event(conn, rid, kind, payload):
    await conn.execute(
        """INSERT INTO run_events(workflow_id,event_type,redacted_payload_json)
        VALUES (%s,%s,%s)""",
        (str(rid), kind, Jsonb(payload)),
    )


class Jobs(Orchestrator):
    persistent = True

    async def enqueue(self, db, body, key=None, retry_of=None, expected_revision=None):
        who = access.actor()
        rid = uuid5(db.mid, f"run:{who.principal}:{retry_of}:{key}") if key else uuid4()
        inputs = dict(
            request=body.model_dump(mode="json"),
            versions=db.dependencies(),
            decisions=decisions(db),
            config=config(),
        )
        async with connect() as conn:
            await access.check(conn, db.mid, lock=True)
            policy = await resolve(conn, who.org)
            if expected_revision is not None and expected_revision != policy.revision:
                raise HTTPException(409, "Policy changed. Reload before starting a run.")
            if body.instruction and policy.text == "disabled":
                raise HTTPException(403, "Instructions disabled for this organization")
            if retry_of:
                source = await one(
                    conn,
                    """SELECT inputs FROM run_snapshots JOIN workflow_runs ON id=run_id
                    WHERE id=%s AND matter_id=%s""",
                    retry_of,
                    db.mid,
                )
                if not source:
                    raise HTTPException(404)
                require_current(source["inputs"], policy)
                inputs["request"] = source["inputs"]["request"]
            inputs.update(policy=asdict(policy), provider=policy.text)
            row = await one(
                conn,
                """INSERT INTO workflow_runs(id,matter_id,target_document_id,workflow_id)
                VALUES (%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING RETURNING *""",
                rid,
                db.mid,
                body.target_document_id,
                str(rid),
            )
            if not row:
                previous = await one(
                    conn,
                    """SELECT r.*,s.inputs FROM workflow_runs r
                    JOIN run_snapshots s ON s.run_id=r.id WHERE id=%s""",
                    rid,
                )
                if not previous or intent(previous["inputs"]) != intent(inputs):
                    raise HTTPException(409, "Run key reused with different inputs")
                tel.metrics.inc("ledger_dispatch_dedup_total", reason="duplicate")
                return d.WorkflowRun(**previous)
            await conn.execute(
                """INSERT INTO run_snapshots(run_id,inputs,initiator,grant_id,correlation)
                VALUES (%s,%s,%s,%s,%s)""",
                (
                    rid,
                    Jsonb(inputs),
                    who.principal,
                    who.grant_id,
                    access.correlation.get(),
                ),
            )
            await access.audit(conn, "enqueue." + policy.text, rid)
            tel.metrics.inc("ledger_dispatch_logical_runs_total")
            tel.emit("dispatch.enqueue", "ok", correlation=access.correlation.get())
        return d.WorkflowRun(**row)

    async def events_after(self, workflow_id, cursor):
        async with connect() as conn:
            rows = await conn.execute(
                "SELECT * FROM run_events WHERE workflow_id=%s AND id>%s ORDER BY id",
                (workflow_id, cursor),
            )
            return [d.RunEvent(**r) for r in await rows.fetchall()]

    async def dispatch_pending(self):
        while True:
            try:
                async with connect() as conn:
                    rows = await (
                        await conn.execute("""SELECT run_id,r.matter_id,generation,correlation,o.org,
                        greatest(0, extract(epoch FROM now()-r.created_at)) AS outbox_age_s FROM run_snapshots
                        JOIN workflow_runs r ON id=run_id JOIN ownership o ON o.matter_id=r.matter_id
                        WHERE dispatched_at IS NULL AND status IN ('QUEUED','RUNNING') AND initiator IS NOT NULL
                        ORDER BY created_at LIMIT 25""")
                    ).fetchall()
                tel.metrics.gauge(
                    "ledger_dispatch_outbox_max_age_s",
                    max((float(r["outbox_age_s"]) for r in rows), default=0.0),
                )
                from backend.admission import fair_order

                for row in fair_order(rows):
                    age_s = float(row["outbox_age_s"])
                    tel.metrics.observe("ledger_dispatch_outbox_age_s", age_s)
                    send_start = time.monotonic()
                    await asyncio.wait_for(
                        self.dispatch(
                            row["run_id"], row["matter_id"], row["generation"]
                        ),
                        10,
                    )
                    send_ms = (time.monotonic() - send_start) * 1000.0
                    tel.metrics.observe("ledger_dispatch_start_ms", send_ms, outcome="ok")
                    tel.emit("dispatch.send", "ok", duration_ms=send_ms, correlation=row["correlation"],
                             fields={"outbox_age_s": round(age_s, 3)})
                    async with connect() as conn:
                        access.correlation.set(row["correlation"])
                        await access.audit(
                            conn,
                            "dispatched",
                            row["run_id"],
                            mid=row["matter_id"],
                            service="dispatch",
                            org=row["org"],
                        )
                        await conn.execute(
                            "UPDATE run_snapshots SET dispatched_at=now() WHERE run_id=%s AND generation=%s",
                            (row["run_id"], row["generation"]),
                        )
            except Exception:
                logging.getLogger(__name__).warning(
                    "Dispatch interrupted; queued jobs remain pending"
                )
                await asyncio.sleep(3)
            await asyncio.sleep(1)


async def terminal(rid, status, message, kind):
    async with connect() as conn:
        if status == "CANCELLED":
            await access.check(conn, access.actor().mid, lock=True)
        changed = await one(
            conn,
            """UPDATE workflow_runs SET status=%s,error_message=%s,
            updated_at=now(),current_phase=%s WHERE id=%s AND status IN ('QUEUED','RUNNING') RETURNING id""",
            status,
            message,
            status,
            rid,
        )
        if changed:
            await event(conn, rid, kind, {"phase": status, "error": message})
    return True


async def claim(rid, index):
    async with connect() as conn:
        row = await one(
            conn,
            """SELECT r.*,s.* FROM workflow_runs r JOIN run_snapshots s ON r.id=s.run_id
            WHERE id=%s FOR UPDATE OF r""",
            rid,
        )
        if not row or row["status"] not in ACTIVE:
            return row
        if not row["initiator"]:
            raise HTTPException(403)
        await access.delegated(conn, row["grant_id"], row["matter_id"], "worker")
        if row["checkpoint"] != index:
            return row
        phase = (
            "Publishing verified batch"
            if index
            else "Researching sources and planning draft"
        )
        kind = Event.RUN_STARTED if row["status"] == "QUEUED" else Event.PHASE_CHANGED
        await conn.execute(
            "UPDATE workflow_runs SET status='RUNNING',current_phase=%s,updated_at=now() WHERE id=%s",
            (phase, rid),
        )
        from temporalio import activity

        attempt = activity.info().attempt if activity.in_activity() else 1
        await event(
            conn, rid, kind, {"phase": phase, "checkpoint": index, "attempt": attempt}
        )
        return row


async def guard(conn, db, rid, inputs):
    row = await one(
        conn,
        """SELECT status FROM workflow_runs WHERE id=%s AND matter_id=%s
        FOR UPDATE""",
        rid,
        db.mid,
    )
    if not row or row["status"] not in ACTIVE:
        raise Denied
    await access.check(conn, db.mid, lock=True)
    current = await resolve(conn, access.actor().org)
    if "policy" not in inputs:
        require_current(inputs, current)
    elif current != pinned(inputs):
        raise Denied
    if not await one(
        conn,
        "SELECT 1 FROM workspaces WHERE matter_id=%s AND revision=%s FOR SHARE",
        db.mid,
        db.revision,
    ):
        raise Denied
    return current


async def finish(db, run, index, plan):
    done = plan is None
    prepared = await asyncio.to_thread(db.prepare) if done else None
    if done:
        run.progress_json["version_id"] = str(
            db.docs[run.target_document_id].head_version_id
        )
        db.emit(run, Event.RUN_COMPLETED, {})
    else:
        run.progress_json.update(
            decisions=len(plan.get("rows", [])), verified=len(plan["pending"])
        )
        run.current_phase = "Verified plan saved"
        db.emit(
            run, Event.PHASE_CHANGED, {"phase": run.current_phase, **run.progress_json}
        )

    cp_start = time.monotonic()
    async with connect() as conn:
        row = await one(
            conn,
            """SELECT status,checkpoint,inputs FROM workflow_runs JOIN run_snapshots
            ON id=run_id WHERE id=%s FOR UPDATE""",
            run.id,
        )
        if not row or row["status"] not in ACTIVE:
            return True
        if row["checkpoint"] != index:
            return False
        # A no-inference audit has no Word batch or disclosure to authorize.
        request = row["inputs"]["request"]
        if request.get("instruction") or request.get("mode") != "audit_only":
            await guard(conn, db, run.id, row["inputs"])
        if done:
            await db.commit(conn, *prepared)
        else:
            await access.check(conn, db.mid, lock=True)
        await access.audit(conn, "published" if done else "planned", run.id)
        await conn.execute(
            """UPDATE run_snapshots SET checkpoint=checkpoint+1,
            plan=coalesce(%s,plan),result_ledger=%s WHERE run_id=%s""",
            (Jsonb(plan) if plan else None, prepared[0] if done else None, run.id),
        )
        await conn.execute(
            """UPDATE workflow_runs SET status=%s,progress_json=%s,
            current_phase=%s,updated_at=now() WHERE id=%s""",
            (
                "COMPLETED" if done else "RUNNING",
                Jsonb(run.progress_json),
                run.current_phase,
                run.id,
            ),
        )
        for item in db.events[run.id]:
            await event(conn, run.id, item.event_type, item.redacted_payload_json)
    cp_ms = (time.monotonic() - cp_start) * 1000.0
    cp_lbl = str(index) if index in (0, 1) else "other"
    tel.metrics.observe("ledger_db_checkpoint_ms", cp_ms, backend="postgres", checkpoint=cp_lbl)
    tel.emit("db.checkpoint", "ok", duration_ms=cp_ms, correlation=access.correlation.get(),
             backend="postgres", checkpoint=cp_lbl)
    if done:
        tel.metrics.inc("ledger_dispatch_committed_effects_total", checkpoint=cp_lbl)
    await barrier("published" if done else "planned")
    return done


async def barrier(stage):
    # Isolated test stack only: pause *after* commit, before Temporal acknowledgement.
    if os.getenv("RECOVERY_TEST") == "1":
        flag = Path("/data/pause-" + stage)
        if flag.exists():
            flag.unlink()
            Path("/data/paused-" + stage).touch()
            await asyncio.sleep(120)


async def advance(rid, index):
    token = access.identity.set(None)
    trace = access.correlation.set(None)
    cp_lbl = "terminal" if index == -1 else (str(index) if index in (0, 1) else "other")
    started = time.monotonic()
    tel.metrics.inc("ledger_dispatch_attempts_total", checkpoint=cp_lbl)
    outcome, reason = "ok", "other"
    try:
        return await _advance(rid, index)
    except (Denied, Exhausted, UnknownCost) as exc:
        messages = {
            Denied: "Authorization or evidence changed. Start a new run.",
            Exhausted: "Inference budget exhausted.",
            UnknownCost: "Inference cost unknown. Check charges before starting another run.",
        }
        outcome = "business_denied"
        reason = {Denied: "stale_evidence", Exhausted: "budget_exhausted", UnknownCost: "unknown_cost"}[type(exc)]
        tel.emit("dispatch.terminal", outcome, correlation=access.correlation.get(), checkpoint=cp_lbl, reason=reason)
        return await terminal(rid, "FAILED", messages[type(exc)], Event.RUN_FAILED)
    except (InvalidInput, Unverified) as exc:
        outcome, reason = "business_denied", "stale_evidence"
        tel.emit("dispatch.terminal", outcome, correlation=access.correlation.get(), checkpoint=cp_lbl, reason=reason)
        return await terminal(rid, "FAILED", str(exc), Event.RUN_FAILED)
    except HTTPException as exc:
        if exc.status_code not in (401, 403, 404):
            outcome = "internal_error"
            raise
        outcome, reason = "business_denied", "revoked_grant"
        tel.emit("dispatch.terminal", outcome, correlation=access.correlation.get(), checkpoint=cp_lbl, reason=reason)
        return await terminal(
            rid, "FAILED", "Assignment expired. Start a new run.", Event.RUN_FAILED
        )
    except Exception:
        outcome = "internal_error"
        raise
    finally:
        cp_ms = (time.monotonic() - started) * 1000.0
        tel.metrics.observe("ledger_dispatch_checkpoint_ms", cp_ms, checkpoint=cp_lbl, outcome=outcome)
        tel.emit("dispatch.checkpoint", outcome, duration_ms=cp_ms, correlation=access.correlation.get(),
                 checkpoint=cp_lbl, reason=reason)
        access.identity.reset(token)
        access.correlation.reset(trace)


async def _advance(rid, index):
    row = await claim(rid, index)
    if row is None:
        return None
    if row["status"] not in ACTIVE:
        tel.metrics.inc("ledger_dispatch_dedup_total", reason="duplicate")
        return True
    access.correlation.set(row["correlation"] or uuid4())
    if index == -1:
        tel.metrics.inc("ledger_dispatch_terminal_failures_total", checkpoint="terminal")
        tel.emit("dispatch.terminal", "dependency_error", correlation=access.correlation.get(),
                 checkpoint="terminal", reason="retry")
        return await terminal(
            rid,
            "FAILED",
            "Activity retries exhausted. Check worker logs and retry.",
            Event.RUN_FAILED,
        )
    if index < row["checkpoint"]:
        tel.metrics.inc("ledger_dispatch_dedup_total", reason="duplicate")
        return False
    if index != row["checkpoint"]:
        raise ValueError("Out of order drafting activity")

    from backend.app import app

    run = d.WorkflowRun(**row)
    db = await app.state.db.workspace(mid=run.matter_id, heads=True)
    inputs = row["inputs"]
    if (
        db.dependencies() != inputs["versions"]
        or decisions(db) != inputs["decisions"]
        or config() != inputs["config"]
    ):
        tel.emit("dispatch.terminal", "business_denied", correlation=access.correlation.get(),
                 checkpoint=str(index) if index in (0, 1) else "other", reason="stale_evidence")
        return await terminal(
            rid,
            "FAILED",
            "Inputs changed. Review the new evidence and re-draft.",
            Event.EDIT_CONFLICT,
        )

    request = a.StartRunRequest(**inputs["request"])
    if request.instruction and not request.workbook_scope and index == 0:
        await journal(
            rid,
            pinned(inputs),
            request.instruction,
            lambda conn: guard(conn, db, rid, inputs),
        )
        await barrier("advised")
    ledger = db.ledgers[db.mid]
    if request.mode == "audit_only":
        run.current_phase = "Audit complete"
        db.emit(
            run,
            Event.LEDGER_UPDATED,
            {"facts": len(ledger.facts), "issues": len(ledger.issues)},
        )
        return await finish(db, run, index, None)

    live_queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

    async def _flush_live_events():
        while True:
            item = await live_queue.get()
            if item is None:
                live_queue.task_done()
                break
            kind, payload = item
            try:
                async with connect() as conn:
                    await event(conn, rid, kind, payload)
                    if kind == Event.PHASE_CHANGED.value and isinstance(payload, dict) and payload.get("phase"):
                        await conn.execute(
                            "UPDATE workflow_runs SET current_phase=%s,updated_at=now() WHERE id=%s AND status IN ('QUEUED','RUNNING')",
                            (str(payload["phase"])[:200], rid),
                        )
            except Exception:
                pass
            finally:
                live_queue.task_done()

    flusher = asyncio.create_task(_flush_live_events())

    def emit(kind, payload):
        kind_val = kind.value if hasattr(kind, "value") else str(kind)
        live_queue.put_nowait((kind_val, payload))

    async def _drain_live_events():
        await live_queue.put(None)
        await flusher

    from backend.core.readings import eligible

    agent = db.services.agent_factory(db, run)
    documents = [
        eligible(i) for i in db.current(db.mid) if not i.document.role.startswith("export_")
    ]
    target = db.index[db.docs[run.target_document_id].head_version_id]
    if index or request.instruction:
        async with connect() as conn:
            await guard(conn, db, rid, inputs)
    try:
        if target.document.role == "target_xlsx":
            if not (request.workbook or request.workbook_scope):
                raise InvalidInput("Workbook draft requires an explicit input change")
            if row["plan"] is None:
                if request.workbook_scope:
                    policy = pinned(inputs)
                    if policy.text not in ("private", "remote"):
                        raise InvalidInput(
                            "Model workbook proposals require an authorized network policy; use explicit offline input editing without keys."
                        )
                    from .gateway import complete

                    class _Authorized:
                        async def complete_with_tools(self, *, messages, tools):
                            async with connect() as conn:
                                await guard(conn, db, rid, inputs)
                            started = time.monotonic()
                            tel.metrics.inc("ledger_inference_billable_attempts_total", work_kind="excel_scoped")
                            try:
                                res = await complete(policy, messages, tools=tools)
                            except Exception:
                                tel.emit("inference.call", "dependency_error",
                                         duration_ms=(time.monotonic() - started) * 1000.0,
                                         work_kind="excel_scoped")
                                raise
                            toks = int((res.get("usage") or {}).get("total_tokens") or 0)
                            if toks:
                                tel.metrics.inc("ledger_inference_tokens_total", toks, work_kind="excel_scoped")
                            tel.emit("inference.call", "ok", duration_ms=(time.monotonic() - started) * 1000.0,
                                     work_kind="excel_scoped", fields={"tokens": toks})
                            return res

                    plan = await plan_model_workbook(
                        db, run, agent, documents, target, ledger,
                        request.workbook_scope, request.instruction, _Authorized(),
                    )
                else:
                    plan = await plan_workbook(
                        db, run, agent, documents, target, ledger, request.workbook
                    )
                await _drain_live_events()
                return await finish(db, run, index, plan)
            await publish_workbook(
                db, run, agent, documents, target, ledger, row["plan"],
                approved=request.workbook, scope=request.workbook_scope,
            )
            await _drain_live_events()
            return await finish(db, run, index, None)
        if index:
            plan = restore(agent, target, documents, row["plan"], emit)
            await agent.compile(plan)
        else:
            policy = pinned(inputs)
            plan = await agent.prepare(
                documents,
                target,
                ledger,
                request.authorized_assumptions,
                emit,
                autonomous=policy.text in ("remote", "private"),
            )
            if isinstance(plan, Plan):
                from backend.core.agent.tasks import local_replay, process, respect_limits

                respect_limits(plan, request.instruction)
                if request.instruction and policy.text == "replay":

                    async def checkpoint(task, research):
                        return await word_section(
                            rid, policy, task,
                            lambda conn: guard(conn, db, rid, inputs), research,
                        )

                    await process(plan, request.instruction, policy, checkpoint, local_replay)
                elif policy.text in ("remote", "private"):
                    from backend.core.agent.section_draft import draft_sections
                    from .gateway import complete

                    class _AuthorizedWord:
                        async def complete_with_tools(self, *, messages, tools):
                            async with connect() as conn:
                                await guard(conn, db, rid, inputs)
                            started = time.monotonic()
                            tel.metrics.inc(
                                "ledger_inference_billable_attempts_total",
                                work_kind="word_model",
                            )
                            try:
                                res = await complete(policy, messages, tools=tools)
                            except Exception:
                                tel.emit(
                                    "inference.call",
                                    "dependency_error",
                                    duration_ms=(time.monotonic() - started) * 1000.0,
                                    work_kind="word_model",
                                )
                                raise
                            toks = int((res.get("usage") or {}).get("total_tokens") or 0)
                            if toks:
                                tel.metrics.inc(
                                    "ledger_inference_tokens_total",
                                    toks,
                                    work_kind="word_model",
                                )
                            tel.emit(
                                "inference.call",
                                "ok",
                                duration_ms=(time.monotonic() - started) * 1000.0,
                                work_kind="word_model",
                                fields={"tokens": toks},
                            )
                            return res

                    async def checkpoint(task, research):
                        return await word_section(
                            rid, policy, task,
                            lambda conn: guard(conn, db, rid, inputs), research,
                        )

                    word_provider = _AuthorizedWord()
                    await draft_sections(
                        plan,
                        getattr(plan, "layout", None),
                        request.instruction or "",
                        policy,
                        checkpoint,
                        lambda *_: word_provider,
                        parallel=True,
                    )
                await _drain_live_events()
                return await finish(db, run, index, freeze(plan))
        await _drain_live_events()
        return await finish(db, run, index, None)
    finally:
        if not flusher.done():
            await live_queue.put(None)
            await flusher
