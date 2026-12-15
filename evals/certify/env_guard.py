"""Protected release-ref pinning and local dotenv isolation guards (7B.3)."""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from pathlib import Path

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
PROTECTED_RELEASE_RE = re.compile(r"^refs/(heads/release/[A-Za-z0-9._-]+|tags/rc-[A-Za-z0-9._-]+)$")
HOSTED_KEYS = (
    "DATABASE_URL", "OWNER_URL", "R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID",
    "PUBLIC_URL", "ACCESS_AUD", "ACCESS_ISSUER", "STEP_TOKEN", "WORKFLOW_TOKEN",
    "PROCESSOR_TOKEN", "DEEPSEEK_API_KEY", "LLM_API_KEY", "RUNPOD_API_KEY",
    "DURABLE_OCR_REMOTE_KEY", "DURABLE_OCR_PRIVATE_KEY",
    "ADVISORY_REMOTE_KEY", "ADVISORY_PRIVATE_KEY",
)


def is_protected_ref(ref: str) -> bool:
    if ref == "refs/heads/main":
        return True
    if ".." in ref or not PROTECTED_RELEASE_RE.fullmatch(ref):
        return False
    return True


def verify_candidate_pin(ref: str, actual_sha: str, requested_sha: str) -> None:
    if not is_protected_ref(ref):
        raise ValueError(f"Untrusted ref for protected private runner: {ref}")
    if not SHA_RE.fullmatch(actual_sha) or not SHA_RE.fullmatch(requested_sha):
        raise ValueError("Candidate SHA must be a full 40-character lowercase hex digest")
    if actual_sha != requested_sha:
        raise ValueError(f"Pinned SHA mismatch: actual={actual_sha} requested={requested_sha}")


def isolated_test_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    for key in HOSTED_KEYS:
        env.pop(key, None)
    env.update(
        EVAL_MODE="offline",
        STORAGE_MODE="local",
        LLM_PROVIDER="replay",
        OCR_BACKEND="replay",
        LEDGER_ENV="local",
        USE_DURABLE_WORKFLOWS="0",
    )
    return env


@contextmanager
def ignore_local_dotenv(workdir: Path | None = None):
    """Ensure local .env files never select hosted services during test runs."""
    prev = dict(os.environ)
    clean = isolated_test_env(prev)
    os.environ.clear()
    os.environ.update(clean)
    try:
        if workdir is not None:
            for name in (".env", ".env.local", ".env.recovery.local"):
                candidate = Path(workdir) / name
                if candidate.exists() and "supabase.co" in candidate.read_text(errors="ignore"):
                    assert "DATABASE_URL" not in os.environ
        yield os.environ
    finally:
        os.environ.clear()
        os.environ.update(prev)
