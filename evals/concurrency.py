"""Real Word edit races across independent APIs in the recovery stack."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from docx import Document

from backend.core.word.oracle import accept_all, reject_all
from evals.benchmark import register
from evals.recovery import ROOT, URL, get, save, wait


def amendment(history, clause, expected, replacement):
    return dict(
        operation_id=str(uuid4()),
        base=history["head"],
        anchor=clause["anchor"]["id"],
        expected=expected,
        replacement=replacement,
        author="Review counsel",
        dependencies=history["dependencies"],
    )


def run():
    other = os.getenv("SECOND_API", "http://127.0.0.1:18001")
    with (
        TemporaryDirectory() as tmp,
        httpx.Client(base_url=URL, timeout=120) as a,
        httpx.Client(base_url=other, timeout=120) as b,
    ):
        wait(lambda: a.get("/_health").is_success and b.get("/_health").is_success)
        path = Path(tmp) / "Review.docx"
        document = Document()
        document.add_paragraph("The notice period is ten days.")
        document.add_paragraph("Signing will occur in June.")
        document.add_paragraph("The closing will be in Dublin.")
        document.save(path)
        mid = (
            a.post("/api/matters", json={"name": "Concurrent review"})
            .raise_for_status()
            .json()["matter"]["id"]
        )
        base = "/api/matters/" + mid
        target = register(a, base, path)
        doc = "/api/documents/" + target["id"]
        history = get(b, doc + "/history")
        clauses = get(b, doc + "/versions/1/review")["clauses"]
        one = amendment(history, clauses[0], "ten", "twelve")
        two = amendment(history, clauses[1], "June", "July")
        overlap = amendment(history, clauses[0], "ten", "eight")
        start = time.monotonic()
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(
                    lambda c, p: c.post(doc + "/edits", json=p), [a, b], [one, two]
                )
            )
        elapsed = time.monotonic() - start
        for result in results:
            result.raise_for_status()
        assert sorted(r.json()["metadata_json"]["rebased"] for r in results) == [
            False,
            True,
        ]
        assert b.post(doc + "/edits", json=one).json()["id"] == results[0].json()["id"]
        conflict = a.post(doc + "/edits", json=overlap)
        assert conflict.status_code == 409, conflict.text
        detail = conflict.json()["detail"]
        assert "twelve" in detail["current"] and detail["proposed"] == "eight"
        b.post(doc + "/conflicts/" + detail["operation"] + "/keep").raise_for_status()
        before = get(a, doc + "/history")
        assert len(before["versions"]) == 3
        assert before["reviews"][-1]["action"] == "keep"
        old = b.get("/api/download/" + history["head"]).raise_for_status().content
        raw = b.get("/api/download/" + before["head"]).raise_for_status().content
        assert old == path.read_bytes() and reject_all(raw) == accept_all(old)
        assert "twelve" in accept_all(raw) and "July" in accept_all(raw)
        stale = amendment(history, clauses[2], "Dublin", "Paris")
        register(b, base, path, "source_docx")
        refused = a.post(doc + "/edits", json=stale)
        assert (
            refused.status_code == 409
            and "Evidence" in refused.json()["detail"]["message"]
        )
        assert get(b, doc + "/history")["head"] == before["head"]
        save(
            ROOT / "Concurrency_Report.json",
            dict(
                status="PASS",
                services=[URL, other],
                concurrent_publication_seconds=elapsed,
                history=before,
                conflict=detail,
                evidence_conflict=refused.json()["detail"],
                accepted=accept_all(raw),
                rejected=reject_all(raw),
                duplicate_versions=0,
            ),
        )


if __name__ == "__main__":
    run()
