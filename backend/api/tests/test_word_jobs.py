import asyncio

from backend.api.collaboration import patch, proposal
from backend.api.tests.test_isolation import sample
from backend.app import MemoryBlobStore, make_ingest
from backend.core.word.oracle import accept_all, reject_all


def target():
    doc, data = sample()
    item = asyncio.run(make_ingest(MemoryBlobStore(), None, None)(doc, data))
    return item, data


def test_counsel_patch():
    item, data = target()
    q = proposal(item.clauses[0], "marker", "amendment")
    result = asyncio.run(patch(data, item, [q], "partner"))
    assert accept_all(result) == "Synthetic amendment"
    assert reject_all(result) == "Synthetic marker"
