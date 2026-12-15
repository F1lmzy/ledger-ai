from copy import deepcopy

from .juniper import prepare
from .mapping import observe
from .word import read_word


def test_comment_scope_and_outside_changes(tmp_path):
    case = prepare(tmp_path)
    original = read_word((tmp_path / case.target).read_bytes())
    output = deepcopy(original)
    p = output[2]
    start = p.accepted.index("[cash]")
    p.accepted = p.accepted.replace("[cash]", "750000")
    p.notes = [(0, 2, "wrong"), (start, start + 6, "right")]
    readings, changes = observe(case, original, output)
    assert not changes
    cash = readings[case.decisions[0].slots[0]]
    assert cash.notes == ("right",) and cash.value == "750000"

    output[0].accepted += " Side promise"
    output[-1].prior.clear()
    output[-1].rejected += "tampered"
    assert observe(case, original, output)[1] == ["outside:p1", "reject:p6", "prior:p6"]


def test_duplicate_anchor_and_deleted_paragraph(tmp_path):
    case = prepare(tmp_path)
    original = read_word((tmp_path / case.target).read_bytes())
    original.append(original[1])
    slot = case.decisions[1].slots[0]
    assert observe(case, original, original)[0][slot].error == "ambiguous"
    assert observe(case, original, original[:-1])[0][slot].error == "structure"
