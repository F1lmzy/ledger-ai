"""Request-local domain objects, immutable indexes and short PostgreSQL commits."""

import asyncio

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from backend.core.ledger import IndexedDocument
from backend.core.storage.ledger import one, register_blob
from backend.workflows.runner import connect
from packages.contracts import api as a
from packages.contracts import domain as d

from .state import State

INDEX = TypeAdapter(IndexedDocument)


def compact(item):
    # Preserve page boundaries for verification; only navigation needs glyph coordinates.
    import json
    from itertools import groupby

    pages = {
        i: [
            (page, sum(1 for _ in group))
            for page, group in groupby(span.locator.bboxes, key=lambda box: box.page)
        ]
        for i, span in enumerate(item.spans)
        if isinstance(span.locator, d.PdfSpanLocator) and len(span.locator.bboxes) > 1
    }
    if not pages:
        return None
    exclude = {"spans": {i: {"locator": {"bboxes"}} for i in pages}}
    return json.dumps(pages).encode() + b"\n" + INDEX.dump_json(item, exclude=exclude)


def decode(data):
    import json

    if b"\n" not in data:
        return INDEX.validate_json(data)
    pages, raw = data.split(b"\n", 1)
    item = INDEX.validate_json(raw)
    for i, runs in json.loads(pages).items():
        item.spans[int(i)].locator._page_runs = runs
    return item


class Stale(HTTPException):
    def __init__(self):
        super().__init__(409, "Matter changed during publication. Reload and retry.")


class Workspace(State):
    ticket = None

    def hydrate(self, row, docs, versions, indexes):
        mid = self.mid = row["id"]
        self.revision = row["revision"]
        self.matters[mid] = d.Matter(**row)
        self.ledgers[mid] = a.MatterLedgerResponse.model_validate_json(row["ledger"])
        self.audit_ids[mid] = set(row["audit_ids"])
        self.reviews = row["reviews"]
        self.docs = {r["id"]: d.DocumentRecord(**r) for r in docs}
        self.versions = {r["id"]: d.DocumentVersion(**r) for r in versions}
        self.original = set(self.versions)
        for r in indexes:
            item = decode(r["projection"])
            doc = self.docs[item.document.id]
            if doc.head_version_id == r["version_id"]:
                item.document = doc
            self.index[r["version_id"]] = item
        return self

    def dependencies(self):
        return {
            str(d.id): str(d.head_version_id)
            for d in self.docs.values()
            if not d.role.startswith("export_")
        }

    def prepare(self):
        projections = {
            vid: (INDEX.dump_json(self.index[vid]), compact(self.index[vid]))
            for vid in self.versions.keys() - self.original
        }
        return self.ledgers[self.mid].model_dump_json().encode(), projections

    async def flush(self):
        prepared = await asyncio.to_thread(self.prepare)
        async with await connect() as conn:
            await self.commit(conn, *prepared)

    async def commit(self, conn, ledger, projections):
        updated = await one(
            conn,
            """UPDATE workspaces SET revision=revision+1,
            updated_at=now(),ledger=%s,audit_ids=%s,reviews=%s,issue_ids=%s
            WHERE matter_id=%s AND revision=%s RETURNING revision""",
            ledger,
            list(self.audit_ids[self.mid]),
            Jsonb(self.reviews),
            [i.id for i in self.ledgers[self.mid].issues],
            self.mid,
            self.revision,
        )
        if not updated:
            raise Stale()
        for ref in self.refs.values():
            await register_blob(conn, ref)
        for doc in self.docs.values():
            if doc.head_version_id in projections:
                await write_document(conn, doc)
        for vid in sorted(projections, key=lambda k: self.versions[k].version_num):
            await write_version(conn, self.versions[vid], projections[vid])
        if self.ticket:
            await conn.execute(
                "UPDATE upload_tickets SET result=%s WHERE token=%s", self.ticket
            )
        if projections:
            # Family membership can change on unrelated registrations.
            async with conn.cursor() as cur:
                await cur.executemany(
                    "UPDATE documents SET family_id=%s WHERE id=%s AND family_id IS DISTINCT FROM %s",
                    [(d.family_id, d.id, d.family_id) for d in self.docs.values()],
                )


async def write_document(conn, doc):
    await conn.execute(
        """INSERT INTO documents(id,matter_id,filename,mime_type,role,
        family_id,original_blob_sha256,head_version_id,execution_audit_json,created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE SET
        head_version_id=excluded.head_version_id,execution_audit_json=excluded.execution_audit_json""",
        (
            doc.id,
            doc.matter_id,
            doc.filename,
            doc.mime_type,
            doc.role,
            doc.family_id,
            doc.original_blob_sha256,
            doc.head_version_id,
            Jsonb(doc.execution_audit.model_dump(mode="json")),
            doc.created_at,
        ),
    )


async def write_version(conn, v, projection):
    await conn.execute(
        """INSERT INTO document_versions(id,document_id,parent_version_id,
        blob_sha256,version_num,op_batch_id,metadata_json,created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            v.id,
            v.document_id,
            v.parent_version_id,
            v.blob_sha256,
            v.version_num,
            v.op_batch_id,
            Jsonb(v.metadata_json),
            v.created_at,
        ),
    )
    await conn.execute(
        "INSERT INTO version_indexes(version_id,projection,summary) VALUES (%s,%s,%s)",
        (v.id, *projection),
    )


class Repository:
    def __init__(self, services):
        self.services = services

    async def create(self, matter):
        db = State(self.services)
        db.matters[matter.id] = matter
        ledger = db.refresh(matter.id)
        async with await connect() as conn:
            await conn.execute(
                "INSERT INTO matters VALUES (%s,%s,%s,%s)",
                (
                    matter.id,
                    matter.name,
                    Jsonb(matter.metadata_json),
                    matter.created_at,
                ),
            )
            await conn.execute(
                """INSERT INTO workspaces(matter_id,ledger,audit_ids,issue_ids)
                VALUES (%s,%s,%s,%s)""",
                (
                    matter.id,
                    ledger.model_dump_json().encode(),
                    list(db.audit_ids[matter.id]),
                    [i.id for i in ledger.issues],
                ),
            )

    async def workspace(
        self, *, mid=None, did=None, vid=None, iid=None, heads=False, extra=()
    ):
        async with await connect() as conn:
            await conn.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            if did:
                mid = await lookup(
                    conn, "SELECT matter_id FROM documents WHERE id=%s", did
                )
            if vid:
                mid = await lookup(
                    conn,
                    """SELECT matter_id FROM document_versions v
                    JOIN documents d ON d.id=v.document_id WHERE v.id=%s""",
                    vid,
                )
                extra = (vid,)
            if iid:
                mid = await lookup(
                    conn,
                    "SELECT matter_id FROM workspaces WHERE issue_ids @> ARRAY[%s]::uuid[]",
                    iid,
                )
            row = await one(
                conn,
                """SELECT m.*,w.* FROM matters m JOIN workspaces w
                ON m.id=w.matter_id WHERE m.id=%s""",
                mid,
            )
            if not row:
                raise HTTPException(404)
            docs = await (
                await conn.execute(
                    """SELECT *,execution_audit_json AS execution_audit
                FROM documents WHERE matter_id=%s ORDER BY created_at,id""",
                    (mid,),
                )
            ).fetchall()
            versions = await (
                await conn.execute(
                    """SELECT v.* FROM document_versions v
                JOIN documents d ON d.id=v.document_id WHERE d.matter_id=%s ORDER BY version_num""",
                    (mid,),
                )
            ).fetchall()
            ids = [d["head_version_id"] for d in docs if heads]
            ids.extend(v for v in extra if any(row["id"] == v for row in versions))
            indexes = (
                await (
                    await conn.execute(
                        """SELECT version_id,
                CASE WHEN %s THEN coalesce(summary,projection) ELSE projection END AS projection
                FROM version_indexes WHERE version_id=ANY(%s)""",
                        (heads, ids),
                    )
                ).fetchall()
                if ids
                else []
            )
        return await asyncio.to_thread(
            Workspace(self.services).hydrate, row, docs, versions, indexes
        )

    async def register(self, mid, token, body, data):
        # Keep the costly ingestion if a parallel upload wins the revision race.
        staged = None
        for attempt in range(10):
            db = await self.workspace(mid=mid, heads=True)
            ticket, _ = await self.ticket(token)
            if vid := ticket["result"]:
                prior = await self.workspace(vid=vid)
                item, v = prior.index[vid], prior.versions[vid]
                if (
                    v.blob_sha256 != body.sha256
                    or item.document.mime_type != body.mime_type
                ):
                    raise HTTPException(409, "Upload token already used")
                break
            if staged is None:
                item, v = await db.save(
                    mid, body.filename, body.role, body.mime_type, data
                )
                v.op_batch_id = str(token)
                staged = db.refs
            else:
                db.refs = staged
                db.index[v.id] = item
                db.versions[v.id] = v
                db.docs[item.document.id] = item.document
                await asyncio.to_thread(db.refresh, mid)
            db.ticket = (v.id, token)
            try:
                await db.flush()
                break
            except Stale:
                await asyncio.sleep(0.05 * (attempt + 1))
        else:
            raise Stale()
        return a.UploadDocumentResponse(
            document=item.document, version=v, spans_indexed=len(item.spans)
        )

    async def issue(self, token, mid, uri, expires, spec):
        async with await connect() as conn:
            await lookup(
                conn, "SELECT matter_id FROM workspaces WHERE matter_id=%s", mid
            )
            await conn.execute(
                """INSERT INTO upload_tickets(token,matter_id,uri,expires,spec)
                VALUES (%s,%s,%s,%s,%s)""",
                (token, mid, uri, expires, Jsonb(spec.model_dump(mode="json"))),
            )

    async def ticket(self, token):
        async with await connect() as conn:
            row = await one(conn, "SELECT * FROM upload_tickets WHERE token=%s", token)
        if not row:
            raise HTTPException(404)
        return row, a.PresignedUploadRequest(**row["spec"])

    async def stage(self, token, data):
        ref = await self.services.blobs.put_bytes(data)
        async with await connect() as conn:
            if not await one(
                conn,
                """UPDATE upload_tickets SET digest=%s WHERE token=%s
                    AND (digest IS NULL OR digest=%s) RETURNING token""",
                ref.sha256,
                token,
                ref.sha256,
            ):
                raise HTTPException(409, "Upload already staged with different bytes")


async def lookup(conn, query, key):
    row = await one(conn, query, key)
    if not row:
        raise HTTPException(404)
    return row["matter_id"]
