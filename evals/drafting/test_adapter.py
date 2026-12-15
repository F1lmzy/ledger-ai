import os

from .adapter import evaluate
from .juniper import prepare


def test_real_offline_matter(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_MODE", "live")
    monkeypatch.setenv("BLOB_ROOT", str(tmp_path / "shared"))
    case = prepare(tmp_path)
    result = evaluate(case, tmp_path)
    assert result["material_recall"]["denominator"] == 3
    assert result["instance_coverage"]["denominator"] == 2
    assert not (tmp_path / "shared").exists()
    assert os.environ["EVAL_MODE"] == "live"
