import json

import pytest
from evals.candidate import configure, separate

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


def test_namespace_alias():
    with pytest.raises(ValueError, match="namespaces"):
        separate({"namespaces": dict(a=1, b=2, c=3)}, {"namespaces": dict(a=4, b=2, c=5)})


def test_ca_and_encoding():
    from psycopg.conninfo import conninfo_to_dict
    from backend.pooler import CA, secure

    ref = "a" * 20
    url = f"postgresql://role.{ref}:a%40b%2Fc@region.pooler.supabase.com:6543/postgres"
    options = conninfo_to_dict(secure(url, ref))
    assert options["password"] == "a@b/c"
    assert options["sslmode"] == "verify-full"
    assert options["sslrootcert"] == str(CA) and CA.is_file()
    with pytest.raises(ValueError):
        secure(url + "?hostaddr=127.0.0.1", ref)


def test_evidence_is_private_and_exclusive(tmp_path):
    from evals.inventory import record

    path = tmp_path / "record"
    record(path, {"test": True})
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        record(path, {})


def test_isolation_evidence():
    from evals.staging import isolation

    row = dict(tasks=64, cpu=1, memory=3 << 30, tmp=1200 << 20, start=1, end=2)
    assert isolation(dict(isolation=[row, row]))
    for change in [dict(cpu=2), dict(start=2), dict(tasks=65)]:
        with pytest.raises(AssertionError):
            isolation(dict(isolation=[row, {**row, **change}]))


def test_cold_wake_requires_new_process(monkeypatch):
    from unittest.mock import Mock
    from evals import staging

    monkeypatch.setattr(staging, "sleep", lambda _: None)
    monkeypatch.setattr(staging, "isolation", lambda _: "checked")
    client = Mock()
    read = client.get.return_value.raise_for_status.return_value.json
    warm = dict(boot="first", durable=True, editor_callback=False)
    read.return_value = warm
    with pytest.raises(AssertionError):
        staging.cold_wake(client)
    read.side_effect = [warm, dict(warm, boot="second")]
    assert staging.cold_wake(client)[1] == "checked"


def test_partial_approval():
    from backend.catalog import capabilities

    assert not capabilities({"distribution_previews.id"})["009"]


def test_missing_launcher(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from backend.probe import ready

    monkeypatch.setenv("EXPECTED_PROJECT", "synthetic")
    monkeypatch.delenv("PROCESSOR_HOST", raising=False)
    monkeypatch.delenv("PROCESSOR_SOCKET", raising=False)
    monkeypatch.setattr("backend.probe._valid_until", 0)
    with pytest.raises(HTTPException) as error:
        asyncio.run(ready())
    assert error.value.status_code == 503


def test_candidate():
    dsn = "postgresql://role.{}@region.pooler.supabase.com/postgres"
    base = dict(PUBLIC_URL="https://test", ACCESS_AUD="old", DATABASE_URL=dsn.format("a"*20))
    env = dict(WORKER="another", WORKFLOW="draft", BUCKET="bucket", PROJECT="b"*20,
               PUBLIC_URL="https://new", CONFIRM_STAGING_URL="https://new",
               ACCESS_AUD="new", DATABASE_URL=dsn.format("b"*20))
    assert configure(base, env)["vars"]["R2_BUCKET"] == "bucket"
    for key, value in {**base, "WORKER": "ledger-ai-staging", "BUCKET": "ledger-ai-staging",
                       "WORKFLOW": "ledger-staging-drafting"}.items():
        with pytest.raises(ValueError):
            configure(base, {**env, key: value})
