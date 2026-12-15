"""Fail closed before creating a client or contacting infrastructure."""

import os
import subprocess
import sys
from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document

from backend.access import validate_environment
from backend.core.ingest.office import read_package


@pytest.mark.parametrize(
    "key,value",
    [
        ("ACCESS_AUD", ""),
        ("ACCESS_ISSUER", "http://team.invalid"),
        ("DATABASE_URL", "postgresql://db.invalid/ledger"),
        ("STORAGE_MODE", "local"),
        ("USE_DURABLE_WORKFLOWS", "0"),
        ("BLOB_SIGNING_KEY", "dev-local-only"),
        ("RECOVERY_TEST", "1"),
        ("STEP_TOKEN", "short"),
        ("WORKFLOW_TOKEN", "s" * 32),
        ("ONLYOFFICE_JWT_SECRET", "local-onlyoffice-secret"),
    ],
)
def test_deployment_guard(monkeypatch, key, value):
    config = {
        "LEDGER_ENV": "staging",
        "DATABASE_URL": "postgresql://db.invalid/ledger?sslmode=verify-full",
        "ACCESS_AUD": "app",
        "ACCESS_ISSUER": "https://team.invalid",
        "R2_ENDPOINT": "https://store.invalid",
        "R2_BUCKET": "isolated",
        "R2_ACCESS_KEY_ID": "test",
        "R2_SECRET_ACCESS_KEY": "mock",
        "API_APP": "backend.app:app",
        "STORAGE_MODE": "r2",
        "USE_DURABLE_WORKFLOWS": "1",
        "STEP_TOKEN": "s" * 32,
        "WORKFLOW_TOKEN": "w" * 32,
        "PUBLIC_URL": "https://app.invalid",
        "WORKFLOW_GATEWAY": "https://app.invalid",
        "RECOVERY_TEST": "0",
        "BLOB_SIGNING_KEY": "",
        "ONLYOFFICE_PUBLIC_URL": "",
        "ONLYOFFICE_JWT_SECRET": "",
    }
    for k, v in config.items():
        monkeypatch.setenv(k, v)
    validate_environment()
    monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError):
        validate_environment()


@pytest.mark.parametrize(
    "name,body",
    [
        ("word/vbaProject.bin", b""),
        ("word/embeddings/object.bin", b""),
        (
            "word/_rels/extra.rels",
            b'<Relationships><Relationship TargetMode="External" Type="image"/></Relationships>',
        ),
    ],
)
def test_untrusted_package(name, body):
    data = BytesIO()
    Document().save(data)
    with ZipFile(data, "a") as archive:
        archive.writestr(name, body)
    with pytest.raises(ValueError):
        read_package(data.getvalue(), "docx")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux processor")
def test_processor_network_denied():
    probe = """from backend.processor import restrict
import socket
restrict()
try:
    socket.socket(socket.AF_INET)
except PermissionError:
    pass
else:
    raise AssertionError('network enabled')
"""
    subprocess.run(
        [sys.executable, "-c", probe], check=True, env={"PATH": os.environ["PATH"]}
    )
