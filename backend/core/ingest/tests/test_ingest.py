import asyncio
import os
import json
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from backend.core.evidence import CitationGate, align_quote
from backend.core.ingest import (
    GraniteOcrClient,
    ingest_document,
    map_bbox,
    render_page,
    should_ocr,
)
from backend.core.ingest.audit import audit_sections, defects
from backend.core.ingest.office import MIME
from packages.contracts import CitationGate as GateProtocol
from packages.contracts import (
    CitationRef,
    ExecutionAuditStatus,
    ExtractionMode,
    GateErrorCode,
    GridBoundingBox,
    OcrClient,
    OcrPageInput,
    ProposeClauseRedlineInput,
    SpanKind,
)

_BASE = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
ROOM = _BASE / "Helioform Data Room" if (_BASE / "Helioform Data Room").is_dir() else _BASE
BOX = "<loc_64><loc_32><loc_448><loc_256>"
TEXT = f"<doclang><text>{BOX}Price: $0.00001</text></doclang>"
TABLE = f"<doclang><table>{BOX}<fcel/>Holder<fcel/>Units<nl/><fcel/>Ava<fcel/>10<nl/><fcel/>Kai<fcel/>20<nl/></table></doclang>"


def ingest(data, ext="pdf", **kwargs):
    return asyncio.run(
        ingest_document(data, filename="source." + ext, version_id=uuid4(), **kwargs)
    )


def replay(data, pages):
    fixtures = {
        sha256(render_page(data, i).image_png_bytes).hexdigest(): xml
        for i, xml in pages.items()
    }
    return GraniteOcrClient("replay", fixtures=fixtures)


@pytest.mark.skipif(not ROOM.exists(), reason="Reference data absent")
def test_e01_word():
    source = next(ROOM.glob("*.docx"))
    data = source.read_bytes()
    result = ingest(data, "docx")
    assert source.read_bytes() == data
    assert result.source_sha256 == sha256(data).hexdigest()
    for k, n in {
        "insertions": 3,
        "deletions": 3,
        "comments": 2,
        "tables": 3,
        "fields": 118,
        "bookmarks": 208,
    }.items():
        assert len(result.inventory[k]) == n
    assert any(s.locator.revision_author for s in result.spans)
    assert any(s.kind == SpanKind.DOCX_COMMENT for s in result.spans)


@pytest.mark.skipif(not ROOM.exists(), reason="Reference data absent")
def test_e02_e03_term_sheet():
    data = next(ROOM.glob("*Term Sheet.pdf")).read_bytes()
    assert (
        sha256(data).hexdigest()
        == "c2ef3486edaae49fd7ab070cd181a1d198181c72dd8b857df70eafd18c082f89"
    )
    raw = Path(__file__).with_name("term_page2.xml").read_text()
    r = ingest(data, ocr_client=replay(data, {2: raw}))
    assert [p["ocr"] for p in r.inventory["pages"]] == [False, True, False]
    terms = {t["heading"]: t["value"] for t in r.inventory["terms"]}
    assert "120 days" in terms["Investment Amounts"]
    assert "$96 million" in terms["Valuation"]
    assert "$2 million" in terms["Information Rights"]
    assert "45 days" in terms["No Shop"]
    assert r.execution_audit.status == ExecutionAuditStatus.UNEXECUTED
    assert r.execution_audit.signature_pages == [3]
    assert not r.execution_audit.has_company_signature
    assert not r.execution_audit.has_counterparty_signature
    assert sha256(raw.encode()).hexdigest() in r.artifacts
    for span in r.spans[1:-1]:
        assert span.extraction_mode == ExtractionMode.REPLAY
        assert not span.verified_against_image
        assert r.artifacts[span.locator.crop_blob_sha256].startswith(b"\x89PNG")


def mixed_pdf():
    buf = BytesIO()
    c = Canvas(buf, pagesize=(400, 600))
    c.showPage()
    c.drawString(30, 500, "WHEREAS:The Section141(f) limit")
    c.drawString(20, 20, "1234-5678-9012.3 -2-")
    c.showPage()
    c.drawString(30, 500, "is $12,000.")
    c.drawString(20, 20, "1234-5678-9012.3 -3-")
    c.showPage()
    c.drawInlineImage(Image.new("RGB", (30, 30), "gray"), 10, 10, 380, 580)
    c.showPage()
    for i, (name, value) in enumerate(
        [("Holder", "Units"), ("Ava", "10"), ("Kai", "20")]
    ):
        c.drawString(40, 540 - i * 25, name)
        c.drawString(210, 540 - i * 25, value)
    c.save()
    return buf.getvalue()


def test_e18_mixed():
    data = mixed_pdf()
    result = ingest(data, ocr_client=replay(data, {4: TEXT, 5: TABLE}))
    assert [p["ocr"] for p in result.inventory["pages"]] == [
        False,
        False,
        False,
        True,
        True,
    ]
    native, scan, table = result.spans
    assert native.text == "WHEREAS:The Section141(f) limit\nis $12,000."
    assert scan.text == "Price: $0.00001"
    assert scan.locator.bboxes[0].x0 == 50
    assert scan.locator.bboxes[0].y1 == 300
    assert table.kind == SpanKind.PDF_OCR_TABLE
    assert table.text == "Holder\tUnits\nAva\t10\nKai\t20"
    assert not should_ocr(0.25, 0) and not should_ocr(0.26, 150)
    assert should_ocr(0.26, 149)


def test_e09_gate():
    data = mixed_pdf()
    span = ingest(data, ocr_client=replay(data, {4: TEXT, 5: TABLE})).spans[0]
    gate = CitationGate()
    assert isinstance(gate, GateProtocol)
    ref = CitationRef(span_id=span.id, verbatim_quote="Section 141(f) limit is $12,000")
    decision = gate.verify_citation(ref, span)
    assert decision.allowed
    assert {b["page"] for b in decision.details["locator"]["bboxes"]} == {2, 3}
    assert (
        span.text[decision.details["start"] : decision.details["end"]]
        == "Section141(f) limit\nis $12,000"
    )
    assert align_quote(span.text, "WHEREAS: The") == (0, 11)
    for quote in ["Section 141(g)", "$12", "section141(f)", "$12,001", "   ", "HEREAS"]:
        bad = gate.verify_citation(
            CitationRef(span_id=span.id, verbatim_quote=quote), span
        )
        assert bad.error_code == GateErrorCode.QUOTE_MISMATCH and bad.closest_snippet
    assert not gate.verify_citation(
        ref.model_copy(update={"span_id": uuid4()}), span
    ).allowed
    proposal = ProposeClauseRedlineInput(
        anchor_id=uuid4(), expected_substring="X", replacement_text="Y", reason="test"
    )
    assert not gate.verify_redline_citations(proposal, {}).allowed
    proposal.is_assumption = True
    assert gate.verify_redline_citations(proposal, {}).allowed
    proposal.citations = [ref]
    assert not gate.verify_redline_citations(proposal, {}).allowed
    assert gate.verify_redline_citations(proposal, {span.id: span}).allowed


def test_live_request_and_rotation(monkeypatch):
    def fake(req, timeout):
        payload = json.loads(req.data)
        assert payload["model"] == "ibm-granite/granite-docling-v2-2b"
        assert payload["messages"][0]["content"][1]["text"] == "<doclang>"
        assert payload["temperature"] == 0 and payload["skip_special_tokens"] is False
        return BytesIO(
            json.dumps({"choices": [{"message": {"content": TEXT}}]}).encode()
        )

    monkeypatch.setenv("OCR_VLLM_BASE_URL", "http://localhost/v1")
    monkeypatch.delenv("OCR_MODEL_ID", raising=False)
    monkeypatch.setattr("backend.core.ingest.ocr.urlopen", fake)
    page = OcrPageInput(1, b"png", 600, 800, 90, (50, 100, 550, 700))
    client = GraniteOcrClient("vllm")
    assert isinstance(client, OcrClient)
    output = asyncio.run(client.process_page(page))
    assert output.blocks[0].text == "Price: $0.00001"
    box = map_bbox(page, GridBoundingBox(x0=0, y0=0, x1=256, y1=256))
    assert (box.x0, box.y0, box.x1, box.y1) == (50, 400, 300, 700)


def archive(parts):
    data = BytesIO()
    with ZipFile(data, "w") as z:
        for path, xml in parts.items():
            z.writestr(path, xml)
    return data.getvalue()


def xlsx(cache="", full=1, extra=None):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    return archive(
        {
            "[Content_Types].xml": f'<Types><Override PartName="/xl/workbook.xml" ContentType="{MIME["xlsx"]}.main+xml"/></Types>',
            "xl/workbook.xml": f'<workbook xmlns="{ns}" xmlns:r="urn:rel"><sheets><sheet name="Cap" r:id="one"/></sheets><calcPr fullCalcOnLoad="{full}"/></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="one" Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/worksheets/sheet1.xml": f"""<worksheet xmlns="{ns}"><sheetData><row r="1">
        <c r="A1" t="inlineStr"><is><t>n/a</t></is></c><c r="B1"><v>0.00001</v></c>
        <c r="D1"><v>2</v></c><c r="E1"><f>SUM(B1:D1)</f><v>{cache}</v></c>
        </row></sheetData></worksheet>""",
            **(extra or {}),
        }
    )


@pytest.mark.parametrize(("cache", "full"), [("", 0), ("1", 1), ("", 1)])
def test_e17_pre_ingest(cache, full):
    data = xlsx(cache, full)

    class Engine:
        def pre_ingest_recalc(self, source):
            assert source == data
            return xlsx("2.00001", 0), True

    r = ingest(data, "xlsx", excel_engine=Engine())
    assert r.inventory["recalculated"]
    assert r.spans[0].text == "n/a"
    formula = r.spans[-1]
    assert Decimal(formula.text) == Decimal("2.00001")
    ref = CitationRef(
        span_id=formula.id,
        citation_kind="CALCULATED_LINEAGE",
        formula_cell_ref="Cap!E1",
        verbatim_quote=formula.text,
    )
    assert CitationGate().verify_citation(ref, formula).allowed
    ref.formula_cell_ref = "Cap!D1"
    assert not CitationGate().verify_citation(ref, formula).allowed


def test_reject_unsafe_inputs():
    for extra in [
        {"../bad": "evil"},
        {"xl/foo.xml": '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///invalid">]><a>&x;</a>'},
    ]:
        with pytest.raises(ValueError):
            ingest(xlsx(extra=extra), "xlsx")
    with pytest.raises(ValueError):
        ingest(xlsx(), "docx")
    with pytest.raises(ValueError):
        ingest(xlsx(), "xlsx", mime_type="application/pdf")
    with pytest.raises(ValueError):
        ingest(b"not a PDF")


@pytest.mark.skipif(not ROOM.exists(), reason="Reference data absent")
def test_signature_on_following_receipt_does_not_execute_assignment():
    data = next(ROOM.rglob("*Common*Lena*.pdf")).read_bytes()
    # Only the form label is needed for this audit; no inference about its fields.
    form = TEXT.replace("Price: $0.00001", "Form 15620")
    r = ingest(data, ocr_client=replay(data, {20: form}))
    assert r.execution_audit.status == ExecutionAuditStatus.PARTIALLY_EXECUTED
    assert r.execution_audit.has_company_signature is False
    assert r.execution_audit.signature_pages == [14]
    assert r.exhibits["EXHIBIT D"].is_blank_form_exhibit
    assert r.exhibits["RECEIPT"].status == ExecutionAuditStatus.UNEXECUTED
    assert r.exhibits["RECEIPT AND CONSENT"].has_counterparty_signature


def test_e19_exhibits():
    data = mixed_pdf()
    span = ingest(data, ocr_client=replay(data, {4: TEXT, 5: TABLE})).spans[0]
    span.text = """Company:
By: _____
Purchaser:
By: /s/ Ava
[Vesting Commencement Date]
EXHIBIT C
IRS Form 15620
EXHIBIT D
FORM OF ASSIGNMENT OF IP
Company:
By: ____
"""
    sections = audit_sections([span])
    assert sections["document"].status == ExecutionAuditStatus.PARTIALLY_EXECUTED
    assert sections["document"].unfilled_brackets == ["[Vesting Commencement Date]"]
    assert sections["EXHIBIT D"].is_blank_form_exhibit
    assert sections["EXHIBIT C"].is_blank_form_exhibit
    assert len(defects(sections)) == 3
