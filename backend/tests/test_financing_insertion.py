import pytest

from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.insertion import _verify, propose_row
from backend.core.word.oracle import accept_all, reject_agent_only, reject_all, signature
from backend.core.word.package import DOC, W, pack, parse, unpack
from backend.tests.test_financing_layout import HEADERS, snapshot, template


def test_structure_only_redline_rejects_to_exact_original():
    doc, _ = template(2)
    doc.add_paragraph("After")
    data, target = snapshot(doc)
    result = propose_row(data, target, build_solstice_inputs())
    assert not result.proposal.cells
    original = accept_all(data)
    assert reject_all(result.redline) == original
    assert reject_agent_only(result.redline) == original
    assert accept_all(result.redline) == accept_all(data).replace("After", "\n" * 6 + "After")
    root = parse(unpack(result.redline)[DOC])
    rows = list(root.iter(W + "tr"))
    assert len(rows) == 4
    rid = rows[-1].find(W + "trPr/" + W + "ins").get(W + "id")
    rows[-1].getparent().remove(rows[-1])
    assert signature(root) == signature(parse(unpack(data)[DOC]))

    # Text alone cannot detect a width change.
    root = parse(unpack(result.redline)[DOC])
    root.find(".//" + W + "tcW").set(W + "w", "20")
    damaged = pack(result.redline, {DOC: root})
    with pytest.raises(ValueError, match="original structure"):
        _verify(data, damaged, rid, accept_all(result.redline))


def test_manual_row_task_names_the_missing_allocation():
    doc, table = template(2, HEADERS + ["Notes"])
    table.cell(2, 6).text = "Protected instructions"
    candidate = propose_row(*snapshot(doc), build_solstice_inputs())
    assert candidate.redline is None
    task = candidate.proposal.tasks[0]
    assert "convertible:safe-boreal-1" in task and "plain trailing blank row" in task
