"""Matter-scoped source index and fail-closed citation verification."""

from difflib import SequenceMatcher
from hashlib import sha256
from uuid import UUID, uuid5

from packages.contracts import (
    CitationRef,
    DocumentRecord,
    EvidenceSearchHit,
    ExtractionMode,
    GateDecision,
    GateErrorCode,
    PdfSpanLocator,
    ProposeClauseRedlineInput,
    SearchEvidenceInput,
    SearchEvidenceOutput,
    SourceSpan,
    SpanKind,
    SpanLocator,
    XlsxSpanLocator,
)


def make_span(
    version_id: UUID,
    kind: SpanKind,
    text: str,
    locator: SpanLocator,
    mode: ExtractionMode,
    confidence=None,
) -> SourceSpan:
    digest = sha256(text.encode()).hexdigest()
    key = f"{kind}:{locator.model_dump_json()}:{digest}"
    return SourceSpan(
        id=uuid5(version_id, key),
        version_id=version_id,
        kind=kind,
        text=text,
        text_hash=digest,
        locator=locator,
        extraction_mode=mode,
        confidence=confidence,
    )


def _compact(text):
    return "".join(text.split())


def _boundary(text, i):
    if i == 0 or i == len(text):
        return True
    a, b = text[i - 1 : i + 1]
    if a.isalnum() and b.isalnum():
        return a.isdigit() != b.isdigit()
    return True


def align_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Return half-open original offsets. Do not take substrings of words or amounts."""
    needle = _compact(quote)
    if not needle:
        return None
    source = _compact(text)
    positions = [i for i, c in enumerate(text) if not c.isspace()]
    start = source.find(needle)
    while start >= 0:
        lo, hi = positions[start], positions[start + len(needle) - 1] + 1
        partial_number = (
            text[lo].isdigit()
            and lo >= 2
            and text[lo - 1] in ",."
            and text[lo - 2].isdigit()
            or text[hi - 1].isdigit()
            and hi + 1 < len(text)
            and text[hi] in ",."
            and text[hi + 1].isdigit()
        )
        if _boundary(text, lo) and _boundary(text, hi) and not partial_number:
            return lo, hi
        start = source.find(needle, start + 1)
    return None


def _reject(message, span=None, quote=""):
    snippet = None
    if span:
        source = span.text
        match = SequenceMatcher(None, source, quote[:512]).find_longest_match()
        start = max(0, match.a - match.b - 40)
        snippet = source[start : start + 240]
    return GateDecision(
        allowed=False,
        error_code=GateErrorCode.QUOTE_MISMATCH,
        message=message,
        closest_snippet=snippet,
    )


def _location(span, lo, hi):
    loc = span.locator
    if isinstance(loc, PdfSpanLocator):
        # Native extraction stores one box per non-whitespace code point.
        boxes = loc.bboxes
        if len(boxes) == len(span.text):
            boxes = boxes[lo:hi]
        elif len(boxes) == len(_compact(span.text)):
            boxes = boxes[len(_compact(span.text[:lo])) : len(_compact(span.text[:hi]))]
        page = boxes[0].page if boxes else loc.page
        if loc._page_runs:
            offset = len(_compact(span.text[:lo]))
            for number, count in loc._page_runs:
                if offset < count:
                    page = number
                    break
                offset -= count
        base = loc.char_start or 0
        loc = loc.model_copy(
            update={
                "bboxes": boxes,
                "page": page,
                "char_start": base + lo,
                "char_end": base + hi,
            }
        )
    return {
        "span_id": str(span.id),
        "start": lo,
        "end": hi,
        "locator": loc.model_dump(mode="json"),
        "url": f"/api/sources/{span.version_id}/spans/{span.id}",
    }


def _formula_matches(ref, loc):
    if not isinstance(loc, XlsxSpanLocator) or not loc.formula or not ref:
        return False
    sheet, sep, cell = ref.rpartition("!")
    if sep and sheet.strip("'").replace("''", "'") != loc.sheet:
        return False
    return cell.replace("$", "").upper() == loc.cell_ref.upper()


class CitationGate:
    def verify_citation(self, citation: CitationRef, span: SourceSpan) -> GateDecision:
        if (
            citation.span_id != span.id
            or sha256(span.text.encode()).hexdigest() != span.text_hash
        ):
            return _reject("Source span identity or digest mismatch")
        quote = citation.verbatim_quote
        offsets = align_quote(span.text, quote)
        if offsets is None:
            return _reject("Quote not found in cited span", span, quote)
        if citation.citation_kind == "CALCULATED_LINEAGE":
            if not _formula_matches(citation.formula_cell_ref, span.locator):
                return _reject("Expected the cited formula cell", span, quote)
            if _compact(quote) != _compact(span.locator.cached_value or ""):
                return _reject("Quote must equal the cached result", span, quote)
        return GateDecision(
            allowed=True, message="Verified", details=_location(span, *offsets)
        )

    def verify_redline_citations(
        self, proposal: ProposeClauseRedlineInput, spans_by_id: dict[UUID, SourceSpan]
    ) -> GateDecision:
        if not proposal.citations and not proposal.is_assumption:
            return GateDecision(
                allowed=False,
                error_code=GateErrorCode.MISSING_CITATION,
                message="Factual edits require evidence",
            )
        verified = []
        for ref in proposal.citations:
            if ref.span_id not in spans_by_id:
                return _reject("Unknown source span")
            decision = self.verify_citation(ref, spans_by_id[ref.span_id])
            if not decision.allowed:
                return decision
            verified.append(decision.details)
        from .claims import supports
        pairs = [(r.verbatim_quote, spans_by_id[r.span_id].text) for r in proposal.citations]
        context = proposal.prefix_ctx + proposal.expected_substring + proposal.suffix_ctx
        if not proposal.is_assumption and not supports(
            proposal.replacement_text, pairs, context, proposal.prefix_ctx, proposal.suffix_ctx
        ):
            return _reject("Quotation does not establish this value in the proposed legal context")
        return GateDecision(
            allowed=True,
            message="Citation checks passed",
            details={"citations": verified},
        )


class EvidenceIndex:
    """Build one index per authorized matter; do not search across tenants."""

    def __init__(self, matter_id: UUID):
        self.matter_id = matter_id
        self._items = {}

    def add(self, document: DocumentRecord, spans: list[SourceSpan]):
        if document.matter_id != self.matter_id:
            raise ValueError("Wrong matter")
        for span in spans:
            self._items[span.id] = (document, span)

    def get_span(self, span_id: UUID) -> SourceSpan:
        return self._items[span_id][1]

    def search_evidence(self, request: SearchEvidenceInput) -> SearchEvidenceOutput:
        hits = []
        query = _compact(request.query.casefold())
        if not query:
            return SearchEvidenceOutput()
        for document, span in self._items.values():
            if not _matches(request.filters, document, span):
                continue
            count = _compact(span.text.casefold()).count(query)
            if count:
                hits.append(
                    EvidenceSearchHit(
                        document_id=document.id,
                        filename=document.filename,
                        span=span,
                        score=count,
                    )
                )
        hits.sort(key=lambda h: -h.score)
        return SearchEvidenceOutput(hits=hits[: request.limit])


def _matches(filters, document, span):
    if not filters:
        return True
    for options, value in [
        (filters.document_ids, document.id),
        (filters.roles, document.role),
        (filters.kinds, span.kind),
    ]:
        if options is not None and value not in options:
            return False
    if filters.family_id and filters.family_id != document.family_id:
        return False
    if filters.page:
        loc = span.locator
        return isinstance(loc, PdfSpanLocator) and (
            loc.page == filters.page or any(b.page == filters.page for b in loc.bboxes)
        )
    return True
