"""Disposable document processor. Only typed JSON and verified bytes cross back."""

import asyncio
import hashlib
import os
import signal
import stat
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from fastapi import HTTPException

from backend.core.ingest.office import MAX_BYTES, MIME
from backend.workflows.runner import Capacity
from packages.contracts import ConversionReport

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
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "TMPDIR": str(root),
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "LANG": "C.UTF-8",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LEDGER_ENV": "processor",
    }
    (root / "document").write_text(doc.model_dump_json())
    (root / "input").write_bytes(data)
    from backend.job import Job

    job = Job.pin(root, doc, action)
    (root / "job").write_text(job.model_dump_json())
    options = {}
    if os.getuid() == 0:
        uid = 65534
        for path in [*root.iterdir(), root]:
            os.chown(path, uid, uid)
        options.update(user=uid, group=uid, extra_groups=[])
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "backend.processor",
        action,
        cwd=root,
        env=env,
        start_new_session=True,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        **options,
    )
    try:
        if await asyncio.wait_for(proc.wait(), 240) != 0:
            raise HTTPException(
                422,
                "Cannot process file. Remove active content, external data and embedded objects or re-export a clean copy.",
            )
        job.accept(output(root / "receipt", 4096))
    except ValueError:
        raise HTTPException(422, "Invalid job result") from None
    except TimeoutError:
        raise HTTPException(
            422, "Processing deadline exceeded. Split the file and retry."
        ) from None
    finally:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


async def workbook(doc, data, op):
    """Use the same limited, credential-free child as ingestion and PDF export."""
    from backend.core.excel import ExcelEngine
    from backend.core.excel.batch import Unverified, verify_package

    async with capacity.reserve():
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "operation").write_text(op.model_dump_json())
            try:
                await execute(root, doc, data, "workbook")
            except HTTPException as exc:
                raise Unverified(exc.detail) from None
            result = output(root / "result")
        await asyncio.to_thread(verify_package, data, result, op)
        lineage = await asyncio.to_thread(ExcelEngine().lineage, result)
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


def isolated_ingest(store):
    from backend.api.persistence import INDEX

    async def ingest(doc, data):
        async with capacity.reserve():
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                from backend.scans import prepare

                await prepare(doc, data, root / "transcripts")
                await execute(root, doc, data, "index")
                item = await asyncio.to_thread(
                    INDEX.validate_json, output(root / "result")
                )
                if (
                    item.document.id != doc.id
                    or item.document.head_version_id != doc.head_version_id
                    or item.document.matter_id != doc.matter_id
                    or item.document.role != doc.role
                    or item.document.filename != doc.filename
                ):
                    raise HTTPException(422, "Document mismatch")
                artifacts = {}
                for path in root.glob("blob-*"):
                    raw = output(path)
                    artifacts[hashlib.sha256(raw).hexdigest()] = raw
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
                for raw in artifacts.values():
                    await store.put_bytes(raw)
                item.inventory["artifacts"] = list(artifacts)
                doc.execution_audit = item.document.execution_audit
                item.document = doc
                return item

    return ingest
