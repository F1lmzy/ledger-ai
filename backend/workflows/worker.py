import asyncio
import os
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError
from temporalio.worker import Worker

with workflow.unsafe.imports_passed_through():
    from backend.workflows.runner import QUEUE, step


@activity.defn
async def section(run_id: str, index: int) -> bool:
    async def heartbeat():
        while True:
            activity.heartbeat(index)
            await asyncio.sleep(3)

    pulse = asyncio.create_task(heartbeat())
    try:
        return await step(run_id, index)
    finally:
        pulse.cancel()


async def execute(run_id, index):
    return await workflow.execute_activity(
        section,
        args=[run_id, index],
        heartbeat_timeout=timedelta(seconds=15),
        start_to_close_timeout=timedelta(minutes=10),
        retry_policy=RetryPolicy(maximum_attempts=5),
    )


@workflow.defn
class DraftingWorkflow:
    @workflow.run
    async def run(self, run_id: str):
        index = 0
        try:
            while not await execute(run_id, index):
                index += 1
        except ActivityError:
            await execute(run_id, -1)
            raise


async def main():
    client = await Client.connect(os.getenv("TEMPORAL_ADDRESS", "localhost:7233"))
    await Worker(
        client, task_queue=QUEUE, workflows=[DraftingWorkflow], activities=[section]
    ).run()


if __name__ == "__main__":
    asyncio.run(main())
