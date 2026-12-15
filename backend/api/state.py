"""Domain staging area, request-local in durable mode and shared only in preview."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import HTTPException

from backend.core.agent import DraftingAgent
from backend.core.ledger import IndexedDocument, build_ledger
from packages.contracts import domain as d
from packages.contracts import enums as e
from packages.contracts.protocols import (
    BlobStore,
    ConversionEngine,
    WorkflowOrchestrator,
)


def now():
    return datetime.now(UTC)


def require(mapping, key):
    if key not in mapping:
        raise HTTPException(404, "Not found")
    return mapping[key]


@dataclass
class Services:
    ingest: Callable[[d.DocumentRecord, bytes], Awaitable[IndexedDocument]] | None = (
        None
    )
    blobs: BlobStore | None = None
    bucket: str = ""
    fetch_upload: Callable[[str], Awaitable[bytes]] | None = None
    workflows: WorkflowOrchestrator | None = None
    events_after: Callable[[str, int], Awaitable[list[d.RunEvent]]] | None = None
    conversion: ConversionEngine | None = None
    agent_factory: Callable[["State", d.WorkflowRun], DraftingAgent] | None = None
    editor_secret: str = ""
    editor_url: str = ""
    editor_internal: str = ""
    api_url: str = ""
    fetch_editor: Callable[[str], Awaitable[bytes]] | None = None


class State:
    def __init__(self, services):
        self.services = services
        self.refs = {}
        self.reviews = []
        self.matters = {}
        self.uploads = {}
        self.staged = {}
        self.data = {}
        self.docs = {}
        self.versions = {}
        self.index = {}
        self.ledgers = {}
        self.audit_ids = {}
        self.runs = {}
        self.proposals = {}
        self.events = defaultdict(list)
        self.editor_sessions = {}
        self.locks = defaultdict(asyncio.Lock)

    async def workspace(self, **kwargs):
        return self

    async def flush(self):
        pass  # The preview already owns its in-process changes.

    def current(self, mid):
        require(self.matters, mid)
        return [
            self.index[doc.head_version_id]
            for doc in self.docs.values()
            if doc.matter_id == mid
        ]

    def refresh(self, mid):
        items = [
            x for x in self.current(mid) if not x.document.role.startswith("export_")
        ]
        expected = self.matters[mid].metadata_json.get("expected_sources", [])
        if getattr(self.services.workflows, "persistent", False):
            from backend.core.readings import eligible, review_items

            ledger = build_ledger(mid, map(eligible, items), expected)
            review_items(ledger, items, self.reviews)
        else:
            ledger = build_ledger(mid, items, expected)
        generated = {i.id for i in ledger.issues}
        previous = self.ledgers.get(mid)
        if previous:
            # Recompute audit findings, but retain agent-authored findings and usage links.
            manual = [
                i
                for i in previous.issues
                if i.id not in self.audit_ids[mid] | generated
            ]
            extra = {i.fact_id for i in manual if i.fact_id}
            ledger.issues.extend(manual)
            ledger.facts.extend(f for f in previous.facts if f.id in extra)
            valid = {f.id for f in ledger.facts}
            active_spans = {s.id for item in items for s in item.spans}
            ledger.evidence_links.extend(
                e
                for e in previous.evidence_links
                if e.fact_id in extra
                or (
                    e.fact_id in valid
                    and e.relationship == "USED_IN"
                    and e.span_id in active_spans
                )
            )

            def dependencies(snapshot, finding):
                return {
                    (l.span_id, l.relationship)
                    for l in snapshot.evidence_links
                    if l.fact_id == finding.fact_id and l.relationship != "USED_IN"
                }

            resolved = {
                i.id: i
                for i in previous.issues
                if i.state != "OPEN"
                and dependencies(previous, i) == dependencies(ledger, i)
            }
            ledger.issues = [resolved.get(i.id, i) for i in ledger.issues]
        self.audit_ids[mid] = generated
        families = {
            r.document_id: f.family_id for f in ledger.family_deltas for r in f.rows
        }
        for item in items:
            item.document.family_id = families.get(item.document.id)
        self.ledgers[mid] = ledger
        return ledger

    async def url(self, version):
        if self.services.blobs:
            return await self.services.blobs.presign_get(version.blob_sha256)
        return f"{self.services.api_url}/api/download/{version.id}"

    async def read(self, version):
        if self.services.blobs:
            return await self.services.blobs.get_bytes(version.blob_sha256)
        return self.data[version.blob_sha256]

    async def publish(self, run, before, after, metadata=None):
        """Under the matter lock: stage all fallible work before switching HEAD."""
        from packages.contracts.tools import GateDecision

        old = self.docs[run.target_document_id]
        parent = self.versions[old.head_version_id]
        if sha256(before).hexdigest() != parent.blob_sha256:
            return GateDecision(
                allowed=False,
                error_code="ANCHOR_STALE_CONFLICT",
                message="The document changed while drafting.",
            )
        digest = sha256(after).hexdigest()
        doc = old.model_copy(deep=True)
        doc.head_version_id = uuid4()
        version = d.DocumentVersion(
            id=doc.head_version_id,
            document_id=doc.id,
            parent_version_id=parent.id,
            version_num=1
            + max(
                v.version_num for v in self.versions.values() if v.document_id == doc.id
            ),
            blob_sha256=digest,
            created_at=now(),
            op_batch_id=(
                f"{run.workflow_id}:{parent.id}"
                if old.role == "target_xlsx"
                else run.workflow_id
            ),
            metadata_json=metadata or {},
        )
        if any(row.get("disposition") == "CALCULATED"
               for row in version.metadata_json.get("coverage", ())):
            from backend.core.approval import calculation_inputs

            version.metadata_json["calculation_inputs"] = calculation_inputs(self, doc.matter_id)
        item = await self.services.ingest(doc, after)
        if item.document.id != doc.id or item.document.head_version_id != version.id:
            raise ValueError("Ingestion returned the wrong version")
        previous = self.index[parent.id]
        if version.metadata_json.get("origin") != "promote" and len(
            previous.clauses
        ) == len(item.clauses):
            # The batch oracle proves paragraph alignment; never infer this for a native save.
            version.metadata_json["anchor_updates"] = {
                str(a.anchor.id): str(b.anchor.id)
                for a, b in zip(previous.clauses, item.clauses)
                if a.anchor.id != b.anchor.id
            }
        if version.metadata_json.get("edits") or version.metadata_json.get("open_items"):
            # Anchor IDs can change with the paragraph text. Preserve the base
            # anchor for provenance and bind the review UI to the reindexed one.
            clauses = {str(c.anchor.id): c for c in item.clauses}
            updates = version.metadata_json.get("anchor_updates", {})
            for key in ("edits", "open_items"):
                for entry in version.metadata_json.get(key, []):
                    anchor = entry.get("anchor")
                    if not anchor:
                        continue
                    entry["result_anchor"] = updates.get(anchor, anchor)
                    clause = clauses.get(entry["result_anchor"])
                    if not clause:
                        continue
                    spans = [UUID(ref["span_id"]) for ref in entry.get("citations", [])]
                    if spans:
                        clause.cited_span_ids = list(dict.fromkeys([*clause.cited_span_ids, *spans]))
        if self.services.blobs:
            self.refs[digest] = await self.services.blobs.put_bytes(
                after, content_type=doc.mime_type
            )
        else:
            self.data[digest] = after

        self.versions[version.id] = version
        self.index[version.id] = item
        self.docs[doc.id] = doc
        try:
            await asyncio.to_thread(self.refresh, doc.matter_id)
        except Exception:
            self.docs[doc.id] = old
            del self.index[version.id], self.versions[version.id]
            raise
        return GateDecision(
            allowed=True,
            message="Committed new canonical version",
            details={"version_id": str(version.id)},
        )

    async def prepare_document(self, mid, filename, role, mime, data, parent=None, *, staged_ref=None):
        digest = sha256(data).hexdigest()
        if staged_ref and (staged_ref.sha256 != digest or staged_ref.byte_size != len(data)):
            raise HTTPException(422, "Staged object mismatch")
        version = d.DocumentVersion(
            id=uuid4(),
            document_id=parent.document_id if parent else uuid4(),
            parent_version_id=parent.id if parent else None,
            version_num=1,
            blob_sha256=digest,
            created_at=now(),
        )
        doc = d.DocumentRecord(
            id=version.document_id,
            matter_id=mid,
            head_version_id=version.id,
            original_blob_sha256=digest,
            filename=filename,
            mime_type=mime,
            role=role,
            created_at=now(),
        )
        if parent:
            original = self.docs[doc.id]
            doc.original_blob_sha256 = original.original_blob_sha256
            doc.created_at = original.created_at
        if role.startswith("export_"):
            item = IndexedDocument(doc)
        elif self.services.ingest:
            item = await self.services.ingest(doc, data)
        else:
            raise HTTPException(503, "Ingestion not configured")
        if item.document.id != doc.id or item.document.head_version_id != version.id:
            raise ValueError("Ingestion returned the wrong version")
        if staged_ref:
            self.refs[digest] = staged_ref
        elif self.services.blobs:
            self.refs[digest] = await self.services.blobs.put_bytes(
                data, content_type=mime
            )
        else:
            self.data[digest] = data
        return item, version

    async def save(self, mid, filename, role, mime, data, parent=None, *, staged_ref=None):
        item, version = await self.prepare_document(
            mid, filename, role, mime, data, parent, staged_ref=staged_ref
        )
        doc = item.document
        async with self.locks[mid]:
            if parent:
                version.version_num = 1 + max(
                    v.version_num
                    for v in self.versions.values()
                    if v.document_id == doc.id
                )
                version.metadata_json = {"branch": "onlyoffice"}
            else:
                self.docs[doc.id] = item.document
            self.index[version.id] = item
            self.versions[version.id] = version
            try:
                if not parent and not role.startswith("export_"):
                    await asyncio.to_thread(self.refresh, mid)
            except Exception:
                self.docs.pop(doc.id, None)
                del self.index[version.id], self.versions[version.id]
                raise
        return item, version

    def emit(self, run, kind, payload):
        events = self.events[run.id]
        events.append(
            d.RunEvent(
                id=len(events) + 1,
                workflow_id=run.workflow_id,
                event_type=kind,
                redacted_payload_json=payload,
                created_at=now(),
            )
        )
        run.updated_at = now()

    async def execute(self, run, request):
        def emit(kind, payload):
            self.emit(run, kind, payload)

        async with self.locks[run.matter_id]:
            run.status = e.RunStatus.RUNNING
            emit(e.EventType.RUN_STARTED, {})
            try:
                run.current_phase = "audit"
                ledger = self.ledgers[run.matter_id]
                emit(
                    e.EventType.LEDGER_UPDATED,
                    {"facts": len(ledger.facts), "issues": len(ledger.issues)},
                )
                if request.mode != "audit_only":
                    run.current_phase = "draft"
                    emit(e.EventType.PHASE_CHANGED, {"phase": "draft"})
                    doc = self.docs[run.target_document_id]
                    agent: DraftingAgent = self.services.agent_factory(self, run)
                    from backend.core.agent.pipeline import Pipeline

                    if isinstance(agent, Pipeline):
                        agent.instruction = request.instruction
                    await agent.draft(
                        self.current(run.matter_id),
                        self.index[doc.head_version_id],
                        ledger,
                        request.authorized_assumptions,
                        emit,
                    )
                run.status = e.RunStatus.COMPLETED
                emit(e.EventType.RUN_COMPLETED, {})
            except Exception as exc:  # noqa: BLE001 - isolate provider errors at run boundary
                import logging
                import re

                logging.getLogger(__name__).exception("Drafting run %s failed", run.id)
                detail = re.sub(
                    r"(?:Bearer\s+\S+|nvapi-\S+|sk-\S+|rpa_\S+)",
                    "[REDACTED]",
                    str(exc),
                ).strip()
                msg = (
                    f"{type(exc).__name__}: {detail[:240]}"
                    if detail
                    else type(exc).__name__
                )
                run.status = e.RunStatus.FAILED
                run.error_message = msg
                emit(e.EventType.RUN_FAILED, {"error": msg})
