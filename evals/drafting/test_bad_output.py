"""A real tracked change with a true, misapplied quote must not earn credit."""

from io import BytesIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from .mapping import observe
from .quarry import prepare
from .score import score
from .word import read_word


def redline(path, quote):
    doc = Document(path)
    p, = [p for p in doc.paragraphs if "[deposit]" in p.text]
    p.text = "Funds payable by the subscriber: $"
    for kind, text, tag, rid in [
        ("del", "[deposit]", "delText", "1"),
        ("ins", "750,000", "t", "2"),
    ]:
        change = OxmlElement("w:" + kind)
        change.set(qn("w:id"), rid)
        change.set(qn("w:author"), "ledger-ai")
        change.set(qn("w:date"), "2026-01-01T00:00:00Z")
        run = p.add_run(text)
        run._r[0].tag = qn("w:" + tag)
        if kind == "ins":
            doc.add_comment(run, f"Allocation.pdf · p.1 · native: “{quote}” [span]",
                            author="ledger-ai")
        run._r.addprevious(change)
        change.append(run._r)
    p.add_run(".")
    data = BytesIO()
    doc.save(data)
    return read_word(data.getvalue())


def test_true_expense_quote_is_not_subscriber_cash(tmp_path):
    case = prepare(tmp_path)
    path = tmp_path / case.target
    before = read_word(path.read_bytes())
    for quote, verdict in [
        ("Fen Capital investment: $750,000", "correct"),
        ("Expense ceiling: $750,000", "wrong_or_missing_evidence"),
    ]:
        readings, changes = observe(case, before, redline(path, quote))
        assert not changes
        report = score(case, readings, changes)
        cash, = [d for d in report["decisions"] if d["key"] == "subscriber.cash"]
        assert cash["observations"][0]["verdict"] == verdict
        assert report["instance_coverage"]["denominator"] == 3
        assert report["instance_coverage"]["numerator"] == int(verdict == "correct")
