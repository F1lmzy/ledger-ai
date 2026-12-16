"""Run from the repository root: python -m evals.runner [--live]."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .cases import CASES, LIVE

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "evals/latest_results.json"


def interpret(xml, code, output):
    if not xml.exists():
        return "FAIL", f"pytest exit {code}; no test report"
    tests = ET.parse(xml).findall(".//testcase")
    for tag in ("failure", "error", "skipped"):
        item = next((t.find(tag) for t in tests if t.find(tag) is not None), None)
        if item is None:
            continue
        message = item.get("message", tag).splitlines()[0][:180]
        if tag == "skipped" and not code:
            return "BLOCKED", message
        if tag == "error" and "ModuleNotFoundError: No module named" in output:
            return "BLOCKED", "Missing dependency: " + output.split("No module named ")[-1].splitlines()[0][:80]
        return "FAIL", message
    if code or not tests:
        return "FAIL", f"pytest exit {code}; {len(tests)} tests"
    return "PASS", f"{len(tests)} checks passed"


def execute(nodes, live):
    missing = [n.split("::")[0] for n in nodes if not (ROOT / n.split("::")[0]).is_file()]
    if missing:
        return "BLOCKED", "Missing " + ", ".join(dict.fromkeys(missing))
    env = dict(os.environ, EVAL_MODE="live" if live else "offline", PYTEST_ADDOPTS="")
    if not live:
        env.update(OCR_BACKEND="replay", LLM_PROVIDER="replay")
        for key in ("OCR_API_KEY", "LLM_API_KEY", "LLM_MODEL"):
            env.pop(key, None)

    with tempfile.TemporaryDirectory() as directory:
        xml = Path(directory) / "case.xml"
        args = [sys.executable, "-m", "pytest", "-q", "--tb=short",
                f"--junitxml={xml}", *nodes]
        # The full 38-document job can exceed eight minutes on a small Docker host.
        full_room = "evals/checks.py::test_benchmark" in nodes
        timeout = 1500 if live or full_room else 480
        proc = subprocess.run(args, cwd=ROOT, env=env, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
        if "No module named pytest" in proc.stdout:
            return "BLOCKED", "Install pytest"
        return interpret(xml, proc.returncode, proc.stdout)


def evaluate(case_id, name, nodes, live):
    start = time.monotonic()
    try:
        room = Path(os.getenv("DATA_ROOM_DIR") or "/nonexistent/data-room")
        if (room / "Helioform Data Room").is_dir():
            room = room / "Helioform Data Room"
        if case_id == "E16" and not room.is_dir():
            status, summary = "BLOCKED", "Helioform data room absent"
        else:
            status, summary = execute(nodes, live)
    except subprocess.TimeoutExpired:
        status, summary = "FAIL", "Evaluation timed out"
    except Exception as exc:
        status, summary = "FAIL", f"{type(exc).__name__}: {exc}"
    return dict(case_id=case_id, name=name, status=status, summary=summary,
                duration_ms=round((time.monotonic() - start) * 1000),
                details={"selectors": nodes})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    live = parser.parse_args().live
    mode = "live" if live else "offline"
    report_path = REPORT.with_name("latest_live_results.json") if live and REPORT.name == "latest_results.json" else REPORT
    job = tempfile.TemporaryDirectory()
    prior = os.environ.get("JOB_OUTPUT")
    os.environ["JOB_OUTPUT"] = job.name
    print(f"Ledger · {mode}\nID   Case                         Status         ms  Summary")
    cases = []
    for key, (name, *nodes) in CASES.items():
        if live and key in LIVE:
            nodes.append(LIVE[key])
        row = evaluate(key, name, nodes, live)
        cases.append(row)
        print("{case_id}  {name:28} {status:8} {duration_ms:8}  {summary}".format(**row),
              flush=True)

    counts = Counter(row["status"] for row in cases)
    report = dict(mode=mode, generated_at=datetime.now(timezone.utc).isoformat(),
                  total_cases=len(cases), passed=counts["PASS"], failed=counts["FAIL"],
                  blocked=counts["BLOCKED"], skipped=0, cases=cases)
    with tempfile.NamedTemporaryFile("w", dir=report_path.parent, delete=False) as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    os.chmod(out.name, 0o644)
    os.replace(out.name, report_path)
    job.cleanup()
    if prior is None:
        os.environ.pop("JOB_OUTPUT",None)
    else:
        os.environ["JOB_OUTPUT"] = prior
    print(f"{counts['PASS']} passed, {counts['FAIL']} failed, {counts['BLOCKED']} blocked"
          f" → {report_path}")
    return int(bool(counts["FAIL"] or counts["BLOCKED"]))


if __name__ == "__main__":
    sys.exit(main())
