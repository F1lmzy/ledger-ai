"""Exercise the actual NVCA signature story, blank schedules and forum choices."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.core.agent.plan import Plan
from backend.core.agent.review_notes import consolidate_notes, flag_unresolved_cells
from backend.core.agent.section_draft import apply_flag_open, apply_section_redline
from backend.core.agent.structure import structure
from backend.core.conversion import accepted_copy
from backend.core.word.anchors import anchors
from backend.core.word.batch import compile_batch
from backend.core.word.oracle import accept_all, project, verify_roundtrip
from backend.core.word.package import COMMENTS, DOC, W, pack, parse, unpack
from backend.core.word.signature import NOTICE
from backend.tests.test_product import arrange, matter
from evals.benchmark import ROOM
from packages.contracts.tools import CitationRef, FlagOpenItemInput, ProposeClauseRedlineInput


@pytest.fixture(scope="module")
def spa():
    data = next(ROOM.glob("*.docx")).read_bytes()
    doc = SimpleNamespace(id=uuid4())
    rows = anchors(parse(unpack(data)[DOC]), doc.id)
    clauses = [SimpleNamespace(anchor=a, accepted_text=t) for a, _, t in rows]
    target = SimpleNamespace(document=doc, clauses=clauses)
    return data, target, list(structure(data, target))


def assert_reserved_for_counsel(plan, index, layout, proposal):
    scope = {proposal.anchor_id: index}
    result = apply_section_redline(plan, scope, layout, proposal.model_dump_json())
    assert result["error"] == "COUNSEL_ELECTION"


@pytest.mark.parametrize("template,slot", [
    ("Arbitration shall take place in [location].", "[location]"),
    ("Depositions under the [state] Code of Civil Procedure.", "[state]"),
    ("The parties submit to state courts of [state].", "[state]"),
    ("Consent to personal jurisdiction in the District of [_____].", "[_____]"),
])
def test_incorporation_does_not_select_forum(matter, template, slot):
    quote = "Acme is incorporated in Delaware."
    agent, target, span = arrange(matter, template, quote)
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    anchor = target.clauses[0].anchor.id
    proposal = ProposeClauseRedlineInput(
        anchor_id=anchor, expected_substring=slot, replacement_text="Delaware",
        citations=[{"span_id": span.id, "verbatim_quote": quote}], reason="Domicile",
    )
    assert_reserved_for_counsel(plan, 0, None, proposal)
    assert plan.rows[0]["disposition"] == "OPEN_ITEM"
    assert len(plan.pending) == 1 and plan.pending[0][2] is None
    assert "Forum election" in plan.pending[0][1]


@pytest.mark.parametrize("paragraph", [219, 229, 231, 247, 267])
def test_safe_conversion_does_not_set_other_closing_conditions(spa, paragraph):
    _, target, layout = spa
    i = paragraph - 1
    anchor = target.clauses[i].anchor.id
    plan = SimpleNamespace(target=target, agent=None)
    ref = CitationRef(span_id=uuid4(), verbatim_quote="convert at the initial closing")
    proposal = ProposeClauseRedlineInput(
        anchor_id=anchor, expected_substring="[Initial]", replacement_text="Initial",
        citations=[ref], reason="SAFE conversion timing",
    )
    assert_reserved_for_counsel(plan, i, layout, proposal)


def test_grouped_review_keeps_evidence_requests_and_separate_edits(matter):
    text = "An opinion dated as of the [Initial] Closing from [counsel]."
    agent, target, span = arrange(matter, text, "SAFEs convert at the initial closing.")
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    first = plan.pending[0][0]
    ref = CitationRef(span_id=span.id, verbatim_quote="initial closing")
    plan.note_refs[id(first)] = [ref]
    note = FlagOpenItemInput(
        anchor_id=first.anchor_id, expected_substring="[counsel]",
        missing_fact_key="opinion_provider", explanation="Identify the opinion provider.",
        requested_doc="Counsel engagement letter",
    )
    entry = (note, agent.comment(note), None)
    edit = (object(), "Separate tracked edit", {"offset": 0})
    plan.pending.extend([entry, entry, edit])

    consolidate_notes(plan)
    consolidate_notes(plan)
    assert len(plan.pending) == 2 and plan.pending[1] == edit
    grouped, message, _ = plan.pending[0]
    assert grouped.expected_substring == text
    assert "Closing scope" in message
    assert message.count("Identify the opinion provider.") == 1
    assert "Counsel engagement letter" in message
    assert plan.note_refs[id(grouped)] == [ref]


def test_empty_exhibit_comments_have_real_cell_ranges(spa):
    data, target, layout = spa
    agent = SimpleNamespace(comment=lambda q: q.explanation)
    plan = SimpleNamespace(target=target, pending=[], agent=agent)
    for paragraph in (345, 346, 348, 349, 360, 361, 362, 363, 364, 365, 366, 374):
        index = paragraph - 1
        anchor = target.clauses[index].anchor.id
        args = json.dumps(dict(
            anchor_id=str(anchor), expected_substring=layout[index]["cell"]["header"],
            missing_fact_key="allocation", explanation=f"Confirm allocation {paragraph}",
            requested_doc="Approved schedule",
        ))
        result = apply_flag_open(plan, {anchor: index}, args, layout)
        assert result["allowed"]
    consolidate_notes(plan)
    assert len(plan.pending) == 12
    compiled, failed = compile_batch(data, target, [(q, m) for q, m, _ in plan.pending])
    assert not failed and accept_all(compiled) == accept_all(data)
    parts = unpack(compiled)
    notes = list(parse(parts[COMMENTS]))[-12:]
    refs = {n.get(W + 'id'): n for n in parse(parts[DOC]).iter(W + 'commentReference')}
    paragraphs = list(parse(parts[DOC]).iter(W + "p"))
    for note in notes:
        number = int("".join(note.itertext()).split()[-1])
        anchor = paragraphs[number - 1]
        note_id = note.get(W + "id")
        assert note_id in refs
        assert anchor.getparent().tag == W + "tc"
        assert anchor.find(".//" + W + "commentReference").get(W + "id") == note_id


def test_silent_section_agent_does_not_hide_unresolved_schedule_cells(spa):
    data, target, layout = spa
    for clause in target.clauses:
        clause.comments = []
    agent = SimpleNamespace(comment=lambda q: q.explanation)
    plan = SimpleNamespace(
        target=target, agent=agent, pending=[], _previously_reviewed=lambda c: False,
    )
    indices = [344, 345, 347, 348, *range(359, 366), *range(373, 376)]
    assigned = [{"indices": indices}]
    flag_unresolved_cells(plan, layout, assigned)
    flag_unresolved_cells(plan, layout, assigned)
    consolidate_notes(plan)
    assert len(plan.pending) == len(indices)
    intents = [(q, m) for q, m, _ in plan.pending]
    compiled, failures = compile_batch(data, target, intents)
    assert not failures and accept_all(compiled) == accept_all(data)


def test_signature_footer_is_tracked_and_other_modifications_fail(spa):
    data, target, _ = spa
    clause = next(c for c in target.clauses if "IN WITNESS WHEREOF" in c.accepted_text)
    proposal = ProposeClauseRedlineInput(
        anchor_id=clause.anchor.id, expected_substring="[___]", replacement_text="B",
        citations=[{"span_id": uuid4(), "verbatim_quote": "Series B"}], reason="Series",
    )
    compiled, failed = compile_batch(data, target, [(proposal, NOTICE + " Source: Series B")])
    assert not failed
    name = "word/footer5.xml"
    before = parse(unpack(data)[name])
    after = parse(unpack(compiled)[name])
    expected = project(before, True).replace("Series [___]", "Series B")
    assert project(after, True) == expected
    assert project(after, False) == project(before, False)
    assert verify_roundtrip(data, compiled).passed
    for revision in after.iter(W + "ins", W + "del"):
        assert revision.get(W + "author") == "ledger-ai" and revision.get(W + "date")
    rendered = parse(unpack(accepted_copy(compiled))[name])
    assert project(rendered, True) == project(rendered, False) == expected
    next(after.iter(W + 't')).text = 'Unrelated footer modification'
    assert not verify_roundtrip(data, pack(compiled, {name: after})).passed
