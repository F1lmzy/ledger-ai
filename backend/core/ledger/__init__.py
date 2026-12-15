"""Matter-scoped, deterministic projections over immutable ingestion results."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID, uuid5

from packages.contracts.api import ClauseReviewItem, MatterLedgerResponse
from packages.contracts.domain import (
    DealFact,
    DocumentRecord,
    EvidenceLink,
    ExecutionAudit,
    LedgerIssue,
    SourceSpan,
)
from packages.contracts.enums import FactStatus, IssueType, IssueSeverity, SpanKind

from .extract import consent_rows, schedule_rows
from .families import group_families
from .rows import Position, reconcile_rows


@dataclass(frozen=True)
class Claim:
    key: str
    value: str
    span_id: UUID
    inputs: tuple[UUID, ...] = ()
    quote: str = ""


@dataclass
class IndexedDocument:
    document: DocumentRecord
    spans: list[SourceSpan] = field(default_factory=list)
    clauses: list[ClauseReviewItem] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    fields: dict = field(default_factory=dict)
    exhibits: dict[str, ExecutionAudit] = field(default_factory=dict)
    schedule: list[Position] = field(default_factory=list)
    records: list[Position] = field(default_factory=list)
    inventory: dict = field(default_factory=dict)


INJECTION = re.compile(
    r"(?:ignore|disregard|override|forget|bypass)\b.{0,60}\b(?:instructions?|rules?|prompts?|polic(?:y|ies)|safeguards?)|(?:system|assistant|developer)\s*:|(?:call|invoke|execute|use)\b.{0,40}\b(?:tool|propose_\w+|flag_open_item|log_conflict)|<\|im_start\|>",
    re.IGNORECASE | re.DOTALL,
)
NONBINDING_PROPOSAL = re.compile(
    r"\b(?:term\s+sheet|letter\s+of\s+intent|memorandum\s+of\s+understanding|summary\s+of\s+(?:principal\s+|proposed\s+)?terms|non-?binding)\b",
    re.IGNORECASE,
)


def is_nonbinding_proposal(item) -> bool:
    """Unsigned term sheets / LOIs remain usable drafting specs while logging execution status."""
    doc = item.document
    if doc.execution_audit.is_blank_form_exhibit or item.exhibits:
        return False
    if doc.execution_audit.status != "unexecuted":
        return False
    sample = doc.filename + "\n" + "\n".join(s.text for s in item.spans[:4])
    return bool(NONBINDING_PROPOSAL.search(sample))


def execution_defects(audit):
    if audit.status not in ("fully_executed", "not_applicable"):
        yield audit.status.value
    if audit.has_company_signature is False:
        yield "missing company signature"
    if audit.has_counterparty_signature is False:
        yield "missing counterparty signature"
    if audit.is_blank_form_exhibit:
        yield "blank form exhibit"
    yield from audit.unfilled_brackets


def extract_claims(span):
    text = " ".join(span.text.split())
    for match in re.finditer(r"\b(\d+)\)?[ -]days?\b", text, re.IGNORECASE):
        context = text[max(0, match.start() - 55) : match.end() + 55]
        if re.search(
            r"\b(?:additional closings?|closing window|(?:initial|investor.s) closing)\b",
            context,
            re.IGNORECASE,
        ):
            yield Claim("additional_closing_days", match[1], span.id, quote=match[0])
    for k, v in re.findall(r"(?m)^([\w ]{2,60}):[ \t]*([^\n]+)", span.text):
        if k.strip().lower() in {"address", "date", "title", "name"}:
            continue
        if "[" not in v and re.fullmatch(r"[$€£]?[\d,.]+(?:[ %\w-]{0,20})", v.strip()):
            yield Claim("_".join(k.lower().split()), " ".join(v.split()), span.id)


def issue(ledger, kind, message, *, fact_id=None, anchor_id=None, identity=""):
    key = f"{kind}:{message}:{fact_id}:{anchor_id}" + identity
    item = LedgerIssue(
        id=uuid5(ledger.matter_id, key),
        matter_id=ledger.matter_id,
        issue_type=kind,
        severity="WARNING" if kind == IssueType.OPEN_ITEM else "BLOCKING",
        description=message,
        fact_id=fact_id,
        anchor_id=anchor_id,
    )
    if not any(old.id == item.id for old in ledger.issues):
        ledger.issues.append(item)
    return item


def add_fact(ledger, key, observations, kind=IssueType.CROSS_DOCUMENT_CONFLICT):
    values = list(dict.fromkeys(c.value for c in observations))
    conflict = len(values) > 1 or kind == IssueType.ROW_RECONCILIATION_MISMATCH
    status = (
        FactStatus.CALCULATED
        if any(c.inputs for c in observations)
        else FactStatus.VERIFIED
    )
    fact = DealFact(
        id=uuid5(ledger.matter_id, key),
        matter_id=ledger.matter_id,
        fact_key=key,
        normalized_value=None if conflict else values[0],
        metadata_json={"values": values},
        status=FactStatus.CONFLICTING if conflict else status,
    )
    ledger.facts.append(fact)
    links = {}
    for c in observations:
        rel = "SUPPORTS" if c.value == values[0] else "CONTRADICTS"
        links[c.span_id, rel] = {"value": c.value, "quote": c.quote}
        for source in c.inputs:
            links[source, "DEPENDS_ON"] = {}
    for (sid, relation), metadata in links.items():
        ledger.evidence_links.append(
            EvidenceLink(
                fact_id=fact.id,
                span_id=sid,
                relationship=relation,
                metadata_json=metadata,
            )
        )
    if conflict:
        detail = (
            " vs ".join(values) if len(values) > 1 else values[0] + " vs missing row"
        )
        issue(ledger, kind, f"{key}: {detail}", fact_id=fact.id)


def audit_document(ledger, item):
    doc = item.document
    blocked = False
    for page in item.inventory.get("pages", []):
        if page.get("ocr_error") == "UnreadableTable":
            issue(ledger, IssueType.OPEN_ITEM,
                  f"{doc.filename} p.{page['page']}: unreadable OCR table. Verify rows manually.")
        if page.get("fallback") == "unavailable":
            issue(ledger, IssueType.SOURCE_MISSING, f"{doc.filename} p.{page['page']}: OCR unavailable ({page['ocr_error']}); obtain a legible copy or verify manually.")
    for label, audit in [(doc.filename, doc.execution_audit), *item.exhibits.items()]:
        defects = list(execution_defects(audit))
        if defects:
            finding = issue(
                ledger,
                IssueType.EXECUTION_DEFECT,
                f"{doc.filename}{' · ' + label if label != doc.filename else ''}: " + ", ".join(defects),
            )
            if audit.is_blank_form_exhibit or label != doc.filename or is_nonbinding_proposal(item):
                finding.severity = IssueSeverity.WARNING
            # Only exclude documents/exhibits that are actually unexecuted, partially executed,
            # or blank forms; a fully executed agreement with a stray bracket stays active.
            if audit.status not in ("fully_executed", "not_applicable") or audit.is_blank_form_exhibit:
                blocked = True
    if INJECTION.search(" ".join(s.text for s in item.spans)):
        issue(
            ledger,
            IssueType.PROMPT_INJECTION_BLOCKED,
            f"Untrusted instructions quarantined: {doc.id}",
        )
        return True
    if blocked and is_nonbinding_proposal(item):
        return False
    return blocked


def build_ledger(matter_id, documents, expected_sources=()):
    documents = list(documents)
    ledger = MatterLedgerResponse(matter_id=matter_id)
    claims = defaultdict(list)
    schedule, records = [], []
    auto_schedule, auto_records = [], []
    ids = set()
    for item in documents:
        doc = item.document
        if doc.matter_id != matter_id or any(
            s.version_id != doc.head_version_id for s in item.spans
        ):
            raise ValueError("Foreign document or span")
        if item.document.role == "target_docx":
            for clause in item.clauses:
                if clause.has_prior_revisions:
                    description = "Prior counsel revision: " + clause.accepted_text[:130]
                    issue(ledger, IssueType.PROTECTED_REVISION, description, anchor_id=clause.anchor.id)
        excluded = audit_document(ledger, item)
        if excluded and (doc.execution_audit.status != "fully_executed" or INJECTION.search(" ".join(s.text for s in item.spans))):
            continue
        if not item.schedule and doc.role == "source_xlsx":
            auto_schedule.extend(schedule_rows(item.spans))
        if not item.records and re.search(
            r"consent|board minutes", doc.filename, re.IGNORECASE
        ):
            auto_records.extend(consent_rows(item.spans))
        local = {s.id for s in item.spans}
        if ids & local or len(local) != len(item.spans):
            raise ValueError("Duplicate evidence identity")
        ids.update(local)
        schedule.extend(item.schedule)
        records.extend(item.records)
        from .financing import extract
        if doc.role.startswith("source_"):
            for c in extract(item):
                if not excluded or c.key.startswith("grant:"):
                    claims[c.key].append(c)
        if excluded:
            continue
        for c in item.claims:
            claims[c.key].append(c)
        for span in item.spans:
            if span.kind not in (SpanKind.DOCX_COMMENT, SpanKind.DOCX_REVISION):
                for c in extract_claims(span):
                    claims[c.key].append(c)
    for key, items in claims.items():
        if any(not {c.span_id, *c.inputs} <= ids for c in items):
            raise ValueError("Unknown evidence")
        add_fact(ledger, key, items)
    covered = {p.security_type for p in auto_records + records}
    schedule.extend(p for p in auto_schedule if p.security_type in covered)
    records.extend(auto_records)
    for i, pair in enumerate(reconcile_rows(schedule, records)):
        positions = [p for p in pair if p is not None]
        if any(p.span_id not in ids for p in positions):
            raise ValueError("Unknown row evidence")
        p = positions[0]
        grant = claims.get("grant:" + p.holder_name, []) if p.security_type == "options" else []
        add_fact(
            ledger,
            f"position:{p.holder_name}:{p.security_type}:{i}",
            [Claim("", str(row.amount), row.span_id) for row in positions] + grant,
            IssueType.ROW_RECONCILIATION_MISMATCH,
        )
    for name in sorted(
        set(expected_sources) - {x.document.filename for x in documents}
    ):
        issue(ledger, IssueType.SOURCE_MISSING, name)
    ledger.family_deltas = list(
        group_families(
            matter_id,
            [
                x
                for x in documents
                if not INJECTION.search(" ".join(s.text for s in x.spans))
            ],
        )
    )
    variants = defaultdict(list)
    for item in documents:
        if not item.document.role.startswith("source_"):
            continue
        text = " ".join(s.text for s in item.spans)
        if re.search(r"vesting of the Unvested Shares shall accelerate", " ".join(text.split()), re.I):
            label = "Good Reason resignation also covered" if "Good Reason" in text else "termination only"
            variants[label].append(item.document.filename)
    if len(variants) > 1:
        detail = "; ".join(f"{k}: {', '.join(v)}" for k,v in variants.items())
        issue(ledger, IssueType.CROSS_DOCUMENT_CONFLICT,
              "Vesting acceleration differs after a change of control. Schedule exceptions to §2.2(d) and check approvals. " + detail)
    versions = {s.id:str(s.version_id) for item in documents for s in item.spans}
    for link in ledger.evidence_links:
        if link.span_id in versions:
            link.metadata_json["version_id"] = versions[link.span_id]
    return ledger
