"""Select pre-vetted passive copies for supplied active PDFs.

The original bytes are never rewritten.  A manifest records each original
SHA-256, the approved static copy and how it was produced.  Unknown active
PDFs are still rejected by the processor policy.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from backend.pdf_policy import validate_pdf


def static_root() -> Path:
    configured = os.getenv("STATIC_SOURCES_DIR")
    if configured:
        return Path(configured).resolve()
    return Path(__file__).resolve().parent.parent / "docs" / "static-sources"


@lru_cache(maxsize=4)
def _manifest(root: str) -> dict[str, dict[str, Any]]:
    path = Path(root) / "approved.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text())
    if data.get("version") != 1:
        raise ValueError("Unsupported static-source manifest")
    return {entry["original"]["sha256"]: entry for entry in data["entries"]}


@lru_cache(maxsize=8)
def _read_static(root: str, filename: str, digest: str, size: int) -> bytes:
    directory = Path(root).resolve()
    path = (directory / filename).resolve()
    if path.parent != directory:
        raise ValueError("Invalid static-source path")
    data = path.read_bytes()
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError("Static-source digest mismatch")
    validate_pdf(data)
    return data


@dataclass(frozen=True)
class StaticCopy:
    data: bytes
    provenance: dict[str, Any]


def select_static_copy(data: bytes, filename: str) -> StaticCopy | None:
    """Return the approved passive copy only for a listed active original."""
    if not filename.lower().endswith(".pdf"):
        return None
    digest = sha256(data).hexdigest()
    root = str(static_root())
    entry = _manifest(root).get(digest)
    if entry is None:
        return None
    # An ordinary passive PDF needs no substitution even if a hash ever matched.
    try:
        validate_pdf(data)
    except Exception:
        pass
    else:
        return None
    copy = entry["static_copy"]
    static_data = _read_static(
        root, copy["filename"], copy["sha256"], int(copy["byte_size"])
    )
    provenance = {
        "selector": "approved-static-source",
        "reason": entry["reason"],
        "method": entry["method"],
        "text_check": entry.get("text_check"),
        "original": dict(entry["original"]),
        "readable_copy": dict(copy),
    }
    return StaticCopy(static_data, provenance)
