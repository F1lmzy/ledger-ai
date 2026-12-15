"""Digest-bound raw responses; called only in the isolated index child."""

from hashlib import sha256

from backend.core.ingest.ocr import MODEL, blocks_from_doclang
from packages.contracts import OcrPageOutput


class LiveUnavailable(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


class Transcripts:
    backend = "vllm"

    def __init__(self, results):
        self.results = results

    async def process_page(self, page):
        digest = sha256(page.image_png_bytes).hexdigest()
        entry = self.results.get(digest, {})
        if entry.get("error") == "budget":
            raise BudgetExceeded
        if not entry.get("raw"):
            raise LiveUnavailable
        raw = entry["raw"]
        blocks = blocks_from_doclang(raw, page)
        return OcrPageOutput(page.page_number, raw, blocks, MODEL + "@" + entry["revision"])
