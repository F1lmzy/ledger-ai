import pytest

from . import Prerequisite, helioform
from .mapping import observe
from .word import read_word


def test_requires_private_room(tmp_path):
    with pytest.raises(Prerequisite, match="Incomplete"):
        helioform.prepare(tmp_path)


@pytest.mark.skipif(not helioform.ROOM.is_dir(), reason="Private originals not installed")
def test_original_clause_locations():
    case = helioform.prepare(helioform.ROOM)
    assert len(case.sources) == 37 and len(case.decisions) == 9
    original = read_word((helioform.ROOM / case.target).read_bytes())
    readings, unexpected = observe(case, original, original)
    assert not unexpected
    assert len(readings) == 6
    for slot, reading in readings.items():
        assert not reading.error and reading.value == slot.original
