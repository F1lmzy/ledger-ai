from docx import Document
from pypdf import PdfReader

from .quarry import prepare


def test_distinct_roles_same_number(tmp_path):
    case = prepare(tmp_path)
    paragraphs = Document(tmp_path / case.target).paragraphs
    assert "[quantity]" in paragraphs[2].text
    assert "[date]" in paragraphs[-1].text
    text = PdfReader(tmp_path / case.sources[0]).pages[0].extract_text()
    assert text.count("$750,000") == 3
    units, holder, cash, _ = case.decisions
    assert units.requires[0] == cash.requires[0]
    assert str(int(750000 / 2.5)) in units.answers
    assert holder.answers == ("Fen Capital",)
    assert all(r.quote in text for d in case.decisions for r in d.requires)
