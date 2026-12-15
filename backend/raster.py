"""Bounded render protocol. Only the isolated child opens PDFs or decodes images."""

import struct
from zlib import crc32
from hashlib import sha256
from math import ceil
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MAX_BYTES = 64 << 20
MAX_PAGES = 256
DPI = 160


def check_chunks(png):
    """Accept only the RGB encoder's framing; never forward metadata or trailers."""
    view = memoryview(png)
    offset = 8
    count = 0
    while offset + 12 <= len(view) and count < 2048:
        size, tag = struct.unpack_from(">I4s", view, offset)
        end = offset + 8 + size
        if end + 4 > len(view):
            raise ValueError("Truncated PNG")
        checksum = struct.unpack_from(">I", view, end)[0]
        if crc32(view[offset + 4:end]) != checksum:
            raise ValueError("Corrupt PNG")
        if tag == b"IEND" and count >= 2 and size == 0 and end + 4 == len(view):
            return
        if tag != (b"IDAT" if count else b"IHDR"):
            raise ValueError("Unexpected PNG chunk")
        offset = end + 4
        count += 1
    raise ValueError("Invalid PNG framing")


class Raster(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    page: int
    width: int
    height: int
    rotation: Literal[0, 90, 180, 270]
    media: tuple[float, float]
    crop: tuple[float, float, float, float]
    digest: str
    size: int

    def verify(self, png):
        a, b, c, d = self.crop
        if not (0 <= a < c <= self.media[0] and 0 <= b < d <= self.media[1]):
            raise ValueError("Invalid crop")
        dims = (ceil((c - a) * DPI / 72), ceil((d - b) * DPI / 72))
        if self.rotation in (90, 270):
            dims = dims[::-1]
        if (
            dims != (self.width, self.height)
            or max(dims) > 16384
            or self.width * self.height > 40_000_000
            or not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            or png[16:26] != struct.pack(">II2B", *dims, 8, 2)
            or len(png) != self.size
            or sha256(png).hexdigest() != self.digest
        ):
            raise ValueError("Invalid raster")
        check_chunks(png)


class Manifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    document: UUID
    version: UUID
    source: str = Field(pattern="^[0-9a-f]{64}$")
    count: int = Field(ge=1, le=MAX_PAGES)
    images: list[Raster] = Field(max_length=MAX_PAGES)


def receive(root, doc, data):
    from backend.processing import output

    manifest = Manifest.model_validate_json(output(root / "result", 128 << 10))
    if (
        manifest.document != doc.id or manifest.version != doc.head_version_id
        or manifest.source != sha256(data).hexdigest()
    ):
        raise ValueError("Render job mismatch")

    images = {}
    remaining = MAX_BYTES
    for image in manifest.images:
        if not 1 <= image.page <= manifest.count or image.page in images:
            raise ValueError("Invalid page")
        png = output(root / str(image.page), remaining)
        image.verify(png)
        remaining -= len(png)
        images[image.page] = (image, png)
    return images


def render(data, doc, pages=None):
    import pypdfium2
    from PIL import Image
    from io import BytesIO
    from backend.core.ingest.pdf import _inspect, render_page

    with pypdfium2.PdfDocument(data) as pdf:
        manifest = Manifest(count=len(pdf), images=[], document=doc.id,
                            version=doc.head_version_id, source=sha256(data).hexdigest())
    remaining = MAX_BYTES
    for info in (pages if pages is not None else _inspect(data)):
        if not info["ocr"]:
            continue
        n = info["page"]
        page = render_page(data, n, DPI)
        png = page.image_png_bytes
        remaining -= len(png)
        if remaining < 0:
            raise ValueError("Split PDF")
        image = Image.open(BytesIO(png))
        if image.convert("L").getextrema() == (255, 255):
            continue
        manifest.images.append(Raster(
            page=n, width=image.width, height=image.height,
            rotation=page.rotation_deg, crop=page.crop_box,
            media=(page.page_width_pt, page.page_height_pt),
            digest=sha256(png).hexdigest(), size=len(png),
        ))
        Path(str(n)).write_bytes(png)
    return manifest.model_dump_json().encode()
