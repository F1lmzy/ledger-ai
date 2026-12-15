from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from docx import Document
from docx.oxml import OxmlElement

from backend.core.financing.layout import locate_grid
from backend.core.word.anchors import anchors
from backend.core.word.package import DOC, parse, unpack

HEADERS = [
    "Total Shares", "Total Cash\nPurchase Price ($)", "Convertible Security Shares",
    "Name of Purchaser", "Invested in Convertible Securities ($)", "Shares Purchased by Cash",
]


def template(n=3, headers=HEADERS):
    doc = Document()
    doc.add_heading("EXHIBIT A", 1)
    table = doc.add_table(rows=n + 1, cols=len(headers))
    for cell, label in zip(table.rows[0].cells, headers):
        cell.text = label
    return doc, table


def snapshot(doc):
    buf = BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    document = SimpleNamespace(id=uuid4(), head_version_id=uuid4(), role="target_docx")
    clauses = [
        SimpleNamespace(anchor=a, accepted_text=t, comments=[], cited_span_ids=[], has_prior_revisions=False)
        for a, _, t in anchors(parse(unpack(data)[DOC]), document.id)
    ]
    return data, SimpleNamespace(document=document, clauses=clauses, spans=[])


def test_reordered_multiple_rows_ignore_extra_paragraphs_in_notes():
    doc, table = template(headers=HEADERS + ["Notes"])
    table.cell(1, 6).add_paragraph("preserve me")
    grid = locate_grid(*snapshot(doc))
    assert len(grid.blanks) == 3
    assert grid.roles[:4] == ["total", "cash", "conversion", "holder"]
    assert len(set().union(*(r.values() for r in grid.blanks))) == 18


@pytest.mark.parametrize("tag", ["fldSimple", "bookmarkStart", "del"])
def test_protected_blank_is_not_an_empty_target(tag):
    doc, table = template()
    table.cell(1, 1).paragraphs[0]._p.append(OxmlElement("w:" + tag))
    with pytest.raises(ValueError, match="Exhibit A"):
        locate_grid(*snapshot(doc))


def test_lead_only_planner_uses_the_same_grid_and_rejects_fields():
    from backend.core.agent.structure import structure

    doc, table = template(1)
    doc.paragraphs[0].text = "Schedule of Purchasers"
    rows = list(structure(*snapshot(doc)))
    lead = [r["cell"] for r in rows if (r["cell"] or {}).get("lead_key")]
    assert [c["lead_key"] for c in lead] == ["lead_cash", "lead"]
    assert all(c["header_index"] == 1 for c in lead)

    table.cell(1, 0).paragraphs[0]._p.append(OxmlElement("w:fldSimple"))
    assert not any((r["cell"] or {}).get("lead_key") for r in structure(*snapshot(doc)))


def test_no_tranche_or_duplicate_columns():
    for label in ("Tranche Shares", "Total Shares"):
        doc, _ = template(headers=HEADERS + [label])
        with pytest.raises(ValueError, match="unambiguous"):
            locate_grid(*snapshot(doc))
