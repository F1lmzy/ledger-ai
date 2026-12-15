"""Unit tests for candidate identity and manifest rejection rules (7B.1)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from evals.certify.manifest import (
    BuildIdentity,
    CheckEvidence,
    EvidenceManifest,
    capture_identity,
    validate_manifest,
)

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def _sample_manifest() -> EvidenceManifest:
    base = BuildIdentity(
        role="baseline", git_sha="4" * 40, git_tree="a" * 40, config_profile="serving_phase3",
        migrations={"004_access.sql": "m4"}, runtime_grants_sha256="g0",
    )
    cand = BuildIdentity(
        role="candidate", git_sha="2" * 40, git_tree="b" * 40, config_profile="synthetic_pilot",
        migrations={"009_approval.sql": "m9", "010_recovery.sql": "m10"},
        runtime_grants_sha256="g1", engine_digest="sha256:" + "e" * 64,
        processor_digest="sha256:" + "p" * 64, evaluator_revisions={"evals/drafting": "ev1"},
    )
    chk = CheckEvidence(
        check_id="public_drafting", git_sha="2" * 40, git_tree="b" * 40,
        evaluator_revision="ev1", test_mode="offline", timestamp=NOW.isoformat(),
        outcome="PASS", artifact_hashes={"drafting.json": "d1"},
        engine_digest=cand.engine_digest, processor_digest=cand.processor_digest,
    )
    return EvidenceManifest(baseline=base, candidate=cand, checks=[chk])


def test_valid_manifest_passes():
    m = _sample_manifest()
    assert validate_manifest(m, mandatory_checks=("public_drafting",), now=NOW) == []


def test_rejects_stale_result_and_evaluator():
    m = _sample_manifest()
    m.checks[0].timestamp = (NOW - timedelta(hours=30)).isoformat()
    m.checks[0].evaluator_revision = "old_eval"
    errs = validate_manifest(m, mandatory_checks=("public_drafting",), max_age_hours=24, now=NOW)
    assert "stale_result:public_drafting" in errs
    assert "stale_evaluator:public_drafting" in errs


def test_rejects_mixed_build_and_digests():
    m = _sample_manifest()
    m.checks[0].git_sha = "9" * 40
    m.checks[0].engine_digest = "sha256:" + "f" * 64
    errs = validate_manifest(m, now=NOW)
    assert "mixed_build:public_drafting" in errs
    assert "mixed_engine_digest:public_drafting" in errs


def test_rejects_missing_and_blocked_mandatory_checks():
    m = _sample_manifest()
    m.checks[0].outcome = "BLOCKED"
    errs = validate_manifest(m, mandatory_checks=("public_drafting", "hosted_restore"), now=NOW)
    assert "mandatory_not_pass:public_drafting:BLOCKED" in errs
    assert "missing_mandatory:hosted_restore" in errs


def test_capture_identity_reads_repo_checksums():
    root = Path(__file__).resolve().parents[2]
    ident = capture_identity(root, role="candidate", config_profile="pearson_package")
    assert len(ident.git_sha) == 40 and len(ident.git_tree) == 40
    assert "010_recovery.sql" in ident.migrations
    assert ident.runtime_grants_sha256 and "backend/requirements.txt" in ident.lockfiles
