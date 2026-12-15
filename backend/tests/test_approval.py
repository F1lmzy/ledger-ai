from types import SimpleNamespace as NS
from uuid import uuid4

from backend.core.approval import Reason, readiness
from packages.contracts.domain import DealFact, LedgerIssue


def test_release_policy():
    mid = uuid4()
    facts = [DealFact(id=uuid4(), matter_id=mid, status=s, fact_key=s)
             for s in ("missing", "assumption", "conflicting")]
    issue = LedgerIssue(id=uuid4(), matter_id=mid, issue_type="PROTECTED_REVISION",
                        description="Prior insertion", severity="WARNING")
    ledger = NS(facts=facts, issues=[issue])
    doc = NS(id=uuid4(), filename="SPA", execution_audit=NS(unfilled_brackets=[]))
    clause = NS(anchor=NS(id=uuid4()), accepted_text="Amount ___", comments=[])
    image = NS(id=uuid4(), locator=NS(crop_blob_sha256="abc"), verified_against_image=False)
    item = NS(document=doc, clauses=[clause], spans=[image])
    branch = NS(id=uuid4(), document_id=doc.id, metadata_json={"branch": "editor"})
    reasons = readiness(ledger, [], [item], item, [branch], stale=True)
    assert {r.reason for r in reasons} == set(Reason) - {Reason.ISSUE}
    assert any(r.evidence == str(image.id) for r in reasons)

    image.verified_against_image = True
    clause.accepted_text = "Refer to [Section 5]"
    doc.head_version_id = uuid4()
    doc.execution_audit.unfilled_brackets = ["[Section 5]"]
    ledger.facts.clear()
    ledger.issues.clear()
    assert not readiness(ledger, [{"branch_id": str(branch.id)}], [item], item, [branch])


def test_legacy_and_supersession():
    from backend.core.approval import Status, binding, digest, status

    doc = NS(matter_id=uuid4(), head_version_id=uuid4())
    heads = {"source": "v1"}
    db = NS(reviews=[], versions={}, dependencies=lambda: heads,
            ledgers={doc.matter_id: NS(facts=[], issues=[])})
    initial = digest(binding(db, doc))
    assert status([], initial) == Status.READY
    assert status(["open"], initial) == Status.REVIEW
    assert status([], initial, initial) == Status.APPROVED
    heads["source"] = "v2"
    assert status([], digest(binding(db, doc)), initial) == Status.SUPERSEDED
    heads["source"] = "v1"
    db.reviews.append({"action": "reverse"})
    assert digest(binding(db, doc)) != initial


def test_calculation_stamp_ignores_own_publication_not_changed_inputs():
    from backend.core.approval import calculation_inputs

    mid = uuid4()
    docs = {role: NS(id=uuid4(), role=role, matter_id=mid, head_version_id=uuid4())
            for role in ("source_xlsx", "target_docx", "export_pdf")}
    db = NS(docs=docs, reviews=[])
    initial = calculation_inputs(db, mid)
    docs["target_docx"].head_version_id = uuid4()
    docs["export_pdf"].head_version_id = uuid4()
    assert calculation_inputs(db, mid) == initial
    docs["source_xlsx"].head_version_id = uuid4()
    changed = calculation_inputs(db, mid)
    assert changed != initial
    db.reviews.append({"reading": {"span": "crop"}, "action": "disputed"})
    assert calculation_inputs(db, mid) != changed


def test_published_schedule_tasks_and_agent_assumptions_survive_clean_projection():
    from backend.core.approval import assess

    doc = NS(id=uuid4(), head_version_id=uuid4(), matter_id=uuid4(), role="target_docx",
             execution_audit=NS(unfilled_brackets=[]))
    anchor = uuid4()
    clause = NS(anchor=NS(id=anchor), accepted_text="Amount 120",
                comments=[{"text": "Agent Assumption: permit the extension"}])
    item = NS(document=doc, clauses=[clause], spans=[])
    edit = dict(result_anchor=str(anchor), schedule_tasks=["Confirm purchaser addresses"])
    version = NS(id=doc.head_version_id, parent_version_id=None, metadata_json={"edits": [edit]})
    db = NS(docs={doc.id: doc}, ledgers={doc.matter_id: NS(facts=[], issues=[])}, reviews=[],
            current=lambda mid: [item], index={version.id: item}, versions={version.id: version})
    blockers = assess(db, doc)
    assert {b.reason for b in blockers} == {Reason.SCHEDULE, Reason.ASSUMPTION}
    assert all(b.evidence == str(anchor) for b in blockers)


def test_named_word_slots_without_source_execution_audit():
    from backend.core.approval import material_blank

    assert material_blank("Payment: [amount] on [Closing Date].")
    assert material_blank("Notice period [ten / thirty] days.")
    assert material_blank("Amount: [•]")
    assert not material_blank("Refer to [Section 5.2(a)], [Exhibit A] and [2].")


def test_recorded_helioform_findings_block_distribution():
    from pathlib import Path
    from backend.core.approval import findings
    from packages.contracts.api import MatterLedgerResponse

    path = Path(__file__).resolve().parents[2] / "outputs/Deal_Integrity_Report.json"
    recorded = MatterLedgerResponse.model_validate_json(path.read_bytes())
    blockers = list(findings(recorded, []))
    assert {Reason.CONFLICT, Reason.SCHEDULE, Reason.PRIOR} <= {b.reason for b in blockers}
    assert any("Foxglove" in b.message for b in blockers)


def test_typed_coverage_rechecks_calculation_after_unrelated_redraft():
    from backend.core.approval import calculation_inputs, drafting_blockers

    mid = uuid4()
    source = NS(id=uuid4(), role="source_docx", matter_id=mid, head_version_id=uuid4())
    doc = NS(id=uuid4(), matter_id=mid)
    db = NS(docs={source.id: source}, reviews=[], versions={})
    row = dict(anchor="base", fact="subscription_units", disposition="CALCULATED")
    coverage = [
        row,
        dict(row, disposition="OPEN_ITEM", cell={"header": "Cash"}),
        dict(row, disposition="EXPLICIT_ASSUMPTION", original="[term]"),
    ]
    meta = dict(coverage=coverage, calculation_inputs=calculation_inputs(db, mid),
                anchor_updates={"base": "published"})
    first = NS(id=uuid4(), parent_version_id=None, metadata_json=meta)
    db.versions[first.id] = first
    reasons = list(drafting_blockers(db, doc, first))
    assert [b.reason for b in reasons] == [Reason.SCHEDULE, Reason.ASSUMPTION]
    assert all(b.evidence == "published" for b in reasons)
    source.head_version_id = uuid4()
    second = NS(id=uuid4(), parent_version_id=first.id, metadata_json={})
    assert [b.reason for b in drafting_blockers(db, doc, second)] == [Reason.STALE]


def test_selection_requires_live_verified_span_not_just_closed_issue():
    from datetime import UTC, datetime
    from backend.core.approval import findings
    from backend.core.decisions import Decision, ChosenEvidence
    from packages.contracts.api import MatterLedgerResponse
    from packages.contracts.domain import EvidenceLink

    mid = uuid4()
    fact = DealFact(id=uuid4(), matter_id=mid, fact_key="notice", status="conflicting")
    issue = LedgerIssue(id=uuid4(), matter_id=mid, fact_id=fact.id, state="RESOLVED",
                        description="Notice days", severity="BLOCKING", issue_type="CROSS_DOCUMENT_CONFLICT")
    span = NS(id=uuid4(), version_id=uuid4(), text="120", verified_against_image=True,
              locator=NS(crop_blob_sha256="crop"))
    doc = NS(id=uuid4(), role="source_pdf", filename="scan.pdf")
    items = [NS(document=doc, spans=[span])]
    link = EvidenceLink(fact_id=fact.id, span_id=span.id, relationship="SUPPORTS",
                        metadata_json={"value": "120"})
    ledger = MatterLedgerResponse(matter_id=mid, facts=[fact], issues=[issue], evidence_links=[link])
    decision = Decision(
        decision_id=uuid4(), issue_id=issue.id, fact_id=fact.id, state="RESOLVED",
        selected_value="120", authority="evidence", reason="Check scan",
        evidence=[ChosenEvidence(span_id=span.id, version_id=span.version_id)],
        principal="lead", decided_at=datetime.now(UTC),
    )
    reviews = [{"decision": decision.model_dump(mode="json")}]
    assert not list(findings(ledger, reviews, items))
    span.verified_against_image = False
    assert list(findings(ledger, reviews, items))[0].reason == Reason.CONFLICT
    span.verified_against_image = True
    span.version_id = uuid4()
    assert list(findings(ledger, reviews, items))[0].evidence == str(issue.id)
