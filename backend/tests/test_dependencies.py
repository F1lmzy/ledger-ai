"""Tests for reverse dependency graph: transitive chains and cycles."""

from datetime import UTC, datetime
from uuid import uuid4

from backend.core.dependencies import compute_impact
from backend.core.evidence import make_span
from backend.core.ledger import Claim, IndexedDocument, build_ledger
from packages.contracts.domain import DocumentRecord, XlsxSpanLocator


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
