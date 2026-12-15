"""Word compiler wire adapter. Never deserialize executable objects."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, TypeAdapter

from backend.core.ledger import IndexedDocument
from backend.core.word.batch import EmptyCell, compile_batch
from packages.contracts.api import ClauseReviewItem
from packages.contracts.tools import FlagOpenItemInput, ProposeClauseRedlineInput

Intent = ProposeClauseRedlineInput | FlagOpenItemInput | EmptyCell
Failure = Literal[
    "ANCHOR_STALE_CONFLICT", "PROTECTED_REVISION", "CASCADE_WARNING", "SUBSTRING_NOT_FOUND"
]
Statuses = TypeAdapter(list[Failure | None])


class Batch(BaseModel):
    clauses: list[ClauseReviewItem]
    author: str = Field(max_length=256)
    intents: list[tuple[Intent, str]] = Field(max_length=4096)


def compile_job(doc, data):
    batch = Batch.model_validate_json(Path("operation").read_bytes())
    target = IndexedDocument(doc, clauses=batch.clauses)
    result, failures = compile_batch(data, target, batch.intents, batch.author)
    statuses = [failures.get(id(q)) for q, _ in batch.intents]
    Path("report").write_bytes(Statuses.dump_json(statuses))
    return result


async def compile_word(data, target, intents, author="ledger-ai"):
    from backend.processing import request

    batch = Batch(clauses=target.clauses, author=author, intents=intents)
    result, report = await request(
        "compile", target.document, data, batch.model_dump_json().encode()
    )
    statuses = Statuses.validate_json(report)
    failures = {
        id(q): status for (q, _), status in zip(intents, statuses, strict=True) if status
    }
    check = expectation(target, intents, failures, author)
    verified, _ = await request(
        "verify_word", target.document, data, check.model_dump_json().encode(), result
    )
    if verified != b"verified":
        raise ValueError("Independent Word verification failed")
    return result, failures


class Expectation(BaseModel):
    text: str
    author: str
    comments: list[str]


def expectation(target, intents, failures, author):
    from collections import defaultdict
    from backend.core.word.engine import locate

    clauses = {c.anchor.id: c.accepted_text for c in target.clauses}
    changes = defaultdict(list)
    comments = []
    for q, message in intents:
        if id(q) in failures:
            continue
        comments.append(message)
        if isinstance(q, FlagOpenItemInput):
            continue
        original = clauses[q.anchor_id]
        if isinstance(q, EmptyCell) and not original:
            start = 0
        else:
            start, = locate(original, q)
        end = start + len(q.expected_substring)
        changes[q.anchor_id].append((start, end, q.replacement_text))

    for key, edits in changes.items():
        boundary = len(clauses[key])
        for left, right, replacement in sorted(edits, reverse=True):
            if right > boundary:
                raise ValueError("Overlapping Word operations")
            text = clauses[key]
            clauses[key] = text[:left] + replacement + text[right:]
            boundary = left
    return Expectation(text="\n".join(clauses.values()), author=author, comments=comments)


def verify_job(data):
    from collections import Counter
    from backend.core.word.oracle import project, verify_roundtrip
    from backend.core.word.package import COMMENTS, parse, unpack

    expected = Expectation.model_validate_json(Path("operation").read_bytes())
    candidate = Path("candidate").read_bytes()
    check = verify_roundtrip(
        data, candidate, agent_author=expected.author, expected_text=expected.text
    )
    old, new = unpack(data), unpack(candidate)
    skip = len(parse(old[COMMENTS])) if COMMENTS in old else 0
    added = parse(new[COMMENTS])[skip:] if COMMENTS in new else []
    notes = Counter(project(c, True) for c in added)
    if not check.passed or notes != Counter(expected.comments):
        raise ValueError("Unexpected Word changes")
    return b"verified"
