"""Tests for provenance-based prior agent operation matching and relocation."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from backend.core.proposals import prior_operations
from backend.core.word.anchors import anchors
from backend.core.word.package import W, parse
from packages.contracts.api import ClauseReviewItem
from packages.contracts.domain import DocumentVersion


def _item(did, paras, comments=None):
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in paras)
    clauses = [
        ClauseReviewItem(anchor=a, accepted_text=t, rejected_text=t, comments=(comments or {}).get(i, []))
        for i, (a, _, t) in enumerate(anchors(parse(f'<w:body xmlns:w="{W[1:-1]}">{body}</w:body>'.encode()), did))
    ]
    return SimpleNamespace(clauses=clauses)


def _ver(did, num, parent=None, meta=None):
    return DocumentVersion(
        id=uuid4(), document_id=did, parent_version_id=parent, version_num=num,
        blob_sha256="0" * 64, op_batch_id=f"batch-{num}" if parent else None,
        metadata_json=meta or {}, created_at=datetime.now(UTC),
    )


def test_provenance_ignores_spoofed_author_and_flags_ambiguous_relocation():
    did = uuid4()
    v1 = _ver(did, 1)
    i1 = _item(did, ["Company: [Company Name]."], comments={0: [{"author": "ledger-ai", "text": "spoofed"}]})
    # No provenance on v1 upload -> spoofed "ledger-ai" comment is NOT matched as an agent operation.
    db = SimpleNamespace(versions={v1.id: v1}, index={v1.id: i1})
    by_anchor, amb = prior_operations(db, did, v1.id)
    assert by_anchor == {} and amb == []

    # Agent edit recorded in v2 provenance maps forward through anchor_updates to v3.
    i2 = _item(did, ["Company: Acme Corp."])
    v2 = _ver(did, 2, v1.id, {
        "edits": [{"anchor": str(i1.clauses[0].anchor.id), "fact": "company", "original": "[Company Name]", "replacement": "Acme Corp."}],
        "anchor_updates": {str(i1.clauses[0].anchor.id): str(i2.clauses[0].anchor.id)},
    })
    db.versions[v2.id], db.index[v2.id] = v2, i2
    by_anchor, amb = prior_operations(db, did, v2.id)
    assert i2.clauses[0].anchor.id in by_anchor and not amb
    assert by_anchor[i2.clauses[0].anchor.id][0]["version_id"] == str(v2.id)

    # Native promote introduces duplicate identical paragraphs -> relocation fails closed into ambiguous list.
    i3 = _item(did, ["Company: Acme Corp.", "Company: Acme Corp."])
    v3 = _ver(did, 3, v2.id, {"origin": "promote"})
    db.versions[v3.id], db.index[v3.id] = v3, i3
    by_anchor, amb = prior_operations(db, did, v3.id)
    assert by_anchor == {} and len(amb) == 1 and amb[0]["fact"] == "company"
