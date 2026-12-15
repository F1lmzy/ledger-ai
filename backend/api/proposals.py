"""Issue option inspection and durable pending proposal set routes."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.core.decisions import evidence_fingerprint, latest_decisions
from backend.core.dependencies import compute_impact
from backend.core.proposals import ProposalSet, build_proposal_preview
from backend.core.storage.ledger import one
from backend.workflows.proposals import (
    finalize_proposal,
    stage_proposal,
    stale_detail,
    with_staleness,
)
from backend.workflows.runner import connect

from .decisions import selectable_evidence
from .state import require


class CreateProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: UUID
    issue_id: UUID | None = None
    fact_keys: list[str] = Field(default_factory=list)


def proposal_routes(app, store):
    durable = bool(getattr(store.services.workflows, "persistent", False))

    @app.get("/api/issues/{iid}/options")
    async def issue_options(iid: UUID):
        db = await store.workspace(iid=iid, heads=True)
        for ledger in db.ledgers.values():
            for issue in ledger.issues:
                if issue.id != iid:
                    continue
                decs = latest_decisions(db.reviews, ledger)
                current = decs.get(iid)
                docs = [x for x in db.current(ledger.matter_id) if not x.document.role.startswith("export_")]
                opts = []
                if issue.fact_id:
                    for info in selectable_evidence(db, ledger, issue.fact_id).values():
                        ev = info["evidence"]
                        opts.append(dict(
                            span_id=str(ev.span_id),
                            version_id=str(ev.version_id) if ev.version_id else None,
                            document_id=str(info["document_id"]),
                            filename=info["filename"],
                            value=ev.value,
                            quote=ev.quote,
                            relationship=info["relationship"],
                            is_target=info["is_target"],
                            eligible=info["eligible"],
                        ))
                fact_key = next((f.fact_key for f in ledger.facts if f.id == issue.fact_id), None)
                impact = compute_impact(ledger, docs, issue_id=iid, decisions=decs)
                return dict(
                    issue_id=str(iid),
                    fact_id=str(issue.fact_id) if issue.fact_id else None,
                    fact_key=fact_key,
                    state=issue.state.value,
                    options=opts,
                    current_decision=current.model_dump(mode="json") if current else None,
                    dependency_fingerprint=evidence_fingerprint(db, ledger.matter_id),
                    impact=impact.model_dump(mode="json"),
                )
        raise HTTPException(404)

    @app.post("/api/matters/{mid}/proposals")
    async def create_proposal(mid: UUID, body: CreateProposalRequest):
        db = await store.workspace(mid=mid, heads=True)
        doc = require(db.docs, body.document_id)
        if doc.matter_id != mid or not doc.role.startswith("target_"):
            raise HTTPException(422, "Invalid proposal target document")
        ps = build_proposal_preview(
            db, mid, body.document_id, issue_id=body.issue_id, fact_keys=body.fact_keys
        )
        if durable:
            staged, needs_finalize = await stage_proposal(db, ps)
            ps = await finalize_proposal(db, staged.proposal_set_id, ps) if needs_finalize else staged
        else:
            existing = db.proposals.get(ps.proposal_set_id)
            if existing and existing.status in ("PENDING", "READY"):
                ps = existing
            else:
                db.proposals[ps.proposal_set_id] = ps
        checked, _ = with_staleness(db, ps)
        return checked.model_dump(mode="json")

    @app.get("/api/matters/{mid}/proposals")
    async def list_proposals(mid: UUID):
        if durable:
            from backend.access import check

            async with connect() as conn:
                await check(conn, mid)
                rows = await (
                    await conn.execute(
                        """SELECT payload_json FROM proposal_sets
                        WHERE matter_id=%s AND status IN ('READY','STALE')
                        ORDER BY created_at DESC""",
                        (mid,),
                    )
                ).fetchall()
            if not rows:
                return {"proposals": []}
        db = await store.workspace(mid=mid, heads=True)
        require(db.matters, mid)
        if durable:
            raw = [ProposalSet.model_validate(r["payload_json"]) for r in rows]
        else:
            raw = [
                p for p in db.proposals.values()
                if p.matter_id == mid and p.status in ("READY", "STALE")
            ]
        return {"proposals": [with_staleness(db, p)[0].model_dump(mode="json", exclude={"schedule_terms"}) for p in raw]}

    async def load(pid: UUID):
        if durable:
            async with connect() as conn:
                row = await one(
                    conn,
                    "SELECT status, matter_id, payload_json FROM proposal_sets WHERE proposal_set_id=%s",
                    pid,
                )
            if not row or row["status"] in ("PENDING", "FAILED"):
                raise HTTPException(404)
            ps = ProposalSet.model_validate(row["payload_json"])
            db = await store.workspace(mid=row["matter_id"], heads=True)
        else:
            ps = store.proposals.get(pid)
            if not ps or ps.status in ("PENDING", "FAILED"):
                raise HTTPException(404)
            db = store
        return db, with_staleness(db, ps)[0]

    from .review import review_routes

    review_routes(app, load, durable, store)

    @app.get("/api/proposals/{pid}")
    async def get_proposal(pid: UUID, require_fresh: bool = False):
        db, checked = await load(pid)
        if require_fresh and checked.stale:
            raise HTTPException(409, stale_detail(checked, with_staleness(db, checked)[1]))
        return checked.model_dump(mode="json", exclude={"schedule_terms"})
