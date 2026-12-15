import json

from . import __main__ as cli


def test_cli_reports_failures_and_continues(tmp_path, monkeypatch):
    folders = []

    def run(name, folder):
        assert not list(folder.iterdir())
        folders.append(folder)
        if name == "juniper":
            raise cli.Prerequisite("need a tool")
        raise RuntimeError("could not draft")

    monkeypatch.setattr(cli, "run", run)
    assert cli.main(["--out", str(tmp_path)]) == 3
    rows = json.loads((tmp_path / "drafting.json").read_text())["cases"]
    assert [r["status"] for r in rows] == ["BLOCKED", "ERROR"]
    assert len(set(folders)) == 2 and not any(f.exists() for f in folders)


def test_quality_exit_and_na(tmp_path, monkeypatch):
    empty = dict(numerator=0, denominator=0, rate=None)
    assert cli.display(empty) == "N/A"
    row = dict(status="QUALITY_FAIL", material_recall=empty, instance_coverage=empty,
               unscored={}, unexpected_changes=[])
    monkeypatch.setattr(cli, "attempt", lambda name: row)
    assert cli.main(["--out", str(tmp_path / "new")]) == 1
