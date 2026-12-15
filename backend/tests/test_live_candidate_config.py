"""Verify opt-in remote policy forwarding and processor secret isolation."""
from __future__ import annotations

from pathlib import Path

from backend.capabilities import FORBIDDEN_ENV

INDEX_TS = Path(__file__).resolve().parents[2] / "infra/cloudflare/src/index.ts"


def test_processor_forbids_remote_inference_and_ocr_keys():
    for key in ("ADVISORY_REMOTE_KEY", "DURABLE_OCR_REMOTE_KEY", "DURABLE_OCR_CROSSCHECK_KEY"):
        assert key in FORBIDDEN_ENV


def test_worker_forwards_remote_vars_only_to_engine_not_processor():
    src = INDEX_TS.read_text()
    engine_block = src.split("export class LedgerAIEngineContainer")[1].split("export class OnlyOfficeContainer")[0]
    proc_block = src.split("export class LedgerProcessorContainer")[1].split("export class MatterCoordinatorDO")[0]
    for key in (
        "ALLOW_REMOTE_POLICY",
        "ADVISORY_REMOTE_KEY",
        "ADVISORY_REMOTE_MICROS_PER_TOKEN",
        "DURABLE_OCR_REMOTE_KEY",
        "DURABLE_OCR_REMOTE_HOST",
        "DURABLE_OCR_REMOTE_PATH",
        "DURABLE_OCR_REMOTE_REVISION",
        "DURABLE_OCR_REMOTE_MICROS_PER_TOKEN",
        "DURABLE_OCR_CROSSCHECK_KEY",
    ):
        assert key in engine_block
        assert key not in proc_block
