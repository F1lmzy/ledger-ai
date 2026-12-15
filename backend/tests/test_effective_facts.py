"""Tests for non-mutating effective fact view, withdrawal, duplicates and absent values."""

from datetime import UTC, datetime
from uuid import uuid4

from backend.core.decisions import ChosenEvidence, Decision
from backend.core.effective import derive_effective_facts
from backend.core.evidence import make_span
from backend.core.ledger import Claim, IndexedDocument, build_ledger
from backend.tests.test_product import matter
from packages.contracts.domain import DocumentRecord, PdfSpanLocator
from packages.contracts.enums import FactStatus, IssueState


def _doc(mid, name, text, key, val, quote):
    vid = uuid4()
    doc = DocumentRecord(
        id=uuid4(), matter_id=mid, filename=name, role="source_pdf",
        original_blob_sha256="0" * 64, head_version_id=vid, created_at=datetime.now(UTC),
    )
    span = make_span(vid, "pdf_native_text", text, PdfSpanLocator(page=1), "native")
    return IndexedDocument(doc, spans=[span], claims=[Claim(key, val, span.id, quote=quote)])


def _decision(iid, fid, *, authority="evidence", value="120", ev=()):
    return Decision(
        decision_id=uuid4(), issue_id=iid, fact_id=fid, fact_key="closing_days",
        state=IssueState.RESOLVED, authority=authority, selected_value=value,
        evidence=list(ev), reason="Counsel choice", principal=str(uuid4()),
        decided_at=datetime.now(UTC),
    )


def test_effective_fact_non_mutating_duplicates_withdrawal_and_absent_value():
    mid = uuid4()
    a = _doc(mid, "DraftMemo.pdf", "Close in 90 days.", "closing_days", "90", "90 days")
    b1 = _doc(mid, "TermSheet.pdf", "Within 120 days of lead.", "closing_days", "120", "120 days of lead")
    b2 = _doc(mid, "Email.pdf", "Confirmed 120 days window.", "closing_days", "120", "120 days window")
    ledger = build_ledger(mid, [a, b1, b2])
    raw_fact = ledger.facts[0]
    iid = ledger.issues[0].id
    assert raw_fact.status == FactStatus.CONFLICTING and raw_fact.normalized_value is None

    # 1. Select b1 specifically (duplicate value 120 exists in b2).
    chosen = ChosenEvidence(
        span_id=b1.spans[0].id, version_id=b1.document.head_version_id,
        quote="120 days of lead", value="120",
    )
    dec = _decision(iid, raw_fact.id, ev=[chosen])
    ef = derive_effective_facts(ledger, [a, b1, b2], [dec])["closing_days"]
    assert raw_fact.status == FactStatus.CONFLICTING and raw_fact.normalized_value is None
    assert ef.effective_status == "selected_evidence" and ef.effective_value == "120"
    assert len(ef.alternatives) == 3  # All alternatives (including duplicate 120) stay visible.
    assert len(ef.supporting_evidence) == 1
    assert ef.supporting_evidence[0].quote == "120 days of lead"
    assert ef.supporting_evidence[0].version_id == b1.document.head_version_id

    # 2. Source withdrawal: b1 removed while duplicate b2 still exists -> fail closed, no silent swap.
    withdrawn = derive_effective_facts(ledger, [a, b2], [dec])["closing_days"]
    assert withdrawn.effective_status == "invalid_decision" and withdrawn.effective_value is None
    assert withdrawn.blocked_reason == "source_withdrawn"

    # 3. Decision whose selected value is absent from active observations -> invalid_decision.
    absent_dec = _decision(iid, raw_fact.id, value="180", ev=[chosen.model_copy(update={"value": "180"})])
    absent = derive_effective_facts(ledger, [a, b1, b2], [absent_dec])["closing_days"]
    assert absent.effective_status == "invalid_decision" and absent.blocked_reason == "selected_value_absent"

    # 4. Closed ticket without authority stays blocked.
    closed = derive_effective_facts(ledger, [a, b1, b2], [_decision(iid, raw_fact.id, authority="none", value=None)])["closing_days"]
    assert closed.effective_value is None and closed.blocked_reason == "closed_without_authority"


def test_plan_get_uses_selected_evidence_with_quote_and_version(matter):
    from uuid import UUID
    from backend.core.agent.plan import Plan
    from backend.tests.test_app_integration import _make_pdf
    from backend.tests.test_product import arrange
    from evals.benchmark import register

    db, client, base, root = matter
    agent, target, span_a = arrange(
        matter,
        "Additional closings: [___ days] after Initial Closing.",
        "Additional closings within 90 days of the Initial Closing.",
    )
    second = root / "TermSheet.pdf"
    second.write_bytes(_make_pdf(["Additional closings within 120 days of the Lead Investor's closing."]))
    src_b = register(client, base, second)
    span_b = db.index[UUID(src_b["head_version_id"])].spans[0]
    conflict = next(i for i in client.get(base + "/ledger").json()["issues"] if i["issue_type"] == "CROSS_DOCUMENT_CONFLICT")
    client.post(f"/api/issues/{conflict['id']}/resolve", json={
        "resolution_note": "Use Term Sheet", "evidence_span_ids": [str(span_b.id)],
    }).raise_for_status()
    agent.ledger = db.ledgers[target.document.matter_id]
    agent.research.items = db.current(target.document.matter_id)
    agent.research.spans[span_b.id] = span_b
    agent.research.sources[span_b.id] = db.docs[UUID(src_b["id"])]
    val, refs = Plan(agent, target).get("additional_closing_days")
    assert val == "120" and len(refs) == 1
    assert refs[0].span_id == span_b.id and "120" in refs[0].verbatim_quote
    assert span_a.id in agent.blocked_evidence() and span_b.id not in agent.blocked_evidence()
