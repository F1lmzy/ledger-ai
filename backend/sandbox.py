"""One disposable OCI container per job. Only the trusted launcher needs Docker."""

import asyncio
import os
from io import BytesIO
from uuid import uuid4

import httpx

from backend.frames import HEADER, MAX_OUTPUT, MAX_REQUEST, OUTPUT, header, receive_results, send_request

LIMIT = 240


class ProcessorTransientError(OSError):
    """Retryable transport or upstream 5xx error from the isolated processor."""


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


def pack_request(root) -> bytes:
    buf = BytesIO()
    total = 0
    for path in root.iterdir():
        data = path.read_bytes()
        total += len(data)
        if total > MAX_REQUEST:
            raise ValueError("Processor request too large")
        buf.write(header(path.name, len(data)))
        buf.write(data)
    return buf.getvalue()


def unpack_results(raw: bytes, root) -> None:
    if len(raw) > MAX_OUTPUT:
        raise ValueError("Processor output too large")
    stream = BytesIO(raw)
    remaining = MAX_OUTPUT
    for _ in range(4097):
        head = stream.read(HEADER.size)
        if not head:
            return
        if len(head) != HEADER.size:
            raise ValueError("Truncated processor header")
        length, size = HEADER.unpack(head)
        name = stream.read(length).decode("ascii")
        remaining -= size
        if not OUTPUT.fullmatch(name) or remaining < 0:
            raise ValueError("Invalid processor output")
        data = stream.read(size)
        if len(data) != size:
            raise ValueError("Truncated processor output")
        with (root / name).open("xb") as target:
            target.write(data)
    raise ValueError("Too many processor outputs")


async def dispatch_http(root, url: str) -> None:
    token = os.getenv("PROCESSOR_TOKEN", "")
    if len(token) < 32:
        raise RuntimeError("Missing or short PROCESSOR_TOKEN")
    payload = await asyncio.to_thread(pack_request, root)
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/octet-stream",
        "Accept-Encoding": "gzip",
    }
    from backend import access

    if cid := access.correlation.get():
        headers["X-Request-ID"] = str(cid)
    job_file = root / "job.json"
    if job_file.exists() and '"probe"' in job_file.read_text(errors="ignore"):
        headers["X-Isolation-Disposable"] = "1"
    endpoint = f"{url.rstrip('/')}/_internal/process/{uuid4()}"
    try:
        async with httpx.AsyncClient(timeout=LIMIT, trust_env=False) as client:
            res = await client.post(endpoint, content=payload, headers=headers)
    except httpx.TimeoutException as exc:
        raise TimeoutError("Cloudflare processor deadline exceeded") from exc
    except httpx.HTTPError as exc:
        raise ProcessorTransientError("Cloudflare processor transport failed") from exc
    if res.status_code == 504:
        raise TimeoutError("Cloudflare processor timed out")
    if res.status_code >= 500 or res.status_code == 429:
        raise ProcessorTransientError(f"Cloudflare processor status {res.status_code}")
    if res.status_code != 200:
        raise OSError(f"Cloudflare processor status {res.status_code}")
    await asyncio.to_thread(unpack_results, res.content, root)


async def dispatch(root):
    url = os.getenv("PROCESSOR_URL")
    socket = os.getenv("PROCESSOR_SOCKET")
    host = os.getenv("PROCESSOR_HOST")
    if url:
        return await dispatch_http(root, url)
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
            try:
                reader, writer = await asyncio.open_unix_connection(socket)
            except (FileNotFoundError, ConnectionRefusedError) as exc:
                raise ProcessorTransientError("Local processor unavailable") from exc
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
