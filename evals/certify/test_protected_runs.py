"""Tests for protected release-ref gating and local dotenv isolation (7B.3)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from evals.certify.env_guard import (
    ignore_local_dotenv,
    is_protected_ref,
    isolated_test_env,
    verify_candidate_pin,
)

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/phase3.yml"


def _eval_gh_if(expr: str, event_name: str, ref: str) -> bool:
    if event_name != "workflow_dispatch":
        return False
    return (
        ref == "refs/heads/main"
        or ref.startswith("refs/heads/release/")
        or ref.startswith("refs/tags/rc-")
    )


def test_workflow_protected_ref_and_pin_enforcement():
    wf = yaml.safe_load(WORKFLOW.read_text())
    job = wf["jobs"]["private-regression"]
    expr = job["if"]
    assert "workflow_dispatch" in expr
    assert "refs/heads/release/" in expr and "refs/tags/rc-" in expr
    assert job["environment"] == "authorized-offline-corpus"
    assert job["steps"][0]["with"]["ref"] == "${{ github.sha }}"
    run_text = "\n".join(str(s.get("run", "")) for s in job["steps"])
    assert "verify_candidate_pin" in run_text
    assert run_text.index("make eval-docker") < run_text.index("make eval-reliability")
    assert run_text.index("make eval-reliability") < run_text.index("--helioform")
    for untrusted in ("refs/heads/dev", "refs/heads/feature/x", "refs/pull/12/merge"):
        assert not _eval_gh_if(expr, "workflow_dispatch", untrusted)
        assert not is_protected_ref(untrusted)
    for trusted in ("refs/heads/main", "refs/heads/release/7b-rc1", "refs/tags/rc-7b.1"):
        assert _eval_gh_if(expr, "workflow_dispatch", trusted)
        assert is_protected_ref(trusted)


def test_verify_candidate_pin_rejects_untrusted_or_mismatched():
    sha = "a" * 40
    verify_candidate_pin("refs/heads/release/7b-rc1", sha, sha)
    with pytest.raises(ValueError, match="Untrusted ref"):
        verify_candidate_pin("refs/heads/feature/test", sha, sha)
    with pytest.raises(ValueError, match="Untrusted ref"):
        verify_candidate_pin("refs/heads/release/../main", sha, sha)
    with pytest.raises(ValueError, match="mismatch"):
        verify_candidate_pin("refs/tags/rc-7b", sha, "b" * 40)


def test_local_dotenv_cannot_select_hosted_services(tmp_path):
    (tmp_path / ".env").write_text(
        "DATABASE_URL=postgresql://user:pass@aws-0-eu-west-1.pooler.supabase.com:6543/postgres\n"
        "R2_ENDPOINT=https://acct.r2.cloudflarestorage.com\n"
        "DEEPSEEK_API_KEY=sk-live-secret\n"
    )
    dirty = {
        "DATABASE_URL": "postgresql://hosted.supabase.co/postgres",
        "R2_ENDPOINT": "https://acct.r2.cloudflarestorage.com",
        "DEEPSEEK_API_KEY": "sk-secret",
    }
    clean = isolated_test_env(dirty)
    assert "DATABASE_URL" not in clean and "R2_ENDPOINT" not in clean and "DEEPSEEK_API_KEY" not in clean
    assert clean["EVAL_MODE"] == "offline" and clean["STORAGE_MODE"] == "local"
    with ignore_local_dotenv(tmp_path) as env:
        assert "DATABASE_URL" not in env
        assert os.environ["LLM_PROVIDER"] == "replay"
