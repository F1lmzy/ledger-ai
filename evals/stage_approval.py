"""Use an independent, plain supported fixture for distribution proof."""
from hashlib import sha256

from evals.lifecycle import word
from evals.phase3 import assign, upload


def verify(lead, viewer):
    mid = lead.post("/api/matters", json={"name": "Synthetic notice"}).raise_for_status().json()["matter"]["id"]
    assign(lead, mid, viewer.get("/api/me").json()["principal"], "viewer")
    target = upload(lead, mid, word("Synthetic notice."))
    doc = "/api/documents/" + target["id"]
    checklist = lead.get(doc + "/readiness").raise_for_status().json()
    assert checklist["status"] == "ready_for_approval", checklist["blockers"]
    body = dict(fingerprint=checklist["fingerprint"], disposition="accept_all_inline_revisions")
    preview = lead.post(doc + "/distribution-preview", json=body).raise_for_status()
    assert preview.content.startswith(b"%PDF")
    digest = sha256(preview.content).hexdigest()
    assert preview.headers["X-SHA256"] == digest
    selection = dict(preview=preview.headers["X-Preview"], digest=digest)
    assert viewer.post(doc + "/approve", json=selection).status_code == 403
    lead.post(doc + "/approve", json=selection).raise_for_status()
    url = doc + "/approved/" + selection["preview"]
    assert viewer.get(url).raise_for_status().content == preview.content

    upload(lead, mid, word("Additional evidence."), "source_docx")
    assert viewer.get(url).status_code == 409
    assert lead.get(doc + "/readiness").json()["status"] == "superseded"
    print("PASS: approved PDF byte match; superseded receipt 409")
    return url
