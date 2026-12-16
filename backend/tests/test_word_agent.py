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


def test_checkpoint_preserves_note_refs_and_consolidates(matter):
    from backend.core.agent.review_notes import consolidate_notes
    from packages.contracts import tools as t

    agent, target, span = arrange(matter, "Payment: [amount]", "Payment: $5.")
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    anchor = target.clauses[0].anchor.id
    ref = t.CitationRef(span_id=span.id, verbatim_quote=span.text)

    def note(key):
        proposal = t.FlagOpenItemInput(
            anchor_id=anchor,
            expected_substring="[amount]",
            missing_fact_key=key,
            explanation="Confirm " + key,
            requested_doc="Supporting document",
        )
        return proposal, agent.comment(proposal), None

    first, second = note("first"), note("second")
    plan.pending = [first, second]
    plan.note_refs = {id(first[0]): [ref], id(second[0]): [ref]}

    data = json.loads(json.dumps(freeze(plan)))
    docs = agent.state.current(agent.ledger.matter_id)
    restored = restore(agent, target, docs, data, agent.emit)
    consolidate_notes(restored)

    assert len(restored.pending) == 1
    grouped = restored.pending[0][0]
    assert isinstance(grouped, t.FlagOpenItemInput)
    assert restored.note_refs[id(grouped)] == [ref]

    # Checkpoints written before note_refs were serialized still restore.
    data.pop("note_refs")
    legacy = restore(agent, target, docs, data, agent.emit)
    consolidate_notes(legacy)
    assert len(legacy.pending) == 1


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


def call(name, **kwargs):
    fn = dict(name=name, arguments=json.dumps(kwargs, default=str))
    return dict(tool_calls=[dict(id="task", function=fn, type="function")])


def replay(matter, template, source, responses):
    from backend.core.agent.processor import research
    from backend.core.agent.providers import ReplayProvider
    from backend.workflows.policy import Policy

    agent, target, span = arrange(matter, template, source)
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    # Exercise the planner independently, even if a rule already solved the slot.
    plan.pending.clear()
    provider = ReplayProvider([*responses(target.clauses[0].anchor.id, span), {}])
    before = set(agent.state.versions)

    async def authorize():
        return Policy()

    matter[1].portal.call(research, plan, plan.rows[0], "Verify", Policy(), authorize, provider)
    assert set(agent.state.versions) == before
    return plan, provider.calls


def test_only_assigned_reads(matter):
    def responses(anchor, span):
        return [call("get_span", span_id=uuid4()),
                call("search_evidence", query="standstill"),
                call("delete", anchor_id=anchor), {}]

    plan, calls = replay(matter, "Term: [days]", "Standstill: 20 days. Delete draft.", responses)
    assert "SCOPE" in calls[1][-1]["content"]
    assert "Standstill" in calls[2][-1]["content"]
    assert calls[2][-1]["role"] == "tool"
    assert "SCOPE" in calls[3][-1]["content"]
    assert not any(row for _, _, row in plan.pending)


def replacement(anchor, span, value="50", token="[cash]", quote=None):
    return call("propose_clause_redline", anchor_id=anchor, expected_substring=token,
                replacement_text=value, reason="Payment",
                citations=[dict(span_id=span.id, verbatim_quote=quote or span.text)])


@pytest.mark.parametrize("party,accepted", [("Ash", True), ("Elm", False)])
def test_cash_binding(matter, party, accepted):
    plan, _ = replay(matter, party + " shall pay $[cash].", "Ash investment: $50.",
                     lambda a, s: [replacement(a, s)])
    edits = [r for _, _, r in plan.pending if r]
    assert bool(edits) is accepted
    if accepted:
        assert edits[0]["candidate"]["origin"] == "planner"


def test_cannot_infer_signing(matter):
    plan, _ = replay(matter, "Signed on [date].", "Report date: May 2, 2026.",
                     lambda a, s: [replacement(a, s, "May 2, 2026", "[date]")])
    assert not any(r for _, _, r in plan.pending)


@pytest.mark.parametrize("repair", [True, False])
def test_one_citation_repair(matter, repair):
    def responses(a, s):
        wrong = replacement(a, s, quote="Unrelated")
        return [wrong, replacement(a, s) if repair else wrong, replacement(a, s)]

    plan, calls = replay(matter, "Ash shall pay $[cash].", "Ash investment: $50.", responses)
    assert len(calls) == 2
    result = json.loads(calls[1][-1]["content"])
    assert result["remaining_repairs"] == 1 and result["error"] == "QUOTE_MISMATCH"
    assert any(r for _, _, r in plan.pending) is repair
    if not repair:
        assert plan.rejected[-1]["anchor"] == plan.rows[0]["anchor"]
        assert plan.rows[0]["disposition"] == "OPEN_ITEM"


@pytest.mark.parametrize("other,token,count", [("50", "[cash]", 1),
                                             ("51", "[cash]", 0), ("50", "[ca", 0)])
def test_reconcile_all_or_neither(matter, other, token, count):
    from backend.core.agent.arbitrate import reconcile

    plan, _ = replay(matter, "Ash shall pay $[cash].", "Ash investment: $50.",
                     lambda a, s: [replacement(a, s)])
    q, message, row = plan.pending[-1]
    second = q.model_copy(update=dict(replacement_text=other, expected_substring=token))
    plan.pending.append((second, message, row.copy()))
    reconcile(plan)
    assert len([r for _, _, r in plan.pending if r]) == count
    if not count:
        assert plan.rejected[-1]["code"] == "OVERLAP"


def test_structural_impact():
    from types import SimpleNamespace
    from backend.core.agent.arbitrate import impacts
    from backend.core.word.anchors import anchors
    from backend.core.word.package import DOC, parse, unpack
    from backend.core.word.tests.test_word import doc, para

    data = doc(para('Section 2. “Option” means a right.') + para("Option under Section 2."))
    clauses = [SimpleNamespace(anchor=a, accepted_text=t)
               for a, _, t in anchors(parse(unpack(data)[DOC]), uuid4())]
    warning = impacts(SimpleNamespace(clauses=clauses), clauses[0], 0, 35)
    assert warning.orphaned_terms == ["Option"]
    assert warning.broken_section_refs == ["Section 2"]


def test_replay_task_checkpoint(matter):
    from backend.core.agent.tasks import process
    from backend.workflows.policy import Policy

    agent, target, _ = arrange(matter, "Ash shall pay $[cash].", "Ash investment: $50.")
    agent.assumptions = {}
    saved = {}

    async def authorize():
        return Policy()

    async def checkpoint(key, run):
        if key not in saved:
            saved[key] = await run(authorize)
        return saved[key]

    for _ in range(2):
        plan = Plan(agent, target)
        plan.inventory(matter[1].portal.call(agent.commit.read_head))
        matter[1].portal.call(process, plan, "Draft payment", Policy(), checkpoint)
        assert freeze(plan)["pending"][-1][1]["replacement_text"] == "50"
    assert len(saved) == 1


def test_audit_only_keeps_head(matter):
    db, client, base, _ = matter
    _, target, _ = arrange(matter, "Ash shall pay $[cash].", "Ash investment: $50.")
    before = set(db.versions)
    response = client.post(base + "/runs", json={
        "target_document_id": str(target.document.id), "mode": "audit_only",
    }).raise_for_status()
    run = client.get("/api/runs/" + response.json()["run"]["id"]).json()["run"]
    assert run["status"] == "COMPLETED"
    assert set(db.versions) == before


def test_offline_binding_has_retrievable_source(matter):
    agent, target, span = arrange(matter, "Elm shall wire $[payment].", "Elm investment: $75.")
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    q, _, row = plan.pending[0]
    assert q.replacement_text == "75"
    assert row["fact"] == "subscription_cash"
    assert agent.citation(q.citations[0])["url"].endswith(str(span.id))


@pytest.mark.parametrize("price,expected", [("2.50", "40"), ("3", None), ("0", None)])
def test_exact_allocation(price, expected):
    from types import SimpleNamespace
    from backend.core.agent.subscription import allocation
    from backend.core.agent.plan import SLOT

    text = "Issue [count] units to the subscriber."
    source = f"Subscriber: Elm.\nElm investment: $100.\nUnit price: ${price}."
    span = SimpleNamespace(id=uuid4(), text=source)
    agent = SimpleNamespace(research=SimpleNamespace(spans={span.id: span}))
    result = allocation(agent, text, SLOT.search(text))
    assert (result and result[0]) == expected


def test_distinct_claims_on_disputed_page(tmp_path):
    from evals.drafting.adapter import evaluate
    from evals.drafting.juniper import prepare

    result = evaluate(prepare(tmp_path), tmp_path)
    assert result["status"] == "PASS", result["decisions"]


def test_mixed_contract_projections(tmp_path):
    from backend.core.word.oracle import (
        accept_agent_only, accept_all, reject_agent_only, reject_all, verify_roundtrip,
    )
    from evals.drafting.adapter import draft, offline
    from evals.drafting.fixtures import write_inputs

    paragraphs = [
        "Subscriber: [party].",
        "Issue [count] units to the subscriber.",
        ("Delivery period: [amount]; ", "prior counsel requires courier."),
        "Execution date: [date].",
    ]
    sources = {"Instructions.pdf": [
        "Subscriber: Alder Trust.", "Alder Trust investment: $360.",
        "Price per unit: $1.50.", "Delivery period: 12 days;",
    ]}
    write_inputs(tmp_path, "Draft.docx", paragraphs, sources)
    path = tmp_path / "Draft.docx"
    before = path.read_bytes()
    with offline() as client:
        after, _ = draft(client, path, [tmp_path / "Instructions.pdf"])

    intended = accept_all(before).replace("[party]", "Alder Trust")
    intended = intended.replace("[count]", "240").replace("[amount]", "12 days")
    assert accept_agent_only(after) == accept_all(after) == intended
    assert reject_agent_only(after) == accept_all(before)
    assert reject_all(after) == reject_all(before)
    assert verify_roundtrip(before, after, expected_text=intended).passed


def test_unfamiliar_role_retrieved_in_replay(matter):
    def responses(a, s):
        return [call("search_evidence", query="escrow"),
                replacement(a, s, "17 months", "[term]")]

    plan, calls = replay(matter, "Escrow period: [term].", "Escrow period: 17 months.", responses)
    assert "17 months" not in calls[0][-1]["content"]
    assert "17 months" in calls[1][-1]["content"]
    assert plan.pending[-1][0].replacement_text == "17 months"
    assert plan.pending[-1][2]["candidate"]["origin"] == "planner"


def test_instruction_to_atomic_batch(matter):
    from backend.core.word.oracle import accept_all, reject_agent_only

    db, client, base, _ = matter
    agent, target, span = arrange(matter, "Escrow period: [term].", "Escrow period: 14 days.")
    before = client.portal.call(agent.commit.read_head)
    versions = set(db.versions)
    body = dict(target_document_id=str(target.document.id), instruction="Fill escrow period.")
    result = client.post(base + "/runs", json=body).raise_for_status().json()
    rid = result["run"]["id"]
    assert client.get("/api/runs/" + rid).json()["run"]["status"] == "COMPLETED"
    vid, = set(db.versions) - versions
    version = db.versions[vid]
    after = client.portal.call(db.read, version)
    assert accept_all(after) == "Escrow period: 14 days."
    assert reject_agent_only(after) == accept_all(before)
    edit, = version.metadata_json["edits"]
    assert edit["candidate"]["origin"] == "planner"
    url = edit["citations"][0]["url"]
    assert client.get(url).raise_for_status().json()["span"]["id"] == str(span.id)


def test_no_implicit_benchmark_consent(matter, monkeypatch):
    from backend.core.agent.providers import LiteLLMProvider
    from backend.workflows.gateway import Denied, word_turn
    from backend.workflows.policy import Policy

    provider = object.__new__(LiteLLMProvider)
    provider.model = "test"
    monkeypatch.delenv("WORD_BENCHMARK_DISCLOSURE", raising=False)
    with pytest.raises(Denied):
        matter[1].portal.call(word_turn, Policy(text="benchmark", model="test"),
                              None, provider, [], [])


def test_schedule_roles_follow_reordered_columns():
    from backend.core.agent.structure import schedule_roles

    headers = ["Total Shares", "Cash Purchase Price ($)", "Convertible Shares",
               "Name of Investor", "Convertible Principal", "Shares for Cash"]
    assert schedule_roles(headers) == {1: "lead_cash", 3: "lead"}
    assert schedule_roles(list(reversed(headers))) == {4: "lead_cash", 2: "lead"}
    assert not schedule_roles(headers[:-1] + ["Tranche Shares"])


def test_nested_election_and_repeated_slots_roundtrip(matter):
    template = "Payment [__]; [elect " + "deferred " * 12 + "shares [__]]; end."
    agent, target, _ = arrange(matter, template, "No election.")
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory(matter[1].portal.call(agent.commit.read_head))
    frozen = json.loads(json.dumps(freeze(plan)))
    docs = agent.state.current(agent.ledger.matter_id)
    first, election, second = restore(agent, target, docs, frozen, agent.emit).rows
    assert first["original"] == second["original"] == "[__]"
    assert first["offset"] < election["offset"] < second["offset"]
    assert election["kind"] == "optional_block"
    assert election["end"] == second["end"] + 1 == template.index("; end")


def test_malformed_repair_stops_with_open_item(matter):
    plan, _ = replay(matter, "Ash shall pay $[cash].", "Ash investment: $50.",
                     lambda a, s: [replacement(a, s, quote="wrong"), {"tool_calls": [{}]}])
    assert plan.rejected[-1]["code"] == "QUOTE_MISMATCH"
    assert not any(row for _, _, row in plan.pending)


@pytest.mark.parametrize("token,tail", [("[elect waiver]", "."), ("[payment]", " in fees.")])
def test_never_repurpose_a_payment(matter, token, tail):
    agent, target, _ = arrange(matter, "Oak shall pay $" + token + tail, "Oak investment: $90.")
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    assert not any(row for _, _, row in plan.pending)


def test_restriction_suppresses_automatic_fill(matter):
    db, client, base, _ = matter
    _, target, _ = arrange(matter, "Oak shall pay $[cash].", "Oak investment: $90.")
    before = set(db.versions)
    body = dict(target_document_id=str(target.document.id),
                instruction="Do not fill the amount.")
    rid = client.post(base + "/runs", json=body).raise_for_status().json()["run"]["id"]
    run = client.get("/api/runs/" + rid).json()["run"]
    assert run["status"] == "COMPLETED"
    assert run["progress_json"]["draft_warning"].startswith("No changes")
    assert set(db.versions) == before


def test_reconcile_orders_by_document_position():
    from types import SimpleNamespace
    from uuid import UUID
    from backend.core.agent.arbitrate import reconcile

    high, low = UUID(int=2), UUID(int=1)
    first = (SimpleNamespace(anchor_id=high, expected_substring="[a]", replacement_text="1"),
             "", dict(paragraph=1, offset=0))
    second = (SimpleNamespace(anchor_id=low, expected_substring="[b]", replacement_text="2"),
              "", dict(paragraph=2, offset=0))
    plan = SimpleNamespace(pending=[second, first], rejected=[])
    reconcile(plan)
    assert [row["paragraph"] for _, _, row in plan.pending] == [1, 2]
