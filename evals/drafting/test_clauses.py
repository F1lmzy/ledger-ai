from openpyxl import Workbook

from .clauses import financing, totals
from .schema import Slot


def test_term_sheet_drives_answer_and_action():
    terms = "$12 million from Alderline Capital (“Lead Investor”) within 120 days of the Lead Investor’s closing"
    cash, lead, window = financing("spa.docx", terms)
    assert "$12,000,000" in cash.answers and lead.answers == ("Alderline Capital",)
    assert window.action == "flag_conflict"
    changed = terms.replace("$12", "$10").replace("120 days", "90 days")
    cash, _, window = financing("spa.docx", changed)
    assert "$10,000,000" in cash.answers and window.action == "preserve"


def test_caps_do_not_trust_formula_cache():
    sheet = Workbook().active
    sheet["B4"], sheet["B7"], sheet["B15"] = 1000, 4000, 23
    decision = totals(sheet, "B", "common", Slot(anchor="issued", original="[_]"))
    assert "5,000" in decision.answers
    assert [r.location for r in decision.requires] == ["Summary!B15", "Summary!B4", "Summary!B7"]
