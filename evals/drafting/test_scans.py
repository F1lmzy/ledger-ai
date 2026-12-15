from hashlib import sha256
from uuid import uuid4

import pytest

from backend.core.ingest import GraniteOcrClient, ingest_document, render_page
from backend.core.ingest.tests.test_scans import FIELDS, ROUTES, mixed, transcript
from .scans import measure


@pytest.mark.asyncio
async def test_score_unseen():
    data = mixed()
    digest = sha256(render_page(data, 2).image_png_bytes).hexdigest()
    client = GraniteOcrClient("replay", fixtures={digest: transcript()})
    item = await ingest_document(data, filename="sample.pdf", version_id=uuid4(), ocr_client=client)
    fields = [(2, value, rect) for value, rect in FIELDS]
    score = measure(item, ROUTES, fields)
    assert score["missed"] == 0
    for metric in ("routing", "critical", "crops"):
        assert score[metric] == {"numerator": 4, "denominator": 4, "rate": 1.0}

    # Swap the two similar amounts, remove the name and displace the date.
    name, date, a, b = [s for s in item.spans if s.locator.crop_blob_sha256]
    a.text, b.text = b.text, a.text
    item.spans.remove(name)
    date.locator.bboxes[0].grid_bbox.y0 += 25
    score = measure(item, ROUTES, fields)
    assert score["critical"]["numerator"] == 0
    assert score["missed"] == 2
    assert score["crops"]["rate"] == 0.5
