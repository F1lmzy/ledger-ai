"""PostgreSQL owns admission, attempts and publication. Queue messages are hints."""

import asyncio
import hmac
import os
from uuid import UUID

from fastapi import Depends, Header, HTTPException

from backend import access, telemetry
from backend.core.storage.ledger import one
from backend.workflows.runner import connect
from packages.contracts.api import PresignedUploadRequest, RegisterUploadedDocumentRequest

MAX_ATTEMPTS = 3


async def enqueue_ticket(conn, token, digest):
    row = await one(
        conn,
        """UPDATE upload_tickets SET digest=%s, ingest_state='queued',
        ingest_created=now(), ingest_after=now(), ingest_notified=now(),
        expires=now()+interval '24 hours'
        WHERE token=%s AND grant_id=%s AND expires>clock_timestamp()
        AND digest IS NULL AND result IS NULL RETURNING token""",
        digest, token, access.actor().grant_id,
    )
    if row:
        return
    replay = await one(
        conn,
        """SELECT token FROM upload_tickets WHERE token=%s AND grant_id=%s
        AND digest=%s AND ingest_state IS NOT NULL AND expires>clock_timestamp()""",
        token, access.actor().grant_id, digest,
    )
    if not replay:
        raise HTTPException(409, "Ticket expired or already staged synchronously")


async def due():
    # Reserve notifications briefly; never mark work done before publication.
    async with connect() as conn:
        rows = await (await conn.execute(
            """WITH pending AS (
                SELECT token FROM upload_tickets
                WHERE ingest_state IN ('queued','running') AND ingest_after<=now()
                AND expires>now() AND ingest_notified<=now()-interval '5 minutes'
                ORDER BY ingest_after LIMIT 100 FOR UPDATE SKIP LOCKED
            )
            UPDATE upload_tickets t SET ingest_notified=now()
            FROM pending p WHERE t.token=p.token RETURNING t.token"""
        )).fetchall()
    return [row["token"] for row in rows]


async def claim(token):
    async with connect() as conn:
        return await one(
            conn,
            """UPDATE upload_tickets SET
            ingest_state=CASE WHEN ingest_attempt >= %s THEN 'failed' ELSE 'running' END,
            ingest_attempt=ingest_attempt+1, ingest_after=now()+interval '15 minutes'
            WHERE token=%s AND expires>now() AND result IS NULL
            AND ingest_state IN ('queued','running') AND ingest_after<=now()
            RETURNING *,EXTRACT(EPOCH FROM now()-ingest_created)*1000 AS age_ms""",
            MAX_ATTEMPTS, token,
        )


async def finish_error(ticket, retry):
    retry = retry and ticket["ingest_attempt"] < MAX_ATTEMPTS
    async with connect() as conn:
        updated = await conn.execute(
            """UPDATE upload_tickets SET ingest_state=%s,
            ingest_after=now()+interval '30 seconds', ingest_notified=now()-interval '5 minutes'
            WHERE token=%s AND ingest_state='running' AND ingest_attempt=%s""",
            ("queued" if retry else "failed", ticket["token"], ticket["ingest_attempt"]),
        )
    if updated.rowcount == 0:
        return "skipped"
    return "retry" if retry else "unsuccessful"


async def process(store, ticket):
    mid = ticket["matter_id"]
    async with connect() as conn:
        await access.delegated(
            conn, ticket["grant_id"], mid, "ingestion", expires=ticket["expires"]
        )
    spec = PresignedUploadRequest(**ticket["spec"])
    if not spec.sha256 or ticket["digest"] != spec.sha256:
        raise HTTPException(422, "Invalid staged digest")
    body = RegisterUploadedDocumentRequest(
        filename=spec.filename, role=spec.role, byte_size=spec.byte_size,
        mime_type=spec.content_type, sha256=spec.sha256, storage_uri=ticket["uri"],
    )
    data = await store.services.blobs.get_bytes(spec.sha256)
    await store.register(mid, ticket, body, data)


async def deliver(store, token):
    ticket = await claim(token)
    if not ticket or ticket["ingest_state"] != "running":
        return "skipped"
    if ticket["ingest_attempt"] == 1:
        telemetry.emit("ingestion.wait", duration_ms=float(ticket["age_ms"]))
    with telemetry.timer("ingestion.attempt") as metric:
        try:
            # Leave room for cleanup before the Queue handler and claim expire.
            async with asyncio.timeout(12 * 60):
                await process(store, ticket)
        except HTTPException as error:
            retry = error.status_code >= 500 or error.status_code == 429
            metric["outcome"] = "dependency_error" if retry else "client_error"
            return await finish_error(ticket, retry)
        except Exception as error:
            # An uncertain commit cannot undo an already-published result.
            metric["outcome"] = "timeout" if isinstance(error, TimeoutError) else "internal_error"
            return await finish_error(ticket, True)
    return "ready"


def internal(authorization: str = Header("")):
    secret = os.getenv("STEP_TOKEN", "")
    if len(secret) < 32 or not hmac.compare_digest(authorization, "Bearer " + secret):
        raise HTTPException(403)


def routes(app, store):
    @app.get("/api/matters/{mid}/ingestions")
    async def progress(mid: UUID):
        async with connect() as conn:
            await access.check(conn, mid)
            return await (await conn.execute(
                """SELECT t.token,t.spec->>'filename' AS filename,
                t.ingest_state AS state,v.document_id
                FROM upload_tickets t LEFT JOIN document_versions v ON v.id=t.result
                WHERE t.matter_id=%s AND t.grant_id=%s AND t.expires>now()
                AND t.ingest_state IS NOT NULL ORDER BY t.ingest_created,t.token""",
                (mid, access.actor().grant_id),
            )).fetchall()

    @app.get("/_internal/ingest/due", dependencies=[Depends(internal)])
    async def due_ingestions():
        return await due()

    @app.post("/_internal/ingest/{token}", dependencies=[Depends(internal)])
    async def ingest(token: UUID):
        return {"outcome": await deliver(store, token)}
