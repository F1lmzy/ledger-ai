from . import juniper, quarry
from .judge import judge
from .mapping import Reading


def test_cash_errors_and_wrong_role_true_quote(tmp_path):
    cash = quarry.prepare(tmp_path).decisions[2]
    slot = cash.slots[0]
    assert judge(cash, slot, Reading("[deposit]")) == "missed_fact"
    assert judge(cash, slot, Reading("900,000")) == "wrong_answer"

    # Both verbatim quotes are on the same page and contain the same number.
    for quote, result in [("Expense ceiling: $750,000", "wrong_or_missing_evidence"),
                          ("Fen Capital investment: $750,000", "correct")]:
        assert quote in " ".join(quarry.SOURCES["Allocation.pdf"])
        note = f"Allocation.pdf · p.1 · native: “{quote}” [span]"
        assert judge(cash, slot, Reading("750000", (note,))) == result


def test_unresolved_blanks_and_conflicts(tmp_path):
    _, date, window, prior = juniper.prepare(tmp_path).decisions
    slot = date.slots[0]
    blank = Reading(slot.original)
    assert judge(date, slot, blank) == "unflagged_blank"
    blank.notes = ("Agent Open Item · Execution date missing.",)
    assert judge(date, slot, blank) == "correct"
    blank.error = "ambiguous"
    assert judge(date, slot, blank) == "unscored"
    assert judge(prior, prior.slots[0], Reading("by mail")) == "forbidden_mutation"

    note = "Conflict: Terms.pdf · p.1 · native: “Additional closings: 60 days” [s]"
    other = "Side letter.pdf · p.1 · native: “Additional closings: 90 days” [t]"
    days = Reading("[days]", (note,))
    assert judge(window, window.slots[0], days) == "missed_conflict"
    days.notes = (note + "\n" + other,)
    assert judge(window, window.slots[0], days) == "correct"
