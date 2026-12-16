"""Runtime checks, also invoked inside every job before opening documents."""

import os
import resource
import socket
from pathlib import Path

FORBIDDEN_ENV = (
    "DATABASE_URL", "PROCESSOR_CANARY", "LLM_API_KEY", "R2_SECRET_ACCESS_KEY",
    "STEP_TOKEN", "WORKFLOW_TOKEN", "PROCESSOR_TOKEN", "ONLYOFFICE_JWT_SECRET",
    "CLOUDFLARE_API_TOKEN", "ADVISORY_REMOTE_KEY", "DURABLE_OCR_REMOTE_KEY",
    "DURABLE_OCR_CROSSCHECK_KEY", "RUNPOD_API_KEY", "OPENCODE_GO_API_KEY",
    "OPENCODE_API_KEY",
)


DOCKER_SOCK = Path("/var/run/docker.sock")


def _cgroup_int(path: Path) -> int | None:
    try:
        raw = path.read_text().strip()
        return None if raw == "max" else int(raw)
    except (OSError, ValueError):
        return None


def _cloudflare_limits():
    if os.getuid() == 0 or DOCKER_SOCK.exists():
        raise RuntimeError("Isolation unavailable")
    try:
        socket.socket(socket.AF_INET)
    except PermissionError:
        pass
    else:
        raise RuntimeError("IP socket available")
    group = Path("/sys/fs/cgroup")
    rlimit_as = resource.getrlimit(resource.RLIMIT_AS)[0]
    cg_mem = _cgroup_int(group / "memory.max")
    memory = min(v for v in (rlimit_as, cg_mem, 3 << 30) if v and v > 0)
    tasks = _cgroup_int(group / "pids.max") or 64
    cpu = 1.0
    try:
        q, p = (group / "cpu.max").read_text().split()
        if q != "max" and int(p) > 0:
            cpu = int(q) / int(p)
    except (OSError, ValueError):
        pass
    tmp = os.statvfs("/tmp")
    size = tmp.f_blocks * tmp.f_frsize
    return dict(
        runtime="cloudflare", seccomp=True, uid=os.getuid(),
        memory=memory, tasks=tasks, tmp=size, cpu=cpu,
    )


def limits():
    if os.getenv("PROCESSOR_RUNTIME") == "cloudflare":
        return _cloudflare_limits()
    group = Path("/sys/fs/cgroup")
    quota, period = (group / "cpu.max").read_text().split()
    memory = int((group / "memory.max").read_text())
    tasks = int((group / "pids.max").read_text())
    tmp = os.statvfs("/tmp")
    size = tmp.f_blocks * tmp.f_frsize
    if not (
        os.getuid() == 65534 and os.statvfs("/").f_flag & os.ST_RDONLY
        and size <= 1200 << 20 and memory <= 3 << 30
        and tasks <= 64 and int(quota) <= int(period)
        and not Path("/var/run/docker.sock").exists()
    ):
        raise RuntimeError("Isolation unavailable")
    try:
        socket.socket(socket.AF_INET)
    except PermissionError:
        pass
    else:
        raise RuntimeError("IP socket available")
    return dict(memory=memory, tasks=tasks, tmp=size, cpu=int(quota) / int(period))


def challenge():
    import json
    import time

    import shutil
    import subprocess

    if not shutil.which("soffice"):
        raise RuntimeError("Office unavailable")
    subprocess.run(["/usr/bin/python3", "-I", "-c", "import uno"], check=True)
    own, peer, marker = Path("operation").read_text().splitlines()
    Path("/tmp", own).write_text("private")
    start = time.time()
    time.sleep(6 if os.getenv("PROCESSOR_RUNTIME") == "cloudflare" else 2)
    forbidden = ["/data", "/app/.env", marker, "/tmp/" + peer]
    if any(Path(p).exists() for p in forbidden):
        raise RuntimeError("Shared filesystem")
    if any(key in os.environ for key in FORBIDDEN_ENV):
        raise RuntimeError("Credential leak")
    return json.dumps(dict(**limits(), start=start, end=time.time())).encode()
