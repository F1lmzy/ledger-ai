from uuid import uuid4

from backend.api.collaboration import relocate
from backend.api.persistence import compact, decode
from backend.api.state import now
from backend.core.evidence import _location, make_span
from backend.core.ledger import IndexedDocument
from backend.core.word.anchors import anchors
from backend.core.word.package import PARA_ID, W, parse
from packages.contracts.api import ClauseReviewItem
from packages.contracts.domain import DocumentRecord, PdfBoundingBox, PdfSpanLocator


def clauses(did, *paragraphs):
    root = parse(f'<w:body xmlns:w="{W[1:-1]}"/>'.encode())
    for pid, text in paragraphs:
        node = parse(
            f'<w:p xmlns:w="{W[1:-1]}"><w:r><w:t>{text}</w:t></w:r></w:p>'.encode()
        )
        if pid:
            node.set(PARA_ID, pid)
        root.append(node)
    return [
        ClauseReviewItem(anchor=a, accepted_text=t, rejected_text=t)
        for a, _, t in anchors(root, did)
    ]


def test_moved_and_regenerated_anchors_fail_closed_on_ambiguity():
    did = uuid4()
    left, target = ("a", "Terms"), ("b", "Notice period")
    source = clauses(did, left, target)[1]
    moved = clauses(did, ("c", "Inserted"), left, target)
    assert relocate(source, moved) == moved[2]
    regenerated = clauses(did, left, ("d", target[1]))
    assert relocate(source, regenerated) == regenerated[1]
    assert relocate(source, clauses(did, left)) is None
    assert relocate(source, clauses(did, left, ("b", "Modified"))) is None
    assert (
        relocate(source, clauses(did, left, ("x", target[1]), ("y", target[1]))) is None
    )
    assert relocate(source, clauses(uuid4(), left, target)) is None


def test_index_summary_keeps_glyph_page_breaks_without_expanding_boxes():
    vid = uuid4()
    doc = DocumentRecord(
        id=uuid4(),
        matter_id=uuid4(),
        filename="A.pdf",
        role="source_pdf",
        original_blob_sha256="0" * 64,
        head_version_id=vid,
        created_at=now(),
    )
    boxes = [
        PdfBoundingBox(page=p, x0=0, x1=1, y0=0, y1=1, page_height=50, page_width=50)
        for p in [1, 1, 2, 2]
    ]
    loc = PdfSpanLocator(page=1, bboxes=boxes)
    span = make_span(vid, "pdf_native_text", "AB CD", loc, "native")
    restored = decode(compact(IndexedDocument(doc, spans=[span]))).spans[0]
    assert not restored.locator.bboxes and restored.id == span.id
    assert (
        _location(restored, 3, 5)["locator"]["page"]
        == _location(span, 3, 5)["locator"]["page"]
        == 2
    )
