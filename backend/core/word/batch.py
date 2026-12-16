"""Compile disjoint intents against one snapshot, then run the independent oracle once."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import count
from uuid import UUID

from lxml import etree as ET

from packages.contracts.tools import FlagOpenItemInput

from .anchors import anchors, cascade, view
from .engine import locate, unsafe
from .oracle import verify_roundtrip
from .package import DOC, W, comment_parts, next_id, pack, parse, unpack
from .splice import add_comment, revision, splice, write_text


EMPTY_CELL_NOTE = "[empty cell]"


@dataclass
class EmptyCell:
    anchor_id: UUID
    replacement_text: str
    citations: list
    context: str = ""
    expected_substring: str = ""
    is_assumption: bool = False


def compile_batch(data, target, intents, author="ledger-ai"):
    parts = unpack(data)
    root = parse(parts[DOC])
    rows = list(anchors(root, target.document.id))
    expected = [text for _, _, text in rows]
    groups = defaultdict(list)
    for proposal, message in intents:
        groups[proposal.anchor_id].append((proposal, message))
    changes = {DOC: root}
    comments = comment_parts(parts, changes)
    ids = count(next_id(root, comments))
    failures = {}
    for i, (anchor, p, text) in enumerate(rows):
        pending = groups.pop(anchor.id, [])
        if not pending:
            continue
        if target.clauses[i].anchor != anchor:
            raise ValueError("Anchor changed before batch")
        expected[i] = patch_paragraph(
            rows, anchor, p, text, pending, comments, ids, author, failures
        )
    if groups:
        raise ValueError("Missing batch anchors")
    from .signature import mirrored_footers

    changes.update(mirrored_footers(parts, root, comments, author))
    result = pack(data, changes)
    check = verify_roundtrip(
        data, result, agent_author=author, expected_text="\n".join(expected)
    )
    if not check.passed:
        raise ValueError(f"Rejected Word batch: {check.mismatches}")
    return result, failures


def patch_paragraph(rows, anchor, p, text, pending, comments, ids, author, failures):
    # Resolve all context before changing any run. Right-to-left keeps offsets valid.
    edits, notes = [], []
    for q, message in pending:
        if isinstance(q, EmptyCell):
            cell = p.getparent()
            if (
                text
                or cell.tag != W + "tc"
                or len(list(cell.iter(W + "p"))) != 1
                or len(pending) != 1
            ):
                failures[id(q)] = "ANCHOR_STALE_CONFLICT"
                continue
            run = ET.Element(W + "r")
            write_text(run, q.replacement_text)
            ins = revision("ins", run, ids, author)
            p.append(ins)
            add_comment(p, [ins], comments, author, message)
            return q.replacement_text
        if isinstance(q, FlagOpenItemInput):
            notes.append((q, message))
            continue
        offsets = list(locate(text, q))
        if len(offsets) != 1:
            failures[id(q)] = "SUBSTRING_NOT_FOUND"
        else:
            edits.append((offsets[0], q, message))
    original = text
    boundary = len(text)
    for left, q, message in sorted(edits, key=lambda x: -x[0]):
        right = left + len(q.expected_substring)
        spans = [s for s in view(p)[1] if s.start < right and s.end > left]
        if right > boundary or not spans:
            failures[id(q)] = "ANCHOR_STALE_CONFLICT"
            continue
        if any(s.protected for s in spans):
            failures[id(q)] = "PROTECTED_REVISION"
            continue
        if any(unsafe(s) for s in spans):
            failures[id(q)] = "ANCHOR_STALE_CONFLICT"
            continue
        if cascade(rows, anchor, q.expected_substring):
            failures[id(q)] = "CASCADE_WARNING"
            continue
        runs = [s for s in spans if s.start != s.end]
        selected = splice(runs, text, left, right, q.replacement_text, ids, author)
        add_comment(p, selected, comments, author, message)
        text = text[:left] + q.replacement_text + text[right:]
        boundary = left

    for q, message in notes:
        if q.expected_substring == EMPTY_CELL_NOTE and not original:
            cell = p.getparent()
            if cell.tag != W + "tc" or len(list(cell.iter(W + "p"))) != 1 or text:
                failures[id(q)] = "ANCHOR_STALE_CONFLICT"
                continue
            # A zero-width range needs a run, not printable placeholder text.
            selected = [ET.SubElement(p, W + "r")]
            add_comment(p, selected, comments, author, message)
            continue
        whole = q.expected_substring == original
        start = 0 if whole else text.find(q.expected_substring)
        if start < 0:
            failures[id(q)] = "SUBSTRING_NOT_FOUND"
            continue
        end = len(text) if whole else start + len(q.expected_substring)
        selected = [
            s.run
            for s in view(p)[1]
            if s.start < end and s.end > start and s.end > s.start
        ]
        add_comment(p, selected, comments, author, message)
    return text
