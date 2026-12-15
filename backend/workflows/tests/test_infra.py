import asyncio
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import uuid4, uuid5

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from backend.core.storage import (
    EditConflict,
    LocalBlobStore,
    commit_edit,
    register_blob,
)
from backend.core.storage.ledger import one
from backend.workflows import runner
from packages.contracts.domain import ClauseAnchor
from packages.contracts.protocols import BlobStore
from packages.contracts.sql import sha256_text


@pytest.mark.asyncio
async def test_blobs(tmp_path, monkeypatch):
    monkeypatch.setenv('LEDGER_ENV', 'local')
    from backend.workflows import server

    store = LocalBlobStore(tmp_path, secret="test")
    assert isinstance(store, BlobStore)
    monkeypatch.setattr(server, "store", store)
    client = TestClient(server.app)
    url = await store.presign_put("abc", content_type="text/plain")
    assert client.put(url, content=b"x").status_code == 403
    assert (
        client.put(
            url, content=b"x", headers={"Content-Type": "text/plain"}
        ).status_code
        == 204
    )
    ref = await store.promote("abc", sha256_text("x"))
    assert client.get(await store.presign_get(ref.sha256)).content == b"x"
    assert (
        client.get(await store.presign_get(ref.sha256, expires_seconds=-1)).status_code
        == 403
    )
    assert all(
        r == ref
        for r in await asyncio.gather(*(store.put_bytes(b"x") for _ in range(8)))
    )
    with pytest.raises(ValueError):
        await store.presign_put("../foo", content_type="text/plain")
    (tmp_path / ref.sha256).write_bytes(b"bad")
    with pytest.raises(ValueError):
        await store.get_bytes(ref.sha256)


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
PARA = "{http://schemas.microsoft.com/office/word/2010/wordml}paraId"


def paragraph(text):
    p = ET.Element(W + "p", {PARA: uuid4().hex[:8]})
    ET.SubElement(ET.SubElement(p, W + "r"), W + "t").text = text
    return p


def anchors(data, *, document_id):
    return [
        ClauseAnchor(
            id=uuid5(document_id, p.get(PARA)),
            para_id=p.get(PARA),
            document_id=document_id,
            text_sha256=sha256_text(p.findtext(".//" + W + "t")),
        )
        for p in ET.fromstring(data)
    ]


def patch(data, anchor, payload):
    body = ET.fromstring(data)
    p = next(p for p in body if p.get(PARA) == anchor.para_id)
    original = p.findtext(".//" + W + "t")
    p.remove(p[0])
    removed = ET.SubElement(p, W + "del")
    ET.SubElement(ET.SubElement(removed, W + "r"), W + "delText").text = original
    inserted = ET.SubElement(p, W + "ins")
    ET.SubElement(ET.SubElement(inserted, W + "r"), W + "t").text = (
        original + payload["text"]
    )
    body.insert(0, paragraph("inserted"))
    return ET.tostring(body)


@pytest_asyncio.fixture
async def case(tmp_path, monkeypatch):
    if "TEST_DATABASE_URL" not in os.environ:
        pytest.skip("Requires migrated test PostgreSQL")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setenv("BLOB_ROOT", str(tmp_path))
    store = LocalBlobStore(tmp_path)
    matter, doc, base = uuid4(), uuid4(), uuid4()
    body = ET.Element(W + "body")
    body.extend(map(paragraph, "ab"))
    data = ET.tostring(body)
    ref = await store.put_bytes(data)
    async with runner.connect() as db:
        await register_blob(db, ref)
        await db.execute("INSERT INTO matters(id,name) VALUES (%s,'test')", (matter,))
        await db.execute(
            """INSERT INTO documents(id,matter_id,filename,role,original_blob_sha256,head_version_id)
            VALUES (%s,%s,'fixture','target_docx',%s,%s)""",
            (doc, matter, ref.sha256, base),
        )
        await db.execute(
            """INSERT INTO document_versions(id,document_id,blob_sha256,version_num)
            VALUES (%s,%s,%s,1)""",
            (base, doc, ref.sha256),
        )
        for i, a in enumerate(anchors(data, document_id=doc)):
            await db.execute(
                """INSERT INTO clause_anchors(id,document_id,para_id,text_sha256,section_path)
                VALUES (%s,%s,%s,%s,%s)""",
                (a.id, doc, a.para_id, a.text_sha256, str(i)),
            )
    return matter, doc


async def edit(doc, i, workflow, text):
    store = LocalBlobStore(os.environ["BLOB_ROOT"])
    async with runner.connect() as db:
        base = await one(
            db,
            "SELECT * FROM document_versions WHERE document_id=%s AND version_num=1",
            doc,
        )
    data = await store.get_bytes(base["blob_sha256"])
    return await commit_edit(
        os.environ["DATABASE_URL"],
        store,
        workflow_id=workflow,
        section_id=str(i),
        base_version_id=base["id"],
        anchor=anchors(data, document_id=doc)[i],
        payload={"text": text},
        extract_anchors=anchors,
        apply=patch,
    )


async def assert_head(doc):
    async with runner.connect() as db:
        head = await one(
            db,
            """SELECT v.* FROM document_versions v JOIN documents d
            ON v.id=d.head_version_id WHERE d.id=%s""",
            doc,
        )
    data = await LocalBlobStore(os.environ["BLOB_ROOT"]).get_bytes(head["blob_sha256"])
    assert head["version_num"] == 3
    body = ET.fromstring(data)
    assert len(list(body.iter(W + "ins"))) == len(list(body.iter(W + "del"))) == 2
    assert [p.text for p in body.iter(W + "t")] == ["inserted", "inserted", "a!", "b!"]


@pytest.mark.asyncio
async def test_e14(case):
    _, doc = case
    x, y = str(uuid4()), str(uuid4())
    a, b = await asyncio.gather(edit(doc, 0, x, "!"), edit(doc, 1, y, "!"))
    assert a == await edit(doc, 0, x, "!")
    assert a.result_version_id != b.result_version_id
    await assert_head(doc)
    with pytest.raises(EditConflict) as err:
        await edit(doc, 0, y, "?")
    assert err.value.status_code == 409
    await assert_head(doc)


@pytest.mark.asyncio
async def test_same_clause_race(case):
    _, doc = case
    results = await asyncio.gather(
        edit(doc, 0, str(uuid4()), "win"),
        edit(doc, 0, str(uuid4()), "race"),
        return_exceptions=True,
    )
    assert sum(isinstance(r, EditConflict) for r in results) == 1
    async with runner.connect() as db:
        row = await one(
            db, "SELECT count(*) n FROM document_versions WHERE document_id=%s", doc
        )
        assert row["n"] == 2


async def crash_handler(*, run, section_id, **kwargs):
    await edit(run.target_document_id, int(section_id), run.workflow_id, "!")
    flag = Path(os.environ["BLOB_ROOT"]) / "kill"
    if section_id == "1" and not flag.exists():
        flag.touch()
        await asyncio.sleep(120)


@pytest.mark.asyncio
async def test_e13(case, monkeypatch, tmp_path):
    matter, doc = case
    monkeypatch.setenv(
        "SECTION_HANDLER", "backend.workflows.tests.test_infra:crash_handler"
    )
    monkeypatch.setenv("TEMPORAL_QUEUE", str(doc))
    monkeypatch.setattr(runner, "QUEUE", str(doc))
    client = runner.Orchestrator()
    run = await client.start_drafting_run(matter_id=matter, target_document_id=doc)

    async def worker_until(predicate):
        worker = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "backend.workflows.worker"
        )
        try:
            async with asyncio.timeout(55):
                while not predicate(await client.get_run_status(run.id)):
                    assert worker.returncode is None
                    await asyncio.sleep(0.25)
        finally:
            if worker.returncode is None:
                worker.kill()
            await worker.wait()

    await worker_until(lambda r: (tmp_path / "kill").exists())
    await worker_until(lambda r: r.status == "COMPLETED")
    await assert_head(doc)
