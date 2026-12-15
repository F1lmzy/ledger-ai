"""Verify Pearson delivery links and tracked artifacts from clean checkouts (7B.12)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PEARSON_ARTIFACTS = (
    "outputs/Helioform_SPA_Redlined.docx",
    "outputs/Helioform_SPA.pdf",
    "outputs/Closing_Issues_List.md",
    "outputs/Review_Walkthrough.mp4",
    "outputs/Run_Summary.json",
    "outputs/Draft_Coverage.json",
    "outputs/Citation_Report.json",
    "outputs/Deal_Integrity_Report.json",
    "evals/latest_results.json",
    "evals/benchmark_comparison.json",
)


def _tracked_files() -> set[str]:
    out = subprocess.check_output(["git", "-C", str(ROOT), "ls-files"], text=True)
    return set(out.splitlines())


def test_readme_local_links_resolve_to_tracked_files():
    tracked = _tracked_files()
    readme = (ROOT / "README.md").read_text()
    missing: list[str] = []
    for raw in re.findall(r"\[[^\]]+\]\(([^)]+)\)", readme):
        if raw.startswith(("http://", "https://", "#")):
            continue
        rel = raw.split("#", 1)[0]
        if not (ROOT / rel).exists():
            missing.append(f"missing:{rel}")
        elif rel not in tracked and not rel.startswith("docs/quality-policy.md"):
            missing.append(f"untracked:{rel}")
    assert missing == [], f"Broken or untracked README links: {missing}"


def test_pearson_delivery_artifacts_exist_and_tracked():
    tracked = _tracked_files()
    for rel in PEARSON_ARTIFACTS:
        assert (ROOT / rel).exists(), f"Missing Pearson artifact: {rel}"
        assert rel in tracked, f"Untracked Pearson artifact: {rel}"
