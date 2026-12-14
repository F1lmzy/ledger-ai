"""Unified, document-agnostic ledger-ai ASGI app and durable section handler."""

from __future__ import annotations

import asyncio
import html
import os
import re
import shutil
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

from dotenv import load_dotenv
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

load_dotenv(override=False)

from backend.api import Services, State, create_app
from backend.core.agent import DraftingAgent, LiteLLMProvider
from backend.core.agent.engines import EngineCommit
from backend.core.conversion import ConversionEngine
from backend.core.evidence import CitationGate
from backend.core.excel import ExcelEngine
from backend.core.ingest import GraniteOcrClient, ingest_document
from backend.core.ledger import IndexedDocument
from backend.core.storage import blob_store
from backend.core.word import WordRedlineEngine
from backend.core.word.anchors import anchors as word_anchors
from backend.core.word.oracle import project as project_word
from backend.core.word.package import COMMENTS, DOC, REVISIONS, W, parse, unpack
from packages.contracts import domain as d
from packages.contracts import tools as t
from packages.contracts.api import ClauseReviewItem

UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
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
    root = Path(os.getenv("OCR_REPLAY_DIR", ""))
    bundled = Path(__file__).parent / "core/ingest/replay"
    fixtures = {p.stem: p.read_text() for p in bundled.glob("*.xml")}
    if not os.getenv("OCR_REPLAY_DIR"):
        return fixtures
    for xml_file in sorted(root.glob("*.xml")):
        stem = xml_file.stem.lower()
        if len(stem) == 64 and all(c in "0123456789abcdef" for c in stem):
            fixtures[stem] = xml_file.read_text(encoding="utf-8")
    return fixtures


def build_ocr_client() -> GraniteOcrClient:
    backend = "replay" if os.getenv("EVAL_MODE", "offline") == "offline" else os.getenv("OCR_BACKEND", "replay").lower()
    if backend != "replay":
        client = GraniteOcrClient(backend)
        if budget := os.getenv("OCR_LIVE_PAGE_BUDGET"):
            client.remaining = int(budget)
            client.replay = GraniteOcrClient("replay",fixtures=load_replay_fixtures())
        return client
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
                    "text": project_word(c, True),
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
        try:
            result = await ingest_document(
                data,
                filename=doc.filename,
                mime_type=doc.mime_type,
                version_id=doc.head_version_id,
                ocr_client=ocr_client,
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
            inventory=result.inventory,
        )

    return ingest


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
            metadata = {}
            if isinstance(proposal, t.ProposeExcelInputInput):
                metadata = {"input": proposal.model_dump(mode="json"), "evidence": comment,
                            "lineage": await run_in_threadpool(excel_engine.lineage, after)}
            result = await state.publish(run, before, after, metadata)
            if result.allowed:
                item = state.index[state.docs[doc.id].head_version_id]
                word_engine.baseline = {c.anchor.id: c.anchor for c in item.clauses}
            return result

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

        use_live = os.getenv("EVAL_MODE", "offline") == "live"
        from backend.core.agent.pipeline import Pipeline

        return Pipeline(state, run, LiteLLMProvider() if use_live else None, gate, commit)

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
