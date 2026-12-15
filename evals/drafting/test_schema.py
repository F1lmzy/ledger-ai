import pytest
from pydantic import ValidationError

from .schema import Case

SLOT = dict(anchor="Price:", original="[amount]")
REF = dict(file="terms.pdf", location="p1", quote="Price $10")
PRICE = dict(key="price", material=True, action="fill", slots=[SLOT],
             answers=["$10"], requires=[REF])


def case(*decisions, **kwargs):
    return Case(version=1, name="tiny", authorship="engineer", target="draft.docx",
                sources=["terms.pdf"], instruction="Draft price.", decisions=decisions, **kwargs)


def test_round_trip():
    gold = case(PRICE)
    assert Case.model_validate_json(gold.model_dump_json()) == gold


@pytest.mark.parametrize("change", [
    dict(action="abstain"), dict(answers=[]), dict(requires=[]), dict(slots=[]),
    dict(action="flag_conflict", answers=[], requires=[REF, REF]),
    dict(requires=[dict(REF, file="unknown.pdf")]), dict(answers=["[amount]"]),
    dict(subject="Buyer"), dict(action="guess"),
])
def test_inconsistent(change):
    with pytest.raises(ValidationError):
        case(PRICE | change)


def test_collisions():
    with pytest.raises(ValidationError, match="duplicate key"):
        case(PRICE, PRICE)
    with pytest.raises(ValidationError, match="duplicate slot"):
        case(PRICE, dict(PRICE, key="other"))
    with pytest.raises(ValidationError, match="protected"):
        case(PRICE, forbidden=["Price: [amount]"])
