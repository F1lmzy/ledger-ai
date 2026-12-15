"""Tests for Cloudflare-native HTTPS processor dispatch, token validation, and telemetry."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import HTTPException

from backend import processing, sandbox, telemetry as tel
from backend.api.tests.test_isolation import sample
from backend.frames import header
from backend.job import Job, Receipt, fingerprint


def _mock_worker(token: str, *, status: int = 200):
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            job_id = self.path.removeprefix("/_internal/process/")
            seen.append({"path": self.path, "job_id": job_id, "auth": self.headers.get("Authorization")})
            if self.headers.get("Authorization") != "Bearer " + token:
                self.send_response(403)
                self.end_headers()
                return
            UUID(job_id)
            if status != 200:
                self.send_response(status)
                self.end_headers()
                return
            # Parse pinned Job from framed request and return a valid pinned Receipt + result.
            from tempfile import TemporaryDirectory
            from backend.frames import receive_request

            with TemporaryDirectory() as td:
                root = Path(td)
                receive_request(BytesIO(raw), root)
                job = Job.model_validate_json((root / "job").read_bytes())
                (root / "result").write_bytes(b"ok-cf-result")
                rec = Receipt(job=job, digest=fingerprint(root)).model_dump_json().encode()
                out = header("result", len(b"ok-cf-result")) + b"ok-cf-result" + header("receipt", len(rec)) + rec
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th, f"http://127.0.0.1:{srv.server_address[1]}", seen


@pytest.mark.asyncio
async def test_cloudflare_http_dispatch_roundtrip_and_telemetry(tmp_path, monkeypatch):
    tel.metrics.reset()
    token = "c" * 40
    srv, th, url, seen = _mock_worker(token)
    try:
        monkeypatch.setenv("PROCESSOR_URL", url)
        monkeypatch.setenv("PROCESSOR_TOKEN", token)
        doc, data = sample()
        await processing.execute(tmp_path, doc, data, "index")
        assert (tmp_path / "result").read_bytes() == b"ok-cf-result"
        assert len(seen) == 1 and seen[0]["path"].startswith("/_internal/process/")
        assert tel.metrics.counter("ledger_op_total", op="isolation.job", outcome="ok", backend="cloudflare") == 1.0
    finally:
        srv.shutdown()
        th.join(timeout=2)


@pytest.mark.asyncio
async def test_cloudflare_dispatch_fails_closed_on_bad_or_short_token(tmp_path, monkeypatch):
    srv, th, url, _ = _mock_worker("a" * 40)
    try:
        monkeypatch.setenv("PROCESSOR_URL", url)
        monkeypatch.setenv("PROCESSOR_TOKEN", "short")
        with pytest.raises(RuntimeError, match="PROCESSOR_TOKEN"):
            await sandbox.dispatch(tmp_path)

        monkeypatch.setenv("PROCESSOR_TOKEN", "b" * 40)
        doc, data = sample()
        with pytest.raises(HTTPException) as exc:
            await processing.execute(tmp_path, doc, data, "index")
        assert exc.value.status_code == 422
    finally:
        srv.shutdown()
        th.join(timeout=2)
