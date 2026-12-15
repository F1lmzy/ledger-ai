"""Linux child process; install limits before loading document engines."""

import asyncio
import ctypes
import errno
import os
import resource
import socket
import sys
from pathlib import Path


def restrict():
    for name, limit in [
        ("AS", 3 * 1024**3),
        ("CPU", 180),
        ("FSIZE", 512 * 1024**2),
        ("NOFILE", 256),
        ("CORE", 0),
    ]:
        resource.setrlimit(getattr(resource, "RLIMIT_" + name), (limit, limit))
    os.umask(0o077)
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(lib.seccomp_init(0x7FFF0000))  # SCMP_ACT_ALLOW

    class Filter(ctypes.Structure):
        _fields_ = [
            ("arg", ctypes.c_uint),
            ("op", ctypes.c_int),
            ("a", ctypes.c_uint64),
            ("b", ctypes.c_uint64),
        ]

    # UNO uses a local pipe. Deny creation of non-Unix sockets in descendants.
    arg = Filter(0, 1, socket.AF_UNIX, 0)  # SCMP_CMP_NE
    for syscall in [
        b"socket",
        b"io_uring_setup",
        b"ptrace",
        b"process_vm_readv",
        b"process_vm_writev",
    ]:
        nr = lib.seccomp_syscall_resolve_name(syscall)
        if nr < 0 or lib.seccomp_rule_add_array(
            ctx, 0x50000 | errno.EPERM, nr, int(syscall == b"socket"), ctypes.byref(arg)
        ):
            raise RuntimeError("seccomp unavailable")
    if lib.seccomp_load(ctx):
        raise RuntimeError("seccomp unavailable")


def main(action):
    from backend.api.persistence import INDEX
    from backend.app import (
        MemoryBlobStore,
        build_ocr_client,
        make_ingest,
    )
    from backend.core.conversion import ConversionEngine
    from packages.contracts import DocumentRecord

    doc = DocumentRecord.model_validate_json(Path("document").read_bytes())
    from backend.job import Job, Receipt, fingerprint

    job = Job.model_validate_json(Path("job").read_bytes())
    from backend.capabilities import limits
    from backend.core.ingest.office import read_package, validate_upload

    limits()
    job.validate_input(Path("."), doc, action)
    data = Path("input").read_bytes()
    ext = validate_upload(doc.filename, data)
    from backend.pdf_policy import validate_pdf

    if ext == "pdf":
        try:
            validate_pdf(data)
        except Exception:
            Path("receipt").write_text(Receipt(job=job, error="unsupported").model_dump_json())
            return
    else:
        read_package(data, ext)
        if Path("candidate").exists():
            read_package(Path("candidate").read_bytes(), ext)
    ocr = build_ocr_client()
    if action == "compile":
        from backend.word_jobs import compile_job

        result = compile_job(doc, data)
    elif action == "verify_word":
        from backend.word_jobs import verify_job

        result = verify_job(data)
    elif action in {"layout", "grid"}:
        from backend.layout_jobs import inspect_layout

        result = inspect_layout(doc, data, action)
    elif action == "link":
        from backend.link_jobs import link_job

        result = link_job(doc, data)
    elif action == "compare":
        from backend.api.collaboration import Differences, package_diff

        diff = package_diff(doc.role, data, Path("candidate").read_bytes())
        result = Differences.model_validate(diff).model_dump_json().encode()
    elif action == "stage":
        from backend.book_jobs import stage_ranges

        result = stage_ranges(data)
    elif action == "verify_book":
        import json
        from backend.core.agent.workbook import check_target
        from backend.core.excel import ExcelEngine
        from backend.core.excel.batch import verify_package
        from packages.contracts.api import WorkbookInput

        op = WorkbookInput.model_validate_json(Path("operation").read_bytes())
        check_target(doc, op)
        candidate = Path("candidate").read_bytes()
        verify_package(data, candidate, op)
        result = json.dumps(ExcelEngine().lineage(candidate)).encode()
    elif action == "inspect_book":
        from backend.core.agent.workbook import inspect
        from packages.contracts.api import WorkbookInput

        op = WorkbookInput.model_validate_json(Path("operation").read_bytes())
        result = inspect(data, op).encode()
    elif action == "scope":
        import json
        from backend.core.agent.workbook import scoped_cells
        from packages.contracts.api import WorkbookScope

        scope = WorkbookScope.model_validate_json(Path("operation").read_bytes())
        result = json.dumps(scoped_cells(data, scope)).encode()
    elif action == "snapshot":
        import json
        from backend.api.workbook import snapshot_cells

        result = json.dumps(snapshot_cells(data)).encode()
    elif action == "preview":
        import json
        from backend.api.workbook import calculate_preview
        from packages.contracts.api import WorkbookInput

        op = WorkbookInput.model_validate_json(Path("operation").read_bytes())
        result = json.dumps(calculate_preview(data, op)).encode()
    elif action == "pdf_check":
        from hashlib import sha256

        result = sha256(data).hexdigest().encode()
    elif action == "probe":
        from backend.capabilities import challenge

        result = challenge()
    elif action == "distribution":
        from backend.core.conversion.clean import clean_pdf

        result = clean_pdf(data)
    elif action == "render":
        from backend.raster import render

        result = render(data, doc)
    elif action == "index_or_render":
        from backend.core.ingest.pdf import _inspect
        from backend.raster import render

        pages = _inspect(data)
        if any(info["ocr"] for info in pages):
            Path("report").write_bytes(b"rasters")
            result = render(data, doc, pages=pages)
        else:
            blobs = MemoryBlobStore()
            from backend.core.excel import ExcelEngine

            ingest = make_ingest(blobs, ocr, ExcelEngine())
            item = asyncio.run(ingest(doc, data, inspected_pages=pages))
            for key, raw in blobs._data.items():
                Path("blob-" + key).write_bytes(raw)
            Path("report").write_bytes(b"index")
            result = INDEX.dump_json(item)
    elif action == "index":
        if Path("transcripts").exists():
            import json
            from backend.transcripts import Transcripts

            ocr = Transcripts(json.loads(Path("transcripts").read_bytes()))
        blobs = MemoryBlobStore()
        from backend.core.excel import ExcelEngine

        ingest = make_ingest(blobs, ocr, ExcelEngine())
        item = asyncio.run(ingest(doc, data))
        for key, raw in blobs._data.items():
            Path("blob-" + key).write_bytes(raw)
        result = INDEX.dump_json(item)
    elif action == "workbook":
        from backend.core.agent.workbook import check_target, inspect
        from backend.core.excel import ExcelEngine
        from backend.core.excel.batch import stage
        from packages.contracts.api import WorkbookInput

        op = WorkbookInput.model_validate_json(Path("operation").read_bytes())
        check_target(doc, op)
        inspect(data, op)
        result, _ = stage(ExcelEngine(), data, op)
    else:
        result, report = ConversionEngine(ocr=ocr).convert(
            data, source_filename=doc.filename, target_format=action
        )
        Path("report").write_text(report.model_dump_json())
    if action in {"pdf", "distribution"}:
        validate_pdf(result)
    Path("result").write_bytes(result)
    receipt = Receipt(job=job, digest=fingerprint(Path(".")))
    Path("receipt").write_text(receipt.model_dump_json())


if __name__ == "__main__":
    import tempfile
    from backend.frames import receive_request, send_results
    from backend.job import Job

    restrict()
    os.chdir(tempfile.mkdtemp())
    receive_request(sys.stdin.buffer, Path("."))
    request = Job.model_validate_json(Path("job").read_bytes())
    stream = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    main(request.action)
    send_results(Path("."), stream)
