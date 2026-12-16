"""Single-pass Granite DocLang OCR; replay never falls through to a network call."""

import asyncio
import base64
import json
import os
import re
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from urllib.request import Request, urlopen

from PIL import Image

from backend.provider_defaults import DEFAULTS
from packages.contracts import (
    GridBoundingBox,
    OcrBackend,
    OcrBlock,
    OcrPageInput,
    OcrPageOutput,
    PdfBoundingBox,
)

MODEL = "ibm-granite/granite-docling-v2-2b"
PROMPT = "<doclang>"


def map_bbox(page: OcrPageInput, grid: GridBoundingBox) -> PdfBoundingBox:
    """Displayed grid -> unrotated media points (top-left); CropBox is PDF bottom-left."""
    w, h = page.page_width_pt, page.page_height_pt
    left, bottom, right, top = page.crop_box or (0, 0, w, h)

    def point(x, y):
        u, v = x / 512, y / 512
        a, b = {0: (u, v), 90: (v, 1 - u), 180: (1 - u, 1 - v), 270: (1 - v, u)}[
            page.rotation_deg
        ]
        return left + a * (right - left), h - top + b * (top - bottom)

    if grid.x0 >= grid.x1 or grid.y0 >= grid.y1:
        raise ValueError("Empty OCR box")
    x, y = point(grid.x0, grid.y0)
    X, Y = point(grid.x1, grid.y1)
    return PdfBoundingBox(
        page=page.page_number,
        x0=min(x, X),
        y0=min(y, Y),
        x1=max(x, X),
        y1=max(y, Y),
        page_width=w,
        page_height=h,
        rotation=page.rotation_deg,
        grid_bbox=grid,
    )


class UnreadableTable(ValueError):
    pass


class ReplayMiss(LookupError):
    pass


def validate_tables(xml):
    starts = re.findall(r"<table\b", xml)
    tables = re.findall(r"<table\b[^>]*>(.*?)</table>", xml, re.S)
    if len(tables) != len(starts):
        raise UnreadableTable
    for body in tables:
        rows = re.split(r"<nl\s*/>", body.strip())
        if rows[-1].strip():
            raise UnreadableTable
        widths = [len(re.findall(r"<(?:fcel|ched|rhed|srow|ecel|lcel|ucel|xcel)\s*/>", row))
                  for row in rows[:-1]]
        if not widths or min(widths) < 2 or len(set(widths)) != 1:
            raise UnreadableTable


def parse_doclang(raw):
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer

    if len(raw) > 4_000_000 or re.search(
        r"<!\s*(?:DOCTYPE|ENTITY|ELEMENT|ATTLIST)\b", raw, re.IGNORECASE
    ):
        raise ValueError("Invalid DocLang response")
    xml = re.sub(r"(?:<\|(?:im_end|endoftext)\|>\s*)+$", "", raw.strip()).rstrip()
    if not xml.startswith("<doclang"):
        xml = PROMPT + xml
    if not xml.endswith("</doclang>"):
        xml += "</doclang>"
    xml = re.sub(r"<loc_(\d+)/?>", r'<location value="\1"/>', xml)
    xml = xml.replace("<otsl>", "<table>").replace("</otsl>", "</table>")
    xml = re.sub(r"<(fcel|ched|rhed|srow|ecel|lcel|ucel|xcel|nl)>", r"<\1/>", xml)
    validate_tables(xml)
    return DocLangDocDeserializer().deserialize_str(
        xml, max_xml_depth=80, repair_unescaped_text=True
    )


def _block_text(item, doc, table):
    if table:
        return "\n".join("\t".join(c.text for c in row) for row in item.data.grid)
    if getattr(item, "text", ""):
        return item.text
    children = [ref.resolve(doc) for ref in item.children]
    return "".join(
        getattr(c, "text", "") for c in children if not getattr(c, "prov", None)
    )


def blocks_from_doclang(raw, page):
    from docling_core.types.doc import TableItem

    doc = parse_doclang(raw)
    blocks = []
    for item, _ in doc.iterate_items():
        if not item.prov:
            continue
        table = isinstance(item, TableItem)
        text = _block_text(item, doc, table)
        if not text.strip():
            continue
        box = item.prov[0].bbox
        grid = GridBoundingBox(x0=box.l, y0=box.t, x1=box.r, y1=box.b)
        blocks.append(
            OcrBlock(item.label.value, text, map_bbox(page, grid), is_table=table)
        )
    if not blocks:
        raise ValueError("No located DocLang content")
    return blocks


def _remote(backend, model, png):
    base = os.getenv(f"OCR_{backend.upper()}_BASE_URL", "").rstrip("/")
    if not base and backend == OcrBackend.VLLM and (ep := os.getenv("RUNPOD_ENDPOINT_ID")):
        base = f"https://{DEFAULTS.runpod_host}/v2/{ep.strip()}/openai/v1"
    if not base:
        raise KeyError(
            f"Set OCR_{backend.upper()}_BASE_URL (or RUNPOD_ENDPOINT_ID for RunPod Serverless)"
        )
    url = base + (
        "/chat/completions" if base.endswith("/v1") else "/v1/chat/completions"
    )
    return _post(url, granite_request(model, png))


def granite_request(model, png):
    encoded = base64.b64encode(png).decode("ascii")
    content = [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
        {"type": "text", "text": PROMPT},
    ]
    # The OpenAI client's extra_body is flattened on the wire.
    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.0,
        "skip_special_tokens": False,
        "max_tokens": 8192,
    }


def _post(url, payload):
    headers = {"Content-Type": "application/json"}
    if key := (os.getenv("OCR_API_KEY") or os.getenv("RUNPOD_API_KEY")):
        headers["Authorization"] = "Bearer " + key
    with urlopen(
        Request(url, json.dumps(payload).encode(), headers),
        timeout=int(os.getenv("OCR_HTTP_TIMEOUT", "600")),
    ) as response:
        choice = json.loads(response.read(8_000_000))["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("Truncated OCR output")
    return choice["message"]["content"]


@lru_cache(maxsize=1)
def _load(model):
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    net = AutoModelForImageTextToText.from_pretrained(
        model, dtype=torch.bfloat16, device_map="auto"
    )
    return AutoProcessor.from_pretrained(model), net.eval()


def _local(model, png):
    processor, net = _load(model)
    image = Image.open(BytesIO(png)).convert("RGB")
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": image},
                {"type": "text", "text": PROMPT},
            ],
        }
    ]
    inputs = processor.apply_chat_template(
        messages,
        add_generation_prompt=True,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
    ).to(net.device)
    output = net.generate(**inputs, do_sample=False, max_new_tokens=8192)
    return processor.decode(
        output[0, inputs.input_ids.shape[1] :], skip_special_tokens=False
    )


class GraniteOcrClient:
    def __init__(self, backend=None, *, fixtures=None, model_id=None):
        self.backend = OcrBackend(backend or os.getenv("OCR_BACKEND", "replay"))
        default = MODEL + "-mlx" if self.backend == OcrBackend.MLX else MODEL
        self.model_id = model_id or os.getenv("OCR_MODEL_ID", default)
        self.fixtures = fixtures or {}

    async def process_page(self, page: OcrPageInput) -> OcrPageOutput:
        png = page.image_png_bytes
        if self.backend == OcrBackend.REPLAY:
            digest = sha256(png).hexdigest()
            if digest not in self.fixtures:
                raise ReplayMiss(f"No replay for page {page.page_number}: {digest}")
            raw = self.fixtures[digest]
        elif self.backend == OcrBackend.TRANSFORMERS:
            raw = await asyncio.to_thread(_local, self.model_id, png)
        else:
            raw = await asyncio.to_thread(_remote, self.backend, self.model_id, png)
        blocks = await asyncio.to_thread(blocks_from_doclang, raw, page)
        return OcrPageOutput(page.page_number, raw, blocks, self.model_id)
