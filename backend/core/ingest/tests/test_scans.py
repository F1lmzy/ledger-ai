"""Synthetic display-space truth, not derived from PDF or OCR extraction."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from backend.processing import execute
from backend.raster import receive
from packages.contracts import DocumentRecord
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from backend.app import load_replay_fixtures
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


def test_render_protocol(tmp_path):
    data = mixed()
    asyncio.run(execute(tmp_path, record(data), data, "render"))
    images = receive(tmp_path)
    assert list(images) == [2, 4]
    image, png = images[2]
    assert image.rotation == 90 and image.crop == (32, 16, 288, 272)
    for change in ({"width": 1}, {"size": 4}, {"digest": "f" * 64}):
        with pytest.raises(ValueError):
            image.model_copy(update=change).verify(png)
    (tmp_path / "result").write_text('{"count":257,"images":[]}')
    with pytest.raises(ValueError):
        receive(tmp_path)
