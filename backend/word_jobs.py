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
    return result, failures
