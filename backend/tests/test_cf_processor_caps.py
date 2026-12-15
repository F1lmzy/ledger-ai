"""Tests for Cloudflare microVM processor capability verification."""

from __future__ import annotations

import socket
import pytest

from backend import capabilities


def test_cloudflare_limits_require_non_root_no_docker_and_seccomp_ip_denial(monkeypatch, tmp_path):
    monkeypatch.setenv("PROCESSOR_RUNTIME", "cloudflare")
    monkeypatch.setattr(capabilities.os, "getuid", lambda: 65534)
    sock = tmp_path / "docker.sock"
    monkeypatch.setattr(capabilities, "DOCKER_SOCK", sock)

    def deny_inet(*_a, **_kw):
        raise PermissionError("seccomp denied")

    monkeypatch.setattr(capabilities.socket, "socket", deny_inet)
    res = capabilities.limits()
    assert res["runtime"] == "cloudflare"
    assert res["seccomp"] is True
    assert res["uid"] == 65534
    assert 0 < res["memory"] <= 3 << 30
    assert res["tmp"] > 0

    # Fail closed if Docker socket is visible.
    sock.touch()
    with pytest.raises(RuntimeError, match="Isolation unavailable"):
        capabilities.limits()
    sock.unlink()

    # Fail closed if root UID.
    monkeypatch.setattr(capabilities.os, "getuid", lambda: 0)
    with pytest.raises(RuntimeError, match="Isolation unavailable"):
        capabilities.limits()

    # Fail closed if IP socket creation is allowed.
    monkeypatch.setattr(capabilities.os, "getuid", lambda: 65534)
    monkeypatch.setattr(capabilities.socket, "socket", lambda *_a, **_kw: object())
    with pytest.raises(RuntimeError, match="IP socket available"):
        capabilities.limits()


def test_forbidden_env_covers_cloudflare_secrets():
    for key in ("DATABASE_URL", "PROCESSOR_TOKEN", "R2_SECRET_ACCESS_KEY", "STEP_TOKEN", "WORKFLOW_TOKEN"):
        assert key in capabilities.FORBIDDEN_ENV
