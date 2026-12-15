"""Assigned matter readers can inspect; never expose raw planner provenance."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend import access
from backend.core.financing.graph import pricing_edges


def group(key):
    edges = pricing_edges({"safe:instrument", "lead_cash"})
    if key in edges or key.startswith(("safe:", "cash:", "cap:", "position:", "safe_", "cash_")):
        return "financing"
    if key in {"exhibit_a", "new_plan_reserve"}:
        return "financing"
    return key


def card(item, versions):
    row = item.model_dump(exclude={"prior_operation_provenance", "citations"})
    row["group"] = group(item.fact_key)
    row["rationale"] = item.revisit_reason or item.branch_guidance or (
        f"Update {item.fact_key} from selected evidence" if item.decision_id
        else f"Check {item.fact_key} against the current ledger"
    )
    row["citations"] = [
        c.model_dump(include={"span_id", "version_id", "filename", "verbatim_quote"})
        for c in item.citations if c.version_id in versions
    ]
    return row


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    item: UUID
    action: Literal["accept", "reject", "request-alternative"]
    reason: str = Field(min_length=1, max_length=2000)


def history(db, pid):
    return [r for r in db.reviews if r.get("proposal") == str(pid)]


def current(db, ps, revision):
    events = history(db, ps.proposal_set_id)
    if ps.stale or ps.status != "READY":
        raise HTTPException(409, "Stale proposal. Rebuild against current sources and draft.")
    if len(events) != revision:
        raise HTTPException(409, "Another reviewer changed this selection. Reload before deciding.")
    return events


def review_routes(app, load, durable):
    @app.get("/api/proposals/{pid}/queue")
    async def queue(pid: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
        db, ps = await load(pid)
        role = access.actor().role if durable else "lead"
        rows = ps.items[offset:offset + limit]
        versions = {v.id for v in db.versions.values() if db.docs[v.document_id].matter_id == ps.matter_id}
        return dict(
            history=history(db, pid), base=ps.base_version_id, total=len(ps.items), stale=ps.stale_reasons,
            writable=role in ("contributor", "lead"), lead=role == "lead",
            items=[card(i, versions) for i in rows],
        )

    @app.post("/api/proposals/{pid}/recommend")
    async def recommend(pid: UUID, body: Recommendation):
        db, ps = await load(pid)
        current(db, ps, body.revision)
        item = next((i for i in ps.items if i.item_id == body.item), None)
        if not item:
            raise HTTPException(404)
        if body.action == "accept" and item.status != "ready":
            raise HTTPException(409, item.branch_guidance or "Resolve proposal blockers first.")

        event = dict(
            proposal=str(pid), document_id=str(ps.document_id),
            principal=str(access.actor().principal) if durable else "offline",
            item=str(body.item), action=body.action, reason=body.reason,
            revision=body.revision + 1,
        )
        db.reviews.append(event)
        await db.flush()
        return event
