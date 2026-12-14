"""Callbacks operate on the locked head, never a client-supplied replacement file."""

import asyncio
from collections.abc import Callable
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from packages.contracts.domain import ClauseAnchor, EditLedgerEntry
from packages.contracts.protocols import BlobStore
from packages.contracts.sql import canonical_payload_hash, compute_idempotency_key


class EditConflict(Exception):
    status_code = 409


async def register_blob(db, ref):
    await db.execute(
        """INSERT INTO blobs(sha256,storage_uri,byte_size,content_type)
        VALUES (%s,%s,%s,%s) ON CONFLICT (sha256) DO NOTHING""",
        (ref.sha256, ref.storage_uri, ref.byte_size, ref.content_type),
    )


async def one(db, sql, *args):
    return await (await db.execute(sql, args)).fetchone()


def locate(anchors, expected):
    candidates = [
        a
        for a in anchors
        if a.document_id == expected.document_id and a.part == expected.part
    ]
    direct = [a for a in candidates if a.para_id == expected.para_id]
    if direct:
        if len(direct) == 1 and direct[0].text_sha256 == expected.text_sha256:
            return direct[0]
        raise EditConflict("ANCHOR_STALE_CONFLICT")

    ctx = expected.context
    matches = [
        a
        for a in candidates
        if a.text_sha256 == expected.text_sha256 and a.context == ctx
    ]
    if len(matches) != 1 or not (
        ctx.prev_para_sha256 or ctx.next_para_sha256 or ctx.heading_path
    ):
        raise EditConflict("ANCHOR_STALE_CONFLICT")
    return matches[0]


async def refresh_anchor(db, anchor_id, current, patched, extract):
    anchors = await asyncio.to_thread(extract, patched, document_id=current.document_id)
    for item in anchors:
        if (item.part, item.para_id) == (current.part, current.para_id):
            await db.execute(
                """UPDATE clause_anchors SET para_id=%s,text_sha256=%s,
                   context_json=%s,section_path=%s WHERE id=%s""",
                (
                    item.para_id,
                    item.text_sha256,
                    Jsonb(item.context.model_dump()),
                    item.section_path,
                    anchor_id,
                ),
            )
            return
    # Keep deleted anchors for historical references. locate() checks live XML.


async def append_version(db, doc, head, ref, key):
    await register_blob(db, ref)
    row = await one(
        db,
        """INSERT INTO document_versions
        (document_id,parent_version_id,blob_sha256,version_num,op_batch_id)
        VALUES (%s,%s,%s,%s,%s) RETURNING id""",
        doc,
        head["id"],
        ref.sha256,
        head["version_num"] + 1,
        key,
    )
    await db.execute(
        "UPDATE documents SET head_version_id=%s WHERE id=%s", (row["id"], doc)
    )
    return row["id"]


async def commit_edit(
    dsn: str,
    store: BlobStore,
    *,
    workflow_id: str,
    section_id: str,
    base_version_id: UUID,
    anchor: ClauseAnchor,
    payload: dict,
    extract_anchors: Callable,
    apply: Callable[[bytes, ClauseAnchor, dict], bytes],
) -> EditLedgerEntry:
    doc = anchor.document_id
    hashed = canonical_payload_hash(payload)
    key = compute_idempotency_key(
        workflow_id=workflow_id,
        section_id=section_id,
        anchor_id=anchor.id,
        payload_hash=hashed,
    )
    async with await AsyncConnection.connect(dsn, row_factory=dict_row) as db:
        await db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (str(doc),)
        )
        previous = await one(
            db, "SELECT * FROM edit_ledger WHERE idempotency_key=%s", key
        )
        if previous and previous["document_id"] != doc:
            raise ValueError("Mismatched replay")
        if previous and previous["status"] == "COMMITTED":
            return EditLedgerEntry(**previous)
        if previous and previous["status"] != "CONFLICT":
            raise ValueError("Edit cannot be replayed in this state")

        head = await one(
            db,
            """SELECT v.*,d.mime_type FROM documents d
            JOIN document_versions v ON v.id=d.head_version_id AND v.document_id=d.id
            JOIN document_versions base ON base.id=%s AND base.document_id=d.id
            JOIN clause_anchors a ON a.id=%s AND a.document_id=d.id
            WHERE d.id=%s FOR UPDATE OF d""",
            base_version_id,
            anchor.id,
            doc,
        )
        if not head:
            raise ValueError("Invalid head, base or anchor")

        data = await store.get_bytes(head["blob_sha256"])
        anchors = await asyncio.to_thread(extract_anchors, data, document_id=doc)
        try:
            current = locate(anchors, anchor)
        except EditConflict:
            result, status, error = None, "CONFLICT", "ANCHOR_STALE_CONFLICT"
        else:
            patched = await asyncio.to_thread(apply, data, current, payload)
            await refresh_anchor(db, anchor.id, current, patched, extract_anchors)
            ref = await store.put_bytes(patched, content_type=head["mime_type"])
            result = await append_version(db, doc, head, ref, key)
            status, error = "COMMITTED", None

        row = await one(
            db,
            """INSERT INTO edit_ledger
            (idempotency_key,workflow_id,document_id,base_version_id,result_version_id,
             anchor_id,payload_hash,status,error_code) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (idempotency_key) DO UPDATE SET result_version_id=excluded.result_version_id,
            status=excluded.status,error_code=excluded.error_code,base_version_id=excluded.base_version_id
            WHERE edit_ledger.status='CONFLICT' RETURNING *""",
            key,
            workflow_id,
            doc,
            base_version_id,
            result,
            anchor.id,
            hashed,
            status,
            error,
        )
        await db.execute(
            """INSERT INTO run_events(workflow_id,event_type,redacted_payload_json)
            VALUES (%s,%s,%s)""",
            (workflow_id, "edit." + status.lower(), Jsonb({"key": key})),
        )
    if error:
        raise EditConflict(error)
    return EditLedgerEntry(**row)
