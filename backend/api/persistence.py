"""Request-local domain objects, immutable indexes and short PostgreSQL commits."""

import asyncio
from weakref import WeakValueDictionary

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from backend.core.ledger import IndexedDocument
from backend.core.storage.ledger import one, register_blob
from backend.workflows.runner import connect
from packages.contracts import api as a
from packages.contracts import domain as d

from backend.access import actor, audit, check, lookup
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
    editor_save = None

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
        from backend.core.readings import latest, latest_crosscheck, project

        decisions = latest(self.reviews)
        checks = latest_crosscheck(self.reviews)
        for r in indexes:
            item = decode(r["projection"])
            project(item, decisions, checks)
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

    async def url(self, version):
        return f"/api/download/{version.id}"

    async def flush(self):
        prepared = await asyncio.to_thread(self.prepare)
        async with connect() as conn:
            await self.commit(conn, *prepared)

    async def commit(self, conn, ledger, projections):
        await check(conn, self.mid, lock=True)
        reviewed = any(self.versions[v].metadata_json.get("review_set") for v in projections)
        if reviewed and actor().role != "lead":
            raise HTTPException(403, "Lead authority required for review publication.")
        if projections:
            await conn.execute("SELECT pg_advisory_xact_lock_shared(38004)")
        if self.editor_save:
            key, status = self.editor_save
            saved = await one(
                conn,
                """UPDATE editor_sessions SET status=%s,updated_at=now()
                WHERE key=%s AND status<>2 AND expires>now() AND grant_id=%s RETURNING base""",
                status,
                key,
                actor().grant_id,
            )
            if not saved:
                raise Stale()
            await audit(conn, "editor.status", saved["base"])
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
            self.versions[vid].metadata_json["principal"] = str(actor().principal)
            await write_version(conn, self.versions[vid], projections[vid])
            await audit(conn, "publication", vid)
        if self.ticket and not await one(
            conn,
            """UPDATE upload_tickets SET result=%s,
            ingest_state=CASE WHEN ingest_state IS NOT NULL THEN 'ready' END,
            ingest_after=NULL
            WHERE token=%s AND ingest_attempt=%s AND expires>clock_timestamp()
            AND (ingest_state IS NULL OR ingest_state='running')
            AND grant_id=%s AND result IS NULL RETURNING token""",
            *self.ticket,
            actor().grant_id,
        ):
            raise Stale()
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
        # Avoid local publication races. PostgreSQL CAS still fences other engines.
        self._publishing = WeakValueDictionary()

    async def create(self, matter):
        who = actor()
        if not who.administrator:
            raise HTTPException(403)
        db = State(self.services)
        db.matters[matter.id] = matter
        ledger = db.refresh(matter.id)
        async with connect() as conn:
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

            await conn.execute(
                "INSERT INTO ownership(matter_id,org) VALUES (%s,%s)",
                (matter.id, who.org),
            )
            if not await one(
                conn,
                """INSERT INTO assignments(matter_id,org,principal,role)
                SELECT %s,org,principal,'lead' FROM memberships WHERE org=%s AND principal=%s
                AND administrator RETURNING grant_id""",
                matter.id,
                who.org,
                who.principal,
            ):
                raise HTTPException(403)
            who.mid = matter.id
            await audit(conn, "grant.lead", who.principal)

    async def document(self, *, did=None, vid=None):
        """Load only the authorized version needed for editor config or source."""
        if did is None and vid is None:
            raise HTTPException(404)
        async with connect() as conn:
            row = await one(
                conn,
                """SELECT to_jsonb(d) AS doc, to_jsonb(v) AS version
                FROM documents d JOIN document_versions v ON v.document_id=d.id
                WHERE d.id=coalesce(%s::uuid,d.id)
                AND v.id=coalesce(%s::uuid,d.head_version_id)""",
                did, vid,
            )
            if not row:
                raise HTTPException(404)
            doc = d.DocumentRecord(**row["doc"])
            await check(conn, doc.matter_id)
        version = d.DocumentVersion(**row["version"])
        db = State(self.services)
        db.mid = doc.matter_id
        db.docs[doc.id] = doc
        db.versions[version.id] = version
        return db

    async def workspace(
        self, *, mid=None, did=None, vid=None, iid=None, heads=False, extra=()
    ):
        async with connect() as conn:
            await conn.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            if did:
                mid = await lookup(conn, "did", did)
            elif vid:
                mid = await lookup(conn, "vid", vid)
                extra = (vid,)
            elif iid:
                mid = await lookup(conn, "iid", iid)
            await check(conn, mid)
            # One round trip for independent reads in the same authorized snapshot.
            async with conn.pipeline():
                matter = await conn.execute(
                    """SELECT m.*,w.* FROM matters m JOIN workspaces w
                    ON m.id=w.matter_id WHERE m.id=%s""",
                    (mid,), binary=True,
                )
                documents = await conn.execute(
                    """SELECT *,execution_audit_json AS execution_audit
                    FROM documents WHERE matter_id=%s ORDER BY created_at,id""",
                    (mid,),
                )
                history = await conn.execute(
                    """SELECT v.* FROM document_versions v
                    JOIN documents d ON d.id=v.document_id
                    WHERE d.matter_id=%s ORDER BY version_num""",
                    (mid,),
                )
            row = await matter.fetchone()
            if not row:
                raise HTTPException(404)
            docs = await documents.fetchall()
            versions = await history.fetchall()
            ids = [d["head_version_id"] for d in docs if heads]
            ids.extend(v for v in extra if any(row["id"] == v for row in versions))
            indexes = (
                await (
                    await conn.execute(
                        """SELECT version_id,
                CASE WHEN %s THEN coalesce(summary,projection) ELSE projection END AS projection
                FROM version_indexes WHERE version_id=ANY(%s)""",
                        (heads, ids), binary=True,
                    )
                ).fetchall()
                if ids
                else []
            )
        return await asyncio.to_thread(
            Workspace(self.services).hydrate, row, docs, versions, indexes
        )

    async def prepare_upload(self, mid, ticket, body, data):
        from backend.scans import registration

        ref = d.BlobRef(
            sha256=ticket["digest"],
            storage_uri=self.services.blobs.uri(ticket["digest"]),
            byte_size=body.byte_size,
            content_type=body.mime_type,
        )
        stage = State(self.services)
        context = registration.set(ticket)
        try:
            item, version = await stage.prepare_document(
                mid, body.filename, body.role, body.mime_type, data, staged_ref=ref
            )
        finally:
            registration.reset(context)
        version.op_batch_id = str(ticket["token"])
        return stage.refs, item, version

    async def _auto_crosscheck(self, mid, item):
        from backend.core.readings import binding
        from backend.workflows import crosscheck
        from backend.workflows.gateway import Denied
        from backend.workflows.policy import resolve
        from backend.workflows.vision import LiveUnavailable
        from .state import now

        pending_spans = [
            (span, pin)
            for span in item.spans
            if (pin := binding(item, span)) is not None
        ]
        if not pending_spans or not self.services.blobs:
            return []

        async def authorize():
            async with connect() as conn:
                await check(conn, mid)
                return await resolve(conn, actor().org)

        try:
            policy = await authorize()
            crosscheck.settings(policy.ocr)
        except (Denied, LiveUnavailable, HTTPException):
            return []

        crops = []
        for span, pin in pending_spans:
            try:
                png = await self.services.blobs.get_bytes(span.locator.crop_blob_sha256)
            except Exception:
                continue
            crops.append((str(span.id), str(item.document.id), pin, span.text, png))
        if not crops:
            return []

        verified, _ = await crosscheck.verify_crops(policy, crops, authorize)
        ts = now().isoformat()
        who = str(actor().principal)
        return [
            dict(document_id=doc_id, crosscheck=pin, actor=who, at=ts, **res)
            for _, doc_id, pin, res in verified
        ]

    async def register(self, mid, ticket, body, data):
        from backend.core.readings import latest, latest_crosscheck, project

        token = ticket["token"]
        attempt_id = ticket["ingest_attempt"]
        auto_checks = []
        # Do not hold a growing matter snapshot in memory during OCR or R2 I/O.
        if not ticket["result"]:
            refs, item, v = await self.prepare_upload(mid, ticket, body, data)
            auto_checks = await self._auto_crosscheck(mid, item)

        for attempt in range(10):
            if vid := ticket["result"]:
                prior = await self.workspace(vid=vid)
                item, v = prior.index[vid], prior.versions[vid]
                break
            try:
                async with self._publishing.setdefault(mid, asyncio.Lock()):
                    db = await self.workspace(mid=mid, heads=True)
                    db.refs = refs
                    db.index[v.id] = item
                    db.versions[v.id] = v
                    db.docs[item.document.id] = item.document
                    if auto_checks:
                        existing = latest_crosscheck(db.reviews)
                        for rec in auto_checks:
                            sid = rec["crosscheck"]["span"]
                            if existing.get(sid, {}).get("crosscheck") != rec["crosscheck"]:
                                db.reviews.append(rec)
                        project(item, latest(db.reviews), latest_crosscheck(db.reviews))
                    await asyncio.to_thread(db.refresh, mid)
                    db.ticket = (v.id, token, attempt_id)
                    await db.flush()
                break
            except Stale:
                await asyncio.sleep(0.05 * (attempt + 1))
                ticket, _ = await self.ticket(token)
                if ticket["ingest_attempt"] != attempt_id or ticket["ingest_state"] == "failed":
                    raise Stale()
        else:
            raise Stale()
        return a.UploadDocumentResponse(
            document=item.document, version=v, spans_indexed=len(item.spans)
        )

    async def issue(self, token, mid, uri, expires, spec):
        async with connect() as conn:
            await check(conn, mid, lock=True)
            await conn.execute(
                """INSERT INTO upload_tickets(token,matter_id,uri,expires,spec,grant_id,ocr_revision)
                SELECT %s,%s,%s,%s,%s,%s,policy_revision FROM organizations WHERE org=%s""",
                (
                    token,
                    mid,
                    uri,
                    expires,
                    Jsonb(spec.model_dump(mode="json")),
                    actor().grant_id,
                    actor().org,
                ),
            )

    async def ticket(self, token):
        async with connect() as conn:
            row = await one(
                conn,
                "SELECT * FROM upload_tickets WHERE token=%s AND grant_id=%s",
                token,
                actor().grant_id,
            )
        if not row:
            raise HTTPException(404)
        return row, a.PresignedUploadRequest(**row["spec"])

    async def stage(self, token, data, *, enqueue=False):
        ref = await self.services.blobs.put_bytes(data)
        async with connect() as conn:
            await check(conn, actor().mid, lock=True)
            if enqueue:
                from .ingestions import enqueue_ticket

                return await enqueue_ticket(conn, token, ref.sha256)
            if not await one(
                conn,
                """UPDATE upload_tickets SET digest=%s WHERE token=%s AND expires>now() AND grant_id=%s
                    AND ingest_state IS NULL AND (digest IS NULL OR digest=%s) RETURNING token""",
                ref.sha256,
                token,
                actor().grant_id,
                ref.sha256,
            ):
                raise HTTPException(409, "Upload already staged with different bytes")
