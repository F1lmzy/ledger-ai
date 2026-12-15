import asyncio
import subprocess
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi import HTTPException

from backend import sandbox
from backend.processing import execute
from backend.api.tests.test_isolation import sample


def test_parallel_reviews_share_process_slots():
    from concurrent.futures import ThreadPoolExecutor
    from backend.processing import Capacity

    capacity = Capacity(1)

    async def run():
        async with capacity.reserve():
            await asyncio.sleep(.05)

    with ThreadPoolExecutor(3) as threads:
        list(threads.map(lambda _: asyncio.run(run()), range(3)))
    assert capacity.active == 0 and capacity.peak == 1


def test_expansion_and_recovery(tmp_path):
    doc, data = sample()
    stream = BytesIO(data)
    with ZipFile(stream, "a", ZIP_DEFLATED) as archive:
        archive.writestr("word/large.xml", b" " * (2 << 20))
    with pytest.raises(HTTPException):
        asyncio.run(execute(tmp_path, doc, stream.getvalue(), "index"))
    asyncio.run(execute(tmp_path, doc, data, "index"))
    assert (tmp_path / "result").is_file()


@pytest.mark.parametrize("cancel", [False, True])
def test_job_tree_cleanup(tmp_path, monkeypatch, cancel):
    names = []
    command = sandbox.command

    def slow(name):
        names.append(name)
        return command(name)[:-3] + ["sh", "-c", "sleep 90 & wait"]

    monkeypatch.setattr(sandbox, "command", slow)
    monkeypatch.setattr(sandbox, "LIMIT", 2)

    async def interrupt():
        task = asyncio.create_task(sandbox.launch(tmp_path))
        if cancel:
            await asyncio.sleep(1)
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
            await task

    asyncio.run(interrupt())
    check = subprocess.run(["docker", "inspect", names[0]], capture_output=True)
    assert b"no such" in check.stderr.lower()
