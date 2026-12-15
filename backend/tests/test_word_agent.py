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


def test_structural_roles_and_protection():
    from types import SimpleNamespace
    from backend.core.agent.structure import structure
    from backend.core.word.anchors import anchors
    from backend.core.word.package import DOC, parse, unpack
    from backend.core.word.tests.test_word import doc, para

    heading = '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{}</w:t></w:r></w:p>'
    cells = lambda *xs: "<w:tr>" + "".join("<w:tc>" + para(x) + "</w:tc>" for x in xs) + "</w:tr>"
    data = doc(heading.format("Payment") + para("Cash [__]; [optional waiver]")
               + heading.format("Allocation") + "<w:tbl>" + cells("Units", "Cash", "Name")
               + cells("[__]", "[__]", "") + "</w:tbl>"
               + '<w:p><w:ins><w:r><w:t>prior</w:t></w:r></w:ins></w:p>')
    did = uuid4()
    clauses = [SimpleNamespace(anchor=a, accepted_text=t)
               for a, _, t in anchors(parse(unpack(data)[DOC]), did)]
    target = SimpleNamespace(clauses=clauses, document=SimpleNamespace(id=did))
    layout = json.loads(json.dumps(list(structure(data, target))))
    assert layout[1]["section"] == "Payment"
    assert layout[6]["section"] == "Allocation"
    assert [l["cell"]["header"] for l in layout[6:9]] == ["Units", "Cash", "Name"]
    assert [0, 5] in layout[-1]["protected"]
