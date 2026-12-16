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
        self._carry_citations(parent, version, previous, item)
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
        self._bind_review_link_spans(version, item)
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

    @staticmethod
    def _merge_refs(existing, incoming):
        seen = {
            (r.get("span_id"), r.get("version"), r.get("verbatim_quote"))
            for r in existing
        }
        merged = list(existing)
        for ref in incoming:
            key = (ref.get("span_id"), ref.get("version"), ref.get("verbatim_quote"))
            if key not in seen:
                seen.add(key)
                merged.append(dict(ref))
        return merged

    def _carry_citations(self, parent, version, previous, item):
        if item.document.role != "target_docx":
            return
        from copy import deepcopy
        from .collaboration import relocate
        from .review import approved_fills

        clauses = {str(c.anchor.id): c for c in item.clauses}
        updates = dict(version.metadata_json.get("anchor_updates", {}))
        if not updates and previous.clauses:
            for old_clause in previous.clauses:
                oid = str(old_clause.anchor.id)
                if oid in clauses:
                    continue
                found = relocate(old_clause, item.clauses)
                if found:
                    updates[oid] = str(found.anchor.id)

        def map_anchor(aid):
            mapped = updates.get(aid, aid)
            return mapped if mapped in clauses else None

        meta = parent.metadata_json or {}
        links = {}
        for old_aid, entry in meta.get("review_links", {}).items():
            target_aid = map_anchor(old_aid)
            if not target_aid:
                continue
            row = links.setdefault(target_aid, {})
            for field in ("fill", "item"):
                if entry.get(field):
                    row[field] = self._merge_refs(row.get(field, []), entry[field])
            if entry.get("issues"):
                row["issues"] = list(dict.fromkeys([*row.get("issues", []), *entry["issues"]]))

        for group, field in (("edits", "fill"), ("open_items", "item")):
            for entry in meta.get(group, []):
                old_aid = entry.get("result_anchor") or entry.get("anchor")
                if not old_aid or not entry.get("citations"):
                    continue
                target_aid = map_anchor(old_aid)
                if not target_aid:
                    continue
                row = links.setdefault(target_aid, {})
                row[field] = self._merge_refs(row.get(field, []), entry["citations"])

        ledger = self.ledgers.get(item.document.matter_id)
        if ledger:
            for finding in ledger.issues:
                key = str(finding.anchor_id) if finding.anchor_id else ""
                if key and key in updates and updates[key] in clauses:
                    row = links.setdefault(updates[key], {})
                    row["issues"] = list(
                        dict.fromkeys([*row.get("issues", []), str(finding.id)])
                    )

        edited = set()
        req = version.metadata_json.get("request") or {}
        if req.get("anchor"):
            edited.add(str(req["anchor"]))
        for entry in version.metadata_json.get("edits", []):
            if entry.get("anchor"):
                edited.add(str(entry["anchor"]))
        old_text = {str(c.anchor.id): c.accepted_text for c in previous.clauses}
        for old_aid, new_aid in updates.items():
            if new_aid in clauses and old_text.get(old_aid) != clauses[new_aid].accepted_text:
                edited.add(old_aid)

        prior_approved = [
            mapped
            for aid in approved_fills(self, parent)
            if aid not in edited and (mapped := map_anchor(aid))
        ]
        if links:
            version.metadata_json["review_links"] = deepcopy(links)
        if prior_approved:
            version.metadata_json["prior_fill_reviews"] = sorted(set(prior_approved))

    @staticmethod
    def _bind_review_link_spans(version, item):
        links = version.metadata_json.get("review_links")
        if not links:
            return
        clauses = {str(c.anchor.id): c for c in item.clauses}
        for aid, row in links.items():
            clause = clauses.get(aid)
            if not clause:
                continue
            spans = []
            for field in ("fill", "item"):
                for ref in row.get(field, []):
                    if ref.get("span_id"):
                        spans.append(UUID(ref["span_id"]))
            if spans:
                clause.cited_span_ids = list(dict.fromkeys([*clause.cited_span_ids, *spans]))

    async def prepare_document(self, mid, filename, role, mime, data, parent=None, *, staged_ref=None):
        original_digest = sha256(data).hexdigest()
        if staged_ref and (
            staged_ref.sha256 != original_digest or staged_ref.byte_size != len(data)
        ):
            raise HTTPException(422, "Staged object mismatch")
        selected = None
        if (
            parent is None
            and role in {"source_pdf", "target_pdf"}
            and filename.lower().endswith(".pdf")
        ):
            from backend.static_sources import select_static_copy

            selected = select_static_copy(data, filename)
        readable = selected.data if selected else data
        digest = sha256(readable).hexdigest()
        version = d.DocumentVersion(
            id=uuid4(),
            document_id=parent.document_id if parent else uuid4(),
            parent_version_id=parent.id if parent else None,
            version_num=1,
            blob_sha256=digest,
            created_at=now(),
        )
        if selected:
            version.metadata_json = {"source_substitution": selected.provenance}
        doc = d.DocumentRecord(
            id=version.document_id,
            matter_id=mid,
            head_version_id=version.id,
            original_blob_sha256=original_digest,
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
            item = await self.services.ingest(doc, readable)
        else:
            raise HTTPException(503, "Ingestion not configured")
        if item.document.id != doc.id or item.document.head_version_id != version.id:
            raise ValueError("Ingestion returned the wrong version")
        if selected:
            note = (
                "Indexed from approved passive static copy; original active PDF "
                f"retained as evidence (SHA-256 {original_digest})."
            )
            audit = item.document.execution_audit
            audit.notes = f"{audit.notes} · {note}" if audit.notes else note
            doc.execution_audit = audit
            item.document = doc
        if staged_ref:
            self.refs[original_digest] = staged_ref
        elif self.services.blobs:
            self.refs[original_digest] = await self.services.blobs.put_bytes(
                data, content_type=mime
            )
        else:
            self.data[original_digest] = data
        if selected:
            if self.services.blobs:
                self.refs[digest] = await self.services.blobs.put_bytes(
                    readable, content_type=mime
                )
            else:
                self.data[digest] = readable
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
                r"(?:Bearer\s+\S+|nvapi-\S+|sk-\S+|rpa_\S+|oc_sk_\S+)",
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
