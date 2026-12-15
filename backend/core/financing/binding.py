"""Rebuild numeric terms from current 5A selections; never reuse stale worksheet values."""

import re
from decimal import Decimal

from backend.core.effective import derive_effective_facts
from backend.core.evidence import align_quote

from .models import EvidenceRef, PricingScalar


def _ref(doc, span, quote, value):
    loc = span.locator
    if loc.kind == "xlsx":
        where = f"{loc.sheet}!{loc.cell_ref}"
    elif loc.kind == "pdf":
        where = f"p.{loc.page}"
    else:
        where = "¶" + loc.para_id
    return EvidenceRef(
        span_id=span.id, document_id=doc.id, version_id=span.version_id,
        filename=doc.filename, locator=where, formula=getattr(loc, "formula", None),
        quote=quote, value=value,
    )


class CurrentSources:
    def __init__(self, ledger, docs, decisions=()):
        self.matter_id = ledger.matter_id
        self.docs = [d for d in docs if d.document.matter_id == ledger.matter_id]
        self.effective = derive_effective_facts(ledger, self.docs, decisions, enforce_verified=True)
        self.sources = {
            s.id: (d.document, s) for d in self.docs if d.document.role.startswith("source_")
            for s in d.spans if s.version_id == d.document.head_version_id
        }

    def references(self, fact):
        selected = [o for o in fact.supporting_evidence if not o.is_target and o.eligible]
        if not selected:
            return []
        refs = []
        for option in selected:
            if option.span_id not in self.sources:
                return []
            doc, span = self.sources[option.span_id]
            offsets = align_quote(span.text, option.quote)
            if not offsets or option.value != fact.effective_value:
                return []
            refs.append(_ref(doc, span, span.text[slice(*offsets)], option.value))

        for sid in fact.dependency_span_ids:
            if sid not in self.sources:
                return []
            doc, span = self.sources[sid]
            if getattr(span.locator, "crop_blob_sha256", None) and not span.verified_against_image:
                return []
            refs.append(_ref(doc, span, span.text, span.text))
        return refs

    def bind(self, scalar: PricingScalar):
        scalar.evidence = []
        scalar.value = scalar.decision_id = scalar.unresolved_reason = None
        scalar.authority = "none"
        scalar.state = "missing"
        fact = self.effective.get(scalar.key)
        if not fact:
            return
        scalar.state = fact.effective_status
        scalar.decision_id = fact.decision_id
        scalar.unresolved_reason = fact.blocked_reason
        scalar.authority = fact.authority
        if fact.effective_value is None:
            return
        raw = fact.effective_value.strip()
        if scalar.unit == "percent":
            raw = raw.removesuffix("%")
        if not re.fullmatch(r"-?\d{1,30}(?:\.\d{1,18})?", raw):
            scalar.state = "invalid_decision"
            scalar.unresolved_reason = f"Check numeric units for {scalar.key}."
            return
        if fact.effective_status != "explicit_assumption":
            scalar.evidence = self.references(fact)
            if not scalar.evidence:
                scalar.state = "missing"
                scalar.unresolved_reason = f"Restore verified source evidence for {scalar.key}."
                return
            scalar.authority = "evidence"
        scalar.value = Decimal(raw)
