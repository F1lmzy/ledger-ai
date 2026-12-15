import json

from evals.inventory import CONFIG, discover


def test_insufficient_scope():
    report, _ = discover(lambda _: None, json.loads(CONFIG.read_text()), {"ACCESS_AUD": "a", "PUBLIC_URL": "https://test"})
    assert set(report.values()) == {"unknown"}


def test_stale_no_editor():
    def get(path):
        if path.endswith("/deployments"):
            return {"deployments": [{"versions": [{"version_id": "old", "percentage": 100}]}]}
        if path.endswith("/old"):
            return {"annotations": {"workers/message": "stale"}, "resources": {
                "bindings": [{"type": "secret_text", "name": "ACCESS_AUD"}]}}

    report, _ = discover(get, json.loads(CONFIG.read_text()),
                         dict(ACCESS_AUD="a", PUBLIC_URL="https://test", VERSION="new", MESSAGE="new"))
    assert report["version"] == report["annotation"] == report["secrets"] == "mismatch"
    assert report["editor"] == "disabled"
    assert report["digest"] == "unknown"
