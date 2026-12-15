from copy import deepcopy

from .juniper import prepare
from .mapping import align, observe
from .schema import Slot
from .word import Paragraph
from .word import read_word


def test_comment_scope_and_outside_changes(tmp_path):
    case = prepare(tmp_path)
    original = read_word((tmp_path / case.target).read_bytes())
    output = deepcopy(original)
    p = output[2]
    start = p.accepted.index("[cash]")
    p.accepted = p.accepted.replace("[cash]", "750000")
    p.notes = [(0, 2, "wrong"), (start, start + 6, "right"), (0, len(p.accepted), "broad")]
    readings, changes = observe(case, original, output)
    assert not changes
    cash = readings[case.decisions[0].slots[0]]
    assert cash.notes == ("right",) and cash.value == "750000"

    output[0].accepted += " Side promise"
    output[-1].prior.clear()
    output[-1].rejected += "tampered"
    assert observe(case, original, output)[1] == ["outside:p1", "reject:p6", "prior:p6"]


def test_two_possible_splits_do_not_earn_credit():
    left = Slot(anchor="Fees", original="[a]")
    right = Slot(anchor="Fees", original="[b]")
    readings = {}
    after = Paragraph("Fees X or Y or Z", "", "", [], [], None, ())
    ranges = {(5, 8): left, (12, 15): right}
    assert align("Fees [a] or [b]", after, ranges, readings)
    assert readings[left].error == readings[right].error == "ambiguous_range"


def test_duplicate_anchor_and_deleted_paragraph(tmp_path):
    case = prepare(tmp_path)
    original = read_word((tmp_path / case.target).read_bytes())
    original.append(original[1])
    slot = case.decisions[1].slots[0]
    assert observe(case, original, original)[0][slot].error == "ambiguous"
    assert observe(case, original, original[:-1])[0][slot].error == "structure"
