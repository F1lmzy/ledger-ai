"""Candidate identity and machine-readable evidence manifest validator (7B.1)."""
from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

LOCKFILES = (
    "backend/requirements.txt",
    "frontend/package-lock.json",
    "infra/cloudflare/package-lock.json",
)
EVALUATOR_PATHS = (
    "evals/drafting",
    "evals/phase3.py",
    "evals/financing.py",
    "evals/approval.py",
    "evals/recovery6b.py",
    "evals/observability_demo.py",
    "evals/certify",
)
TestMode = Literal[
    "offline", "simulated", "local_durable", "hosted_candidate", "live_authorized", "read_only_inventory"
]
Outcome = Literal["PASS", "FAIL", "BLOCKED", "ERROR", "DISABLED"]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_path(path: Path) -> str:
    if path.is_file():
        return sha256_bytes(path.read_bytes())
    h = hashlib.sha256()
    for child in sorted(p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        rel = child.relative_to(path).as_posix()
        h.update(rel.encode() + b"\0" + child.read_bytes() + b"\0")
    return h.hexdigest()


class BuildIdentity(BaseModel):
    role: Literal["baseline", "candidate"]
    git_sha: str
    git_tree: str
    dirty: bool = False
    lockfiles: dict[str, str] = Field(default_factory=dict)
    migrations: dict[str, str] = Field(default_factory=dict)
    runtime_grants_sha256: str = ""
    worker_version: str | None = None
    engine_digest: str | None = None
    processor_digest: str | None = None
    config_profile: str
    evaluator_revisions: dict[str, str] = Field(default_factory=dict)


class CheckEvidence(BaseModel):
    check_id: str
    git_sha: str
    git_tree: str
    evaluator_revision: str
    test_mode: TestMode
    timestamp: str
    outcome: Outcome
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    engine_digest: str | None = None
    processor_digest: str | None = None
    notes: str = ""


class EvidenceManifest(BaseModel):
    schema_version: int = 1
    baseline: BuildIdentity
    candidate: BuildIdentity
    checks: list[CheckEvidence] = Field(default_factory=list)


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def capture_identity(
    root: Path,
    *,
    role: Literal["baseline", "candidate"],
    config_profile: str,
    worker_version: str | None = None,
    engine_digest: str | None = None,
    processor_digest: str | None = None,
) -> BuildIdentity:
    root = Path(root)
    lockfiles = {rel: hash_path(root / rel) for rel in LOCKFILES if (root / rel).exists()}
    migrations = {
        p.name: hash_path(p)
        for p in sorted((root / "migrations").glob("*.sql"))
    } if (root / "migrations").is_dir() else {}
    grants = root / "infra/runtime.sql"
    eval_revs = {rel: hash_path(root / rel) for rel in EVALUATOR_PATHS if (root / rel).exists()}
    return BuildIdentity(
        role=role,
        git_sha=_git(root, "rev-parse", "HEAD"),
        git_tree=_git(root, "rev-parse", "HEAD^{tree}"),
        dirty=bool(_git(root, "status", "--porcelain")),
        lockfiles=lockfiles,
        migrations=migrations,
        runtime_grants_sha256=hash_path(grants) if grants.exists() else "",
        worker_version=worker_version,
        engine_digest=engine_digest,
        processor_digest=processor_digest,
        config_profile=config_profile,
        evaluator_revisions=eval_revs,
    )


def validate_manifest(
    manifest: EvidenceManifest,
    *,
    mandatory_checks: tuple[str, ...] = (),
    max_age_hours: float = 24.0,
    now: datetime | None = None,
) -> list[str]:
    errors: list[str] = []
    cand = manifest.candidate
    if manifest.baseline.role != "baseline" or cand.role != "candidate":
        errors.append("invalid_identity_roles")
    if cand.dirty:
        errors.append("dirty_candidate_tree")
    if not cand.migrations or not cand.runtime_grants_sha256:
        errors.append("missing_schema_or_grants_checksum")
    ref_time = now or datetime.now(timezone.utc)
    eval_values = set(cand.evaluator_revisions.values())
    seen: dict[str, CheckEvidence] = {}
    for chk in manifest.checks:
        seen[chk.check_id] = chk
        if chk.git_sha != cand.git_sha or chk.git_tree != cand.git_tree:
            errors.append(f"mixed_build:{chk.check_id}")
        if chk.engine_digest and cand.engine_digest and chk.engine_digest != cand.engine_digest:
            errors.append(f"mixed_engine_digest:{chk.check_id}")
        if chk.processor_digest and cand.processor_digest and chk.processor_digest != cand.processor_digest:
            errors.append(f"mixed_processor_digest:{chk.check_id}")
        if eval_values and chk.evaluator_revision not in eval_values:
            errors.append(f"stale_evaluator:{chk.check_id}")
        try:
            ts = datetime.fromisoformat(chk.timestamp.replace("Z", "+00:00"))
        except ValueError:
            errors.append(f"invalid_timestamp:{chk.check_id}")
            continue
        age = ref_time - ts
        if age > timedelta(hours=max_age_hours) or age < -timedelta(minutes=5):
            errors.append(f"stale_result:{chk.check_id}")
    for req in mandatory_checks:
        if req not in seen:
            errors.append(f"missing_mandatory:{req}")
        elif seen[req].outcome != "PASS":
            errors.append(f"mandatory_not_pass:{req}:{seen[req].outcome}")
    return errors
