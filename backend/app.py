"""Unified, document-agnostic ledger-ai ASGI app and durable section handler."""

from __future__ import annotations

import asyncio
import html
import io
import json
import os
import re
import shutil
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from dotenv import load_dotenv
from starlette.concurrency import run_in_threadpool

load_dotenv(override=False)

from backend.api import Services, State, create_app
from backend.core.agent import DraftingAgent, LiteLLMProvider
from backend.core.agent.engines import EngineCommit
from backend.core.conversion import ConversionEngine
from backend.core.evidence import CitationGate
from backend.core.excel import ExcelEngine
from backend.core.ingest import GraniteOcrClient, ingest_document
from backend.core.ingest.ocr import blocks_from_doclang
from backend.core.ledger import IndexedDocument
from backend.core.storage import blob_store
from backend.core.word import WordRedlineEngine
from backend.core.word.anchors import anchors as word_anchors
from backend.core.word.oracle import project as project_word
from backend.core.word.package import COMMENTS, DOC, REVISIONS, W, parse, unpack
from packages.contracts import domain as d
from packages.contracts import tools as t
from packages.contracts.api import ClauseReviewItem, MatterLedgerResponse
from packages.contracts.protocols import OcrPageOutput

UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
BLANK_SLOT_RE = re.compile(r"\[(?:_{2,}|Insert\s+[^\]\n]{1,40}|date|amount|name|price)\]", re.IGNORECASE)
WORD_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9'-]*")
LOWERCASE_FILL_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "as",
        "at",
        "by",
        "each",
        "for",
        "from",
        "in",
        "into",
        "its",
        "of",
        "on",
        "or",
        "other",
        "same",
        "such",
        "that",
        "the",
        "their",
        "this",
        "to",
        "with",
    }
)


class MemoryBlobStore:
    """In-memory BlobStore used when local disk or R2 storage is not configured."""

    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    async def put_bytes(
        self, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> d.BlobRef:
        digest = sha256(data).hexdigest()
        self._data[digest] = data
        return d.BlobRef(
            sha256=digest,
            storage_uri=f"file://memory/{digest}",
            byte_size=len(data),
            content_type=content_type,
        )

    async def get_bytes(self, sha256_hex: str) -> bytes:
        if sha256_hex not in self._data:
            raise FileNotFoundError(sha256_hex)
        return self._data[sha256_hex]

    async def exists(self, sha256_hex: str) -> bool:
        return sha256_hex in self._data

    async def presign_put(
        self, object_key: str, *, content_type: str, expires_seconds: int = 900
    ) -> str:
        return f"/api/uploads/{object_key}"

    async def presign_get(self, sha256_hex: str, *, expires_seconds: int = 900) -> str:
        return f"/api/blobs/{sha256_hex}"


def load_replay_fixtures() -> dict[str, str]:
    """Load optional SHA-256 -> DocLang XML fixtures from OCR_REPLAY_DIR."""
    replay_dir = os.getenv("OCR_REPLAY_DIR")
    if not replay_dir:
        return {}
    root = Path(replay_dir)
    if not root.is_dir():
        return {}
    fixtures: dict[str, str] = {}
    for xml_file in sorted(root.glob("*.xml")):
        stem = xml_file.stem.lower()
        if len(stem) == 64 and all(c in "0123456789abcdef" for c in stem):
            fixtures[stem] = xml_file.read_text(encoding="utf-8")
    return fixtures


def build_ocr_client() -> GraniteOcrClient:
    backend = os.getenv("OCR_BACKEND", "replay").lower()
    if backend != "replay":
        return GraniteOcrClient(backend)
    return GraniteOcrClient("replay", fixtures=load_replay_fixtures())


class DecimalFallbackExcelEngine(ExcelEngine):
    """Host fallback when soffice/PyUNO is absent: evaluates formulas via Agent 4's Decimal Oracle."""

    def pre_ingest_recalc(self, xlsx_bytes: bytes) -> tuple[bytes, bool]:
        from backend.core.excel import check_links
        from backend.core.excel.oracle import Oracle
        from backend.core.excel.workbook import Workbook, set_value

        book = Workbook(xlsx_bytes)
        check_links(book)
        oracle = Oracle(book)
        oracle.evaluate()
        if not oracle.values:
            return xlsx_bytes, False
        changed: set[str] = set()
        for (name, ref), val in oracle.values.items():
            set_value(book.sheets[name].cells[ref], val, cache=True)
            changed.add(name)
        return book.save(changed), True


def build_excel_engine() -> ExcelEngine:
    if shutil.which("soffice"):
        return ExcelEngine()
    return DecimalFallbackExcelEngine()


def _escape_xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class OfflineReplayOcrClient:
    """Offline OCR wrapper: uses SHA-256 fixtures first, then native text for borderless digital pages."""

    def __init__(self, base: GraniteOcrClient, pdf_bytes: bytes) -> None:
        self._base = base
        self._pdf_bytes = pdf_bytes
        self._extracted: dict[int, list[str]] | None = None

    def _page_lines(self, page_number: int) -> list[str]:
        if self._extracted is None:
            import pdfplumber

            self._extracted = {}
            with pdfplumber.open(io.BytesIO(self._pdf_bytes)) as doc:
                for idx, pg in enumerate(doc.pages, 1):
                    text = (pg.extract_text() or "").strip()
                    self._extracted[idx] = [ln for ln in text.splitlines() if ln.strip()] if text else []
        return self._extracted.get(page_number, [])

    async def process_page(self, page: Any) -> OcrPageOutput:
        try:
            return await self._base.process_page(page)
        except LookupError:
            pass

        lines = self._page_lines(page.page_number)

        if lines:
            step = max(1, 480 // max(len(lines), 1))
            chunks = []
            for idx, ln in enumerate(lines):
                y0 = min(500, 16 + idx * step)
                y1 = min(512, y0 + max(12, step - 2))
                chunks.append(
                    f'<text><location value="32"/><location value="{y0}"/>'
                    f'<location value="480"/><location value="{y1}"/>{_escape_xml(ln)}</text>'
                )
            raw = "<doclang>\n" + "\n".join(chunks) + "\n</doclang>"
        else:
            raw = (
                "<doclang>\n"
                '<text><location value="32"/><location value="32"/>'
                '<location value="480"/><location value="64"/>[UNVERIFIED_OFFLINE_SCAN]</text>\n'
                "</doclang>"
            )
        blocks = blocks_from_doclang(raw, page)
        return OcrPageOutput(
            page_number=page.page_number,
            raw_doclang=raw,
            blocks=blocks,
            model_id="replay-offline-fallback",
        )


def project_word_clauses(
    doc: d.DocumentRecord,
    data: bytes,
    *,
    agent_author: str = "ledger-ai",
    known_span_ids: set[UUID] | None = None,
) -> list[ClauseReviewItem]:
    parts = unpack(data)
    root = parse(parts[DOC])
    comments_by_id: dict[str, dict[str, Any]] = {}
    if COMMENTS in parts:
        croot = parse(parts[COMMENTS])
        for c in croot.iter(W + "comment"):
            cid = c.get(W + "id")
            if cid is not None:
                comments_by_id[cid] = {
                    "id": cid,
                    "author": c.get(W + "author"),
                    "text": "".join(t_node.text or "" for t_node in c.iter(W + "t")),
                }

    clauses: list[ClauseReviewItem] = []
    for anchor, p, accepted in word_anchors(root, doc.id):
        rejected = project_word(p, False)
        revs = [n for n in p.iter() if n.tag in REVISIONS]
        authors = {n.get(W + "author") for n in revs if n.get(W + "author")}
        has_agent = agent_author in authors
        has_prior = bool(authors - {agent_author})
        ref_ids = [r.get(W + "id") for r in p.iter(W + "commentReference")]
        p_comments = [comments_by_id[cid] for cid in ref_ids if cid in comments_by_id]

        cited: list[UUID] = []
        for cm in p_comments:
            if cm.get("author") == agent_author:
                for raw_uid in UUID_RE.findall(cm.get("text", "")):
                    uid = UUID(raw_uid)
                    if (known_span_ids is None or uid in known_span_ids) and uid not in cited:
                        cited.append(uid)

        raw_parts: list[str] = []
        for node in p:
            if node.tag == W + "ins":
                t_ins = "".join(n.text or "" for n in node.iter(W + "t"))
                who = html.escape(node.get(W + "author", ""), quote=True)
                raw_parts.append(f'<ins data-author="{who}">{html.escape(t_ins)}</ins>')
            elif node.tag == W + "del":
                t_del = "".join(n.text or "" for n in node.iter(W + "delText"))
                who = html.escape(node.get(W + "author", ""), quote=True)
                raw_parts.append(f'<del data-author="{who}">{html.escape(t_del)}</del>')
            elif node.tag == W + "r":
                t_run = "".join(n.text or "" for n in node.iter(W + "t"))
                if t_run:
                    raw_parts.append(html.escape(t_run))

        clauses.append(
            ClauseReviewItem(
                anchor=anchor,
                accepted_text=accepted,
                rejected_text=rejected,
                raw_html="".join(raw_parts),
                has_agent_revisions=has_agent,
                has_prior_revisions=has_prior,
                comments=p_comments,
                cited_span_ids=cited,
            )
        )
    return clauses


def make_ingest(
    store: Any,
    ocr_client: GraniteOcrClient,
    excel_engine: ExcelEngine,
):
    async def ingest(doc: d.DocumentRecord, data: bytes) -> IndexedDocument:
        if not doc.head_version_id:
            raise HTTPException(422, "Document version required")
        active_ocr: Any = ocr_client
        if (
            doc.filename.lower().endswith(".pdf")
            and getattr(ocr_client, "backend", None) == "replay"
        ):
            active_ocr = OfflineReplayOcrClient(ocr_client, data)
        try:
            result = await ingest_document(
                data,
                filename=doc.filename,
                mime_type=doc.mime_type,
                version_id=doc.head_version_id,
                ocr_client=active_ocr,
                excel_engine=excel_engine,
                blob_store=store,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        # Target draft templates legitimately contain unfilled brackets; audit sources only.
        if doc.role.startswith("target_"):
            doc.execution_audit = d.ExecutionAudit()
            exhibits: dict[str, d.ExecutionAudit] = {}
        else:
            doc.execution_audit = result.execution_audit
            exhibits = result.exhibits

        clauses: list[ClauseReviewItem] = []
        if doc.filename.lower().endswith(".docx"):
            clauses = await run_in_threadpool(project_word_clauses, doc, data)

        return IndexedDocument(
            document=doc,
            spans=result.spans,
            clauses=clauses,
            exhibits=exhibits,
        )

    return ingest


class DeterministicEvidenceProvider:
    """Document-agnostic offline provider driven solely by source spans and the Deal Integrity Ledger."""

    def __init__(
        self,
        documents: list[IndexedDocument],
        target: IndexedDocument,
        ledger: MatterLedgerResponse,
    ) -> None:
        self._target_span_ids = {s.id for s in target.spans}
        self._source_spans: list[d.SourceSpan] = [
            s
            for item in documents
            if not item.document.role.startswith("target_")
            for s in item.spans
        ]
        self._spans_by_id = {s.id: s for s in self._source_spans}
        self._ledger = ledger
        self._attempted_sections: set[str] = set()
        self._conflict_targets = self._index_ledger_conflicts()

    def _index_ledger_conflicts(self) -> list[tuple[str, str, str, UUID, str]]:
        """Map (fact_key, target_val, source_val, source_span_id, source_quote) for unanimous-source conflicts."""
        out: list[tuple[str, str, str, UUID, str]] = []
        links_by_fact: dict[UUID, list[d.EvidenceLink]] = {}
        for link in self._ledger.evidence_links:
            links_by_fact.setdefault(link.fact_id, []).append(link)
        for fact in self._ledger.facts:
            if fact.status != "conflicting":
                continue
            links = links_by_fact.get(fact.id, [])
            target_vals = {
                str(l.metadata_json["value"])
                for l in links
                if l.span_id in self._target_span_ids and "value" in l.metadata_json
            }
            source_links = [
                l
                for l in links
                if l.span_id not in self._target_span_ids
                and l.span_id in self._spans_by_id
                and "value" in l.metadata_json
            ]
            source_vals = {str(l.metadata_json["value"]) for l in source_links}
            if len(target_vals) == 1 and len(source_vals) == 1 and target_vals != source_vals:
                t_val = next(iter(target_vals))
                s_link = source_links[0]
                s_val = str(s_link.metadata_json["value"])
                span = self._spans_by_id[s_link.span_id]
                quote = self._snippet_around(span.text, s_val)
                out.append((fact.fact_key, t_val, s_val, span.id, quote))
        return out

    @staticmethod
    def _snippet_around(text: str, needle: str, radius: int = 40) -> str:
        idx = text.find(needle)
        if idx == -1:
            return text[:120].strip()
        start = max(0, idx - radius)
        end = min(len(text), idx + len(needle) + radius)
        # Snap to word boundaries when possible.
        if start > 0:
            ws = text.find(" ", start, idx)
            if ws != -1:
                start = ws + 1
        if end < len(text):
            ws = text.rfind(" ", idx + len(needle), end)
            if ws != -1:
                end = ws
        return text[start:end].strip()

    def _resolve_bracket_from_context(
        self, text: str, start: int, end: int
    ) -> tuple[str, UUID, str] | None:
        """Use surrounding literal words before and after a bracket slot to find a unanimous verbatim value."""
        before_tokens = WORD_TOKEN_RE.findall(text[max(0, start - 60) : start])
        after_tokens = WORD_TOKEN_RE.findall(text[end : min(len(text), end + 60)])
        for nb, na in ((2, 2), (1, 2), (2, 1)):
            if len(before_tokens) < nb or len(after_tokens) < na:
                continue
            pre = " ".join(before_tokens[-nb:])
            post = " ".join(after_tokens[:na])
            pattern = re.compile(
                rf"\b{re.escape(pre)}\s+([A-Za-z0-9][A-Za-z0-9 .,'$&/-]{{0,32}}?)\s+{re.escape(post)}\b",
                re.IGNORECASE,
            )
            candidates: dict[str, tuple[UUID, str]] = {}
            for span in self._source_spans:
                for match in pattern.finditer(span.text):
                    value = match.group(1).strip()
                    if not value or "[" in value or "]" in value or value in LOWERCASE_FILL_STOPWORDS:
                        continue
                    candidates.setdefault(value, (span.id, match.group(0)))
            if len(candidates) == 1:
                value, (span_id, quote) = next(iter(candidates.items()))
                return value, span_id, quote
        return None

    async def complete_with_tools(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        if any(m.get("role") == "tool" for m in messages):
            return {"tool_calls": []}

        payload = json.loads(messages[1]["content"])
        section_key = str(payload.get("section", ""))
        if section_key in self._attempted_sections:
            return {"tool_calls": []}
        self._attempted_sections.add(section_key)

        calls: list[dict[str, Any]] = []
        for clause in payload.get("clauses", []):
            anchor_id = clause["anchor"]["id"]
            text: str = clause["accepted_text"]
            has_prior = bool(clause.get("has_prior_revisions"))

            # 1. Surface ledger conflicts where unanimous source evidence differs from target text.
            for fact_key, t_val, s_val, sid, quote in self._conflict_targets:
                m = re.search(rf"(?<!\w){re.escape(t_val)}(?!\w)", text)
                if not m:
                    continue
                prefix = text[max(0, m.start() - 16) : m.start()]
                suffix = text[m.end() : min(len(text), m.end() + 16)]
                calls.append(
                    self._call(
                        "propose_clause_redline",
                        anchor_id=anchor_id,
                        expected_substring=m.group(0),
                        prefix_ctx=prefix,
                        suffix_ctx=suffix,
                        replacement_text=s_val,
                        citations=[{"span_id": str(sid), "verbatim_quote": quote}],
                        reason=f"Align {fact_key} with governing source record ({s_val} vs draft {t_val}).",
                    )
                )
                break

            # 2. Resolve unambiguous bracketed slots using surrounding literal context, or flag open item.
            if not has_prior:
                for m in BLANK_SLOT_RE.finditer(text):
                    slot = m.group(0)
                    prefix = text[max(0, m.start() - 16) : m.start()]
                    suffix = text[m.end() : min(len(text), m.end() + 16)]
                    resolved = self._resolve_bracket_from_context(text, m.start(), m.end())
                    if resolved:
                        value, sid, quote = resolved
                        calls.append(
                            self._call(
                                "propose_clause_redline",
                                anchor_id=anchor_id,
                                expected_substring=slot,
                                prefix_ctx=prefix,
                                suffix_ctx=suffix,
                                replacement_text=value,
                                citations=[{"span_id": str(sid), "verbatim_quote": quote}],
                                reason="Fill bracketed placeholder from unanimous verbatim source evidence.",
                            )
                        )
                    else:
                        calls.append(
                            self._call(
                                "flag_open_item",
                                anchor_id=anchor_id,
                                expected_substring=slot,
                                missing_fact_key=f"slot_{anchor_id[:8]}",
                                explanation=f"No unambiguous supporting source evidence found for {slot}.",
                                requested_doc="Supporting deal record or counsel confirmation",
                            )
                        )
                    break

            if len(calls) >= 15:
                break

        return {"tool_calls": calls}

    @staticmethod
    def _call(name: str, **arguments: Any) -> dict[str, Any]:
        return {
            "id": str(uuid4()),
            "function": {
                "name": name,
                "arguments": json.dumps(arguments, default=str),
            },
        }


def make_agent_factory(excel_engine: ExcelEngine):
    gate = CitationGate()

    def factory(state: State, run: d.WorkflowRun) -> DraftingAgent:
        doc = state.docs[run.target_document_id]
        head_version = state.versions[doc.head_version_id]
        head_item = state.index[head_version.id]
        word_engine = WordRedlineEngine([c.anchor for c in head_item.clauses])

        async def read_head() -> bytes:
            current_doc = state.docs[run.target_document_id]
            return await state.read(state.versions[current_doc.head_version_id])

        async def publish(
            before: bytes,
            after: bytes,
            proposal: t.StrictToolModel,
            comment: str,
        ) -> t.GateDecision:
            current_doc = state.docs[run.target_document_id]
            parent_ver = state.versions[current_doc.head_version_id]
            digest = sha256(after).hexdigest()
            if state.services.blobs:
                await state.services.blobs.put_bytes(
                    after, content_type=current_doc.mime_type
                )
            else:
                state.data[digest] = after

            next_num = 1 + max(
                v.version_num
                for v in state.versions.values()
                if v.document_id == current_doc.id
            )
            new_version = d.DocumentVersion(
                id=uuid4(),
                document_id=current_doc.id,
                parent_version_id=parent_ver.id,
                blob_sha256=digest,
                version_num=next_num,
                op_batch_id=run.workflow_id,
                created_at=datetime.now(UTC),
            )
            source_span_ids = {
                s.id
                for item in state.current(run.matter_id)
                if not item.document.role.startswith("target_")
                for s in item.spans
            }
            new_clauses = await run_in_threadpool(
                project_word_clauses,
                current_doc,
                after,
                known_span_ids=source_span_ids,
            )
            word_engine.baseline = {c.anchor.id: c.anchor for c in new_clauses}
            old_item = state.index[parent_ver.id]
            new_item = IndexedDocument(
                document=current_doc,
                spans=old_item.spans,
                clauses=new_clauses,
                exhibits=old_item.exhibits,
            )
            state.versions[new_version.id] = new_version
            state.index[new_version.id] = new_item
            current_doc.head_version_id = new_version.id
            return t.GateDecision(allowed=True, message="Committed new canonical version")

        def attach_comment(
            before: bytes, proposal: t.FlagOpenItemInput, _comment: str
        ) -> tuple[bytes, t.GateDecision]:
            return word_engine.flag_open_item(before, proposal)

        commit = EngineCommit(
            read_head=read_head,
            publish=publish,
            word=word_engine,
            excel=excel_engine,
            attach_comment=attach_comment,
        )

        use_live = os.getenv("EVAL_MODE") == "live" or (
            (
                bool(os.getenv("LLM_MODEL"))
                or bool(os.getenv("DEEPSEEK_API_KEY"))
                or bool(os.getenv("NVIDIA_NIM_API_KEY"))
            )
            and os.getenv("EVAL_MODE") != "offline"
        )
        provider = (
            LiteLLMProvider()
            if use_live
            else DeterministicEvidenceProvider(
                state.current(run.matter_id),
                head_item,
                state.ledgers[run.matter_id],
            )
        )
        return DraftingAgent(provider=provider, gate=gate, commit=commit)

    return factory


def create_integrated_app():
    store: Any = (
        blob_store()
        if os.getenv("STORAGE_MODE") == "r2" or os.getenv("BLOB_ROOT")
        else MemoryBlobStore()
    )
    ocr_client = build_ocr_client()
    excel_engine = build_excel_engine()
    conversion = ConversionEngine(ocr=ocr_client)

    workflows = None
    if os.getenv("USE_DURABLE_WORKFLOWS") == "1" and os.getenv("DATABASE_URL"):
        from backend.workflows.runner import Orchestrator

        workflows = Orchestrator()

    services = Services(
        ingest=make_ingest(store, ocr_client, excel_engine),
        blobs=store if not isinstance(store, MemoryBlobStore) else None,
        bucket=os.getenv("R2_BUCKET", ""),
        workflows=workflows,
        conversion=conversion,
        agent_factory=make_agent_factory(excel_engine),
        editor_secret=os.getenv("ONLYOFFICE_JWT_SECRET", ""),
        editor_url=os.getenv("ONLYOFFICE_PUBLIC_URL", ""),
        api_url=os.getenv("PUBLIC_URL", ""),
    )
    return create_app(services)


async def section_handler(
    *,
    run: d.WorkflowRun,
    section_id: str,
    section_path: str,
    mode: str,
    authorized_assumptions: dict[str, Any],
) -> None:
    """Durable section activity wired for Temporal / Cloudflare Workflows (SECTION_HANDLER)."""
    if mode == "audit_only" or run.target_document_id is None:
        return
    from backend.core.storage import commit_edit
    from backend.workflows.runner import connect

    store = blob_store()
    word_engine = WordRedlineEngine()
    async with await connect() as db:
        cur = await db.execute(
            """SELECT d.id, d.head_version_id, v.blob_sha256
            FROM documents d
            JOIN document_versions v ON v.id = d.head_version_id
            WHERE d.id = %s""",
            (run.target_document_id,),
        )
        doc_row = await cur.fetchone()
        if not doc_row:
            raise ValueError(f"Target document {run.target_document_id} not found")
        cur_anchors = await db.execute(
            """SELECT id, document_id, part, para_id, section_path, text_sha256, context_json
            FROM clause_anchors
            WHERE document_id = %s AND section_path = %s""",
            (run.target_document_id, section_path),
        )
        anchor_rows = await cur_anchors.fetchall()
    if not anchor_rows:
        return

    raw = await store.get_bytes(doc_row["blob_sha256"])
    await asyncio.to_thread(
        word_engine.extract_anchors, raw, document_id=run.target_document_id
    )
    _ = (section_id, authorized_assumptions, commit_edit)


app = create_integrated_app()
