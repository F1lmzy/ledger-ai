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
    clause = NS(anchor=NS(id=uuid4()), accepted_text="Amount ___")
    image = NS(id=uuid4(), locator=NS(crop_blob_sha256="abc"), verified_against_image=False)
    item = NS(document=doc, clauses=[clause], spans=[image])
    branch = NS(id=uuid4(), metadata_json={"branch": "editor"})
    reasons = readiness(ledger, [], [item], item, [branch], stale=True)
    assert {r.reason for r in reasons} == set(Reason) - {Reason.ISSUE}
    assert any(r.evidence == str(image.id) for r in reasons)

    image.verified_against_image = True
    clause.accepted_text = "Refer to [Section 5]"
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
