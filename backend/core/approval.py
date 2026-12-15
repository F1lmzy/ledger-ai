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
    document: str | None = None


KINDS = {
    "CROSS_DOCUMENT_CONFLICT": Reason.CONFLICT,
    "PROTECTED_REVISION": Reason.PRIOR,
    "ROW_RECONCILIATION_MISMATCH": Reason.SCHEDULE,
    "FORMULA_ERROR": Reason.STALE,
    "SOURCE_MISSING": Reason.SCHEDULE,
}
PLACEHOLDER = re.compile(r"_{3,}|\b(?:TBD|TBC)\b|\[\s*\]", re.I)
REFERENCE = re.compile(r"\[(?:\d+|(?:Section|Article|Exhibit|Schedule) [0-9.()a-z]+)\]", re.I)


def material_blank(text):
    # Target templates deliberately bypass source execution audits at ingestion.
    # Inventory unresolved choices too, but permit citations like [Section 5] and [1].
    if PLACEHOLDER.search(text):
        return True
    for slot in re.findall(r"\[[^\[\]]*\]", text):
        if not REFERENCE.fullmatch(slot):
            return True
    return False


def findings(ledger, reviews, items=()):
    from backend.core.effective import derive_effective_facts

    decisions = latest_decisions(reviews, ledger)
    selected = set()
    if any(d.authority == "evidence" for d in decisions.values()):
        effective = derive_effective_facts(ledger, items, decisions, enforce_verified=True)
        selected = {f.decision_id for f in effective.values() if f.effective_status == "selected_evidence"}
    verified = set()
    for issue in ledger.issues:
        decision = decisions.get(issue.id)
        kind = KINDS.get(issue.issue_type, Reason.ISSUE)
        if issue.state == "RESOLVED" and decision:
            if decision.decision_id in selected:
                verified.add(issue.fact_id)
                continue
            if decision.authority == "assumption":
                kind = Reason.ASSUMPTION
            elif not issue.fact_id and kind in (Reason.ISSUE, Reason.PRIOR):
                continue
        yield Blocker(kind, str(issue.id), issue.description)

    for fact in ledger.facts:
        kind = {"missing": Reason.SCHEDULE, "assumption": Reason.ASSUMPTION,
                "conflicting": Reason.CONFLICT}.get(fact.status)
        if kind and fact.id not in verified:
            yield Blocker(kind, str(fact.id), fact.fact_key)


def readiness(ledger, reviews, items, target, versions, *, stale=False):
    result = list(findings(ledger, reviews, items))
    for item in items:
        for span in item.spans:
            image = getattr(span.locator, "crop_blob_sha256", None)
            ocr = getattr(span, "kind", None) in ("pdf_ocr_text", "pdf_ocr_table")
            if (image or ocr) and not (image and span.verified_against_image):
                result.append(Blocker(Reason.OCR, str(span.id), item.document.filename))

    for clause in target.clauses:
        for comment in clause.comments:
            if comment.get("text", "").startswith("Agent Assumption:"):
                result.append(Blocker(Reason.ASSUMPTION, str(clause.anchor.id), comment["text"]))
        if material_blank(clause.accepted_text):
            result.append(Blocker(Reason.BLANK, str(clause.anchor.id), clause.accepted_text))
    for blank in target.document.execution_audit.unfilled_brackets:
        # Non-material cross-references can be cleared through the execution finding.
        if not re.fullmatch(r"\[Section [0-9.()a-z]+\]", blank, re.I):
            anchor = next((c.anchor.id for c in target.clauses if blank in c.accepted_text),
                          target.document.head_version_id)
            result.append(Blocker(Reason.BLANK, str(anchor), blank))

    closed = {r.get("branch_id") for r in reviews}
    for version in versions:
        if version.metadata_json.get("branch") and str(version.id) not in closed:
            result.append(Blocker(Reason.BRANCH, str(version.id), "Review the editor branch",
                                  str(version.document_id)))
    resolved = {r.get("resolves") for r in reviews}
    for event in reviews:
        if event.get("operation") and event["operation"] not in resolved:
            result.append(Blocker(Reason.CONFLICT, event["operation"], event["message"],
                                  event["document_id"]))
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
        policy="plain-word-v1", disposition="accept_all_inline_revisions",
        version=str(doc.head_version_id),
        heads=db.dependencies(),
        reviews=digest(db.reviews),
        decisions=[str(d.decision_id) for d in latest_decisions(
            db.reviews, db.ledgers[doc.matter_id]
        ).values()],
        branches=sorted(str(v.id) for v in db.versions.values() if v.metadata_json.get("branch")),
    )


def calculation_inputs(db, mid):
    sources = {
        str(d.id): str(d.head_version_id)
        for d in db.docs.values()
        if d.matter_id == mid and not d.role.startswith("export_") and d.role != "target_docx"
    }
    events = [r for r in db.reviews if "reading" in r or "decision" in r or "issue" in r]
    return digest([sources, events])


def drafting_blockers(db, doc, version):
    """Read typed coverage even when the visible text no longer contains a slot."""
    inputs = calculation_inputs(db, doc.matter_id)
    checked = set()
    current = version
    while current:
        meta = current.metadata_json
        for row in meta.get("coverage", ()):
            disposition = row["disposition"]
            fact = row["fact"]
            anchor = meta.get("anchor_updates", {}).get(row["anchor"], row["anchor"])
            if disposition == "CALCULATED" and fact not in checked:
                checked.add(fact)
                if meta.get("calculation_inputs") != inputs:
                    yield Blocker(Reason.STALE, str(doc.id), f"Recompute {fact}")
            if current.id != version.id:
                continue
            if disposition == "EXPLICIT_ASSUMPTION":
                yield Blocker(Reason.ASSUMPTION, anchor, row["original"])
            if disposition == "OPEN_ITEM" and row.get("cell"):
                yield Blocker(Reason.SCHEDULE, anchor, f"Complete the schedule: {fact}")
        current = db.versions.get(current.parent_version_id)


def assess(db, doc):
    from backend.core.financing.preview import matter_preview

    mid = doc.matter_id
    ledger = db.ledgers[mid]
    version = db.versions[doc.head_version_id]
    stamp = version.metadata_json.get("schedule_inputs")
    stale = stamp is not None and stamp != calculation_inputs(db, mid)
    target = db.index[version.id]
    items = [i for i in db.current(mid) if not i.document.role.startswith("export_")]
    blockers = readiness(ledger, db.reviews, items, target, db.versions.values(), stale=stale)
    blockers.extend(drafting_blockers(db, doc, version))
    for edit in version.metadata_json.get("edits", ()):
        for task in edit.get("schedule_tasks", ()):
            blockers.append(Blocker(Reason.SCHEDULE, edit["result_anchor"], task))
    if not stamp and any(f.fact_key.startswith(("lead_cash", "safe:", "cash:", "convertible:", "note:"))
                         for f in ledger.facts):
        preview = matter_preview(db, mid)
        if preview.bracketed:
            blockers.append(Blocker(Reason.SCHEDULE, str(doc.id), ", ".join(preview.bracketed)))
        for term in preview.assumptions:
            blockers.append(Blocker(Reason.ASSUMPTION, str(doc.id), term))
    return blockers
