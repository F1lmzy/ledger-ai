"""Synthetic queue rehearsal. Explicit opt-in, fresh PG, no external data or OCR."""

import asyncio
import os
import time
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import HTTPException

from backend.api import create_app, ingestions
from backend.api.state import Services
from backend.core.ledger import IndexedDocument
from backend.core.storage.blobs import LocalBlobStore
from evals.upgrade import MIGRATIONS, PG, docker, migrate

pytestmark = pytest.mark.skipif(os.getenv("TEST_INGESTION_PG") != "1", reason="requires Docker")
SECRET = "synthetic-step-token-for-tests-only"
AUTH = {"Authorization": "Bearer " + SECRET}
DATA = b"synthetic document"


@pytest.fixture(scope="module")
def pg():
    container = docker("run", "--rm", "-d", "-e", "POSTGRES_PASSWORD=synthetic",
                       "-p", "127.0.0.1::5432", PG).decode().strip()
    try:
        port = docker("port", container, "5432/tcp").decode().strip().split(":")[-1]
        owner = f"postgresql://postgres:synthetic@127.0.0.1:{port}/postgres"
        for _ in range(60):
            try:
                with psycopg.connect(owner) as db:
                    db.execute("CREATE ROLE runtime LOGIN PASSWORD 'synthetic'")
                break
            except psycopg.OperationalError:
                time.sleep(0.25)
        migrate(owner, [*MIGRATIONS, Path("infra/local.sql")])
        docker(
            "exec", "-i", container, "psql", "-X", "-v", "ON_ERROR_STOP=1",
            "-v", "runtime=runtime", "-U", "postgres",
            data=Path("infra/runtime.sql").read_bytes(),
        )
        with psycopg.connect(owner, autocommit=True) as db:
            yield owner.replace("//postgres:", "//runtime:"), db
    finally:
        docker("stop", container)


async def index(doc, data):
    assert data == DATA
    if doc.filename == "bad.docx":
        raise HTTPException(422)
    return IndexedDocument(doc)


@pytest.fixture
def app(pg, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", pg[0])
    monkeypatch.setenv("USE_DURABLE_WORKFLOWS", "1")
    monkeypatch.setenv("LEDGER_ENV", "local")
    monkeypatch.setenv("STEP_TOKEN", SECRET)
    monkeypatch.setenv("ASYNC_INGESTION", "1")
    return create_app(Services(
        ingest=index, blobs=LocalBlobStore(tmp_path), workflows=SimpleNamespace(persistent=True),
        editor_url="https://office.invalid", api_url="https://test", editor_secret="x" * 40,
    ))


async def stage(client, base, name="test.docx"):
    spec = dict(filename=name, content_type="application/octet-stream",
                byte_size=len(DATA), sha256=sha256(DATA).hexdigest(), role="target_docx")
    ticket = (await client.post(base + "/upload-url", json=spec)).raise_for_status().json()
    headers = {**ticket["required_headers"], "Prefer": "respond-async"}
    url = ticket["upload_url"]
    assert (await client.put(url, content=b"x" * len(DATA), headers=headers)).status_code == 422
    for _ in range(2):
        res = await client.put(url, content=DATA, headers=headers)
        assert res.status_code == 202, res.text
    body = dict(spec, storage_uri=ticket["storage_uri"], mime_type=spec["content_type"])
    assert (await client.post(base + "/documents", json=body)).status_code == 409
    return res.json()["token"]


async def matter(client):
    response = await client.post("/api/matters", json={"name": "synthetic"})
    return "/api/matters/" + response.raise_for_status().json()["matter"]["id"]


@pytest.mark.asyncio
async def test_recovery_race_and_editor(app, pg, monkeypatch):
    db = pg[1]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as c:
        base = await matter(c)
        token = await stage(c, base)
        url = "/_internal/ingest/" + token
        assert (await c.post(url)).status_code == 403
        db.execute("UPDATE upload_tickets SET ingest_notified=now()-interval '6 min' WHERE token=%s",
                   (token,))
        assert token in (await c.get("/_internal/ingest/due", headers=AUTH)).json()
        results = await asyncio.gather(c.post(url, headers=AUTH), c.post(url, headers=AUTH))
        assert sorted(r.json()["outcome"] for r in results) == ["ready", "skipped"]
        progress = (await c.get(base + "/ingestions")).json()
        assert len(progress) == 1 and progress[0]["state"] == "ready"
        assert (await c.get(base + "/ingestions", headers={"x-local-user": "viewer"})).status_code == 404
        docs = (await c.get(base + "/inventory")).json()["documents"]
        assert len(docs) == 1 and docs[0]["id"] == progress[0]["document_id"]

        async def forbidden(**kwargs):
            raise AssertionError("unexpected workspace load")

        monkeypatch.setattr(app.state.db, "workspace", forbidden)
        assert (await c.get(base + "/proposals")).json() == {"proposals": []}
        payload = {"document_id": docs[0]["id"]}
        wrong = dict(payload, version_id=str(uuid4()))
        assert (await c.post("/api/editor/config", json=wrong)).status_code == 404
        config = (await c.post("/api/editor/config", json=payload)).raise_for_status().json()
        source = config["config"]["document"]["url"]
        assert (await c.get(source)).content == DATA
        db.execute("DELETE FROM assignments WHERE matter_id=%s", (base.split("/")[-1],))
        assert (await c.get(source)).status_code == 404


@pytest.mark.asyncio
async def test_lease_revocation_and_poison_document(app, pg):
    db = pg[1]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as c:
        base = await matter(c)
        bad = await stage(c, base, "bad.docx")
        path = "/_internal/ingest/"
        assert (await c.post(path + bad, headers=AUTH)).json()["outcome"] == "unsuccessful"
        assert (await c.post(path + bad, headers=AUTH)).json()["outcome"] == "skipped"
        token = await stage(c, base)
        db.execute("""UPDATE upload_tickets SET ingest_state='running',ingest_attempt=1,
                   ingest_after=now()-interval '1 minute' WHERE token=%s""", (token,))
        assert (await c.post(path + token, headers=AUTH)).json()["outcome"] == "ready"
        revoked = await stage(c, base)
        db.execute("DELETE FROM assignments WHERE matter_id=%s", (base.split("/")[-1],))
        await c.post(path + revoked, headers=AUTH)
        assert db.execute("SELECT ingest_state,result FROM upload_tickets WHERE token=%s",
                          (revoked,)).fetchone() == ("failed", None)


@pytest.mark.asyncio
async def test_batch_overlaps_processing_and_serializes_same_matter_publication(app, pg):
    active = peak = 0

    async def stagger(doc, data):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return await index(doc, data)

    app.state.db.services.ingest = stagger
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as c:
        base = await matter(c)
        tokens = []
        for i in range(0, 30, 3):
            jobs = [stage(c, base, f"input-{n}.docx") for n in range(i, i + 3)]
            tokens.extend(await asyncio.gather(*jobs))
        assert (await c.get(base + "/inventory")).json()["documents"] == []

        async def worker(batch):
            for token in batch:
                res = await c.post("/_internal/ingest/" + token, headers=AUTH)
                assert res.json()["outcome"] == "ready"

        await asyncio.gather(worker(tokens[::2]), worker(tokens[1::2]))
        assert peak == 2
        jobs = (await c.get(base + "/ingestions")).json()
        assert len(jobs) == 30 and all(j["state"] == "ready" for j in jobs)
        assert len({j["document_id"] for j in jobs}) == 30
        assert len((await c.get(base + "/inventory")).json()["documents"]) == 30


@pytest.mark.asyncio
async def test_late_delivery_expiry_and_retry_ceiling(app, pg, monkeypatch):
    db = pg[1]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as c:
        base = await matter(c)
        token = await stage(c, base)
        url = "/_internal/ingest/" + token
        original = ingestions.process

        async def lose_lease(store, ticket):
            db.execute("UPDATE upload_tickets SET ingest_attempt=2 WHERE token=%s", (token,))
            await original(store, ticket)

        monkeypatch.setattr(ingestions, "process", lose_lease)
        await c.post(url, headers=AUTH)
        assert db.execute("SELECT ingest_state,result FROM upload_tickets WHERE token=%s",
                          (token,)).fetchone() == ("running", None)
        assert (await c.get(base + "/inventory")).json()["documents"] == []

        async def transient(store, ticket):
            raise TimeoutError

        monkeypatch.setattr(ingestions, "process", transient)
        retry = await stage(c, base)
        retry_url = "/_internal/ingest/" + retry
        assert (await c.post(retry_url, headers=AUTH)).json()["outcome"] == "retry"
        assert (await c.post(retry_url, headers=AUTH)).json()["outcome"] == "skipped"
        db.execute("UPDATE upload_tickets SET ingest_after=now() WHERE token=%s", (token,))
        await c.post(url, headers=AUTH)
        assert db.execute("SELECT ingest_state,ingest_attempt FROM upload_tickets WHERE token=%s",
                          (token,)).fetchone() == ("failed", 3)
        expired = await stage(c, base)
        db.execute("UPDATE upload_tickets SET expires=now() WHERE token=%s", (expired,))
        assert await ingestions.claim(expired) is None
