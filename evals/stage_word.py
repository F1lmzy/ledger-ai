"""Word publication case shared with compatible rollback."""
from backend.core.word.oracle import accept_all, reject_agent_only
from evals.lifecycle import word
from evals.phase3 import create, queue, upload
from evals.staging import complete

QUOTE = "Escrow period: 19 months."


def plan(client):
    mid = create(client, "Synthetic escrow")
    doc = upload(client, mid, word("Escrow period: [term]."))
    source = upload(client, mid, word(QUOTE), "source_docx")
    rid = queue(client, mid, doc["id"], "full", instruction="Fill the escrow period.")
    return rid, doc["id"], doc["head_version_id"], source["head_version_id"]


def verify(client, hosted, rid, did, vid, source):
    complete(client, rid, hosted)
    report = client.get(f"/api/runs/{rid}/report").raise_for_status().json()
    assert report["plan"]["kind"] == "word-v1"
    row, = report["plan"]["rows"]
    ref, = row["candidate"]["proposal"]["citations"]
    assert ref["verbatim_quote"] == QUOTE
    span = f"/api/sources/{source}/spans/" + ref["span_id"]
    client.get(span, params={"quote": QUOTE}).raise_for_status()

    history = client.get(f"/api/documents/{did}/history").raise_for_status().json()
    assert len(history["versions"]) == 2 and history["head"] != vid
    original = client.get("/api/download/" + vid).raise_for_status().content
    result = client.get("/api/download/" + history["head"]).raise_for_status().content
    assert accept_all(result) == QUOTE
    assert reject_agent_only(result) == accept_all(original)
    print("PASS: cited Word replay, historical bytes and one canonical publication")
