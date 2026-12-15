"""One disposable OCI container per job. Only the trusted launcher needs Docker."""

import asyncio
import os
from uuid import uuid4

from backend.frames import receive_results, send_request

LIMIT = 240


def command(name):
    image = os.getenv("PROCESSOR_IMAGE", "ledger-processor:6a")
    return [
        "docker", "run", "--name", name, "--rm", "-i", "--pull=never",
        "--network=none", "--ipc=private", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user=65534:65534",
        "--pids-limit=64", "--memory=3g", "--memory-swap=3g", "--cpus=1",
        "--tmpfs=/tmp:size=1200m,mode=1777,nosuid,nodev,noexec",
        "--log-driver=none", "--entrypoint=/usr/bin/env", image,
        "-i", "HOME=/tmp", "TMPDIR=/tmp", "PATH=/usr/local/bin:/usr/bin:/bin",
        "LEDGER_ENV=processor", "PYTHONPATH=/app", "LANG=C.UTF-8",
        "OPENBLAS_NUM_THREADS=1", "PYTHONDONTWRITEBYTECODE=1",
        "python", "-m", "backend.processor",
    ]


async def remove(name, proc):
    if proc.returncode is None:
        proc.kill()
    cleanup = await asyncio.create_subprocess_exec(
        "docker", "rm", "-f", name,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    await asyncio.gather(cleanup.wait(), proc.communicate())


async def dispatch(root):
    socket = os.getenv("PROCESSOR_SOCKET")
    host = os.getenv("PROCESSOR_HOST")
    if not host and not socket:
        if os.getenv("EXPECTED_PROJECT"):
            raise RuntimeError("Missing private launcher")
        return await launch(root)
    async with asyncio.timeout(LIMIT):
        if host:
            from backend.launcher_tls import PORT, context

            reader, writer = await asyncio.open_connection(
                host, PORT, ssl=context(server=False), ssl_handshake_timeout=5
            )
        else:
            reader, writer = await asyncio.open_unix_connection(socket)
        try:
            await send_request(root, writer, remote=True)
            await receive_results(reader, root)
        finally:
            writer.close()


async def launch(root):
    name = "ledger-job-" + uuid4().hex
    proc = await asyncio.create_subprocess_exec(
        *command(name), stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(LIMIT):
            async with asyncio.TaskGroup() as group:
                group.create_task(send_request(root, proc.stdin))
                group.create_task(receive_results(proc.stdout, root))
            if await proc.wait():
                raise ValueError("Processor failed")
    except BaseException:
        await asyncio.shield(remove(name, proc))
        raise
