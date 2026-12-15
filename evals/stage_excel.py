"""Offline workbook upgrade and rollback case."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.drafting.excel import build, CASE, QUOTE
from evals.phase3 import create, upload, queue
from evals.staging import complete


def plan(client):
    mid = create(client, "Synthetic workbook")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        build(root)
        doc = upload(client, mid, (root / CASE.target).read_bytes(), "target_xlsx")
        upload(client, mid, (root / CASE.sources[0]).read_bytes(), "source_pdf")
    did, vid = doc["id"], doc["head_version_id"]
    view = snapshot(client, did, vid)
    span = next(s for s in view["sources"] if QUOTE in s["text"])
    op = dict(document_id=did, version_id=vid, sheet="Order", cell_ref="B2",
              expected_old_value=10, new_value=12.5,
              citations=[dict(span_id=span["span_id"], verbatim_quote=QUOTE)])
    return queue(client, mid, did, "draft_only", workbook=op), did, vid


def snapshot(client, did, vid):
    path = f"/api/documents/{did}/versions/{vid}/workbook"
    return client.get(path).raise_for_status().json()


def verify(client, hosted, rid, did, vid):
    complete(client, rid, hosted)
    report = client.get(f"/api/runs/{rid}/report").raise_for_status().json()
    assert report["plan"]["kind"] == "xlsx-v1"
    history = client.get(f"/api/documents/{did}/history").raise_for_status().json()
    assert len(history["versions"]) == 2 and history["head"] != vid
    view = snapshot(client, did, history["head"])
    total = view["lineage"]["Order!C2"]
    assert Decimal(total["decimal"]) == Decimal("37.5")
    assert view["citations"]
    print("PASS: offline xlsx-v1, cited input and Calc lineage")
