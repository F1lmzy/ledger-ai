import json

from backend.core.word.oracle import accept_all, reject_agent_only
from evals.financing import run


def test_rehearsal_generates_only_one_reconciled_redline(tmp_path):
    out = tmp_path / "review"
    run(out)
    original = (out / "Original.docx").read_bytes()
    selected = (out / "Selected.docx").read_bytes()
    assert reject_agent_only(selected) == accept_all(original)
    assert "1,950,000" in accept_all(selected)
    assert not (out / "Revised.docx").exists()
    revision = json.loads((out / "Revised.json").read_text())
    assert revision["schedule"]["settlement"]["status"] == "REVIEW"
    text = (out / "Review.md").read_text()
    assert "allocated shares 3,600,000" in text
    assert "converted principal 1,100,000" in text
