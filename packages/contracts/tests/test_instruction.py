from uuid import uuid4

import pytest
from pydantic import ValidationError

from packages.contracts.api import StartRunRequest


def test_instruction_is_not_authority():
    target = uuid4()
    assert StartRunRequest(target_document_id=target).instruction is None
    request = StartRunRequest(target_document_id=target, instruction="x" * 2000)
    assert not request.authorized_assumptions


@pytest.mark.parametrize("value", ["", "  ", "a\x00", "x" * 2001, 42])
def test_invalid_instruction(value):
    with pytest.raises(ValidationError):
        StartRunRequest(target_document_id=uuid4(), instruction=value)
