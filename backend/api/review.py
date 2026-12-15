"""Assigned matter readers can inspect; never expose raw planner provenance."""

from uuid import UUID

from fastapi import Query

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


def review_routes(app, load, durable):
    @app.get("/api/proposals/{pid}/queue")
    async def queue(pid: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
        db, ps = await load(pid)
        role = access.actor().role if durable else "lead"
        rows = ps.items[offset:offset + limit]
        versions = {v.id for v in db.versions.values() if db.docs[v.document_id].matter_id == ps.matter_id}
        return dict(
            base=ps.base_version_id, total=len(ps.items), stale=ps.stale_reasons,
            writable=role in ("contributor", "lead"), lead=role == "lead",
            items=[card(i, versions) for i in rows],
        )
