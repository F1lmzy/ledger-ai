"""Link only the verified redline, using an approved public origin, never API credentials."""

import os
from pathlib import Path

from pydantic import BaseModel

from backend.core.ledger import IndexedDocument
from backend.core.proposals import ProposalItem
from backend.core.word.links import link_comments, origin
from backend.core.word.oracle import accept_all, verify_roundtrip
from backend.processing import request
from packages.contracts.api import ClauseReviewItem


class Links(BaseModel):
    base: str
    clauses: list[ClauseReviewItem]
    items: list[ProposalItem]


def link_job(doc, before):
    args = Links.model_validate_json(Path("operation").read_bytes())
    candidate = Path("candidate").read_bytes()
    os.environ["PUBLIC_URL"] = args.base
    target = IndexedDocument(doc, clauses=args.clauses)
    linked = link_comments(before, candidate, doc.matter_id, target, args.items)
    report = verify_roundtrip(before, linked, expected_text=accept_all(candidate))
    if not report.passed:
        raise ValueError("Evidence links changed redline")
    return linked


async def linked(before, result, target, items):
    base = origin()
    if not base:
        return result
    args = Links(base=base, clauses=target.clauses, items=items)
    output, _ = await request(
        "link", target.document, before, args.model_dump_json().encode(), result
    )
    return output
