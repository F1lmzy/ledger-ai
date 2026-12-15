import json
from uuid import uuid4

import pytest

from backend.core.agent.plan import Plan
from backend.tests.test_product import arrange, matter
from backend.workflows.jobs import freeze, restore


def test_candidate_checkpoint(matter):
    agent, target, _ = arrange(matter, "Duration: [amount]", "Duration: 12 days")
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    data = json.loads(json.dumps(freeze(plan)))
    docs = agent.state.current(agent.ledger.matter_id)

    def load():
        return restore(agent, target, docs, data, agent.emit)

    row = data["rows"][0]
    assert row["candidate"]["offset"] == 10
    assert freeze(load()) == data
    row["candidate"]["version"] = str(uuid4())
    with pytest.raises(ValueError, match="Stale"):
        load()
    del row["candidate"], row["candidate_id"]
    assert load().pending[0][0].replacement_text == "12 days"
