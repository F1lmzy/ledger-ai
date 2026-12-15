"""Reopen the isolated synthetic Playwright matters after restarting the API."""

import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from backend.core.word.links import LINKS
from backend.core.word.oracle import verify_roundtrip
from backend.core.word.package import parse, unpack


def verify(client, mid, pid, did):
    def get(path):
        return client.get("/api/" + path).raise_for_status().json()

    queue = get(f"proposals/{pid}/queue")
    assert [r["action"] for r in queue["history"]] == [
        "accept", "reject", "request-alternative", "alternative", "accept",
    ]
    assert len({e["principal"] for e in queue["history"]}) == 2
    assert sum(i["status"] == "branch_review" for i in queue["items"]) == 1
    version = queue["publication"]["version"]
    history = get(f"documents/{did}/history")
    assert history["head"] == version and len(history["versions"]) == 2
    original = client.get("/api/download/" + queue["base"]).raise_for_status().content
    result = client.get("/api/download/" + version).raise_for_status().content
    expected = "Additional closings: 90 days; next [___ days]; last 90 DAYS.\nAdditional closings: 60 days"
    check = verify_roundtrip(original, result, expected_text=expected)
    assert check.passed, check.mismatches

    links = parse(unpack(result)[LINKS])
    assert len(links) == 2
    for link in links:
        key = parse_qs(urlsplit(link.get("Target")).query)["evidence"][0]
        ref = get(f"matters/{mid}/evidence/{key}")
        source = get(f"sources/{ref['version']}/spans/{ref['span']}")
        assert source["filename"] == "Closing-window.pdf"

    native = next(m for m in get("matters") if m["name"] == "Native counsel review")
    doc = get(f"matters/{native['id']}/inventory")["documents"][0]
    snapshots = get(f"documents/{doc['id']}/history")
    branch = next(v for v in snapshots["versions"] if v["decision"] == "reconcile")
    assert get(f"branches/{branch['id']}")["head"] == snapshots["head"]
    out = Path(os.environ["RECOVERY_DIR"])
    out.mkdir(exist_ok=True, parents=True)
    (out / "Synthetic-reviewed.docx").write_bytes(result)
    print("PASS: two reviewers, protected markup, partial publication, Word links and native comparison")
    print(version, expected)


if __name__ == "__main__":
    url = "http://127.0.0.1:" + os.environ["API_PORT"]
    with httpx.Client(base_url=url, timeout=30) as api:
        verify(api, **json.loads(os.environ["REVIEW_SEED"]))
