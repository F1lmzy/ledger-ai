"""Run distro PyUNO separately from the application interpreter (Linux)."""

import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path


def run_office(data: bytes, extension: str, *, formulas=None, timeout=90):
    if extension not in ("xlsx", "docx"):
        raise ValueError("Unsupported office input")
    with tempfile.TemporaryDirectory(prefix="lo-") as folder:
        root = Path(folder)
        source = root / f"source.{extension}"
        source.write_bytes(data)
        (root / "cells.json").write_text(json.dumps(formulas))
        command = [
            os.getenv("UNO_PYTHON", "/usr/bin/python3"),
            "-I",
            str(Path(__file__).with_name("_uno.py").resolve()),
            str(source),
        ]
        with subprocess.Popen(command, start_new_session=True, cwd=root) as worker:
            try:
                status = worker.wait(timeout)
            finally:
                # Include the soffice launcher and soffice.bin even if UNO hangs.
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        if status:
            raise RuntimeError("LibreOffice worker failed")
        if formulas is None:
            return (root / "output.pdf").read_bytes()
        return json.loads((root / "values.json").read_text())
