"""Cross-package checks beyond the individual engine fixtures."""

import shutil
from uuid import uuid4

import pytest

from backend.core.word import accept_all
from backend.core.word.package import COMMENTS, unpack
from backend.core.word.tests.test_word import doc, edit, para, setup
from packages.contracts import CitationRef


def draft(value, refs):
    original = doc(para("Amount: [value]"))
    engine, (anchor,) = setup(original)
    proposal = edit(anchor, "[value]", value)
    proposal.citations = refs
    return original, engine, proposal


def test_pdf_comment():
    from backend.core.evidence import CitationGate
    from backend.core.ingest.tests.test_ingest import TABLE, TEXT, ingest, mixed_pdf, replay

    data = mixed_pdf()
    span = ingest(data, ocr_client=replay(data, {4: TEXT, 5: TABLE})).spans[0]
    ref = CitationRef(span_id=span.id, verbatim_quote="Section 141(f) limit is $12,000")
    original, engine, proposal = draft("$12,000", [ref])
    gate = CitationGate()
    assert gate.verify_redline_citations(proposal, {span.id: span}).allowed
    boxes = gate.verify_citation(ref, span).details["locator"]["bboxes"]
    assert {b["page"] for b in boxes} == {2, 3}
    result, decision = engine.apply_redline(original, proposal)
    assert decision.allowed and accept_all(result) == "Amount: $12,000"
    comment = unpack(result)[COMMENTS]
    assert str(span.id).encode() not in comment
    assert f"Source: “{ref.verbatim_quote}”".encode() in comment


@pytest.mark.skipif(not shutil.which("soffice"), reason="Requires LibreOffice + PyUNO")
def test_excel_comment():
    from backend.core.excel.test_excel import CAP, engine, proposal

    _, decision = engine.patch_and_recalc(CAP, proposal())
    assert decision.allowed
    lineage = decision.details["lineage"]
    cell = "Summary!D15"
    total = lineage[cell]["decimal"]
    assert total == "9080001"
    cells = [cell, *lineage[cell]["inputs"], *lineage["Summary!D4"]["inputs"]]
    refs = [CitationRef(span_id=uuid4(), verbatim_quote=key,
                        formula_cell_ref=key, citation_kind="CALCULATED_LINEAGE")
            for key in cells]
    original, word, change = draft(total, refs)
    result, decision = word.apply_redline(original, change)
    assert decision.allowed and accept_all(result) == "Amount: 9080001"
    comment = unpack(result)[COMMENTS]
    assert all(key.encode() in comment for key in cells)
