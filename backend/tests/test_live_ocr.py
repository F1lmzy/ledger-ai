"""Live RunPod Granite OCR integration tests (skipped when RunPod is not configured)."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from dotenv import load_dotenv

load_dotenv(override=False)

HAS_RUNPOD = bool(os.getenv("RUNPOD_ENDPOINT_ID") and os.getenv("RUNPOD_API_KEY"))


@pytest.mark.skipif(not HAS_RUNPOD, reason="Requires RUNPOD_ENDPOINT_ID and RUNPOD_API_KEY")
@pytest.mark.asyncio
async def test_live_runpod_ocr_and_citation_gate():
    from backend.core.evidence import CitationGate
    from backend.core.ingest import GraniteOcrClient, ingest_document
    from backend.core.ingest.ocr import blocks_from_doclang
    from backend.core.ingest.pdf import render_page
    from backend.core.ingest.tests.test_scans import mixed
    from backend.workflows.policy import Policy
    from backend.workflows.vision import infer
    from packages.contracts import CitationRef, ExtractionMode

    data = mixed()
    page = render_page(data, 2)

    # 1. Verify durable vision transport against RunPod Serverless.
    policy = Policy(org="Alder", revision=1, text="remote", ocr="remote")

    async def authorize():
        return policy

    raw, usage = await infer(policy, page.image_png_bytes, authorize)
    assert usage > 0
    blocks = blocks_from_doclang(raw, page)
    assert blocks and any("Ava Moss" in b.text or "18," in b.text for b in blocks)

    # 2. Verify full ingest_document with GraniteOcrClient("vllm") and CitationGate.
    client = GraniteOcrClient("vllm")
    item = await ingest_document(data, filename="scan.pdf", version_id=uuid4(), ocr_client=client)
    ocr_spans = [
        s for s in item.spans if s.extraction_mode == ExtractionMode.GRANITE_DOCLING_OCR
    ]
    assert ocr_spans, f"Expected live OCR spans, inventory={item.inventory}"
    span = ocr_spans[0]
    assert span.locator.crop_blob_sha256 in item.artifacts
    quote = span.text.split()[0]
    ref = CitationRef(span_id=span.id, verbatim_quote=quote)
    decision = CitationGate().verify_citation(ref, span)
    assert decision.allowed


HAS_OPENCODE = bool(os.getenv("OPENCODE_GO_API_KEY") or os.getenv("OPENCODE_API_KEY"))


@pytest.mark.skipif(not HAS_OPENCODE, reason="Requires OPENCODE_GO_API_KEY or OPENCODE_API_KEY")
@pytest.mark.asyncio
async def test_live_opencode_go_vision_crosscheck():
    from backend.core.ingest.pdf import render_page
    from backend.core.ingest.tests.test_scans import mixed
    from backend.workflows.crosscheck import verify_crop
    from backend.workflows.policy import Policy

    png = render_page(mixed(), 2).image_png_bytes
    policy = Policy(org="Alder", revision=1, text="remote", ocr="remote")

    async def authorize():
        return policy

    res = await verify_crop(policy, png, "Ava Moss May 12, 2031 $18,250 $18,520", authorize)
    assert res["model"] == "deepseek-v4.1-flash"
    assert res["status"] in ("match", "mismatch")
    assert "Ava Moss" in res["text"] and "$18,250" in res["text"]
