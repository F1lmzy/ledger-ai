"""Tests for reverse dependency graph: transitive chains and cycles."""

from datetime import UTC, datetime
from uuid import uuid4

from backend.core.dependencies import compute_impact
from backend.core.evidence import make_span
from backend.core.ledger import Claim, IndexedDocument, build_ledger
from backend.core.word.anchors import anchors
from backend.core.word.package import W, parse
from packages.contracts.api import ClauseReviewItem
from packages.contracts.domain import DocumentRecord, DocxSpanLocator, XlsxSpanLocator


def _xlsx_item(mid):
    did, vid = uuid4(), uuid4()
    doc = DocumentRecord(
        id=did, matter_id=mid, filename="Model.xlsx", role="source_xlsx",
        original_blob_sha256="0" * 64, head_version_id=vid, created_at=datetime.now(UTC),
    )
    s_in = make_span(vid, "xlsx_cell", "1000000", XlsxSpanLocator(sheet="Cap", cell_ref="B2", cached_value="1000000"), "ooxml_lxml")
    s_mid = make_span(vid, "xlsx_cell", "2000000", XlsxSpanLocator(sheet="Cap", cell_ref="B3", formula="=B2*2", cached_value="2000000"), "ooxml_lxml")
    s_tot = make_span(vid, "xlsx_cell", "3000000", XlsxSpanLocator(sheet="Cap", cell_ref="B4", formula="=B3+1000000", cached_value="3000000"), "ooxml_lxml")
    claims = [
        Claim("lead_cash", "1000000", s_in.id),
        Claim("pool_total", "2000000", s_mid.id, inputs=(s_in.id,)),
        Claim("common_outstanding", "3000000", s_tot.id, inputs=(s_mid.id,)),
    ]
    return IndexedDocument(doc, spans=[s_in, s_mid, s_tot], claims=claims)


def test_transitive_formula_and_fact_chain_plus_cycle():
    mid = uuid4()
    xlsx = _xlsx_item(mid)
    ledger = build_ledger(mid, [xlsx])
    report = compute_impact(ledger, [xlsx], fact_keys=["lead_cash"])
    assert report.affected_facts == ["lead_cash", "pool_total", "common_outstanding"]
    assert {f.cell_ref for f in report.affected_formulas} == {"B3", "B4"}
    assert report.cycles_detected == []

    cyclic = compute_impact(
        ledger, [xlsx], fact_keys=["lead_cash"],
        extra_fact_edges={"common_outstanding": ["lead_cash"]},
    )
    assert cyclic.affected_facts == ["lead_cash", "pool_total", "common_outstanding"]
    assert cyclic.cycles_detected == [["lead_cash", "pool_total", "common_outstanding", "lead_cash"]]


def _docx_item(mid, paras, comments=None):
    did, vid = uuid4(), uuid4()
    body = "".join(
        "<w:p>" + (f'<w:pPr><w:pStyle w:val="{h}"/></w:pPr>' if h else "") + f"<w:r><w:t>{t}</w:t></w:r></w:p>"
        for h, t in paras
    )
    doc = DocumentRecord(
        id=did, matter_id=mid, filename="SPA.docx", role="target_docx",
        original_blob_sha256="0" * 64, head_version_id=vid, created_at=datetime.now(UTC),
    )
    clauses, spans = [], []
    for idx, (a, _, text) in enumerate(anchors(parse(f'<w:body xmlns:w="{W[1:-1]}">{body}</w:body>'.encode()), did)):
        clauses.append(ClauseReviewItem(anchor=a, accepted_text=text, rejected_text=text, comments=(comments or {}).get(idx, [])))
        spans.append(make_span(vid, "docx_paragraph", text, DocxSpanLocator(para_id=a.para_id), "ooxml_lxml"))
    return IndexedDocument(doc, spans=spans, clauses=clauses)


def test_clauses_slots_open_comments_exhibits_and_excludes_unrelated():
    mid = uuid4()
    xlsx = _xlsx_item(mid)
    spa = _docx_item(mid, [
        ("Heading1", "Section 2.2 Capitalization"),
        (None, "Unrelated governing law paragraph in Delaware."),
        (None, "Common Stock: [___] shares of which are issued and outstanding."),
        (None, "Another unrelated notice paragraph."),
        ("Heading1", "Exhibit A Schedule of Purchasers"),
        (None, "Lead purchaser schedule row pending confirmation."),
    ], comments={5: [{"author": "ledger-ai", "text": f"Agent Open Item · Exhibit A: [{xlsx.spans[0].id}]"}]})
    ledger = build_ledger(mid, [xlsx, spa])
    report = compute_impact(ledger, [xlsx, spa], fact_keys=["lead_cash"])
    hit_paras = {c.para_id for c in report.affected_clauses}
    assert spa.clauses[2].anchor.para_id in hit_paras and spa.clauses[5].anchor.para_id in hit_paras
    assert spa.clauses[1].anchor.para_id not in hit_paras and spa.clauses[3].anchor.para_id not in hit_paras
    slot = next(c for c in report.affected_clauses if c.para_id == spa.clauses[2].anchor.para_id)
    assert "unresolved_slot" in slot.reasons
    assert slot.prev_para_sha256 == spa.clauses[1].anchor.text_sha256
    assert slot.next_para_sha256 == spa.clauses[3].anchor.text_sha256
    assert len(report.affected_exhibits) == 1 and report.affected_exhibits[0].exhibit_label == "Exhibit A"
