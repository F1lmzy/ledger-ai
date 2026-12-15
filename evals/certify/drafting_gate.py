"""Public and private drafting quality gate validator and baseline comparator (7B.4)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from evals.drafting.__main__ import CODES, PUBLIC

DEV_BASELINE = {
    "juniper": {"material": (3, 3), "instances": (2, 2), "unscored": 0, "unexpected": 0},
    "quarry": {"material": (4, 4), "instances": (3, 3), "unscored": 0, "unexpected": 0},
}


def validate_drafting_report(
    report: dict,
    *,
    requested: tuple[str, ...] = PUBLIC,
    baseline: dict | None = DEV_BASELINE,
) -> dict:
    errors: list[str] = []
    if report.get("version") != 1 or not isinstance(report.get("mode"), str):
        return {"status": "ERROR", "exit_code": CODES["ERROR"], "errors": ["invalid_schema"], "cases": {}}
    raw_cases = report.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        return {"status": "ERROR", "exit_code": CODES["ERROR"], "errors": ["empty_cases"], "cases": {}}

    by_name = {c.get("name"): c for c in raw_cases if isinstance(c, dict) and c.get("name")}
    summary: dict[str, dict] = {}
    worst = 0
    for name in requested:
        row = by_name.get(name)
        if row is None:
            errors.append(f"missing_case:{name}")
            worst = max(worst, CODES["ERROR"])
            continue
        status = row.get("status", "ERROR")
        if status not in CODES:
            errors.append(f"invalid_status:{name}:{status}")
            worst = max(worst, CODES["ERROR"])
            continue
        worst = max(worst, CODES[status])
        if status in ("BLOCKED", "ERROR"):
            errors.append(f"case_{status.lower()}:{name}:{row.get('reason', '')}")
            summary[name] = {"status": status, "reason": row.get("reason", "")}
            continue
        mat = row.get("material_recall") or {}
        inst = row.get("instance_coverage") or {}
        unscored = sum((row.get("unscored") or {}).values())
        unexpected = len(row.get("unexpected_changes") or [])
        m_num, m_den = int(mat.get("numerator", 0)), int(mat.get("denominator", 0))
        i_num, i_den = int(inst.get("numerator", 0)), int(inst.get("denominator", 0))
        if m_den <= 0 or i_den <= 0:
            errors.append(f"empty_denominator:{name}")
            worst = max(worst, CODES["ERROR"])
        if unscored > 0:
            errors.append(f"unscored_observations:{name}:{unscored}")
            worst = max(worst, CODES["QUALITY_FAIL"])
        if unexpected > 0:
            errors.append(f"unexpected_changes:{name}:{unexpected}")
            worst = max(worst, CODES["QUALITY_FAIL"])
        regressed = False
        if baseline and name in baseline:
            bm_num, bm_den = baseline[name]["material"]
            bi_num, bi_den = baseline[name]["instances"]
            if (m_num, m_den) != (bm_num, bm_den) or (i_num, i_den) != (bi_num, bi_den):
                regressed = True
                errors.append(f"baseline_mismatch:{name}:{m_num}/{m_den},{i_num}/{i_den}")
                worst = max(worst, CODES["QUALITY_FAIL"])
        summary[name] = {
            "status": status,
            "material": f"{m_num}/{m_den}",
            "instances": f"{i_num}/{i_den}",
            "unscored": unscored,
            "unexpected": unexpected,
            "matches_dev_baseline": not regressed if (baseline and name in baseline) else None,
        }

    inv = {v: k for k, v in CODES.items()}
    final_status = inv[worst] if not errors or worst > 0 else "ERROR"
    return {
        "status": final_status,
        "exit_code": CODES[final_status],
        "mode": report["mode"],
        "errors": errors,
        "cases": summary,
    }


def run_drafting_gate(out_dir: Path, *, helioform: bool = False, python: str | None = None) -> dict:
    out_dir = Path(out_dir)
    if (out_dir / "drafting.json").exists():
        raise ValueError(f"Output directory already contains drafting.json: {out_dir}")
    cmd = [python or sys.executable, "-m", "evals.drafting", "--out", str(out_dir)]
    if helioform:
        cmd.append("--helioform")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    report_path = out_dir / "drafting.json"
    if not report_path.exists():
        return {"status": "ERROR", "exit_code": CODES["ERROR"], "errors": ["missing_report"], "cases": {}}
    report = json.loads(report_path.read_text())
    requested = (*PUBLIC, "helioform") if helioform else PUBLIC
    result = validate_drafting_report(report, requested=requested)
    if proc.returncode != result["exit_code"]:
        result["errors"].append(f"exit_code_mismatch:proc={proc.returncode},validated={result['exit_code']}")
        if proc.returncode > result["exit_code"]:
            result["exit_code"] = proc.returncode
            result["status"] = {v: k for k, v in CODES.items()}.get(proc.returncode, "ERROR")
    return result
