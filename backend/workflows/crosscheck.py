"""Single-attempt text-only cross-check on a cropped evidence PNG."""

import asyncio
import base64
import json
import os
import re
import time

import httpx

from backend import telemetry as tel
from backend.provider_defaults import DEFAULTS

from .gateway import Denied
from .vision import TOKENS, LiveUnavailable

CROP_MAX_BYTES = 2_000_000
CROP_MAX_TOKENS = 4096
TEXT_MAX_CHARS = 2000
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PROMPT = (
    "Transcribe the exact text in this cropped document image. "
    "Return only the verbatim text. Preserve exact digits, punctuation, "
    "currency symbols, and capitalization. Do not explain."
)


def settings(mode):
    if mode not in ("private", "remote"):
        raise Denied
    explicit_key = os.getenv("DURABLE_OCR_CROSSCHECK_KEY") or ""
    opencode_key = (
        ""
        if explicit_key or mode != "remote"
        else (os.getenv("OPENCODE_GO_API_KEY") or os.getenv("OPENCODE_API_KEY") or "")
    )
    use_opencode = bool(opencode_key)
    if mode == "private":
        host = os.getenv("DURABLE_OCR_PRIVATE_CROSSCHECK_HOST") or DEFAULTS.private_host
        path = os.getenv("DURABLE_OCR_PRIVATE_CROSSCHECK_PATH", "").rstrip("/")
    else:
        host = os.getenv("DURABLE_OCR_CROSSCHECK_HOST") or (
            DEFAULTS.opencode_host if use_opencode else DEFAULTS.deepseek_host
        )
        path = (os.getenv("DURABLE_OCR_CROSSCHECK_PATH") or (
            DEFAULTS.opencode_path if use_opencode else ""
        )).rstrip("/")
    model = os.getenv("DURABLE_OCR_CROSSCHECK_MODEL") or (
        DEFAULTS.opencode_model if use_opencode else DEFAULTS.crosscheck_model
    )
    revision = os.getenv("DURABLE_OCR_CROSSCHECK_REVISION") or DEFAULTS.crosscheck_revision
    key = explicit_key or opencode_key
    if not (
        re.fullmatch(r"[A-Za-z0-9.-]+", host)
        and re.fullmatch(r"(?:/[A-Za-z0-9][A-Za-z0-9_-]{0,63}){0,6}", path)
        and re.fullmatch(r"[A-Za-z0-9._/:-]{1,128}", model)
        and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", revision)
        and key
    ):
        raise LiveUnavailable
    return host + path, model, revision, key


def payload(model, png):
    if not png or len(png) > CROP_MAX_BYTES or not png.startswith(PNG_MAGIC):
        raise LiveUnavailable
    encoded = base64.b64encode(png).decode("ascii")
    return {
        "model": model,
        "temperature": 0.0,
        "max_tokens": CROP_MAX_TOKENS,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
                    {"type": "text", "text": PROMPT},
                ],
            }
        ],
    }


async def post(endpoint, key, body):
    headers = {"Authorization": "Bearer " + key}
    if endpoint.partition("/")[0] == DEFAULTS.opencode_host:
        headers["x-opencode-session"] = "ledger-ocr-crosscheck"
    async with httpx.AsyncClient(trust_env=False, timeout=45) as client:
        async with client.stream(
            "POST", f"https://{endpoint}/v1/chat/completions",
            headers=headers, json=body,
        ) as response:
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > 1_000_000:
                    raise LiveUnavailable
            return json.loads(raw)


_TYPO_MAP = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u00a0": " ",
})


def compare(original, checked):
    left = " ".join(original.translate(_TYPO_MAP).split())
    right = " ".join(checked.translate(_TYPO_MAP).split())
    return "match" if left == right else "mismatch"


async def verify_crop(policy, png, original, authorize, send=None):
    endpoint, model, revision, key = settings(policy.ocr)
    if await authorize() != policy:
        raise Denied
    body = payload(model, png)
    started = time.monotonic()
    tel.metrics.inc("ledger_inference_billable_attempts_total", work_kind="crop_crosscheck")
    try:
        result = await (send or post)(endpoint, key, body)
        usage = result["usage"]["total_tokens"]
        choice = result["choices"][0]
        text = choice["message"]["content"]
        if (
            type(usage) is not int or not 0 < usage <= TOKENS
            or choice["finish_reason"] != "stop"
            or not isinstance(text, str) or "\x00" in text
        ):
            raise LiveUnavailable
        cleaned = text.strip()
        if not 0 < len(cleaned) <= TEXT_MAX_CHARS:
            raise LiveUnavailable
        verdict = compare(original, cleaned)
        # Never report a model match as human confirmation.
        r_state = "crosscheck_match" if verdict == "match" else "crosscheck_mismatch"
        tel.metrics.inc("ledger_inference_tokens_total", usage, work_kind="crop_crosscheck")
        tel.metrics.inc("ledger_reading_states_total", reading_state=r_state)
        tel.emit("ocr.crosscheck", "ok", duration_ms=(time.monotonic() - started) * 1000.0,
                 work_kind="crop_crosscheck", reading_state=r_state, fields={"tokens": usage})
        return dict(
            status=verdict, text=cleaned,
            model=model, revision=revision, tokens=usage,
        )
    except Exception as exc:
        reason = f"HTTP_{exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
        tel.emit("ocr.crosscheck", "dependency_error",
                 duration_ms=(time.monotonic() - started) * 1000.0, work_kind="crop_crosscheck",
                 reason=reason)
        raise LiveUnavailable from None


async def verify_crops(policy, crops, authorize, *, concurrency=None, send=None):
    """Run bounded parallel cross-checks; individual failures never abort siblings."""
    limit = max(1, min(12, int(concurrency or os.getenv("CROSSCHECK_CONCURRENCY", "6"))))
    sem = asyncio.Semaphore(limit)

    async def one_crop(entry):
        span_id, doc_id, pin, text, png = entry
        async with sem:
            res = await verify_crop(policy, png, text, authorize, send=send)
            return span_id, doc_id, pin, res

    outcomes = await asyncio.gather(*(one_crop(c) for c in crops), return_exceptions=True)
    verified = []
    failed = 0
    for item in outcomes:
        if isinstance(item, Exception):
            failed += 1
        else:
            verified.append(item)
    return verified, failed
