"""Helpers for 7A local acceptance proofs and origin-guarded candidate checks."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import time
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import psycopg
from fastapi.testclient import TestClient

from backend import alerts, backup, db_metrics, recovery_signals, vault
from backend.workflows import runner
from evals.lifecycle import word
from evals.load_driver import validate_target


def cmd(*args: str) -> str:
    return subprocess.check_output(args, stderr=subprocess.DEVNULL).decode().strip()


def sql(dsn: str, query: str, params=None):
    with psycopg.connect(dsn, autocommit=True) as conn:
        cur = conn.execute(query) if params is None else conn.execute(query, params)
        return cur.fetchall() if cur.description else []


def seed_matter(client: TestClient, name: str, text: str) -> tuple[str, str]:
    mid = client.post("/api/matters", json={"name": name}).raise_for_status().json()["matter"]["id"]
    raw = word(text)
    spec = {
        "filename": "CANARY_FILE_7A.docx", "role": "target_docx",
        "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "byte_size": len(raw), "sha256": sha256(raw).hexdigest(),
    }
    up = client.post(f"/api/matters/{mid}/upload-url", json=spec).raise_for_status().json()
    client.put(up["upload_url"], content=raw, headers=up["required_headers"]).raise_for_status()
    doc = client.post(f"/api/matters/{mid}/documents", json={
        "filename": spec["filename"], "role": spec["role"], "mime_type": spec["content_type"],
        "storage_uri": up["storage_uri"], "byte_size": spec["byte_size"], "sha256": spec["sha256"],
    }).raise_for_status().json()["document"]
    return mid, doc["id"]


def prove_webhook_alert(outbox_age_s: float) -> dict:
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/hook"
        notifier = alerts.Notifier()
        notifier.sync(url, alerts.evaluate({
            "runtime": "cloudflare", "engine_awake": True, "outbox_age_s": outbox_age_s,
            "backup_age_s": 120, "heartbeat_age_s": 10,
        }))
        notifier.sync(url, alerts.evaluate({
            "runtime": "cloudflare", "engine_awake": True, "outbox_age_s": 1.0,
            "backup_age_s": 120, "heartbeat_age_s": 10,
        }))
    finally:
        srv.shutdown()
        th.join(timeout=2)
    return {
        "delivered": len(received), "fired": received[0]["name"],
        "resolved": received[1]["status"], "runbook": received[0]["runbook"],
    }


async def prove_db_vs_wake() -> dict:
    sat_cap = runner.Capacity(limit=2, timeout=0.06)
    hold, ready_ev = asyncio.Event(), asyncio.Event()
    held_n = 0

    async def holder():
        nonlocal held_n
        async with sat_cap.reserve():
            held_n += 1
            if held_n == 2:
                ready_ev.set()
            await hold.wait()

    tasks = [asyncio.create_task(holder()), asyncio.create_task(holder())]
    await ready_ev.wait()
    t0 = time.monotonic()
    try:
        async with sat_cap.reserve():
            pass
    except TimeoutError:
        pass
    sat_ms = round((time.monotonic() - t0) * 1000.0, 2)
    hold.set()
    await asyncio.gather(*tasks)
    async with runner.connect() as conn:
        pg_agg = await db_metrics.collect_pg_stats(conn)
    return {
        "pool_saturation": db_metrics.classify_bottleneck(
            pool_wait_ms=sat_ms, pool_timeouts=sat_cap.timeouts, boot_changed=False, first_byte_ms=sat_ms
        ),
        "pool_wait_ms": sat_ms,
        "cold_engine_wake": db_metrics.classify_bottleneck(
            pool_wait_ms=1.0, pool_timeouts=0, boot_changed=True, first_byte_ms=1800.0
        ),
        "pg_aggregate": pg_agg,
    }


def prove_recovery_trace(tmp: Path) -> dict:
    key_f = tmp / "backup.key"
    key_f.write_bytes(os.urandom(32))
    key_f.chmod(0o400)
    hb_f = tmp / "verify.hb.json"
    os.environ.update(LEDGER_BACKUP_KEY=str(key_f), LEDGER_VERIFY_HEARTBEAT=str(hb_f))
    cipher = vault.key("BACKUP")
    set_dir = tmp / "sets" / "disp01"
    set_dir.mkdir(parents=True)
    raw_dump = b"PGDMP-disposable-local-7a"
    backup.write(set_dir, cipher, "database", raw_dump)
    meta = dict(
        version=1, started=time.time() - 30.0, expires=time.time() + 86400,
        schema={}, images=[], head={"lineage": "l7a", "revision": 3, "stamp": "s7a"},
        database=backup.digest(raw_dump), objects=[],
    )
    backup.write(set_dir, cipher, "pending", vault.encode(meta))
    os.replace(set_dir / "pending", set_dir / "complete")
    b_mon = backup.monitor(tmp / "sets")
    rec_sig = recovery_signals.read_signals(hb_f, witness_revision=3, local_revision=3)
    rec_unknown = recovery_signals.read_signals(tmp / "missing.hb.json")
    return {"backup": b_mon, "signals": rec_sig, "missing_proof_state": rec_unknown["backup_age_s"]}


def run_candidate(target: str, confirm: str, serving_env: str | None) -> dict:
    origin = validate_target(target, confirm, serving_env=serving_env, duration_s=15.0, concurrency=2)
    with httpx.Client(timeout=15, trust_env=False) as client:
        t0 = time.monotonic()
        res = client.get(origin + "/_health")
        ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {"environment": "hosted_candidate", "origin": origin, "health_status": res.status_code, "health_ms": ms}
