"""Runtime checks, also invoked inside every job before opening documents."""

import os
import socket
from pathlib import Path


def limits():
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
    time.sleep(2)
    forbidden = ["/data", "/app/.env", marker, "/tmp/" + peer]
    if any(Path(p).exists() for p in forbidden):
        raise RuntimeError("Shared filesystem")
    if any(key in os.environ for key in ("DATABASE_URL", "PROCESSOR_CANARY", "LLM_API_KEY")):
        raise RuntimeError("Credential leak")
    return json.dumps(dict(**limits(), start=start, end=time.time())).encode()
