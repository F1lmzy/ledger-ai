"""Canonical SQL migration loader and deterministic hashing helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_MIGRATION_PATH = REPO_ROOT / "migrations" / "001_init.sql"


def load_init_migration_sql() -> str:
    """Return the frozen migrations/001_init.sql DDL text."""

    return INIT_MIGRATION_PATH.read_text(encoding="utf-8")


def sha256_bytes(data: bytes) -> str:
    """Return lowercase 64-char hex SHA-256 digest of raw bytes."""

    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Return lowercase 64-char hex SHA-256 digest of UTF-8 text."""

    return sha256_bytes(text.encode("utf-8"))


def canonical_payload_hash(payload: dict[str, Any]) -> str:
    """Compute stable SHA-256 over a JSON-serializable payload dict."""

    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return sha256_text(serialized)


def compute_idempotency_key(
    *,
    workflow_id: str,
    section_id: str,
    anchor_id: UUID | str,
    payload_hash: str,
) -> str:
    """Canonical edit_ledger idempotency key: sha256(workflow_id, section_id, anchor_id, payload_hash)."""

    joined = "|".join([workflow_id, section_id, str(anchor_id), payload_hash])
    return sha256_text(joined)
