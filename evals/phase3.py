"""Isolated synthetic HTTP, policy, populated upgrade and pg_dump restore rehearsal."""

import asyncio
import hashlib
import json
import logging
import os
import resource
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
import psycopg
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from backend import access, ops
from backend.workflows.jobs import advance
from backend.workflows.runner import connect


def command(*args, data=None):
    return subprocess.run(
        ["docker", *args], input=data, stdout=subprocess.PIPE, check=True
    ).stdout


def sql(query, params=()):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        cur = db.execute(query, params)
        return cur.fetchall() if cur.description else None


async def transaction(fn, *args):
    async with connect() as db:
        return await fn(db, *args)


def op(fn, *args):
    return asyncio.run(transaction(fn, *args))


def create(client, name):
    return (
        client.post(
            "/api/matters",
            json={"name": name, "metadata_json": {"expected_sources": ["absent.pdf"]}},
        )
        .raise_for_status()
        .json()["matter"]["id"]
    )


def assign(client, mid, person, role):
    return client.put(
        f"/api/admin/{mid}/assignments/{person}?role={role}"
    ).raise_for_status()


def upload(client, mid, data, role="target_docx", other=None):
    base = f"/api/matters/{mid}"
    meta = {
        "filename": "synthetic." + role.split("_")[1],
        "role": role,
        "sha256": hashlib.sha256(data).hexdigest(),
        "byte_size": len(data),
    }
    ticket = client.post(base + "/upload-url", json=meta).raise_for_status().json()
    url = ticket["upload_url"]
    headers = ticket["required_headers"]
    if other:
        assert other.put(url, headers=headers, content=data).status_code == 404
        assert client.put(url, headers=headers, content=b"wrong").status_code == 422
    client.put(url, headers=headers, content=data).raise_for_status()
    if other:
        client.put(url, headers=headers, content=data).raise_for_status()
    body = dict(meta, storage_uri=ticket["storage_uri"])
    result = client.post(base + "/documents", json=body).raise_for_status().json()
    assert (
        client.post(base + "/documents", json=body).json()["version"]["id"]
        == result["version"]["id"]
    )
    return result["document"]


def r2_upload(app, client, mid, data):
    """Exercise the durable proxy, including duplicate immutable writes, without a cloud key."""
    import boto3
    from botocore.stub import Stubber

    from backend.core.storage import R2BlobStore

    sdk = boto3.client(
        "s3",
        region_name="auto",
        endpoint_url="https://storage.invalid",
        aws_access_key_id="fake",
        aws_secret_access_key="fake",
    )
    bucket = "test"
    params = {"Bucket": bucket, "Key": hashlib.sha256(data).hexdigest()}
    put = {
        **params,
        "Body": data,
        "ContentType": "application/octet-stream",
        "IfNoneMatch": "*",
    }
    service = app.state.db.services
    with (
        Stubber(sdk) as stub,
        patch.object(service, "bucket", bucket),
        patch.object(service, "blobs", R2BlobStore(bucket, sdk)),
    ):
        stub.add_response("put_object", {}, put)
        stub.add_response("get_object", {"Body": BytesIO(data)}, params)
        stub.add_client_error(
            "put_object",
            "PreconditionFailed",
            http_status_code=412,
            expected_params=put,
        )
        for _ in range(3):
            stub.add_response("get_object", {"Body": BytesIO(data)}, params)
        result = upload(client, mid, data, "source_docx")
        assert client.get("/api/download/" + result["head_version_id"]).content == data
        stub.assert_no_pending_responses()
    return result


def queue(client, mid, did, mode="audit_only", **extra):
    key = {"Idempotency-Key": str(uuid4())}

    def start():
        return (
            client.post(
                f"/api/matters/{mid}/runs",
                json={"target_document_id": did, "mode": mode, **extra},
                headers=key,
            )
            .raise_for_status()
            .json()["run"]["id"]
        )

    rid = start()
    assert rid == start()
    return rid


async def revoke_stream(app, rid, revoke):
    started = asyncio.Event()
    sent = []

    async def send(event):
        sent.append(event)
        if event["type"] == "http.response.start":
            started.set()

    async def receive():
        await asyncio.Future()

    scope = {
        "type": "http",
        "method": "GET",
        "path": f"/api/runs/{rid}/events",
        "query_string": b"",
        "headers": [(b"x-local-user", b"counsel")],
        "http_version": "1.1",
        "scheme": "http",
    }
    stream = asyncio.create_task(app(scope, receive, send))
    await asyncio.wait_for(started.wait(), 3)
    assert sent[0]["status"] == 200
    await asyncio.sleep(0.08)
    before = time.monotonic()
    await asyncio.to_thread(revoke)
    await asyncio.wait_for(stream, 2)
    assert not sent[-1].get("more_body")
    return round(time.monotonic() - before, 3)


def signed_check(app):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issuer = "https://identity.invalid"
    sql("UPDATE principals SET issuer=%s WHERE subject='viewer'", (issuer,))
    now = int(time.time())
    with (
        patch.dict(
            os.environ,
            LEDGER_ENV="staging",
            ACCESS_ISSUER=issuer,
            ACCESS_AUD="workbench",
            PUBLIC_URL="https://ui.invalid",
        ),
        patch.object(access, "keyset") as keys,
    ):
        keys.return_value.get_signing_key_from_jwt.return_value = SimpleNamespace(
            key=key.public_key()
        )
        client = TestClient(app, headers={"x-local-user": "partner"})
        assert client.get("/api/me").status_code == 401
        for audience, code in [("other", 401), ("workbench", 200)]:
            token = jwt.encode(
                {
                    "iss": issuer,
                    "sub": "viewer",
                    "aud": audience,
                    "iat": now,
                    "exp": now + 60,
                },
                key,
                algorithm="RS256",
            )
            res = client.get("/api/me", headers={"cf-access-jwt-assertion": token})
            assert res.status_code == code
            if code == 200:
                assert res.json()["name"] == "Viewer"
    sql("UPDATE principals SET issuer='local' WHERE subject='viewer'")


def mixed_load(client, mid, did, span, other, other_mid, data):
    from backend.workflows.runner import connections

    def audit_job():
        rid = queue(client, mid, did)
        return asyncio.run(advance(UUID(rid), 0))

    timings = []
    with ThreadPoolExecutor(2) as pool:
        ingest = pool.submit(upload, other, other_mid, data, "source_docx")
        draft = pool.submit(audit_job)
        for path in [span, f"/api/documents/{did}/versions/1/review"] * 20:
            start = time.monotonic()
            client.get(path).raise_for_status()
            timings.append(round(1000 * (time.monotonic() - start), 1))
        assert draft.result() and ingest.result()
    timings.sort()
    return {
        "read_count": len(timings),
        "p50_ms": timings[19],
        "p95_ms": timings[37],
        "db_peak": connections.peak,
        "api_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


def restart_after_advice(rid, boundary="advised"):
    # Separate worker processes, using the same step entry point as Temporal.
    script = """
import asyncio, sys
from uuid import UUID
from backend.workflows import jobs

async def pause(stage):
    if stage == sys.argv[2]:
        print('saved', flush=True)
        await asyncio.sleep(120)

original = jobs.word_section

async def journal(*args):
    result = await original(*args)
    await pause('researched')
    return result

if sys.argv[2] == 'reuse':
    from backend.core.agent import tasks

    def forbid(*args):
        raise AssertionError('Accepted task ran again')

    tasks.task = forbid

jobs.word_section = journal
jobs.barrier = pause
assert not asyncio.run(jobs.advance(UUID(sys.argv[1]), 0))
"""
    args = [sys.executable, "-c", script, rid]
    with subprocess.Popen([*args, boundary], stdout=subprocess.PIPE) as worker:
        try:
            import select

            assert select.select([worker.stdout], [], [], 45)[0]
            assert worker.stdout.readline().strip() == b"saved"
        finally:
            worker.kill()
            worker.wait()
    check = "SELECT attempt,result FROM inference_calls WHERE run_id=%s"
    saved = sql(check, (rid,))
    assert len(saved) == 1 and saved[0][1]["answer"]
    resume = "resume"
    if boundary == "researched":
        sections, = sql("SELECT plan->'word_sections' FROM run_snapshots WHERE run_id=%s", (rid,))
        result, = sections[0].values()
        assert "proposal" in result
        resume = "reuse"
    subprocess.run([*args, resume], check=True, timeout=60)
    assert sql(check, (rid,)) == saved


def recovered_word_task(client):
    from backend.core.word.oracle import accept_all, reject_agent_only
    from backend.workflows.jobs import advance
    from evals.lifecycle import word

    mid = create(client, "Research recovery")
    original = word("Escrow period: [term].")
    did = upload(client, mid, original)["id"]
    upload(client, mid, word("Escrow period: 19 months."), "source_docx")
    rid = queue(client, mid, did, "full", instruction="Fill the escrow period.")
    restart_after_advice(rid, "researched")
    assert asyncio.run(advance(UUID(rid), 1))
    assert asyncio.run(advance(UUID(rid), 1))
    history = client.get(f"/api/documents/{did}/history").raise_for_status().json()
    assert len(history["versions"]) == 2
    after = client.get("/api/download/" + history["head"]).raise_for_status().content
    assert accept_all(after) == "Escrow period: 19 months."
    assert reject_agent_only(after) == accept_all(original)


def local_restore(root, pg, backup):
    control = json.loads(json.dumps(op(ops.control), default=str))
    t = time.monotonic()
    command("exec", pg, "createdb", "-U", "ledger", "restored")
    command(
        "exec",
        "-i",
        pg,
        "pg_restore",
        "-U",
        "ledger",
        "-e",
        "-d",
        "restored",
        data=backup,
    )
    os.environ["DATABASE_URL"] = (
        os.environ["DATABASE_URL"].rsplit("/", 1)[0] + "/restored"
    )
    os.environ["BLOB_ROOT"] = str(root / "copy")
    sql("UPDATE organizations SET provider='private' WHERE org='Birch'")
    op(ops.guard, control)
    assert sql("SELECT provider FROM organizations WHERE org='Birch'") == [("disabled",)]
    store = ops.blob_store()
    op(ops.recover, store, root / "objects")
    assert op(ops.reconcile) == 2
    return t, store


def scenario(root, pg, drill=None):
    from backend.app import app
    from evals.lifecycle import save_branch, word

    signed_check(app)

    def user(subject, org="Alder"):
        return TestClient(app, headers={"x-local-user": subject, "x-organization": org})

    partner, counsel, viewer, admin, joint = map(
        user, ["partner", "counsel", "viewer", "admin", "joint"]
    )
    birch = user("birch", "Birch")
    alder, secret, other = (
        create(partner, "Alder public"),
        create(partner, "Alder restricted"),
        create(birch, "Birch"),
    )

    def person(c):
        return c.get("/api/me").raise_for_status().json()["principal"]

    for client, role in [
        (counsel, "contributor"),
        (viewer, "viewer"),
        (joint, "viewer"),
    ]:
        assign(admin, alder, person(client), role)
    assign(birch, other, person(joint), "contributor")
    for client, expected in [
        (partner, [alder, secret]),
        (joint, [alder]),
        (counsel, [alder]),
        (admin, []),
        (user("joint", "Birch"), [other]),
    ]:
        result = client.get("/api/matters").raise_for_status()
        assert {r["id"] for r in result.json()} == set(expected)
        assert "no-store" in result.headers["cache-control"]
    assert counsel.get("/api/matters?q=restricted").json() == []
    assert viewer.post("/api/matters", json={"name": "x"}).status_code == 403
    for mid in (secret, other):
        for route in ("inventory", "ledger", "closing-issues", "runs"):
            assert counsel.get(f"/api/matters/{mid}/{route}").status_code == 404

    data = word("Evidence sentence.")
    source = upload(counsel, alder, data, "source_docx", partner)
    shared = r2_upload(app, birch, other, data)
    target = upload(counsel, alder, word("Draft terms."))
    pdf = BytesIO()
    canvas = Canvas(pdf)
    canvas.drawString(100, 700, "Synthetic PDF evidence.")
    canvas.save()
    exhibit = upload(counsel, alder, pdf.getvalue(), "source_pdf")

    source_vid = source["head_version_id"]
    [(raw,)] = sql("SELECT projection FROM version_indexes WHERE version_id=%s", (source_vid,))
    sid = json.loads(raw)["spans"][0]["id"]
    span = f"/api/sources/{source_vid}/spans/{sid}"
    assert birch.get(span).status_code == 404
    assert counsel.get(span, params={"quote": "Evidence sentence."}).status_code == 200
    assert counsel.get(span, params={"quote": "CANARY-LEGAL-TEXT"}).status_code == 422
    did = target["id"]
    load = mixed_load(counsel, alder, did, span, birch, other, data)
    vid = target["head_version_id"]
    base = "/api/matters/" + alder
    doc = "/api/documents/" + did
    issue = partner.get(base + "/ledger").json()["issues"][0]["id"]
    resolve = f"/api/issues/{issue}/resolve"
    assert (
        counsel.post(
            resolve, json={"resolution_note": "OK", "resolved_by": "impostor"}
        ).json()["issue"]["resolution_json"]["resolved_by"]
        == "Counsel"
    )
    config = (
        counsel.post(
            "/api/editor/config",
            json={"document_id": did, "mode": "edit", "user_name": "spoof"},
        )
        .raise_for_status()
        .json()["config"]
    )
    assert config["editorConfig"]["user"]["name"] == "Counsel"
    link = config["document"]["url"]
    assert partner.get(link).status_code == 200
    save_branch(partner, app, did, word("Amended terms."))
    branch = partner.get(doc + "/history").json()["versions"][-1]["id"]
    rid = queue(counsel, alder, did, instruction="CANARY: revoked")
    run = "/api/runs/" + rid
    assert "inputs" not in viewer.get(run + "/report").json()
    assert "inputs" in partner.get(run + "/report").json()
    snap = "SELECT (SELECT count(*) FROM document_versions),(SELECT count(*) FROM run_events),(SELECT count(*) FROM workflow_runs)"
    before = sql(snap)
    for path in [
        run,
        run + "/report",
        run + "/events",
        doc + "/history",
        doc + "/versions/1/review",
        "/api/download/" + vid,
        "/api/branches/" + branch,
    ]:
        assert birch.get(path).status_code == 404
        assert admin.get(path).status_code == 404
    for path in [
        run + "/cancel",
        run + "/retry",
        base + "/runs",
        base + "/upload-url",
        doc + "/exports",
        doc + "/edits",
        resolve,
        "/api/branches/" + branch,
    ]:
        assert viewer.post(path, json={}).status_code == 403
    assert before == sql(snap)
    pid = person(counsel)
    latency = asyncio.run(
        revoke_stream(app, rid, lambda: assign(admin, alder, pid, "revoke"))
    )
    assert counsel.get(run + "/events").status_code == 404
    assert partner.get(link).status_code == 404
    payload = {
        "key": config["document"]["key"],
        "status": 2,
        "url": "https://editor.invalid/cache/test",
    }
    token = jwt.encode(
        {"payload": payload}, os.environ["ONLYOFFICE_JWT_SECRET"], algorithm="HS256"
    )
    assert (
        partner.post(
            "/api/editor/callback",
            json=payload,
            headers={"Authorization": "Bearer " + token},
        ).status_code
        == 404
    )
    assign(admin, alder, pid, "viewer")
    assert counsel.post(run + "/cancel").status_code == 403
    assert asyncio.run(advance(UUID(rid), 0))
    assert partner.get(run).json()["run"]["status"] == "FAILED"
    assert not sql("SELECT 1 FROM inference_calls WHERE run_id=%s", (rid,))
    assert partner.get("/api/download/" + vid).status_code == 200
    sql("UPDATE organizations SET retention_days=0 WHERE org='Alder'")
    sql("UPDATE ownership SET held=true WHERE matter_id=%s", (alder,))
    assert not op(ops.purge, UUID(alder))
    changed = queue(partner, alder, did, "full", instruction="Check new terms")
    assert not asyncio.run(advance(UUID(changed), 0))
    upload(partner, alder, word("Changed evidence."), "source_docx")
    assert asyncio.run(advance(UUID(changed), 1))
    assert partner.get("/api/runs/" + changed).json()["run"]["status"] == "FAILED"
    assert not sql("SELECT 1 FROM audit_log WHERE action='published' AND resource=%s", (changed,))
    queued = queue(partner, alder, did)
    # Reapply the additive migration to populated, unassigned Phase 2-shaped work.
    sql("DELETE FROM ownership WHERE matter_id=%s", (alder,))
    sql(
        "UPDATE run_snapshots SET grant_id=NULL,initiator=NULL WHERE run_id=%s",
        (queued,),
    )
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
        db.execute(Path("migrations/004_access.sql").read_text())
    assert partner.get(doc + "/history").status_code == 404
    op(ops.adopt, "Alder", UUID(alder), UUID(person(partner)))
    assert partner.get(doc + "/history").json()["versions"][-1]["id"] == branch
    sql("UPDATE ownership SET held=true WHERE matter_id=%s", (alder,))
    sql("UPDATE run_snapshots SET dispatched_at=now() WHERE run_id=%s", (queued,))
    sql(
        """UPDATE workflow_runs SET created_at=now()-interval '2 minutes',
        updated_at=now()-interval '15 minutes' WHERE id=%s""",
        (queued,),
    )
    assert any(row["alert"] for row in op(ops.status)["jobs"])
    policy = partner.get("/api/me").json()["policy"]
    assert policy["text"] == policy["ocr"] == "replay"
    assert partner.post(
        base + "/runs",
        params={"policy_revision": policy["revision"] - 1},
        json={"target_document_id": did, "instruction": "CANARY"},
    ).status_code == 409
    stale = queue(partner, alder, did, instruction="CANARY")
    sql("UPDATE organizations SET provider='remote' WHERE org='Alder'")
    assert asyncio.run(advance(UUID(stale), 0))
    route = "/api/runs/" + stale
    assert partner.get(route).json()["run"]["status"] == "FAILED"
    assert partner.post(route + "/retry").status_code == 409
    sql("UPDATE organizations SET provider='offline' WHERE org='Alder'")
    cancelled = queue(partner, alder, did, instruction="CANARY")
    partner.post("/api/runs/" + cancelled + "/cancel").raise_for_status()
    assert asyncio.run(advance(UUID(cancelled), 0))
    assert not sql(
        "SELECT 1 FROM inference_calls WHERE result IS NOT NULL AND run_id IN (%s,%s)",
        (stale, cancelled),
    )
    retry = partner.post("/api/runs/" + cancelled + "/retry").raise_for_status().json()
    assert retry["id"] != cancelled
    saved = partner.get("/api/runs/" + retry["id"] + "/report").json()
    assert saved["inputs"]["request"]["instruction"] == "CANARY"
    assert asyncio.run(advance(UUID(retry["id"]), 0))

    done = queue(partner, alder, did, instruction="CANARY: check dates")
    assert asyncio.run(advance(UUID(done), 0))
    report = partner.get("/api/runs/" + done + "/report").raise_for_status().json()
    assert report["advisory"].startswith("Check the instruction")
    assert not sql(
        "SELECT 1 FROM run_events WHERE redacted_payload_json::text LIKE %s", ("%CANARY%",)
    )
    instruction = "CANARY: check dates"
    second = upload(birch, other, word("Draft terms."))
    sql("UPDATE organizations SET provider='disabled' WHERE org='Birch'")
    before = sql("SELECT count(*) FROM inference_calls")
    denied = birch.post(
        f"/api/matters/{other}/runs",
        json=dict(target_document_id=second["id"], instruction=instruction),
    )
    assert denied.status_code == 403
    assert sql("SELECT count(*) FROM inference_calls") == before
    partial = queue(partner, alder, did, "full", instruction=instruction)
    restart_after_advice(partial)
    assert partner.get("/api/runs/" + partial + "/report").json()["checkpoint"] == 1
    assign(admin, alder, pid, "viewer")
    if drill:
        drill.capture(root, pg, partner, alder)
    else:
        backup = command("exec", pg, "pg_dump", "-U", "ledger", "-Fc", "ledger")
        op(ops.archive, ops.blob_store(), root / "objects")
    assign(admin, alder, pid, "revoke")
    assert op(ops.purge, UUID(secret))
    if drill:
        t, store = drill.restore(root, partner, alder)
    else:
        t, store = local_restore(root, pg, backup)
    app.state.db.services.blobs = store
    from backend.processing import isolated_ingest

    app.state.db.services.ingest = isolated_ingest(store)
    if drill:
        drill.check(partner, alder, done)
    assert not op(ops.purge, UUID(alder))
    assert counsel.get(doc + "/history").status_code == 404
    assert partner.get("/api/matters/" + secret + "/inventory").status_code == 404
    assert partner.get(doc + "/history").json()["versions"][-1]["id"] == branch
    assert partner.get(base + "/ledger").json()["issues"][0]["state"] == "RESOLVED"
    assert partner.get("/api/runs/" + done).json()["run"]["status"] == "COMPLETED"
    assert asyncio.run(advance(UUID(queued), 0))
    assert not asyncio.run(advance(UUID(partial), 0))
    with ThreadPoolExecutor(2) as pool:
        publication = pool.submit(asyncio.run, advance(UUID(partial), 1))
        op(ops.collect, store, True)
        assert publication.result()
    assert asyncio.run(advance(UUID(partial), 1))
    assert sql(
        "SELECT count(*) FROM audit_log WHERE action='published' AND resource=%s",
        (partial,),
    ) == [(1,)]
    alerts = [row for row in op(ops.status)["jobs"] if row["alert"]]
    assert not alerts, alerts
    assert partner.get(span, params={"quote": "Evidence sentence."}).status_code == 200
    exported = (
        partner.post(
            "/api/documents/" + exhibit["id"] + "/exports",
            json={"target_format": "docx", "version_id": exhibit["head_version_id"]},
        )
        .raise_for_status()
        .json()
    )
    assert partner.get(exported["download_url"]).content.startswith(b"PK")
    assert not sql("SELECT seq FROM audit_log WHERE action LIKE '%%CANARY%%'")
    assert partner.get("/api/download/" + source_vid).content == data
    if drill:
        drill.finish()
    elapsed = round(time.monotonic() - t, 2)
    orphan = asyncio.run(store.put_bytes(b"uncommitted"))
    op(ops.collect, store, True)
    assert asyncio.run(store.exists(orphan.sha256))
    sql("UPDATE ownership SET held=false WHERE matter_id=%s", (alder,))
    if drill:
        drill.erase(alder)
    else:
        assert op(ops.purge, UUID(alder))
    sql("UPDATE blob_leases SET expires=now()-interval '1 minute'")
    gc = op(ops.collect, store, True)
    assert not asyncio.run(store.exists(orphan.sha256))
    assert birch.get("/api/download/" + shared["head_version_id"]).content == data
    assert partner.get("/api/download/" + vid).status_code == 404
    recovered_word_task(partner)
    print(
        json.dumps(
            {
                "status": "PASS",
                "sse_stop_s": latency,
                "restore_s": elapsed,
                "gc": gc,
                "mixed": load,
                **({"recovery": drill.report} if drill else {}),
            }
        )
    )


def main(drill=None):
    pg = (
        command(
            "run",
            "--rm",
            "-d",
            "-e",
            "POSTGRES_USER=ledger",
            "-e",
            "POSTGRES_PASSWORD=ledger",
            "-p",
            "127.0.0.1::5432",
            "pgvector/pgvector:pg16",
        )
        .decode()
        .strip()
    )
    try:
        port = command("port", pg, "5432/tcp").decode().strip().split(":")[-1]
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.update(
                DATABASE_URL=f"postgresql://ledger:ledger@127.0.0.1:{port}/ledger",
                USE_DURABLE_WORKFLOWS="1",
                LEDGER_ENV="local",
                BLOB_ROOT=tmp + "/blobs",
                EVAL_MODE="offline",
                ONLYOFFICE_PUBLIC_URL="https://editor.invalid",
                EDITOR_API_URL="http://testserver",
                ONLYOFFICE_JWT_SECRET=uuid4().hex,
                STORAGE_MODE="local",
            )
            for _ in range(60):
                try:
                    sql("SELECT 1")
                    break
                except psycopg.OperationalError:
                    time.sleep(0.5)
            for path in [
                *sorted(Path("migrations").glob("*.sql")),
                Path("infra/local.sql"),
            ]:
                with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
                    db.execute(path.read_text())
            output = StringIO()
            logger = logging.getLogger("uvicorn.error")
            logger.setLevel(logging.INFO)
            logger.addHandler(logging.StreamHandler(output))
            scenario(Path(tmp), pg, drill)
            assert "action=span" in output.getvalue()
            assert all(
                value not in output.getvalue()
                for value in (
                    "CANARY",
                    "synthetic.docx",
                    "quote=",
                    "ticket=",
                    "Evidence sentence.",
                    os.environ["ONLYOFFICE_JWT_SECRET"],
                )
            )
    finally:
        command("stop", pg)


if __name__ == "__main__":
    main()
