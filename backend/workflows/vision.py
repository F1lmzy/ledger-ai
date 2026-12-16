"""Operator-pinned, single-attempt Granite transport, outside the parser."""

import json
import os
import re

import httpx

from backend.core.ingest.ocr import MODEL, granite_request
from backend.provider_defaults import DEFAULTS

from .gateway import Denied

TOKENS = 32768  # Deployment context ceiling, inclusive of 8192 output tokens.


class LiveUnavailable(RuntimeError):
    pass


def settings(mode):
    if mode not in ("private", "remote"):
        raise Denied
    prefix = "DURABLE_OCR_" + mode.upper()
    runpod_ep = os.getenv("RUNPOD_ENDPOINT_ID", "").strip() if mode == "remote" else ""
    default_host = DEFAULTS.runpod_host if runpod_ep else ""
    if mode == "private":
        default_host = DEFAULTS.private_host
    host = os.getenv(prefix + "_HOST") or default_host
    path = (os.getenv(prefix + "_PATH") or (f"/v2/{runpod_ep}/openai" if runpod_ep else "")).rstrip("/")
    revision = os.getenv(prefix + "_REVISION") or (DEFAULTS.runpod_revision if runpod_ep else "")
    key = os.getenv(prefix + "_KEY") or (os.getenv("RUNPOD_API_KEY") if runpod_ep else None)
    rate = os.getenv(prefix + "_MICROS_PER_TOKEN") or (
        str(DEFAULTS.runpod_micros_per_token) if runpod_ep else ""
    )
    if not (
        re.fullmatch(r"[A-Za-z0-9.-]+", host)
        and re.fullmatch(r"(?:/[A-Za-z0-9][A-Za-z0-9_-]{0,63}){0,6}", path)
        and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", revision)
        and key and re.fullmatch(r"[1-9][0-9]{0,7}", rate)
    ):
        raise LiveUnavailable
    return host + path, revision, key, int(rate)


async def post(host, key, payload):
    http_timeout = max(5, min(240, int(os.getenv("DURABLE_OCR_HTTP_TIMEOUT", "55"))))
    async with httpx.AsyncClient(trust_env=False, timeout=http_timeout) as client:
        async with client.stream(
            "POST", f"https://{host}/v1/chat/completions",
            headers={"Authorization": "Bearer " + key}, json=payload,
        ) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 8_000_000:
                    raise LiveUnavailable
            return json.loads(body)


async def infer(policy, png, authorize, send=None):
    host, _, key, _ = settings(policy.ocr)
    if await authorize() != policy:
        raise Denied
    model_id = os.getenv("OCR_MODEL_ID", "").strip() or MODEL
    try:
        result = await (send or post)(host, key, granite_request(model_id, png))
        usage = result["usage"]["total_tokens"]
        choice = result["choices"][0]
        raw = choice["message"]["content"]
        if (
            type(usage) is not int or not 0 < usage <= TOKENS
            or choice["finish_reason"] != "stop"
            or not isinstance(raw, str) or not 0 < len(raw.encode()) <= 4_000_000
            or "\x00" in raw
        ):
            raise LiveUnavailable
        return raw, usage
    except Exception:
        raise LiveUnavailable from None
