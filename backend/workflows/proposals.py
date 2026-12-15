"""Durable persistence, staleness checks, grant guards and restart resume for proposal sets."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from backend import access
from backend.core.proposals import ProposalSet, build_proposal_preview
from backend.core.storage.ledger import one
from backend.workflows.runner import connect


def evaluate_staleness(db, ps: ProposalSet) -> tuple[bool, list[str], str]:
    reasons: list[str] = []
    doc = db.docs.get(ps.document_id)
    if not doc or doc.head_version_id != ps.base_version_id:
        reasons.append("TARGET_VERSION_CHANGED")
    current_ev = {
        str(d.id): str(d.head_version_id)
        for d in db.docs.values()
        if d.matter_id == ps.matter_id and not d.role.startswith("export_")
    }
    for did, vid in ps.evidence_versions.items():
        if did not in current_ev:
            reasons.append(f"SOURCE_WITHDRAWN:{did}")
        elif current_ev[did] != vid:
            reasons.append(f"SOURCE_CHANGED:{did}")
    for did in sorted(set(current_ev) - set(ps.evidence_versions)):
        reasons.append(f"SOURCE_ADDED:{did}")
    fresh_fp = ps.dependency_fingerprint
    if doc and ps.matter_id in db.ledgers and doc.head_version_id in db.index:
        fresh = build_proposal_preview(
            db, ps.matter_id, ps.document_id,
            issue_id=ps.issue_id, fact_keys=ps.impact.seed_fact_keys,
        )
        fresh_fp = fresh.dependency_fingerprint
        if sorted(fresh.decision_ids) != sorted(ps.decision_ids):
            reasons.append("DECISION_CHANGED")
        if fresh_fp != ps.dependency_fingerprint and not reasons:
            reasons.append("DEPENDENCY_FINGERPRINT_MISMATCH")
    return bool(reasons), list(dict.fromkeys(reasons)), fresh_fp


def with_staleness(db, ps: ProposalSet) -> tuple[ProposalSet, str]:
    stale, reasons, current_fp = evaluate_staleness(db, ps)
    if not stale:
        return ps.model_copy(update={"stale": False, "stale_reasons": []}), current_fp
    return ps.model_copy(
        update={"stale": True, "stale_reasons": reasons, "status": "STALE"}
    ), current_fp


def stale_detail(ps: ProposalSet, current_fp: str) -> dict:
    return dict(
        error_code="PROPOSAL_STALE",
        message="Proposal set is stale because source evidence, target version or decisions changed.",
        proposal_set_id=str(ps.proposal_set_id),
        pinned_dependency_fingerprint=ps.dependency_fingerprint,
        current_dependency_fingerprint=current_fp,
        stale_reasons=ps.stale_reasons,
    )


async def stage_proposal(db, ps: ProposalSet) -> tuple[ProposalSet, bool]:
    """Insert a PENDING proposal row under pinned grant, or reuse an existing row."""
    who = access.actor()
    pending = ps.model_copy(update={"status": "PENDING"})
    async with connect() as conn:
        await access.check(conn, ps.matter_id, lock=True)
        existing = await one(
            conn,
            """SELECT status, payload_json FROM proposal_sets
            WHERE matter_id=%s AND document_id=%s AND base_version_id=%s
              AND dependency_fingerprint=%s AND request_hash=%s AND status IN ('PENDING','READY')""",
            ps.matter_id, ps.document_id, ps.base_version_id,
            ps.dependency_fingerprint, ps.request_hash,
        )
        if existing:
            return ProposalSet.model_validate(existing["payload_json"]), existing["status"] == "PENDING"
        await conn.execute(
            """INSERT INTO proposal_sets(
                proposal_set_id, matter_id, document_id, base_version_id, issue_id,
                decision_ids, dependency_fingerprint, request_hash, status,
                initiator, grant_id, payload_json
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'PENDING',%s,%s,%s)
            ON CONFLICT (proposal_set_id) DO NOTHING""",
            (
                ps.proposal_set_id, ps.matter_id, ps.document_id, ps.base_version_id,
                ps.issue_id, ps.decision_ids, ps.dependency_fingerprint, ps.request_hash,
                who.principal, who.grant_id, Jsonb(pending.model_dump(mode="json")),
            ),
        )
        await access.audit(conn, "proposal.staged", ps.proposal_set_id)
    return pending, True


async def finalize_proposal(db, proposal_set_id: UUID, ps: ProposalSet) -> ProposalSet:
    """Verify pinned grant and freshness before making a pending proposal set visible as READY."""
    async with connect() as conn:
        row = await one(
            conn, "SELECT * FROM proposal_sets WHERE proposal_set_id=%s FOR UPDATE", proposal_set_id
        )
        if not row:
            raise HTTPException(404)
        if row["status"] == "READY":
            return ProposalSet.model_validate(row["payload_json"])
        try:
            await access.delegated(conn, row["grant_id"], row["matter_id"], "worker")
        except HTTPException:
            await conn.execute(
                "UPDATE proposal_sets SET status='FAILED', updated_at=now() WHERE proposal_set_id=%s",
                (proposal_set_id,),
            )
            raise HTTPException(403, "Grant revoked before proposal set became visible.") from None
        stale, reasons, current_fp = evaluate_staleness(db, ps)
        rev_ok = await one(
            conn,
            "SELECT 1 FROM workspaces WHERE matter_id=%s AND revision=%s FOR SHARE",
            db.mid, db.revision,
        )
        if stale or not rev_ok:
            if not rev_ok and "WORKSPACE_CHANGED" not in reasons:
                reasons.append("WORKSPACE_CHANGED")
            marked = ps.model_copy(update={"status": "STALE", "stale": True, "stale_reasons": reasons})
            await conn.execute(
                "UPDATE proposal_sets SET status='STALE', payload_json=%s, updated_at=now() WHERE proposal_set_id=%s",
                (Jsonb(marked.model_dump(mode="json")), proposal_set_id),
            )
            raise HTTPException(409, stale_detail(marked, current_fp))
        ready = ps.model_copy(update={"status": "READY", "stale": False, "stale_reasons": []})
        await conn.execute(
            "UPDATE proposal_sets SET status='READY', payload_json=%s, updated_at=now() WHERE proposal_set_id=%s",
            (Jsonb(ready.model_dump(mode="json")), proposal_set_id),
        )
        await access.audit(conn, "proposal.ready", proposal_set_id)
    return ready


async def resume_pending_proposal(store, proposal_set_id: UUID) -> ProposalSet:
    """Resume an interrupted PENDING proposal set after a worker restart without duplicating."""
    token = access.identity.set(None)
    try:
        async with connect() as conn:
            row = await one(conn, "SELECT * FROM proposal_sets WHERE proposal_set_id=%s", proposal_set_id)
            if not row:
                raise HTTPException(404)
            if row["status"] == "READY":
                return ProposalSet.model_validate(row["payload_json"])
            await access.delegated(conn, row["grant_id"], row["matter_id"], "worker")
        prior = ProposalSet.model_validate(row["payload_json"])
        db = await store.workspace(mid=row["matter_id"], heads=True)
        if prior.schedule_terms:
            from backend.core.financing.queue import schedule_set

            target = db.index[db.docs[prior.document_id].head_version_id]
            raw = await db.read(db.versions[target.document.head_version_id])
            import asyncio

            candidate = await asyncio.to_thread(
                schedule_set, db, target, raw, prior.schedule_terms, prior.impact.seed_fact_keys
            )
            if candidate.proposal_set_id != proposal_set_id:
                raise HTTPException(409, "Exhibit A changed during recovery.")
            return await finalize_proposal(db, proposal_set_id, prior)
        rebuilt = build_proposal_preview(
            db, row["matter_id"], row["document_id"],
            issue_id=row["issue_id"], fact_keys=prior.impact.seed_fact_keys,
        )
        return await finalize_proposal(db, proposal_set_id, rebuilt)
    finally:
        access.identity.reset(token)
