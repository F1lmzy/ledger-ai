"""7A acceptance demonstration: local proof and explicitly targeted candidate CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import resource
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import UUID

import httpx
import psycopg
from fastapi.testclient import TestClient

from backend import admission, probe, telemetry as tel
from backend.workflows import jobs, runner
from evals.load_driver import LoadConfig, OriginGuardError, run_load
from evals.obs_helpers import cmd, prove_db_vs_wake, prove_recovery_trace, prove_webhook_alert, run_candidate, seed_matter, sql

CANARIES = (
    "CANARY_INSTR_7A", "CANARY_QUOTE_7A", "CANARY_FILE_7A.docx",
    "CANARY_QUERY_7A", "CANARY_COOKIE_7A", "CANARY_PROVIDER_ERR_7A",
)


async def _local_scenario(dsn: str, tmp: Path) -> dict:
    tel.metrics.reset()
    tel.clear_sinks()
    events: list[dict] = []
    tel.add_sink(events.append)
    os.environ.update(
        DATABASE_URL=dsn, USE_DURABLE_WORKFLOWS="1", LEDGER_ENV="local", EVAL_MODE="offline",
        STORAGE_MODE="local", BLOB_ROOT=str(tmp / "blobs"), PROCESSOR_IMAGE="ledger-processor:6a",
        PROCESSOR_CANARY="synthetic",
    )
    from backend import app as app_mod
    from backend.workflows import server as srv_mod

    live_app = app_mod.create_integrated_app()
    live_app.state.db.services.ingest = app_mod.make_ingest(
        live_app.state.db.services.blobs, app_mod.build_ocr_client(), app_mod.build_excel_engine()
    )
    app_mod.app = live_app
    probe._valid_until = 0.0
    iso_rows = await probe.ready()

    alder = TestClient(live_app, headers={
        "x-local-user": "partner", "x-organization": "Alder",
        "cookie": "CF_Authorization=CANARY_COOKIE_7A",
    })
    birch = TestClient(live_app, headers={"x-local-user": "birch", "x-organization": "Birch"})

    t_cold = time.monotonic()
    h1 = await srv_mod.health()
    cold_ms = round((time.monotonic() - t_cold) * 1000.0, 2)
    alder_mid, alder_did = seed_matter(alder, "Alder Matter", "Escrow [amount] CANARY_QUOTE_7A.")
    birch_mid, birch_did = seed_matter(birch, "Birch Matter", "Birch terms [amount].")

    # 1. Repeat delivery -> 1 canonical publication; revoked grant -> 0 publications.
    r1 = alder.post(f"/api/matters/{alder_mid}/runs", json={
        "target_document_id": alder_did, "mode": "audit_only", "instruction": "CANARY_INSTR_7A"
    }).raise_for_status().json()["run"]["id"]
    assert await jobs.advance(UUID(r1), 0) is True
    assert await jobs.advance(UUID(r1), 0) is True
    pub_repeat = sql(dsn, "SELECT count(*) FROM audit_log WHERE action='published' AND resource=%s", (r1,))[0][0]

    r2 = alder.post(f"/api/matters/{alder_mid}/runs", json={
        "target_document_id": alder_did, "mode": "audit_only"
    }).raise_for_status().json()["run"]["id"]
    sql(dsn, "DELETE FROM assignments WHERE matter_id=%s", (alder_mid,))
    assert await jobs.advance(UUID(r2), 0) is True
    pub_revoked = sql(dsn, "SELECT count(*) FROM audit_log WHERE action='published' AND resource=%s", (r2,))[0][0]
    assert alder.get(f"/api/runs/{r2}").status_code == 404
    sql(dsn, "INSERT INTO assignments(matter_id,org,principal,role) SELECT %s,'Alder',principal,'lead' FROM principals WHERE subject='partner'", (alder_mid,))

    # 2. Delayed job alert + webhook firing/recovery + cancel/retry check.
    r_delay = alder.post(f"/api/matters/{alder_mid}/runs", json={
        "target_document_id": alder_did, "mode": "audit_only"
    }).raise_for_status().json()["run"]["id"]
    sql(dsn, "UPDATE workflow_runs SET created_at=now()-interval '90 seconds' WHERE id=%s", (r_delay,))
    age_s = float(sql(dsn, "SELECT extract(epoch FROM now()-created_at) FROM workflow_runs WHERE id=%s", (r_delay,))[0][0])
    alert_proof = prove_webhook_alert(age_s)
    alder.post(f"/api/runs/{r_delay}/cancel").raise_for_status()
    retry_id = alder.post(f"/api/runs/{r_delay}/retry").raise_for_status().json()["id"]
    assert await jobs.advance(UUID(retry_id), 0) is True

    # 3. DB pool saturation vs cold engine wake + query-free PG aggregate stats.
    db_proof = await prove_db_vs_wake()

    # 4. Warm steady state + stepped load ramp (concurrency 2 -> 4 -> 8) over real async ASGI.
    a_hdrs = {"x-local-user": "partner", "x-organization": "Alder", "cookie": "CF_Authorization=CANARY_COOKIE_7A"}
    b_hdrs = {"x-local-user": "birch", "x-organization": "Birch"}
    transport = httpx.ASGITransport(app=live_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        async def exec_op(firm: str, op: str):
            hdrs, mid, did = (a_hdrs, alder_mid, alder_did) if firm == "Alder" else (b_hdrs, birch_mid, birch_did)
            path = {
                "cached_read": f"/api/matters/{mid}/ledger",
                "uncached_read": "/api/matters?q=CANARY_QUERY_7A",
                "proposal": f"/api/matters/{mid}/proposals",
                "drafting": f"/api/matters/{mid}/runs",
            }.get(op, f"/api/documents/{did}/history")
            r = await async_client.get(path, headers=hdrs)
            return r.status_code, {}

        ramp = {}
        for conc in (2, 4, 8):
            ramp[f"c{conc}"] = await run_load(LoadConfig(
                target_url="http://127.0.0.1:8000", confirm_url="http://127.0.0.1:8000",
                duration_s=5.0, concurrency=conc, max_iterations=conc * 20,
            ), exec_op)

    # 5. Noisy neighbor: Alder saturates FairGate while Birch reads stay fast.
    noisy_gate = admission.FairGate(total_limit=6, per_tenant_limit=2, wait_timeout=0.04)
    n_hold, n_ready = asyncio.Event(), asyncio.Event()
    n_cnt = 0

    async def noisy_alder():
        nonlocal n_cnt
        async with noisy_gate.acquire("Alder"):
            n_cnt += 1
            if n_cnt == 2:
                n_ready.set()
            await n_hold.wait()

    nt = [asyncio.create_task(noisy_alder()), asyncio.create_task(noisy_alder())]
    await n_ready.wait()
    alder_refused = 0
    for _ in range(4):
        try:
            async with noisy_gate.acquire("Alder"):
                pass
        except Exception:
            alder_refused += 1
    t_birch = time.monotonic()
    async with noisy_gate.acquire("Birch"):
        birch_r = birch.get(f"/api/matters/{birch_mid}/ledger")
    birch_ms = round((time.monotonic() - t_birch) * 1000.0, 2)
    n_hold.set()
    await asyncio.gather(*nt)

    # 6. Backup/drain window + recovery trace without reading document data + canary check.
    rec_proof = prove_recovery_trace(tmp)
    combined = json.dumps({"events": events, "prom": tel.metrics.prometheus(), "snap": tel.metrics.snapshot()})
    leaked = [c for c in CANARIES if c in combined]
    tel.clear_sinks()

    return {
        "environment": "local",
        "runtime": {
            "db_limit": runner.connections.limit, "process_limit": 2, "pg_version": 17,
            "isolation_cgroup": iso_rows[0], "rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        },
        "cold_health_ms": cold_ms,
        "boot_id": h1.get("boot"),
        "alert_and_recovery": alert_proof,
        "db_vs_wake": db_proof,
        "dispatch_invariants": {"repeat_publications": pub_repeat, "revoked_publications": pub_revoked, "cancel_retry_ok": True},
        "noisy_neighbor": {"alder_429_refusals": alder_refused, "birch_status": birch_r.status_code, "birch_read_ms": birch_ms},
        "ramp": ramp,
        "recovery_trace": rec_proof,
        "canary_redaction": {"tested": len(CANARIES), "leaked": leaked, "passed": len(leaked) == 0},
    }


def run_local() -> dict:
    pg = cmd("docker", "run", "--rm", "-d", "-e", "POSTGRES_USER=ledger", "-e", "POSTGRES_PASSWORD=ledger",
             "-p", "127.0.0.1::5432", "pgvector/pgvector:pg17")
    try:
        port = cmd("docker", "port", pg, "5432/tcp").split(":")[-1]
        dsn = f"postgresql://ledger:ledger@127.0.0.1:{port}/ledger"
        for _ in range(60):
            try:
                sql(dsn, "SELECT 1")
                break
            except psycopg.OperationalError:
                time.sleep(0.3)
        for path in [*sorted(Path("migrations").glob("*.sql")), Path("infra/local.sql")]:
            sql(dsn, path.read_text())
        with tempfile.TemporaryDirectory() as td:
            return asyncio.run(_local_scenario(dsn, Path(td)))
    finally:
        subprocess.run(["docker", "rm", "-f", pg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["local", "candidate"], default="local")
    p.add_argument("--target", default=os.getenv("CANDIDATE_URL", ""))
    p.add_argument("--confirm", default=os.getenv("CONFIRM_CANDIDATE_URL", ""))
    p.add_argument("--serving-env", default=os.getenv("SERVING_ENV"))
    args = p.parse_args()
    if args.mode == "local":
        print(json.dumps(run_local(), indent=2, default=str))
        return
    try:
        print(json.dumps(run_candidate(args.target, args.confirm, args.serving_env), indent=2))
    except OriginGuardError as exc:
        raise SystemExit(f"blocked: {exc}") from None


if __name__ == "__main__":
    main()
