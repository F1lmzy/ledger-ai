"""General-purpose end-to-end integration tests for backend.app (non-Helioform domain)."""

from __future__ import annotations

import hashlib
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from backend.app import create_integrated_app


def _make_docx(body_xml: str) -> bytes:
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml">'
                f"<w:body>{body_xml}</w:body></w:document>"
            ),
        )
        z.writestr(
            "[Content_Types].xml",
            (
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Override PartName="/word/document.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                "</Types>"
            ),
        )
    return buf.getvalue()


def _make_pdf(lines: list[str]) -> bytes:
    buf = BytesIO()
    c = canvas.Canvas(buf)
    y = 740
    for line in lines:
        c.drawString(72, y, line)
        y -= 20
    c.save()
    return buf.getvalue()


def _upload(client: TestClient, base: str, filename: str, role: str, mime: str, data: bytes) -> dict:
    meta = {
        "filename": filename,
        "byte_size": len(data),
        "role": role,
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    ticket = client.post(base + "/upload-url", json=dict(meta, content_type=mime))
    assert ticket.status_code == 200, ticket.text
    t = ticket.json()
    put = client.put(t["upload_url"], content=data, headers=t["required_headers"])
    assert put.status_code == 204
    reg = client.post(
        base + "/documents",
        json=dict(meta, storage_uri=t["storage_uri"], mime_type=mime),
    )
    assert reg.status_code == 200, reg.text
    return reg.json()["document"]


def test_generic_commercial_msa_drafting_end_to_end() -> None:
    """Proves backend.app drafts arbitrary contracts without domain-specific hardcoding."""
    draft_docx = _make_docx(
        '<w:p w14:paraId="11111111"><w:r><w:t>'
        "MASTER SERVICES AGREEMENT between Acme Cloud Corp and [___] Holdings LLC."
        "</w:t></w:r></w:p>"
        '<w:p w14:paraId="22222222"><w:r><w:t>'
        "Effective as of [________], the parties agree to the payment terms."
        "</w:t></w:r></w:p>"
        '<w:p w14:paraId="33333333">'
        '<w:r><w:t>Additional Closings window is </w:t></w:r>'
        '<w:ins w:id="1" w:author="Prior Counsel"><w:r><w:t>30 days</w:t></w:r></w:ins>'
        '<w:r><w:t> after initial closing.</w:t></w:r></w:p>'
    )
    order_pdf = _make_pdf(
        [
            "ORDER FORM SUMMARY",
            "MASTER SERVICES AGREEMENT between Acme Cloud Corp and Northstar Holdings LLC.",
            "Additional Closings window: within 45 days of initial closing.",
        ]
    )

    with TestClient(create_integrated_app()) as client:
        matter = client.post("/api/matters", json={"name": "Acme SaaS MSA"}).json()["matter"]
        base = "/api/matters/" + matter["id"]
        target = _upload(
            client,
            base,
            "msa_draft.docx",
            "target_docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            draft_docx,
        )
        _upload(client, base, "order_form.pdf", "source_pdf", "application/pdf", order_pdf)

        run_resp = client.post(
            base + "/runs", json={"target_document_id": target["id"], "mode": "full"}
        )
        assert run_resp.status_code == 200, run_resp.text
        run = client.get("/api/runs/" + run_resp.json()["run"]["id"]).json()["run"]
        assert run["status"] == "COMPLETED", run

        inv = client.get(base + "/inventory").json()
        head_id = next(d["head_version_id"] for d in inv["documents"] if d["id"] == target["id"])
        assert head_id != target["head_version_id"]

        clauses = client.get(f"/api/documents/{target['id']}/versions/{head_id}/review").json()["clauses"]
        by_pid = {c["anchor"]["para_id"]: c for c in clauses}

        # 1. Unambiguous placeholder filled with verified verbatim citation
        assert by_pid["11111111"]["has_agent_revisions"]
        assert "Northstar Holdings LLC" in by_pid["11111111"]["accepted_text"]
        assert by_pid["11111111"]["cited_span_ids"]

        # 2. Missing execution date stays bracketed with Agent Open Item comment
        assert "[________]" in by_pid["22222222"]["accepted_text"]
        assert any("Agent Open Item" in cm["text"] for cm in by_pid["22222222"]["comments"])

        # 3. Prior counsel revision ("30 days") preserved intact + conflict comment citing "45"
        assert by_pid["33333333"]["has_prior_revisions"]
        assert "30 days" in by_pid["33333333"]["accepted_text"]
        assert any("45" in cm["text"] for cm in by_pid["33333333"]["comments"])

        ledger = client.get(base + "/ledger").json()
        kinds = {i["issue_type"] for i in ledger["issues"]}
        assert {"CROSS_DOCUMENT_CONFLICT", "PROTECTED_REVISION", "OPEN_ITEM"} <= kinds
