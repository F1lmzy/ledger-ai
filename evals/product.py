"""Independent product oracles. E16 builds an isolated work product for each evaluation."""

import json
import os
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pdfplumber
import pytest
from fastapi.testclient import TestClient

from backend.core.evidence import CitationGate, make_span
from backend.core.word import accept_all, verify_roundtrip
from backend.core.word.package import COMMENTS, DOC, SPECIAL, W, parse, unpack
from packages.contracts import CitationRef, DocxSpanLocator, ProposeClauseRedlineInput

from .benchmark import ROOM, register

OUT = Path(os.getenv("JOB_OUTPUT", "outputs"))


def data(name):
    file = OUT / name
    if not file.exists():
        pytest.skip("Requires successful E16 product run")
    return file.read_bytes()


def report(key):
    return json.loads(data(key + ".json"))


def draft():
    return data("Helioform_SPA_Redlined.docx")


@pytest.mark.parametrize(
    "source,value,ok",
    [
        ("Investment amount: $12 million", "$99 million", False),
        ("Investment amount: $12 million", "$12,000,000", True),
        ("Term sheet November 9, 2026", "November 9, 2026", False),
        ("Agreement date: November 9, 2026", "2026-11-09", True),
        ("Acme Holdings, Inc.", "Acme Holdings LLC", False),
        ("Series A Preferred Stock", "Series B Preferred Stock", False),
        ("Issue 100,000 shares", "100000 shares", True),
        ("fifteen percent", "15%", True),
        ("one hundred twenty days", "120 days", True),
        ("one hundred twenty days", "120 months", False),
    ],
)
def test_claim(source, value, ok):
    s = make_span(
        uuid4(),
        "docx_paragraph",
        source,
        DocxSpanLocator(part=DOC, para_id="abc"),
        "ooxml_lxml",
    )
    q = ProposeClauseRedlineInput(
        anchor_id=uuid4(),
        expected_substring="[date]" if "2026" in source else "[__]",
        replacement_text=value,
        reason="verify",
        citations=[CitationRef(span_id=s.id, verbatim_quote=source)],
    )
    assert CitationGate().verify_redline_citations(q, {s.id: s}).allowed == ok


def test_coverage():
    rows = report("Draft_Coverage")
    assert len(rows) >= 270
    assert sum(r["disposition"] == "FILLED_FROM_SOURCE" for r in rows) >= 20
    assert {
        "company",
        "series",
        "lead",
        "lead_cash",
        "plan_reserve",
        "common_par",
        "board_size",
    } <= {r["fact"] for r in rows if "replacement" in r}
    assert any(r["disposition"] == "CONFLICT_REQUIRES_COUNSEL" for r in rows)


def test_pdf():
    data("Helioform_SPA.pdf")
    with pdfplumber.open(OUT / "Helioform_SPA.pdf") as pdf:
        assert len(pdf.pages) > 25
        text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
        assert "A[___]" not in text and "[___]A" not in text
        assert "Section 2.2(a)(i) above" in text and "1.3(dd)(i)" not in text
        assert "1.4 Defined Terms Used" in text and "(a) The authorized capital" in text
        for phrase in ["Alderline", "9,000,000", "80,000", "12,000,000"]:
            assert phrase in text


def test_history(tmp_path, monkeypatch):
    if not shutil.which("soffice"):
        pytest.skip("Requires LibreOffice")
    from uuid import UUID

    from backend.api.state import now
    from backend.app import create_integrated_app
    from backend.core.word.tests.test_word import edit, setup
    from backend.tests.test_app_integration import _make_pdf
    from packages.contracts import FlagOpenItemInput, WorkflowRun

    monkeypatch.setenv("EVAL_MODE", "offline")
    monkeypatch.setenv("BLOB_ROOT", "")
    app = create_integrated_app()
    db = app.state.db
    with TestClient(app) as client:
        mid = client.post("/api/matters", json={"name": "versions"}).json()["matter"][
            "id"
        ]
        base = "/api/matters/" + mid
        path = next(ROOM.glob("*.docx"))
        doc = register(client, base, path)
        did = UUID(doc["id"])
        run = WorkflowRun(
            id=uuid4(),
            matter_id=UUID(mid),
            target_document_id=did,
            workflow_id="batch",
            created_at=now(),
            updated_at=now(),
        )
        old = path.read_bytes()
        engine, anchors = setup(old)
        variants = [old]
        for i in [317, 318]:
            s, value = (
                ("[___]", "A")
                if i == 317
                else ("[Insert Company Name]", "Example Inc.")
            )
            new, gate = engine.apply_redline(variants[-1], edit(anchors[i], s, value))
            assert gate.allowed
            variants.append(new)
        note = FlagOpenItemInput(
            anchor_id=anchors[3].id,
            expected_substring="[________]",
            missing_fact_key="date",
            explanation="Obtain signature date",
            requested_doc="signed counterpart",
        )
        final, gate = engine.flag_open_item(variants[-1], note)
        assert gate.allowed
        variants.append(final)
        for j, version in enumerate(variants):
            if j:
                assert client.portal.call(
                    db.publish, run, variants[j - 1], version
                ).allowed
            head = db.docs[did].head_version_id
            item = db.index[head]
            assert item.spans and all(s.version_id == head for s in item.spans)
            url = f"/api/documents/{did}"
            export = (
                client.post(url + "/exports", json={"target_format": "pdf"})
                .raise_for_status()
                .json()
            )
            assert client.get(export["download_url"]).content.startswith(b"%PDF")
        extra = tmp_path / "new.pdf"
        extra.write_bytes(_make_pdf(["additional evidence"]))
        register(client, base, extra)
        assert not client.portal.call(db.publish, run, old, final).allowed
        for i, content in enumerate(variants, 1):
            review = client.get(f"{url}/versions/{i}/review").json()
            assert review["document"]["head_version_id"] == review["version"]["id"]
            assert client.get(review["download_url"]).content == content
            assert "\n".join(
                c["accepted_text"] for c in review["clauses"]
            ) == accept_all(content)


def test_multiple():
    text = accept_all(draft()).splitlines()
    assert any("9,000,000" in x and "$0.00001" in x for x in text)
    assert any(
        "1,500,000" in x and "80,000" in x and "2026 Equity Incentive Plan" in x
        for x in text
    )
    assert any(x.count("Alderline Capital") == 3 and "not to exceed" in x for x in text)


def test_scan():
    terms = next(
        d
        for d in report("Deal_Integrity_Report")["documents"]
        if "Term Sheet" in d["filename"]
    )
    assert [p["ocr"] for p in terms["pages"]] == [False, True, False]
    page = terms["pages"][1]
    assert page["doclang_sha256"] and page["image_sha256"]
    refs = [
        r
        for edit in report("Citation_Report")
        for r in edit["citations"]
        if r["locator"].get("page") == 2
    ]
    assert any(
        "Director" in r["verbatim_quote"] and r["locator"]["crop_blob_sha256"]
        for r in refs
    )
    assert all(
        r["mode"]
        == ("replay" if os.getenv("EVAL_MODE") != "live" else "granite_docling_ocr")
        for r in refs
    )


def test_missing():
    text = accept_all(draft())
    assert "is made as of [________], 20[__]" in text
    assert "not to exceed, in the aggregate, $[________]" in text
    comments = "".join(parse(unpack(draft())[COMMENTS]).itertext())
    for phrase in (
        "Execution date",
        "Expense cap",
        "$50,000",
        "Keep the NVCA footnotes",
    ):
        assert phrase in comments


def test_financial():
    ledger = report("Deal_Integrity_Report")
    facts = {f["fact_key"]: f for f in ledger["facts"]}
    for k, v in (
        ("common_outstanding", 9000000),
        ("options_outstanding", 80000),
        ("safe_schedule", 650000),
    ):
        f = facts[k]
        assert f["status"] == "calculated" and Decimal(f["normalized_value"]) == v
        assert (
            sum(
                l["fact_id"] == f["id"] and l["relationship"] == "DEPENDS_ON"
                for l in ledger["evidence_links"]
            )
            >= 3
        )
    assert set(facts["safe:Foxglove Ventures, LLC"]["metadata_json"]["values"]) == {"250000","300000"}
    for person,count in (("Mei Chen","25000"),("Sam Ruiz","15000"),("Grace Holland","40000")):
        assert facts["grant:"+person]["normalized_value"] == count
    assert not any(k.startswith("position:") and "common stock" in k for k in facts)
    assert len(ledger["sensitivity"]) == 2
    for row in ledger["sensitivity"]:
        fd = Decimal(row["fd"])
        assert abs(fd * Decimal(row["price"]) - 96000000) < Decimal(".000001")
        assert abs(Decimal(row["available"]) - fd * Decimal(".15")) < Decimal(".000001")
        assert (
            sum(Decimal(x["principal"]) for x in row["allocations"].values()) == 700000
        )


def test_citations():
    edits = report("Citation_Report")
    comments = [
        "".join(SPECIAL.get(part.tag, part.text or "") for part in node.iter())
        for node in parse(unpack(draft())[COMMENTS])
    ]
    assert len(edits) == report("Run_Summary")["progress"]["edits"]
    for e in edits:
        assert e["citations"]
        comment = e["comment"]
        assert comment in comments
        for r in e["citations"]:
            assert r["span_id"] not in comment
            assert f'Source: {r["filename"]} (' in comment
            assert f'“{r["verbatim_quote"]}”' in comment
            assert r["version"] in r["url"] and r["span_id"] in r["url"]


def test_product():
    summary = report("Run_Summary")
    assert summary["documents"] == 38 and not summary["rejected"]
    ledger = report("Deal_Integrity_Report")
    facts = {f["fact_key"]: f["normalized_value"] for f in ledger["facts"]}
    for k, v in {
        "company": "Helioform Technologies, Inc.",
        "lead": "Alderline Capital",
        "security": "Series A Preferred Stock",
        "lead_cash": "12000000",
        "post_money": "96000000",
        "additional_limit": "4000000",
        "pool_percent": "15%",
        "board_size": "4",
        "major_investor_threshold": "2000000",
        "no_shop": "45 days",
    }.items():
        assert facts[k] == v
    issues = " ".join(i["description"] for i in ledger["issues"])
    for phrase in (
        "90 vs 120",
        "Sam Ruiz",
        "Mei Chen",
        "Foxglove",
        "missing company signature",
        "EXHIBIT D",
        "acceleration",
    ):
        assert phrase in issues
    original = next(ROOM.glob("*.docx")).read_bytes()
    assert verify_roundtrip(original, draft()).passed
    accepted = accept_all(draft())
    assert "ninety (90) days" in accepted and "Series A Preferred Stock" in accepted
    assert "Company named as parties" in accepted
    edits = report("Citation_Report")
    paragraphs = list(parse(unpack(original)[DOC]).iter(W + "p"))
    from backend.core.word.oracle import project

    expected = [project(p, True) for p in paragraphs]
    for e in sorted(edits, key=lambda e: -e["offset"]):
        i, start = e["paragraph"] - 1, e["offset"]
        end = start + len(e["original"])
        assert expected[i][start:end] == e["original"]
        expected[i] = expected[i][:start] + e["replacement"] + expected[i][end:]
    assert accepted == "\n".join(expected)
    changes = [
        n
        for n in parse(unpack(draft())[DOC]).iter()
        if n.tag in (W + "ins", W + "del") and n.get(W + "author") == "ledger-ai"
    ]
    assert len(changes) >= len(edits) and all(n.get(W + "date") for n in changes)
    assert zipfile.ZipFile(OUT / "Helioform_SPA_Redlined.docx").testzip() is None
