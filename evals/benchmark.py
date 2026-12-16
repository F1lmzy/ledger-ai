"""Run the same upload, draft, review, citation and export routes as the workbench."""

import hashlib
import json
import mimetypes
import os
import time
from pathlib import Path
from uuid import UUID

_BASE = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
ROOM = _BASE / "Helioform Data Room" if (_BASE / "Helioform Data Room").is_dir() else _BASE


def register(client, base, path, role=None):
    data = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    role = role or (
        "target_docx" if path.suffix == ".docx" else "source_" + path.suffix[1:]
    )
    meta = dict(
        filename=path.name,
        byte_size=len(data),
        role=role,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    ticket = client.post(base + "/upload-url", json=dict(meta, content_type=mime))
    ticket.raise_for_status()
    ticket = ticket.json()
    client.put(
        ticket["upload_url"], content=data, headers=ticket["required_headers"]
    ).raise_for_status()
    payload = dict(meta, storage_uri=ticket["storage_uri"], mime_type=mime)
    response = client.post(base + "/documents", json=payload)
    response.raise_for_status()
    return response.json()["document"]


def execute(out):
    from fastapi.testclient import TestClient

    from backend.app import create_integrated_app
    from backend.core.ledger.report import scenarios

    start = time.monotonic()
    files = sorted(p for p in ROOM.rglob("*") if p.suffix in {".pdf", ".docx", ".xlsx"})
    if len(files) != 38:
        raise FileNotFoundError("Incomplete benchmark corpus")
    app = create_integrated_app()
    db = app.state.db
    out.mkdir(parents=True, exist_ok=True)

    def save(name, data):
        (out / name).write_text(
            json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"
        )

    mode = os.getenv("EVAL_MODE", "offline")
    with TestClient(app) as client:
        mid = client.post("/api/matters", json={"name": "Series A transaction"}).json()[
            "matter"
        ]["id"]
        base = "/api/matters/" + mid
        for n, p in enumerate(files, 1):
            print(n, p.name, flush=True)
            doc = register(client, base, p)
            if doc["role"] == "target_docx":
                target = doc
        did = target["id"]
        url = "/api/documents/" + did
        result = client.post(
            base + "/runs", json={"target_document_id": did, "mode": "full"}
        )
        result.raise_for_status()
        rid = result.json()["run"]["id"]
        run = client.get("/api/runs/" + rid).json()["run"]
        print(run, flush=True)
        if run["status"] != "COMPLETED":
            raise RuntimeError(run.get("error_message"))
        vid = db.docs[UUID(did)].head_version_id
        review = client.get(f"{url}/versions/{vid}/review").json()
        meta = review["version"]["metadata_json"]
        save("Draft_Coverage.json", meta["coverage"])
        for edit in meta["edits"]:
            for ref in edit["citations"]:
                r = client.get(ref["url"], params={"quote": ref["verbatim_quote"]})
                r.raise_for_status()
                assert r.json()["span"]["id"] == ref["span_id"]
        save("Citation_Report.json", meta["edits"])
        (out / "Helioform_SPA_Redlined.docx").write_bytes(
            client.get(review["download_url"]).raise_for_status().content
        )
        result = client.post(
            url + "/exports", json={"version_id": str(vid), "target_format": "pdf"}
        )
        result.raise_for_status()
        pdf = client.get(result.json()["download_url"]).raise_for_status().content
        assert pdf.startswith(b"%PDF-")
        (out / "Helioform_SPA.pdf").write_bytes(pdf)
        (out / "Closing_Issues_List.md").write_bytes(
            client.get(base + "/closing-issues").raise_for_status().content
        )
        items = [
            x
            for x in db.current(UUID(mid))
            if not x.document.role.startswith("export_")
        ]
        ledger = client.get(base + "/ledger").json()
        ledger["sensitivity"] = scenarios(db.ledgers[UUID(mid)], items)
        ledger["documents"] = [
            dict(
                filename=x.document.filename,
                version=x.document.head_version_id,
                sha256=x.document.original_blob_sha256,
                pages=x.inventory.get("pages", []),
            )
            for x in items
        ]
        save("Deal_Integrity_Report.json", ledger)
        result = dict(
            mode=mode,
            ocr=os.getenv("OCR_BACKEND") if mode == "live" else "replay",
            live_page_budget=os.getenv("OCR_LIVE_PAGE_BUDGET") or None,
            ocr_pages=[
                dict(
                    file=x.document.filename,
                    page=p["page"],
                    backend=p.get("backend", p.get("fallback")),
                )
                for x in items
                for p in x.inventory.get("pages", [])
                if p["ocr"]
            ],
            documents=len(items),
            duration_seconds=round(time.monotonic() - start, 2),
            status="REQUIRES_COUNSEL_REVIEW",
            model=run["progress_json"].get("model", "deterministic"),
            estimated_cost_usd=0 if mode == "offline" else None,
            issues=len(ledger["issues"]),
            blocking=sum(i["severity"] == "BLOCKING" for i in ledger["issues"]),
            progress=run["progress_json"],
            rejected=meta["rejected"],
            artifacts=sorted(
                p.name
                for p in out.iterdir()
                if p.is_file() and p.name != "Run_Summary.json"
            ),
        )
        save("Run_Summary.json", result)
        print(result, flush=True)


if __name__ == "__main__":
    execute(Path("outputs/live" if os.getenv("EVAL_MODE") == "live" else "outputs"))
