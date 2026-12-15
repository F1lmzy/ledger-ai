import asyncio
from contextlib import asynccontextmanager
import importlib
import os
from uuid import UUID, uuid4

import httpx
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.core.storage.ledger import one
from packages.contracts.domain import WorkflowRun

QUEUE = os.getenv("TEMPORAL_QUEUE", "ledger-drafting")


def load(path):
    module, name = path.split(":")
    return getattr(importlib.import_module(module), name)


class Capacity:
    def __init__(self, limit):
        self.slots = asyncio.Semaphore(limit)
        self.active = 0
        self.peak = 0

    @asynccontextmanager
    async def reserve(self):
        await asyncio.wait_for(self.slots.acquire(), 15)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            yield
        finally:
            self.active -= 1
            self.slots.release()


connections = Capacity(int(os.getenv("DB_LIMIT", "12")))


@asynccontextmanager
async def connect():
    async with connections.reserve():
        async with await AsyncConnection.connect(
            os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=8,
            prepare_threshold=None,
        ) as conn:
            yield conn


async def transition(db, run_id, status, index, total, error=None):
    progress = {"completed": index, "total": total}
    row = await one(
        db,
        """UPDATE workflow_runs SET status=%s,progress_json=%s,
        current_phase=%s,error_message=%s,updated_at=now() WHERE id=%s RETURNING workflow_id""",
        status,
        Jsonb(progress),
        f"section:{index}" if status == "RUNNING" else None,
        error,
        run_id,
    )
    event = {"COMPLETED": "run.completed", "FAILED": "run.failed"}.get(
        status, "run.started" if index == 0 else "run.phase_changed"
    )
    await db.execute(
        "INSERT INTO run_events(workflow_id,event_type,redacted_payload_json) VALUES (%s,%s,%s)",
        (row["workflow_id"], event, Jsonb(progress)),
    )


class Orchestrator:
    async def start_drafting_run(
        self,
        *,
        matter_id: UUID,
        target_document_id: UUID,
        mode="full",
        authorized_assumptions=None,
    ):
        run_id = uuid4()
        async with connect() as db:
            run = await one(
                db,
                """INSERT INTO workflow_runs(id,matter_id,target_document_id,workflow_id)
                SELECT %s,matter_id,id,%s FROM documents WHERE matter_id=%s AND id=%s RETURNING *""",
                run_id,
                str(run_id),
                matter_id,
                target_document_id,
            )
            if not run:
                raise ValueError("Document does not belong to matter")
            cursor = await db.execute(
                """SELECT section_path FROM clause_anchors WHERE document_id=%s
                GROUP BY section_path ORDER BY min(created_at),section_path""",
                (target_document_id,),
            )
            sections = [row["section_path"] for row in await cursor.fetchall()] or [""]
            await db.execute(
                "INSERT INTO drafting_plans VALUES (%s,%s,%s,%s)",
                (run_id, mode, Jsonb(authorized_assumptions or {}), Jsonb(sections)),
            )

        await self.dispatch(run_id, matter_id)
        return WorkflowRun(**run)

    async def dispatch(self, run_id, matter_id, generation=0):
        gateway = os.getenv("WORKFLOW_GATEWAY")
        if gateway:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    gateway + "/_internal/start",
                    headers={"Authorization": "Bearer " + os.environ["WORKFLOW_TOKEN"]},
                    json={
                        "id": str(run_id),
                        "matter": str(matter_id),
                        "generation": generation,
                    },
                )
                response.raise_for_status()
            return

        from temporalio.client import Client
        from temporalio.common import WorkflowIDReusePolicy
        from temporalio.exceptions import WorkflowAlreadyStartedError

        client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
        try:
            await client.start_workflow(
                "DraftingWorkflow",
                str(run_id),
                id=str(run_id) if not generation else f"{run_id}-{generation}",
                task_queue=QUEUE,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            pass

    async def get_run_status(self, run_id: UUID):
        async with connect() as db:
            row = await one(db, "SELECT * FROM workflow_runs WHERE id=%s", run_id)
            if not row:
                raise KeyError(run_id)
            return WorkflowRun(**row)


async def step(run_id: str, index: int):
    from .jobs import advance

    managed = await advance(UUID(str(run_id)), index)
    if managed is not None:
        return managed

    # Legacy section adapter retained for the standalone infrastructure tests.
    async with connect() as db:
        row = await one(
            db,
            """SELECT r.*,p.sections,p.mode,p.assumptions FROM workflow_runs r
            JOIN drafting_plans p ON p.run_id=r.id WHERE r.id=%s FOR UPDATE OF r""",
            run_id,
        )
        if not row:
            raise KeyError(run_id)
        total = len(row["sections"])
        done = row["progress_json"].get("completed", 0)
        if row["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
            return True
        if index == -1:
            await transition(
                db, run_id, "FAILED", done, total, "Section retries exhausted"
            )
            return True
        if index < done:
            return False
        if index != done:
            raise ValueError("Out-of-order section")
        if row["status"] == "QUEUED":
            await transition(db, run_id, "RUNNING", 0, total)
            await db.commit()
            return await step(run_id, index)

        handler = os.getenv("SECTION_HANDLER")
        if not handler:
            raise RuntimeError("Configure SECTION_HANDLER=module:async_function")
        await load(handler)(
            run=WorkflowRun(**row),
            section_id=str(index),
            section_path=row["sections"][index],
            mode=row["mode"],
            authorized_assumptions=row["assumptions"],
        )
        finished = index + 1 == total
        await transition(
            db, run_id, "COMPLETED" if finished else "RUNNING", index + 1, total
        )
        return finished
