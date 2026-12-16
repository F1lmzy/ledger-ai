"""Workspace-wide source control graph and non-destructive version restore routes."""

from __future__ import annotations

from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from packages.contracts import domain as d

from .state import now, require


class CheckoutRequest(BaseModel):
    version_id: UUID
    reason: str = Field(default="Restored previous version", max_length=240)


def _commit_node(doc: d.DocumentRecord, v: d.DocumentVersion, reviews: list[dict[str, Any]]) -> dict[str, Any]:
    meta = v.metadata_json or {}
    sc = meta.get("source_control") or {}
    origin = (
        meta.get("branch")
        or meta.get("origin")
        or ("upload" if not v.parent_version_id else "agent")
    )
    parent_id = str(v.parent_version_id) if v.parent_version_id else None
    branch_base_id = sc.get("base_version_id") or parent_id
    is_merge = bool(
        sc.get("kind") == "merge"
        or (branch_base_id and parent_id and branch_base_id != parent_id)
    )
    rebase = sc.get("rebase")
    conflicts_count = (
        int(rebase.get("conflicts", 0))
        if isinstance(rebase, dict)
        else len(sc.get("conflict_summaries") or meta.get("rejected") or [])
    )
    conflict_free_merge = bool(
        sc.get("conflict_free_merge")
        if "conflict_free_merge" in sc
        else (is_merge and conflicts_count == 0)
    )
    edit_summaries = sc.get("edit_summaries")
    if edit_summaries is None:
        raw_edits = meta.get("edits") or []
        edit_summaries = [
            {
                "paragraph": e.get("paragraph"),
                "original": str(e.get("original", ""))[:80],
                "replacement": str(e.get("replacement", ""))[:120],
                "disposition": e.get("disposition", ""),
                "citations": len(e.get("citations", [])),
            }
            for e in raw_edits[:40]
        ]
    conflict_summaries = sc.get("conflict_summaries")
    if conflict_summaries is None:
        raw_rej = meta.get("rejected") or []
        conflict_summaries = [
            {
                "code": r.get("code", "CONFLICT"),
                "expected": str(r.get("expected", ""))[:80],
                "proposed": str(r.get("proposed", ""))[:80],
            }
            for r in raw_rej[:20]
        ]
    decision = next(
        (r.get("action") for r in reviews if r.get("branch_id") == str(v.id)),
        None,
    )
    return {
        "id": str(v.id),
        "document_id": str(v.document_id),
        "version_num": v.version_num,
        "parent_id": parent_id,
        "branch_base_id": branch_base_id,
        "is_head": v.id == doc.head_version_id,
        "is_merge": is_merge,
        "conflict_free_merge": conflict_free_merge,
        "kind": sc.get("kind") or ("upload" if not parent_id else origin),
        "origin": origin,
        "decision": decision,
        "model": sc.get("model") or "",
        "workflow_id": sc.get("workflow_id") or v.op_batch_id or "",
        "instruction": sc.get("instruction") or "",
        "reader_agents": int(sc.get("reader_agents") or 0),
        "section_agents": int(sc.get("section_agents") or 0),
        "edits_count": len(edit_summaries),
        "conflicts_count": conflicts_count,
        "rebase": rebase,
        "restored_from_version_id": sc.get("restored_from_version_id"),
        "edit_summaries": edit_summaries,
        "conflict_summaries": conflict_summaries,
        "blob_sha256": v.blob_sha256[:12],
        "created_at": v.created_at.isoformat(),
    }


def build_document_tree(db, did: UUID) -> dict[str, Any]:
    doc = require(db.docs, did)
    versions = sorted(
        (v for v in db.versions.values() if v.document_id == did),
        key=lambda v: (v.version_num, v.created_at),
    )
    reviews = [r for r in db.reviews if r.get("document_id", str(did)) == str(did)]
    commits = [_commit_node(doc, v, reviews) for v in versions]
    return {
        "document_id": str(doc.id),
        "filename": doc.filename,
        "role": doc.role,
        "head_version_id": str(doc.head_version_id),
        "commits": commits,
        "summary": {
            "total_commits": len(commits),
            "merge_commits": sum(1 for c in commits if c["is_merge"]),
            "conflict_free_merges": sum(1 for c in commits if c["conflict_free_merge"]),
            "conflicts_total": sum(c["conflicts_count"] for c in commits),
        },
    }


def source_control_routes(app, store) -> None:
    @app.get("/api/matters/{mid}/source-control")
    async def matter_source_control(mid: UUID):
        db = await store.workspace(mid=mid)
        docs = [doc for doc in db.docs.values() if doc.matter_id == mid]
        # Show target documents first (most active in drafting), then source documents.
        docs.sort(key=lambda doc: (0 if doc.role.startswith("target_") else 1, doc.filename.lower()))
        trees = [build_document_tree(db, doc.id) for doc in docs]
        return {
            "matter_id": str(mid),
            "documents": trees,
            "summary": {
                "documents": len(trees),
                "total_commits": sum(t["summary"]["total_commits"] for t in trees),
                "merge_commits": sum(t["summary"]["merge_commits"] for t in trees),
                "conflict_free_merges": sum(t["summary"]["conflict_free_merges"] for t in trees),
                "conflicts_total": sum(t["summary"]["conflicts_total"] for t in trees),
            },
        }

    @app.get("/api/documents/{did}/source-control")
    async def document_source_control(did: UUID):
        db = await store.workspace(did=did)
        return build_document_tree(db, did)

    @app.post("/api/documents/{did}/checkout")
    async def checkout_version(did: UUID, body: CheckoutRequest):
        db = await store.workspace(did=did)
        doc = require(db.docs, did)
        target_v = require(db.versions, body.version_id)
        if target_v.document_id != did:
            raise HTTPException(404, "Version does not belong to this document")
        if target_v.id == doc.head_version_id:
            return build_document_tree(db, did)

        restored_bytes = await db.read(target_v)
        head_v = db.versions[doc.head_version_id]
        before_bytes = await db.read(head_v)

        run = d.WorkflowRun(
            id=uuid4(),
            workflow_id=f"restore:{target_v.id}",
            matter_id=doc.matter_id,
            target_document_id=did,
            created_at=now(),
            updated_at=now(),
        )
        metadata = {
            "origin": "restore",
            "source_control": {
                "kind": "restore",
                "base_version_id": str(head_v.id),
                "restored_from_version_id": str(target_v.id),
                "instruction": body.reason or f"Restored v{target_v.version_num}",
                "model": "counsel",
                "edit_summaries": [],
                "conflict_summaries": [],
            },
        }
        if not db.services.workflows:
            async with db.locks[doc.matter_id]:
                res = await db.publish(run, before_bytes, restored_bytes, metadata)
                if not res.allowed:
                    raise HTTPException(409, res.message)
        else:
            from backend.workflows.runner import connect

            res = await db.publish(run, before_bytes, restored_bytes, metadata)
            if not res.allowed:
                raise HTTPException(409, res.message)
            prepared = db.prepare()
            async with connect() as conn:
                await db.commit(conn, *prepared)

        return build_document_tree(db, did)
