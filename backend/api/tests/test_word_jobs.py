import asyncio

from backend.api.collaboration import patch, proposal
from backend.api.tests.test_isolation import sample
from backend.app import MemoryBlobStore, make_ingest
from backend.core.word.oracle import accept_all, reject_all


def target():
    doc, data = sample()
    item = asyncio.run(make_ingest(MemoryBlobStore(), None, None)(doc, data))
    return item, data


def test_layout():
    from backend.layout_jobs import layout

    item, data = target()
    assert asyncio.run(layout(data, item)) == [
        {"section": item.clauses[0].anchor.section_path, "cell": None, "protected": []}
    ]


def test_counsel_patch():
    item, data = target()
    q = proposal(item.clauses[0], "marker", "amendment")
    result = asyncio.run(patch(data, item, [q], "partner"))
    assert accept_all(result) == "Synthetic amendment"
    assert reject_all(result) == "Synthetic marker"


def test_verifier_rejects_unmodified_candidate():
    import pytest
    from fastapi import HTTPException
    from backend.processing import request
    from backend.word_jobs import expectation

    item, data = target()
    q = proposal(item.clauses[0], "marker", "amendment")
    check = expectation(item, [(q, "note")], {}, "ledger-ai")
    with pytest.raises(HTTPException):
        asyncio.run(request(
            "verify_word", item.document, data, check.model_dump_json().encode(), data
        ))
