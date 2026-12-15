from .juniper import prepare
from .mapping import Reading
from .score import score


def test_hand_tally(tmp_path):
    case = prepare(tmp_path)
    cash, date, window, prior = case.decisions
    note = "Terms.pdf · p.1 · native: “Beryl Fund cash commitment: $750,000” [s]"
    readings = {
        cash.slots[0]: Reading("750000", (note,)),
        cash.slots[1]: Reading("[payment]"),
        date.slots[0]: Reading("[execution date]", ("Agent Open Item · Need date",)),
        window.slots[0]: Reading("[days]"),
        prior.slots[0]: Reading("by courier only."),
    }
    result = score(case, readings, [])
    assert result["status"] == "QUALITY_FAIL"
    assert result["material_recall"] == dict(numerator=1, denominator=3, rate=1/3)
    assert result["instance_coverage"] == dict(numerator=1, denominator=2, rate=0.5)
    assert result["by_action"]["calculate"] == dict(numerator=0, denominator=0, rate=None)
    assert result["by_action"]["preserve"]["numerator"] == 1

    readings[date.slots[0]].error = "ambiguous"
    result = score(case, readings, [])
    assert result["unscored"] == {"ambiguous": 1}
    assert result["material_recall"]["denominator"] == 2
    assert result["by_action"]["abstain"]["rate"] is None


def test_outside_mutation_fails_even_with_perfect_decisions(tmp_path):
    case = prepare(tmp_path)
    d = case.decisions[-1]
    case = case.model_copy(update={"decisions": (d,)})
    readings = {d.slots[0]: Reading("by courier only.")}
    assert score(case, readings, [])["status"] == "PASS"
    assert score(case, readings, ["outside:p1"])["status"] == "QUALITY_FAIL"
