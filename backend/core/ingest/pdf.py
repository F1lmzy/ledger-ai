"""Page-wise extraction, preserving evidence geometry through footer removal."""

import asyncio
import itertools
import os
import re
from collections import Counter
from hashlib import sha256
from io import BytesIO
from threading import Lock

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image

from backend.core.evidence import make_span
from packages.contracts import (
    ExtractionMode,
    OcrBackend,
    OcrPageInput,
    PdfBoundingBox,
    PdfSpanLocator,
    SpanKind,
)

from .ocr import GraniteOcrClient

_PDFIUM_LOCK = Lock()
FOOTER = re.compile(
    r"(?:\d{4}-\d{4}-\d{4}\.\d+\s*)?(?:[-–]\s*\d+\s*[-–]|Page \d+(?: of \d+)?)?",
    re.IGNORECASE,
)


def should_ocr(image_area_ratio, native_chars, borderless=False):
    return borderless or (image_area_ratio > 0.25 and native_chars < 150)


def _columns(line):
    chars = line["chars"]
    if not chars:
        return []
    starts = [chars[0]["x0"]]
    for left, right in itertools.pairwise(chars):
        if right["x0"] - left["x1"] > 18:
            starts.append(right["x0"])
    return starts


def borderless_table(lines):
    """Require repeated aligned gutters, not paragraph indents or signature forms."""
    rows = []
    for line in lines:
        cols = _columns(line)
        if len(cols) < 2 or re.match(
            r"(?i)^(?:by|name|title|date|signature)\s*:", line["text"]
        ):
            rows = []
            continue
        # Two-column prose typically spans most of the page on every line.
        if len(cols) == 2 and len(line["text"]) > 95:
            rows = []
            continue
        rows.append(cols)
        if len(rows) >= 3:
            shared = [
                x
                for x in cols
                if all(any(abs(x - y) < 8 for y in r) for r in rows[-3:-1])
            ]
            if len(shared) >= 2:
                return True
    return False


def _image_ratio(page):
    # Clip to visible area; use a sweep to avoid double-counting overlapping images.
    a, b, c, d = page.bbox
    events = []
    for image in page.images:
        l, r = max(a, image["x0"]), min(c, image["x1"])
        t, u = max(b, image["top"]), min(d, image["bottom"])
        if l < r and t < u:
            events.extend([(l, 1, t, u), (r, -1, t, u)])
    active = Counter()
    area = 0
    prev = a
    for x, change, top, bottom in sorted(events):
        end = b
        for t, u in sorted(active):
            area += (x - prev) * max(0, u - max(t, end))
            end = max(u, end)
        active[top, bottom] += change
        if not active[top, bottom]:
            del active[top, bottom]
        prev = x
    return area / (page.width * page.height)


def _png(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def render_page(data, number, dpi=None):
    dpi = int(dpi or os.getenv("OCR_RENDER_DPI", "160"))
    if not 144 <= dpi <= 200:
        raise ValueError("OCR_RENDER_DPI must be 144..200")
    with _PDFIUM_LOCK, pdfium.PdfDocument(data) as doc:
        page = doc[number - 1]
        if page.get_width() * page.get_height() * (dpi / 72) ** 2 > 40_000_000:
            raise ValueError("Page exceeds render budget")
        x, y, r, t = page.get_mediabox()
        a, b, c, d = page.get_bbox()
        bitmap = page.render(scale=dpi / 72)
        png = _png(bitmap.to_pil().convert("RGB"))
        return OcrPageInput(
            number, png, r - x, t - y, page.get_rotation(), (a - x, b - y, c - x, d - y)
        )


def _native_box(page, char):
    # pdfplumber returns rotated display coordinates relative to the media box.
    w, h = page.width, page.height
    if page.rotation in (90, 270):
        w, h = h, w

    def inverse(x, y):
        x -= page.mediabox[0]
        y -= page.mediabox[1]
        return {0: (x, y), 90: (y, h - x), 180: (w - x, h - y), 270: (w - y, x)}[
            page.rotation
        ]

    a, b = inverse(char["x0"], char["top"])
    c, d = inverse(char["x1"], char["bottom"])
    return PdfBoundingBox(
        page=page.page_number,
        page_width=w,
        page_height=h,
        rotation=page.rotation,
        x0=min(a, c),
        x1=max(a, c),
        y0=min(b, d),
        y1=max(b, d),
    )


def _native_lines(page, lines):
    result = []
    for line in lines:
        boxes = []
        for char in line["chars"]:
            boxes.extend([_native_box(page, char)] * len("".join(char["text"].split())))
        if len(boxes) != len("".join(line["text"].split())):
            raise ValueError("Native PDF text/geometry lost alignment")
        result.append(
            (line["text"], boxes, line["bottom"] > page.bbox[1] + page.height * 0.86)
        )
    return result


def _inspect(data):
    pages = []
    with pdfplumber.open(BytesIO(data)) as doc:
        for page in doc.pages:
            visible = (
                page.crop(page.cropbox, strict=False)
                if page.cropbox != page.bbox
                else page
            )
            lines = visible.extract_text_lines(expand_ligatures=False)
            count = sum(len(line["chars"]) for line in lines)
            ratio = _image_ratio(visible)
            table = borderless_table(lines)
            ocr = should_ocr(ratio, count, table)
            pages.append(
                {
                    "page": page.page_number,
                    "ocr": ocr,
                    "native_chars": count,
                    "image_area_ratio": ratio,
                    "borderless": table,
                    "lines": _native_lines(visible, lines),
                }
            )
            page.close()
    return pages


def _crop(image, box):
    g = box.grid_bbox
    if not g:
        raise ValueError("Missing OCR grid coordinates")
    from math import ceil

    return _png(
        image.crop(
            (
                int(g.x0 * image.width / 512),
                int(g.y0 * image.height / 512),
                ceil(g.x1 * image.width / 512),
                ceil(g.y1 * image.height / 512),
            )
        )
    )


async def _save(data, mime, artifacts, store):
    key = sha256(data).hexdigest()
    if store:
        ref = await store.put_bytes(data, content_type=mime)
        if ref.sha256 != key:
            raise ValueError("Blob digest mismatch")
    else:
        artifacts[key] = data
    return key


async def _ocr_spans(data, info, version, client, store, artifacts):
    page = await asyncio.to_thread(render_page, data, info["page"])
    output = await client.process_page(page)
    if output.page_number != page.page_number or not output.blocks:
        raise ValueError("Invalid OCR page")
    if info["borderless"] and not any(block.is_table for block in output.blocks):
        from .ocr import UnreadableTable

        raise UnreadableTable
    info.update(
        model=output.model_id,
        backend=getattr(client, "backend", "custom"),
        image_sha256=sha256(page.image_png_bytes).hexdigest(),
        crop_box=page.crop_box,
        rotation=page.rotation_deg,
        width=page.page_width_pt,
        height=page.page_height_pt,
    )
    info["doclang_sha256"] = await _save(
        output.raw_doclang.encode(), "application/xml", artifacts, store
    )
    image = Image.open(BytesIO(page.image_png_bytes))
    mode = ExtractionMode.GRANITE_DOCLING_OCR
    if getattr(client, "backend", None) == OcrBackend.REPLAY:
        mode = ExtractionMode.REPLAY
    spans = []
    offset = 0
    for block in output.blocks:
        if block.bbox_pdf.page != page.page_number:
            raise ValueError("Mislocated OCR block")
        if FOOTER.fullmatch(block.text.strip()):
            continue
        crop = await _save(_crop(image, block.bbox_pdf), "image/png", artifacts, store)
        kind = SpanKind.PDF_OCR_TABLE if block.is_table else SpanKind.PDF_OCR_TEXT
        loc = PdfSpanLocator(
            page=page.page_number,
            bboxes=[block.bbox_pdf],
            char_start=offset,
            char_end=offset + len(block.text),
            doclang_tag=block.doclang_tag,
            crop_blob_sha256=crop,
        )
        spans.append(make_span(version, kind, block.text, loc, mode, block.confidence))
        offset += len(block.text) + 1
    return spans


async def pdf(data, version, client, store, artifacts, *, pages=None):
    if pages is None:
        pages = await asyncio.to_thread(_inspect, data)
    repeated = Counter()
    for p in pages:
        repeated.update({s for s, _, low in p["lines"] if low})
    client = client or GraniteOcrClient()
    spans = []
    pending = []

    def flush():
        if not pending:
            return
        text = "\n".join(s for s, _ in pending)
        boxes = [box for _, row in pending for box in row]
        loc = PdfSpanLocator(
            page=boxes[0].page, bboxes=boxes, char_start=0, char_end=len(text)
        )
        spans.append(
            make_span(
                version, SpanKind.PDF_NATIVE_TEXT, text, loc, ExtractionMode.NATIVE
            )
        )
        pending.clear()

    for info in pages:
        lines = info.pop("lines")
        if info["ocr"]:
            flush()
            active = client
            if hasattr(client, "remaining"):
                if client.remaining > 0:
                    client.remaining -= 1
                else:
                    info["budget_exhausted"] = True
                    active = client.replay
            try:
                found = await _ocr_spans(data, info, version, active, store, artifacts)
                if not found:
                    raise ValueError("Empty OCR response")
            except (LookupError, ValueError, RuntimeError, OSError) as exc:
                # Never invent text or geometry for a missing scan. A digital table
                # still has its original glyph boxes if structured OCR is unavailable.
                info["ocr_error"] = type(exc).__name__
                info["fallback"] = "native" if info["borderless"] and lines else "unavailable"
                if info["fallback"] == "unavailable":
                    continue
            else:
                spans.extend(found)
                continue
        for s, boxes, low in lines:
            if not boxes or FOOTER.fullmatch(s.strip()):
                continue
            if (
                low
                and repeated[s] > 1
                and not re.search(r"(?i)by:|signature|___|/s/", s)
            ):
                continue
            pending.append((s, boxes))
        if pending and (
            not lines or pending[-1][0].endswith((".", "?", "!", ":", ";"))
        ):
            flush()
    flush()
    return spans, {
        "pages": pages,
        "image_review": [str(s.id) for s in spans if s.locator.crop_blob_sha256],
        "terms": _terms(spans),
    }


def _terms(spans):
    """Index literal heading/value pairs across combined and split OCR heading/body blocks."""
    terms = []
    pattern = re.compile(r"(?m)^([^\n:]{2,72}):(?=\s|$)")
    pending_heading = None
    for span in spans:
        text = span.text.strip()
        headings = list(pattern.finditer(span.text))
        if not headings:
            if pending_heading and text:
                terms.append(
                    {"heading": pending_heading, "value": text, "span_id": str(span.id)}
                )
                pending_heading = None
            continue
        if pending_heading:
            if getattr(span.locator, "doclang_tag", None) != "section_header" and text:
                terms.append(
                    {"heading": pending_heading, "value": text, "span_id": str(span.id)}
                )
            pending_heading = None
        for i, heading in enumerate(headings):
            end = headings[i + 1].start() if i + 1 < len(headings) else len(span.text)
            value = span.text[heading.end() : end].strip()
            if value:
                terms.append(
                    {
                        "heading": heading[1].strip(),
                        "value": value,
                        "span_id": str(span.id),
                    }
                )
            elif i == len(headings) - 1:
                pending_heading = heading[1].strip()
    return terms
