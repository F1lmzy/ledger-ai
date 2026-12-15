from dataclasses import asdict
from uuid import uuid4

import pytest

from backend.workflows.policy import Policy, intent, pinned


def test_legacy_offline_identity():
    legacy = {"request": {"target_document_id": str(uuid4())}}
    assert pinned(legacy).text == "replay"
    request, policy = intent(legacy)
    current = dict(request=request.model_dump(mode="json"), policy=asdict(policy))
    assert intent(current) == intent(legacy)
    current["request"]["instruction"] = "Check dates"
    assert intent(current) != intent(legacy)


@pytest.mark.parametrize("key", ["revision", "text", "model", "planner", "ocr"])
def test_idempotency_includes_authorization(key):
    original = dict(request=dict(target_document_id=uuid4()), policy=asdict(Policy()))
    changed = dict(original, policy={**original["policy"], key: 2})
    assert intent(original) != intent(changed)
