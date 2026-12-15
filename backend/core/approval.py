"""Release policy on an already projected, current matter snapshot."""
from dataclasses import dataclass
from enum import StrEnum
import re

from backend.core.decisions import latest_decisions


class Reason(StrEnum):
    BLANK = "material_blank"
    CONFLICT = "conflict"
    OCR = "unverified_reading"
    ASSUMPTION = "assumption"
    SCHEDULE = "incomplete_schedule"
    PRIOR = "prior_markup"
    STALE = "stale_calculation"
    BRANCH = "open_branch"
    ISSUE = "finding"


@dataclass(frozen=True)
class Blocker:
    reason: Reason
    evidence: str
    message: str


KINDS = {
    "CROSS_DOCUMENT_CONFLICT": Reason.CONFLICT,
    "PROTECTED_REVISION": Reason.PRIOR,
    "ROW_RECONCILIATION_MISMATCH": Reason.SCHEDULE,
    "FORMULA_ERROR": Reason.STALE,
    "SOURCE_MISSING": Reason.SCHEDULE,
}
PLACEHOLDER = re.compile(r"\[\s*(?:[•●_…]+|TBD|insert\b[^\]]*)?\s*\]|_{3,}|\bTBD\b", re.I)


def findings(ledger, reviews):
    decisions = latest_decisions(reviews, ledger)
    verified = set()
    for issue in ledger.issues:
        decision = decisions.get(issue.id)
        kind = KINDS.get(issue.issue_type, Reason.ISSUE)
        if issue.state == "RESOLVED" and decision:
            if decision.authority == "evidence" and decision.evidence:
                verified.add(issue.fact_id)
                continue
            if decision.authority == "assumption":
                kind = Reason.ASSUMPTION
            elif not issue.fact_id and kind not in (Reason.CONFLICT, Reason.STALE):
                continue
        yield Blocker(kind, str(issue.id), issue.description)

    for fact in ledger.facts:
        kind = {"missing": Reason.SCHEDULE, "assumption": Reason.ASSUMPTION,
                "conflicting": Reason.CONFLICT}.get(fact.status)
        if kind and fact.id not in verified:
            yield Blocker(kind, str(fact.id), fact.fact_key)


def readiness(ledger, reviews, items, target, versions, *, stale=False):
    result = list(findings(ledger, reviews))
    for item in items:
        for span in item.spans:
            if getattr(span.locator, "crop_blob_sha256", None) and not span.verified_against_image:
                result.append(Blocker(Reason.OCR, str(span.id), item.document.filename))

    for clause in target.clauses:
        if PLACEHOLDER.search(clause.accepted_text):
            result.append(Blocker(Reason.BLANK, str(clause.anchor.id), clause.accepted_text))
    for blank in target.document.execution_audit.unfilled_brackets:
        result.append(Blocker(Reason.BLANK, str(target.document.head_version_id), blank))

    closed = {r.get("branch_id") for r in reviews}
    for version in versions:
        if version.metadata_json.get("branch") and str(version.id) not in closed:
            result.append(Blocker(Reason.BRANCH, str(version.id), "Review the editor branch"))
    resolved = {r.get("resolves") for r in reviews}
    for event in reviews:
        if event.get("operation") and event["operation"] not in resolved:
            result.append(Blocker(Reason.CONFLICT, event["operation"], event["message"]))
    if stale:
        result.append(Blocker(Reason.STALE, str(target.document.id), "Recompute the schedule"))
    return result


class Status(StrEnum):
    REVIEW = "review"
    READY = "ready_for_approval"
    APPROVED = "approved"
    SUPERSEDED = "superseded"


def status(blockers, fingerprint, approved=None):
    if approved:
        return Status.APPROVED if not blockers and approved == fingerprint else Status.SUPERSEDED
    return Status.REVIEW if blockers else Status.READY


def digest(value):
    import json
    from hashlib import sha256

    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def binding(db, doc):
    return dict(
        policy="plain-word-v1",
        version=str(doc.head_version_id),
        heads=db.dependencies(),
        reviews=digest(db.reviews),
        decisions=[str(d.decision_id) for d in latest_decisions(
            db.reviews, db.ledgers[doc.matter_id]
        ).values()],
        branches=sorted(str(v.id) for v in db.versions.values() if v.metadata_json.get("branch")),
    )
