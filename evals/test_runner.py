import json
import sys
from unittest.mock import patch

import pytest

from evals import runner
from packages.contracts.domain import EvalReport


@pytest.mark.parametrize(("code", "content", "status"), [
    (0, "<testcase/>", "PASS"),
    (0, '<testcase><skipped message="no service"/></testcase>', "BLOCKED"),
    (1, "<testcase><failure/></testcase>", "FAIL"),
    (1, "<testcase><skipped/></testcase><testcase><failure/></testcase>", "FAIL"),
    (0, "", "FAIL"),
    (4, "<testcase/>", "FAIL"),
])
def test_outcomes(tmp_path, code, content, status):
    xml = tmp_path / "report.xml"
    xml.write_text(f"<testsuite>{content}</testsuite>")
    assert runner.interpret(xml, code, "")[0] == status


@pytest.mark.parametrize("live", [True, False])
def test_report(tmp_path, monkeypatch, live):
    dest = tmp_path / "results.json"
    monkeypatch.setattr(runner, "REPORT", dest)
    monkeypatch.setattr(sys, "argv", ["runner", "--live"] if live else ["runner"])
    with patch.object(runner, "execute", side_effect=[RuntimeError("failure")] +
                      [("PASS", "ok")] * (len(runner.CASES) - 1)):
        assert runner.main() == 1
    data = json.loads(dest.read_text())
    report = EvalReport.model_validate(data)
    assert report.total_cases == len(runner.CASES) == 36
    assert report.failed == 1 and report.passed == report.total_cases - 1
    assert report.mode == ("live" if live else "offline")
    assert [c.case_id for c in report.cases] == [f"E{i:02}" for i in range(1, report.total_cases + 1)]
    assert ("evals/checks.py::test_live_ocr" in report.cases[2].details["selectors"]) == live
