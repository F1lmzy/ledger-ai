"""Generate only synthetic inputs for local proposal and native review."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from reportlab.pdfgen.canvas import Canvas

from evals.benchmark import register


def native(path):
    doc = Document()
    doc.add_paragraph("Preliminary Note")
    doc.add_paragraph("Additional closings: [___ days].")
    doc.save(path)


def seed(client, root):
    mid = client.post("/api/matters", json={"name": "Synthetic queue"}).raise_for_status().json()["matter"]["id"]
    base = f"/api/matters/{mid}"
    target = root / "Synthetic.docx"
    doc = Document()
    doc.add_paragraph("Additional closings: [___ days]; next [___ days]; last [___ days].")
    p = doc.add_paragraph("Additional closings: ")
    p._p.append(parse_xml(
        f'<w:ins {nsdecls("w")} w:id="41" w:author="Prior Counsel">'
        '<w:r><w:t>60 days</w:t></w:r></w:ins>'
    ))
    doc.save(target)
    draft = register(client, base, target)
    source = root / "Closing-window.pdf"
    pdf = Canvas(str(source))
    pdf.drawString(40, 700, "Additional closings within 90 days of the Initial Closing.")
    pdf.save()
    register(client, base, source)

    issues = client.get(base + "/ledger").raise_for_status().json()["issues"]
    conflict = next(i for i in issues if i["issue_type"] == "CROSS_DOCUMENT_CONFLICT")
    path = "/api/issues/" + conflict["id"]
    options = client.get(path + "/options").raise_for_status().json()
    chosen = next(o for o in options["options"] if not o["is_target"])
    client.post(path + "/resolve", json=dict(
        resolution_note="Follow the signed closing window", evidence_span_ids=[chosen["span_id"]],
        dependency_fingerprint=options["dependency_fingerprint"],
    )).raise_for_status()
    body = dict(document_id=draft["id"], fact_keys=["additional_closing_days"])
    proposal = client.post(base + "/proposals", json=body).raise_for_status().json()
    statuses = [item["status"] for item in proposal["items"]]
    assert statuses == ["ready"] * 3 + ["branch_review"], statuses
    return dict(mid=mid, pid=proposal["proposal_set_id"], did=draft["id"])


if __name__ == "__main__":
    if os.getenv("REVIEW_NATIVE"):
        native(Path(os.environ["REVIEW_NATIVE"]))
    url = "http://127.0.0.1:" + os.environ["API_PORT"]
    with TemporaryDirectory() as tmp, httpx.Client(base_url=url, timeout=60) as client:
        print(json.dumps(seed(client, Path(tmp))))
