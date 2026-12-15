"""Disposable document processor. Only typed JSON and verified bytes cross back."""

import asyncio
import hashlib
import os
import stat
import tempfile
import time
from contextlib import asynccontextmanager
from threading import Lock
from pathlib import Path

from fastapi import HTTPException

from backend import telemetry as tel
from backend.core.ingest.office import MAX_BYTES, MIME
from packages.contracts import ConversionReport

class Capacity:
    """Review threads use private event loops. Share slots, not asyncio waiters."""

    def __init__(self, limit):
        self.limit = limit
        self.active = self.peak = 0
        self.lock = Lock()

    def acquire(self):
        with self.lock:
            if self.active >= self.limit:
                return False
            self.active += 1
            self.peak = max(self.peak, self.active)
            return True

    @asynccontextmanager
    async def reserve(self, timeout=15.0):
        wait_start = time.monotonic()
        try:
            async with asyncio.timeout(timeout):
                while not self.acquire():
                    await asyncio.sleep(0.05)
        except TimeoutError:
            wait_ms = (time.monotonic() - wait_start) * 1000.0
            tel.metrics.observe("ledger_isolation_wait_ms", wait_ms, backend="docker", outcome="timeout")
            tel.metrics.inc("ledger_isolation_timeouts_total", backend="docker", reason="pool_timeout")
            tel.emit("isolation.job", "timeout", duration_ms=wait_ms, backend="docker", reason="pool_timeout")
            raise
        wait_ms = (time.monotonic() - wait_start) * 1000.0
        tel.metrics.observe("ledger_isolation_wait_ms", wait_ms, backend="docker", outcome="ok")
        tel.metrics.gauge("ledger_isolation_slots_available", self.limit - self.active, backend="docker")
        tel.metrics.gauge("ledger_isolation_slots_active", self.active, backend="docker")
        try:
            yield
        finally:
            with self.lock:
                self.active -= 1
                avail = self.limit - self.active
                act = self.active
            tel.metrics.gauge("ledger_isolation_slots_available", avail, backend="docker")
            tel.metrics.gauge("ledger_isolation_slots_active", act, backend="docker")


capacity = Capacity(int(os.getenv("PROCESS_LIMIT", "2")))


def validate_spec(body):
    ext = body.filename.rpartition(".")[2].lower()
    if (
        ext not in MIME
        or body.role not in ("target_" + ext, "source_" + ext)
        or body.content_type not in (MIME[ext], "application/octet-stream")
        or not body.sha256
        or body.byte_size > MAX_BYTES
        or any(c in body.filename for c in ("/", "\\", "\x00"))
    ):
        raise HTTPException(
            422,
            "Choose a PDF, DOCX or XLSX with matching type, SHA-256 and size up to 100 MiB",
        )


def output(path, limit=512 * 1024**2):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise HTTPException(422, "Invalid processor output")
    return path.read_bytes()


async def execute(root, doc, data, action):
    from backend.sandbox import ProcessorTransientError, dispatch

    (root / "document").write_text(doc.model_dump_json())
    (root / "input").write_bytes(data)
    from backend.job import Job, UnsupportedPDF

    try:
        job = Job.pin(root, doc, action)
    except ValueError:
        raise HTTPException(422, "Invalid processor request") from None
    (root / "job").write_text(job.model_dump_json())
    started = time.monotonic()
    backend = (
        "cloudflare" if os.getenv("PROCESSOR_URL")
        else ("broker" if (os.getenv("PROCESSOR_HOST") or os.getenv("PROCESSOR_SOCKET")) else "docker")
    )
    try:
        await dispatch(root)
        await asyncio.to_thread(job.accept, output(root / "receipt", 4096), root)
        tel.emit("isolation.job", "ok", duration_ms=(time.monotonic() - started) * 1000.0, backend=backend)
    except UnsupportedPDF:
        tel.emit("isolation.job", "unsupported", duration_ms=(time.monotonic() - started) * 1000.0, backend=backend)
        raise HTTPException(
            422, "Unsupported PDF. Remove active content or provide an unencrypted static copy."
        ) from None
    except TimeoutError:
        tel.metrics.inc("ledger_isolation_timeouts_total", backend=backend)
        tel.emit("isolation.job", "timeout", duration_ms=(time.monotonic() - started) * 1000.0, backend=backend)
        raise HTTPException(
            422, "Processing deadline exceeded. Split the file and retry."
        ) from None
    except ProcessorTransientError:
        tel.metrics.inc("ledger_isolation_capability_failures_total", backend=backend, reason="transient")
        tel.emit("isolation.job", "dependency_error", duration_ms=(time.monotonic() - started) * 1000.0,
                 backend=backend, reason="transient")
        raise HTTPException(503, "Processor temporarily unavailable") from None
    except (OSError, ValueError, EOFError, ExceptionGroup):
        tel.metrics.inc("ledger_isolation_capability_failures_total", backend=backend, reason="capability")
        tel.emit("isolation.job", "dependency_error", duration_ms=(time.monotonic() - started) * 1000.0,
                 backend=backend, reason="capability")
        raise HTTPException(422, "Cannot process file or isolation unavailable") from None


async def request(action, doc, data, operation=b"", candidate=None):
    """Internal adapter: caller owns policy, operation schema and result decoding."""
    async with capacity.reserve():
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "operation").write_bytes(operation)
            if candidate is not None:
                (root / "candidate").write_bytes(candidate)
            await execute(root, doc, data, action)
            report = root / "report"
            return output(root / "result"), output(report) if report.exists() else None


async def released(db, version):
    """Recheck historical originals before download, editor access or canvas preview."""
    doc = db.docs[version.document_id]
    data = await db.read(version)
    if doc.filename.lower().endswith(".pdf"):
        pinned = doc.model_copy(update={"head_version_id": version.id})
        digest, _ = await request("pdf_check", pinned, data)
        if digest != version.blob_sha256.encode():
            raise HTTPException(422, "PDF digest mismatch")
    return data


async def workbook(doc, data, op):
    """Stage and independently verify in fresh jobs before publication."""
    from pydantic import TypeAdapter
    from backend.core.excel.batch import Unverified

    operation = op.model_dump_json().encode()
    try:
        result, _ = await request("workbook", doc, data, operation)
        raw, _ = await request("verify_book", doc, data, operation, result)
        lineage = TypeAdapter(dict[str, dict]).validate_json(raw)
    except (HTTPException, ValueError):
        from backend import telemetry as tel

        tel.metrics.inc("ledger_legal_gate_total", op="legal.excel", gate="excel_recalc_error")
        tel.emit("legal.excel", "business_denied", gate="excel_recalc_error")
        raise Unverified("Workbook processing or verification failed") from None
    return result, dict(input=op.model_dump(mode="json"), lineage=lineage)


async def distribution(doc, data):
    async with capacity.reserve():
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            await execute(root, doc, data, "distribution")
            return output(root / "result")


async def convert(doc, data, fmt):
    async with capacity.reserve():
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            await execute(root, doc, data, fmt)
            return output(root / "result"), ConversionReport.model_validate_json(
                output(root / "report")
            )


def checked_artifacts(root, item, doc):
    if (
        item.document.id != doc.id
        or item.document.head_version_id != doc.head_version_id
        or item.document.matter_id != doc.matter_id
        or item.document.role != doc.role
        or item.document.filename != doc.filename
        or item.document.original_blob_sha256 != doc.original_blob_sha256
        or any(c.anchor.document_id != doc.id for c in item.clauses)
    ):
        raise HTTPException(422, "Document mismatch")
    artifacts = {}
    for path in root.glob("blob-*"):
        raw = output(path)
        digest = hashlib.sha256(raw).hexdigest()
        if path.name != "blob-" + digest:
            raise HTTPException(422, "Artifact digest mismatch")
        artifacts[digest] = raw
    for page in item.inventory.get("pages", []):
        raw = page.get("doclang_sha256")
        if raw and raw not in artifacts:
            raise HTTPException(422, "Missing OCR transcript")
    for span in item.spans:
        if span.version_id != doc.head_version_id:
            raise HTTPException(422, "Evidence version mismatch")
        crop = getattr(span.locator, "crop_blob_sha256", None)
        if crop and crop not in artifacts:
            raise HTTPException(422, "Missing evidence crop")
    return artifacts


async def store_artifacts(store, artifacts):
    # Every failure cancels sibling writes and prevents publication.
    pending = iter(artifacts.values())

    async def writer():
        for raw in pending:
            await store.put_bytes(raw)

    async with asyncio.TaskGroup() as group:
        for _ in range(min(4, len(artifacts))):
            group.create_task(writer())


def isolated_ingest(store):
    from backend.api.persistence import INDEX

    async def ingest(doc, data):
        from backend.scans import prepare

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            indexed = await prepare(doc, data, root / "transcripts", index_root=root)
            if not indexed:
                try:
                    async with capacity.reserve():
                        await execute(root, doc, data, "index")
                except TimeoutError:
                    raise HTTPException(503, "Processor busy") from None
            item = await asyncio.to_thread(INDEX.validate_json, output(root / "result"))
            artifacts = await asyncio.to_thread(checked_artifacts, root, item, doc)
            await store_artifacts(store, artifacts)
            item.inventory["artifacts"] = list(artifacts)
            doc.execution_audit = item.document.execution_audit
            item.document = doc
            return item

    return ingest
