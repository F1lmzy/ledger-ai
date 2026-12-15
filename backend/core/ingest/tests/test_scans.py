"""Synthetic display-space truth, not derived from PDF or OCR extraction."""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest

from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from backend.app import load_replay_fixtures
from backend.processing import execute
from backend.raster import receive
from packages.contracts import DocumentRecord
from backend.core.ingest.pdf import _inspect, render_page

ROUTES = ["native", "scan", "blank", "table"]
FIELDS = [
    ("Ava Moss", (40, 40, 240, 100)),
    ("May 12, 2031", (40, 130, 280, 190)),
    ("$18,250", (40, 220, 240, 280)),
    ("$18,520", (40, 340, 240, 400)),
]


def mixed():
    stream = BytesIO()
    pdf = Canvas(stream, pagesize=(320, 320), invariant=True)
    pdf.drawString(30, 260, "Synthetic agreement.")
    pdf.showPage()

    scan = Image.new("RGB", (512, 512), "white")
    draw = ImageDraw.Draw(scan)
    for text, (x, y, _, _) in FIELDS:
        draw.text((x + 8, y + 8), text, fill="black", font_size=28)
    # Counter-rotate the bitmap so the reader sees upright text.
    pdf.drawImage(ImageReader(scan.rotate(90)), 32, 16, 256, 256)
    pdf.showPage()
    pdf.showPage()
    for y, row in enumerate([("Holder", "Units"), ("Ava", "10"), ("Kai", "20")]):
        pdf.drawString(30, 260 - 30 * y, row[0])
        pdf.drawString(180, 260 - 30 * y, row[1])
    pdf.save()

    writer = PdfWriter()
    writer.append(PdfReader(stream))
    page = writer.pages[1]
    page.cropbox = RectangleObject([32, 16, 288, 272])
    page.rotate(90)
    result = BytesIO()
    writer.write(result)
    return result.getvalue()


def test_unseen_routes():
    data = mixed()
    pages = _inspect(data)
    assert [p["ocr"] for p in pages] == [False, True, False, True]
    assert [p["borderless"] for p in pages] == [False] * 3 + [True]
    assert pages[2]["native_chars"] == 0
    for n in (2, 4):
        png = render_page(data, n).image_png_bytes
        assert sha256(png).hexdigest() not in load_replay_fixtures()


def record(data):
    return DocumentRecord(
        id=uuid4(), matter_id=uuid4(), filename="example.pdf",
        role="source_pdf", original_blob_sha256=sha256(data).hexdigest(),
        head_version_id=uuid4(), created_at=datetime.now(UTC),
        mime_type="application/pdf",
    )


def transcript():
    return "".join(
        "<text>" + "".join(f"<loc_{v}>" for v in rect) + text + "</text>"
        for text, rect in FIELDS
    )


@pytest.mark.asyncio
async def test_isolated_parse(tmp_path):
    import json
    from backend.api.persistence import INDEX

    data = mixed()
    doc = record(data)
    entries = {}
    broken = "<table><loc_0><loc_0><loc_512><loc_512><fcel>A<nl><fcel>B<fcel>C<nl></table>"
    for n, raw in [(2, transcript()), (4, broken)]:
        digest = sha256(render_page(data, n).image_png_bytes).hexdigest()
        entries[digest] = {"raw": raw, "revision": "test"}
    (tmp_path / "transcripts").write_text(json.dumps(entries))
    await execute(tmp_path, doc, data, "index")
    item = INDEX.validate_json((tmp_path / "result").read_bytes())
    assert item.inventory["pages"][3]["ocr_error"] == "UnreadableTable"
    assert item.inventory["pages"][3]["fallback"] == "native"
    for text, (x, y, r, b) in FIELDS:
        span = next(s for s in item.spans if s.text == text)
        assert span.version_id == doc.head_version_id
        box = span.locator.bboxes[0]
        assert (box.x0, box.y0, box.x1, box.y1) == (
            32 + y / 2, 48 + (512 - r) / 2, 32 + b / 2, 48 + (512 - x) / 2,
        )
        crop = Image.open(tmp_path / ("blob-" + span.locator.crop_blob_sha256))
        original = Image.open(BytesIO(render_page(data, 2).image_png_bytes))
        scale = original.width / 512
        from math import ceil
        expected = original.crop((int(x*scale), int(y*scale), ceil(r*scale), ceil(b*scale)))
        assert crop.tobytes() == expected.tobytes()
        assert crop.convert("L").getextrema() == (0, 255)


@pytest.mark.asyncio
async def test_reading_provenance():
    from backend.core.ingest import GraniteOcrClient, ingest_document
    from backend.core.readings import binding, latest, project, reading

    data = mixed()
    digest = sha256(render_page(data, 2).image_png_bytes).hexdigest()
    item = await ingest_document(data, filename="mixed.pdf", version_id=uuid4(),
                                 ocr_client=GraniteOcrClient("replay", fixtures={digest: transcript()}))
    span = next(s for s in item.spans if s.text == "$18,250")
    pin = binding(item, span)
    assert reading(item, span, {}, "$18,250")["quote"] == "matched"
    assert reading(item, span, {}, "$18,520")["quote"] == "mismatch"
    assert reading(item, span, {})["human"] == "pending"
    confirmed = dict(action="confirmed", actor=str(uuid4()), reading=pin)
    decisions = latest([confirmed])
    project(item, decisions)
    assert span.verified_against_image
    for key in ("image_sha256", "doclang_sha256"):
        page = item.inventory["pages"][1]
        original = page[key]
        page[key] = "f" * 64
        project(item, decisions)
        assert not span.verified_against_image
        page[key] = original
    dispute = dict(confirmed, action="disputed", correction="$18,520")
    status = reading(item, span, latest([confirmed, dispute]))
    assert status["correction"] == "$18,520" and span.text == "$18,250"


def test_render_protocol(tmp_path):
    data = mixed()
    doc = record(data)
    asyncio.run(execute(tmp_path, doc, data, "render"))
    with pytest.raises(ValueError, match="job mismatch"):
        receive(tmp_path, record(data), data)
    with pytest.raises(ValueError, match="job mismatch"):
        receive(tmp_path, doc, b"wrong")
    images = receive(tmp_path, doc, data)
    assert list(images) == [2, 4]
    image, png = images[2]
    assert image.rotation == 90 and image.crop == (32, 16, 288, 272)
    for change in ({"width": 1}, {"size": 4}, {"digest": "f" * 64}):
        with pytest.raises(ValueError):
            image.model_copy(update=change).verify(png)
    for invalid in (png + b"trailer", png[:-12], png[:40] + b"bad" + png[43:]):
        changes = dict(size=len(invalid), digest=sha256(invalid).hexdigest())
        with pytest.raises(ValueError):
            image.model_copy(update=changes).verify(invalid)
    result = tmp_path / "result"
    result.write_text(result.read_text().replace('"count":4', '"count":257'))
    with pytest.raises(ValueError):
        receive(tmp_path, doc, data)
