"""Append-only counsel readings in the workspace revision transaction."""

import asyncio
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.access import actor
from backend.core.readings import binding, latest, project, reading
from .state import now, require


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    action: Literal["confirmed", "disputed"]
    correction: str | None = Field(default=None, max_length=1000)
    previous: str | None = None


def locate(db, vid, sid):
    item = require(db.index, vid)
    for span in item.spans:
        if span.id == sid and binding(item, span):
            return item, span
    raise HTTPException(404)


def routes(app, store):
    path = "/api/sources/{vid}/spans/{sid}/reading"

    @app.get(path)
    async def inspect_reading(vid: UUID, sid: UUID, quote: str | None = None):
        db = await store.workspace(vid=vid)
        item, span = locate(db, vid, sid)
        active = db.docs[item.document.id].head_version_id == vid
        return dict(
            **reading(item, span, latest(db.reviews), quote),
            writable=active and actor().role in ("contributor", "lead"),
        )

    @app.post(path)
    async def review_reading(vid: UUID, sid: UUID, body: Decision):
        db = await store.workspace(vid=vid, heads=True)
        item, span = locate(db, vid, sid)
        status = reading(item, span, latest(db.reviews))
        if (
            db.docs[item.document.id].head_version_id != vid
            or status["fingerprint"] != body.fingerprint
            or status["at"] != body.previous
        ):
            raise HTTPException(409, "Evidence changed. Inspect the image again.")
        if body.action == "confirmed" and body.correction:
            raise HTTPException(422, "Dispute a reading to supply a correction.")
        db.reviews.append(dict(
            document_id=str(item.document.id), reading=binding(item, span),
            actor=str(actor().principal), at=now().isoformat(),
            action=body.action, correction=body.correction,
        ))
        decisions = latest(db.reviews)
        project(item, decisions)
        await asyncio.to_thread(db.refresh, db.mid)
        await db.flush()
        return dict(**reading(item, span, decisions), writable=True)
