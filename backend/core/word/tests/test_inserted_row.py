from backend.core.word.oracle import (
    accept_agent_only, accept_all, reject_agent_only, reject_all, verify_roundtrip,
)

from backend.core.word.tests.test_word import doc, para


def row(author, rid, value):
    mark = f'<w:ins w:author="{author}" w:id="{rid}"/>'
    cells = "<w:tc>" + para(value) + "</w:tc><w:tc><w:p/></w:tc>"
    return f"<w:tr><w:trPr>{mark}</w:trPr>{cells}</w:tr>"


def test_row_projection_preserves_prior_insertions_and_paragraph_boundaries():
    def wrap(rows):
        return doc(para("before") + "<w:tbl>" + rows + "</w:tbl>" + para("after"))

    prior = row("Counsel", 1, "A")
    updated = wrap(prior + row("ledger-ai", 2, "B"))
    assert accept_all(updated) == accept_agent_only(updated) == "before\nA\n\nB\n\nafter"
    assert reject_agent_only(updated) == "before\nA\n\nafter"
    assert reject_all(updated) == "before\nafter"
    assert verify_roundtrip(wrap(prior), updated).passed
