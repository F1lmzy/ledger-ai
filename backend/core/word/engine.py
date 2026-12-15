from itertools import count
from uuid import UUID

from packages.contracts.domain import CascadeWarning, ClauseAnchor
from packages.contracts.enums import GateErrorCode as Code
from packages.contracts.tools import (
    FlagOpenItemInput,
    GateDecision,
    ProposeClauseRedlineInput,
)

from .anchors import anchors, cascade, view
from .oracle import verify_roundtrip
from .package import DOC, SPECIAL, W, comment_parts, next_id, pack, parse, unpack
from .splice import add_comment, splice


def deny(code, message):
    return GateDecision(allowed=False, error_code=code, message=message)


def locate(text, proposal):
    old = proposal.expected_substring
    prefix = getattr(proposal, "prefix_ctx", "")
    suffix = getattr(proposal, "suffix_ctx", "")
    pos = text.find(old)
    while pos != -1:
        if text.endswith(prefix, 0, pos) and text.startswith(suffix, pos + len(old)):
            yield pos
        pos = text.find(old, pos + 1)


def annotation(proposal, comment_text):
    if isinstance(proposal, FlagOpenItemInput):
        return f"Agent Open Item: {proposal.missing_fact_key}: {proposal.explanation} Request: {proposal.requested_doc}"
    if comment_text:
        label = (
            "Agent Assumption: "
            if proposal.is_assumption and not comment_text.startswith("Agent Assumption:")
            else ""
        )
        return label + comment_text
    label = "Agent Assumption: " if proposal.is_assumption else ""
    lines = [label + proposal.reason]
    for citation in proposal.citations:
        loc = f" ({citation.formula_cell_ref})" if citation.formula_cell_ref else ""
        lines.append(f"Source{loc}: “{citation.verbatim_quote}”")
    return "\n".join(lines)


SAFE_RUN_CHILDREN = {W + "t", W + "rPr", W + "lastRenderedPageBreak", *SPECIAL}


def unsafe(span):
    return any(
        c.tag not in SAFE_RUN_CHILDREN or (c.tag == W + "br" and bool(c.attrib))
        for c in span.run
    )


class WordRedlineEngine:
    """One snapshot per drafting session. Reuse extracted or persisted anchors."""

    verify_roundtrip = staticmethod(verify_roundtrip)

    def __init__(self, baseline=()):
        self.baseline = {a.id: a for a in baseline}

    def extract_anchors(
        self, docx_bytes: bytes, *, document_id: UUID
    ) -> list[ClauseAnchor]:
        root = parse(unpack(docx_bytes)[DOC])
        result = [a for a, _, _ in anchors(root, document_id)]
        self.baseline.update({a.id: a for a in result})
        return result

    def analyze_cascade(
        self, docx_bytes: bytes, *, source_anchor_id: UUID, removed_text: str
    ) -> CascadeWarning | None:
        source = self.baseline[source_anchor_id]
        rows = list(anchors(parse(unpack(docx_bytes)[DOC]), source.document_id))
        return cascade(rows, source, removed_text)

    def flag_open_item(
        self, docx_bytes: bytes, proposal: FlagOpenItemInput, *, author="ledger-ai"
    ):
        return self._apply(docx_bytes, proposal, author, None)

    def apply_redline(
        self,
        docx_bytes: bytes,
        proposal: ProposeClauseRedlineInput,
        *,
        author: str = "ledger-ai",
        comment_text: str | None = None,
    ) -> tuple[bytes, GateDecision]:
        return self._apply(docx_bytes, proposal, author, comment_text)

    def _apply(self, data, proposal, author, comment_text):
        source = self.baseline.get(proposal.anchor_id)
        if not source:
            return data, deny(
                Code.ANCHOR_NOT_FOUND, "Load the baseline anchor before drafting"
            )
        parts = unpack(data)
        root = parse(parts[DOC])
        rows = list(anchors(root, source.document_id))
        matches = [(a, p, t) for a, p, t in rows if a.id == source.id]
        if len(matches) != 1 or matches[0][0].text_sha256 != source.text_sha256:
            return data, deny(
                Code.ANCHOR_STALE_CONFLICT, "Clause changed or vanished; re-draft"
            )

        _, p, text = matches[0]
        offsets = list(locate(text, proposal))
        if len(offsets) != 1:
            return data, deny(
                Code.SUBSTRING_NOT_FOUND, "Expected one exact match with context"
            )
        left = offsets[0]
        right = left + len(proposal.expected_substring)
        spans = [s for s in view(p)[1] if s.start < right and s.end > left]
        conflict = any(s.protected for s in spans)
        runs = [s for s in spans if s.end > s.start]
        note_only = isinstance(proposal, FlagOpenItemInput)
        if not conflict and not note_only and any(unsafe(s) for s in runs):
            return data, deny(
                Code.ANCHOR_STALE_CONFLICT,
                "Cannot split a field, drawing or control run",
            )

        message = annotation(proposal, comment_text)
        details = {"anchor_id": str(source.id)}
        selected = [s.run for s in runs]
        expected = [t for _, _, t in rows]
        if conflict and not note_only:
            message = "Cross-Document Conflict: PROTECTED_REVISION: " + message
            details.update(
                issue_type="CROSS_DOCUMENT_CONFLICT",
                severity="BLOCKING",
                requires_branch_resolution=True,
            )
        elif not note_only:
            replacement = proposal.replacement_text
            selected = splice(
                runs, text, left, right, replacement, count(next_id(root)), author
            )
            expected[next(i for i, row in enumerate(rows) if row[1] is p)] = (
                text[:left] + replacement + text[right:]
            )
            if replacement != proposal.expected_substring and (
                warning := cascade(rows, source, text, (left, right))
            ):
                details["CASCADE_WARNING"] = warning.model_dump(mode="json")
                message += "\nCASCADE_WARNING: " + ", ".join(
                    sorted({r.para_id for r in warning.downstream_references})
                )
        else:
            details["issue_type"] = "OPEN_ITEM"
            if not conflict and not any(unsafe(s) for s in runs):
                selected = splice(
                    runs,
                    text,
                    left,
                    right,
                    proposal.expected_substring,
                    count(next_id(root)),
                    author,
                )

        changes = {DOC: root}
        add_comment(p, selected, comment_parts(parts, changes), author, message)
        output = pack(data, changes)
        check = verify_roundtrip(
            data, output, agent_author=author, expected_text="\n".join(expected)
        )
        if not check.passed:
            raise ValueError(f"Word verification failed: {check.mismatches}")
        blocked = conflict and not note_only
        return output, GateDecision(
            allowed=not blocked,
            error_code=Code.PROTECTED_REVISION if blocked else None,
            message=message,
            details=details,
        )
