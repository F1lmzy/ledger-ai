"""No Cloudflare or database credentials. All release writes replaced with spies."""
import json
import time

import pytest

from evals import candidate, editor_release as editor
from evals.test_cf_candidate import _candidate_env

DIGEST = "sha256:" + "b" * 64


@pytest.fixture
def pilot():
    base, env = _candidate_env()
    env.update(WORKER="ledger-ai-cand", BUCKET="ledger-ai-cand", CLOUDFLARE_ACCOUNT_ID="0" * 32,
               PUBLIC_URL="https://ledger-cand.srirajkavin.com", CONFIRM_STAGING_URL="https://ledger-cand.srirajkavin.com",
               ONLYOFFICE_PUBLIC_URL="https://office-cand.srirajkavin.com", VERSION="v0", MESSAGE="old",
               DIGEST="sha256:" + "a" * 64, ONLYOFFICE_JWT_SECRET="never-serialize-this")
    for key in editor.IMAGES:
        env[key] = "registry.cloudflare.com/" + "0" * 32 + "/ledger-ai-cand-" + key.lower() + "@" + env["DIGEST"]
    return base, env


def live_inventory():
    names = editor.REQUIRED | editor.OFFICE | editor.REMOTE | {"PROCESSOR_TOKEN"}
    return dict(namespaces={key: key for key in [*editor.IMAGES.values(), "MATTER_COORDINATOR"]},
                secret_names=sorted(names), binding_types={key: "secret_text" for key in names})


def test_default_gate_is_unchanged(pilot, monkeypatch):
    monkeypatch.setattr(candidate, "inventory", lambda *args: ({"editor": "match"}, {}))
    with pytest.raises(ValueError, match="blocked: editor"):
        candidate.verify(*pilot)
    assert len(candidate.configure(*pilot)["routes"]) == 1


def test_pins_and_domains(pilot):
    cfg, target = editor.configure_editor(*pilot, DIGEST)
    assert cfg["keep_vars"] and not cfg["workers_dev"] and not cfg["preview_urls"]
    assert [d["pattern"] for d in cfg["routes"]] == ["ledger-cand.srirajkavin.com", "office-cand.srirajkavin.com"]
    assert cfg["containers"][1]["image"] == pilot[1]["OFFICE_IMAGE"]
    assert target["ENGINE_IMAGE"].endswith(DIGEST) and target["PROCESSOR_IMAGE"].endswith(DIGEST)
    assert "never-serialize-this" not in json.dumps(cfg)
    assert target["INGESTION_QUEUE"] == "ledger-ai-cand-ingestion"


@pytest.mark.parametrize("key,value", [("ONLYOFFICE_PUBLIC_URL", "https://serving.example"),
                                       ("PROCESSOR_MODE", "local"), ("WORKER", "other"),
                                       ("BUCKET", "other"), ("ENGINE_IMAGE", "registry/x/other@tag")])
def test_reject_other_targets(pilot, key, value):
    base, env = pilot
    with pytest.raises(ValueError):
        editor.configure_editor(base, {**env, key: value}, DIGEST)


def test_binding_and_image_drift(pilot):
    cfg, _ = editor.configure_editor(*pilot, DIGEST)
    live = live_inventory()
    report = {"editor": "match"}
    editor.check_bindings(report, live, cfg)
    for key in ["DURABLE_OCR_REMOTE_KEY", "ONLYOFFICE_JWT_SECRET", "ADVISORY_REMOTE_KEY"]:
        edited = dict(live, secret_names=set(live["secret_names"]) - {key})
        with pytest.raises(ValueError, match="secret inventory"):
            editor.check_bindings(report, edited, cfg)
    env = pilot[1]
    apps = [dict(durable_objects={"namespace_id": ns}, configuration={"image": env[k]})
            for k, ns in editor.IMAGES.items()]
    domains = [dict(hostname=r["pattern"], enabled=True, service=env["WORKER"]) for r in cfg["routes"]]
    resources = {
        "/workers/domains": domains,
        "/containers/applications": apps,
        "/workers/scripts/ledger-ai-cand/subdomain": dict(enabled=False, previews_enabled=False),
    }
    editor.check_resources(resources.get, env, cfg, live)
    apps[1]["configuration"]["image"] = "wrong"
    with pytest.raises(ValueError, match="live PROCESSOR_IMAGE"):
        editor.check_resources(resources.get, env, cfg, live)
    domains.pop()
    with pytest.raises(ValueError, match="domain inventory"):
        editor.check_resources(resources.get, env, cfg, live)


def test_review_cannot_deploy(pilot, tmp_path, monkeypatch):
    path = tmp_path / "review.json"
    calls = []
    monkeypatch.setattr(editor, "revision", lambda: "a" * 40)
    monkeypatch.setattr(editor, "discover", lambda *args: live_inventory())
    monkeypatch.setattr(editor, "wrangler", lambda *args, dry=False: calls.append(dry))
    monkeypatch.setattr(editor, "check_queue", lambda *args: pytest.fail("unapproved release"))
    monkeypatch.setattr(editor, "scope", lambda *args: {"revision": "a" * 40})
    editor.run("review", *pilot, DIGEST, path)
    assert not path.stat().st_mode & 0o077
    with pytest.raises(ValueError, match="security review"):
        editor.run("deploy", *pilot, DIGEST, path)
    assert calls == [True, True]
    review = json.loads(path.read_text())
    review.update(operator="one", security_reviewer="two", expires_unix=time.time() + 60)
    path.write_text(json.dumps(review))
    with pytest.raises(ValueError, match="incomplete review"):
        editor.approval(path, review["scope"])
    review["checks"] = dict.fromkeys(editor.CHECKS, True)
    path.write_text(json.dumps(review))
    editor.approval(path, review["scope"])
    with pytest.raises(ValueError, match="release changed"):
        editor.approval(path, {"revision": "different"})
    path.write_text(json.dumps(dict(review, expires_unix=0)))
    with pytest.raises(ValueError, match="approval window"):
        editor.approval(path, review["scope"])


def test_queue_ownership_and_limits(pilot, monkeypatch):
    from contextlib import nullcontext

    import httpx

    name = "ledger-ai-cand-ingestion"
    queue = dict(queue_name=name, queue_id="id", producers=[], consumers=[],
                 producers_total_count=0, consumers_total_count=0)

    def get(request):
        result = [queue] if request.url.path == "/queues" else queue
        return httpx.Response(200, json={"result": result})

    with httpx.Client(base_url="https://synthetic.invalid", transport=httpx.MockTransport(get)) as client:
        monkeypatch.setattr(editor, "control", lambda env: nullcontext(client))
        editor.check_queue(pilot[1], name)
        queue.update(producers_total_count=1, producers=[dict(script="other")])
        with pytest.raises(ValueError, match="ownership"):
            editor.check_queue(pilot[1], name)
        queue["producers"][0]["script"] = "ledger-ai-cand"
        settings = dict(max_concurrency=6, batch_size=1)
        queue.update(consumers_total_count=1, consumers=[dict(service="ledger-ai-cand", settings=settings)])
        editor.check_queue(pilot[1], name, active=True)
        settings["max_concurrency"] = 10
        with pytest.raises(ValueError, match="consumer limits"):
            editor.check_queue(pilot[1], name, active=True)


def test_unfenced_project_never_connects(pilot):
    with pytest.raises(ValueError, match="drain and tested restore"):
        editor.database(pilot[1], migrate=True)
