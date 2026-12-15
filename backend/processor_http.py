"""Cloudflare Container processor runner: spawns one scrubbed seccomp child per job."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Request, Response

from backend.frames import MAX_OUTPUT, MAX_REQUEST

LIMIT = 240
APP_ROOT = str(Path(__file__).resolve().parent.parent)

app = FastAPI(title="Ledger AI Processor")


def child_env() -> dict[str, str]:
    """Return a minimal scrubbed environment with zero application secrets."""
    return {
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LEDGER_ENV": "processor",
        "PROCESSOR_RUNTIME": os.getenv("PROCESSOR_RUNTIME", "cloudflare"),
        "PYTHONPATH": os.getenv("PYTHONPATH", APP_ROOT),
        "LANG": "C.UTF-8",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


async def run_child(payload: bytes, *, timeout: float = LIMIT, cmd: list[str] | None = None) -> bytes:
    """Spawn an unprivileged child process; kill it on timeout or cancellation."""
    argv = cmd or [sys.executable, "-m", "backend.processor"]
    kwargs: dict[str, object] = {}
    if os.geteuid() == 0:
        kwargs["user"] = 65534
        kwargs["group"] = 65534
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=child_env(),
        **kwargs,
    )
    try:
        async with asyncio.timeout(timeout):
            out, _ = await proc.communicate(payload)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
        await asyncio.shield(proc.wait())
        raise
    if proc.returncode != 0 or len(out) > MAX_OUTPUT:
        raise ValueError("Processor child failed")
    return out


@app.get("/_live")
async def live():
    return {"ok": True}


@app.post("/process")
async def process(request: Request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST:
            return Response(status_code=413)
        body.extend(chunk)
    try:
        result = await run_child(bytes(body))
    except TimeoutError:
        return Response(status_code=504)
    except (OSError, ValueError):
        return Response(status_code=422)
    return Response(result, media_type="application/octet-stream")


def main() -> None:
    import uvicorn

    port = int(os.getenv("PROCESSOR_PORT", "8001"))
    uvicorn.run(app, host="0.0.0.0", port=port, access_log=False)


if __name__ == "__main__":
    main()
