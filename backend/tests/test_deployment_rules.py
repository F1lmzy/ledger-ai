"""Operator profiles must work without a matching demo document or filename."""

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend import provider_defaults, static_sources
from backend.core import rules
from backend.core.agent import plan
from backend.core.ingest.audit import classify_execution
from backend.core.ledger import financing
from backend.workflows import crosscheck, vision


def test_independent_profile(tmp_path, monkeypatch):
    path = tmp_path / "lease.json"
    path.write_text(json.dumps({
        "version": 1,
        "documents": [{"sample": "lease", "patterns": {"rent": r"Rent: (\$[\d,]+)"}}],
        "slots": [{"key": "rent", "slot": r"^\[rent\]$"}],
        "notes": [{"any": ["premises"], "title": "Location",
                   "note": "Confirm address", "needed": "Premises schedule"}],
    }))
    monkeypatch.setenv("LEDGER_RULES_PATH", str(path))
    profile = rules.load_profile()
    for module in (plan, financing):
        monkeypatch.setattr(module, "PROFILE", profile)

    span = SimpleNamespace(id=uuid4(), kind="pdf_native_text", text="Lease — Rent: $2,350")
    item = SimpleNamespace(
        document=SimpleNamespace(filename="record.pdf", role="source_pdf"), spans=[span],
    )
    claim, = financing.extract(item)
    assert (claim.key, claim.value, claim.span_id) == ("rent", "2350", span.id)
    assert plan.key_for("[Rent]", plan.SLOT.search("[Rent]")) == claim.key
    assert plan.key_for("[Company name]", plan.SLOT.search("[Company name]")) is None
    assert plan.unresolved("Premises [___]", ["[___]"])[0] == "Location"
    assert plan.unresolved("reasonable fees [___]", ["[___]"])[0] == "Counsel selection"


@pytest.mark.parametrize("override", [
    {"slots": [{"key": "rent"}]},
    {"documents": [{"patterns": {"rent": "no capture"}}]},
    {"slots": [{"slot": "[", "key": "rent"}]},
    {"version": 2},
])
def test_invalid_profile_is_not_silently_replaced(override):
    profile = dict(version=1, documents=[], slots=[], notes=[])
    with pytest.raises(ValidationError):
        rules.Profile.model_validate({**profile, **override})


def test_signature_evidence_not_form_title():
    def status(*lines):
        return classify_execution([(1, line) for line in lines]).status

    signed = ["I certify this declaration.", "Declarant signature Date signed", "/s/ Example"]
    assert status(*signed) == "fully_executed"
    assert status(*signed, "Witness signature") == "partially_executed"
    assert status(*signed, "Company:", "By: ____") == "partially_executed"
    assert status("Section 83(b) Election", "Taxpayer", "/s/ Example") == "partially_executed"
    assert status("Election", "Declarant signature", "Date signed") != "fully_executed"
    assert status("Form 4921") == "blank_form_exhibit"


def test_external_static_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("STATIC_SOURCES_DIR", str(tmp_path))
    assert static_sources.static_root() == tmp_path
    assert static_sources.select_static_copy(b"unlisted", "upload.pdf") is None
    other = tmp_path / "other"
    other.mkdir()
    (other / "approved.json").write_text('{"version": 2}')
    monkeypatch.setenv("STATIC_SOURCES_DIR", str(other))
    with pytest.raises(ValueError, match="manifest"):
        static_sources.select_static_copy(b"unlisted", "upload.pdf")


def test_provider_profile_and_private_routing(tmp_path, monkeypatch):
    source = Path(provider_defaults.__file__).parent / "config/providers.toml"
    path = tmp_path / "profiles.toml"
    path.write_text(source.read_text().replace("inference.internal", "vision.internal")
                    .replace("deepseek-flash", "custom-reader"))
    monkeypatch.setenv("LEDGER_PROVIDERS_PATH", str(path))
    defaults = provider_defaults.load_defaults()
    for module in (crosscheck, vision):
        monkeypatch.setattr(module, "DEFAULTS", defaults)
    for suffix in ("KEY", "REVISION", "MICROS_PER_TOKEN"):
        monkeypatch.setenv("DURABLE_OCR_PRIVATE_" + suffix, "1")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "example")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_HOST", "remote.example")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_MODEL", "")
    assert crosscheck.settings("private")[:2] == ("vision.internal", "custom-reader")
    assert vision.settings("private")[0] == "vision.internal"
    monkeypatch.setenv("DURABLE_OCR_PRIVATE_HOST", "internal.example")
    assert vision.settings("private")[0] == "internal.example"
    monkeypatch.setenv("DURABLE_OCR_PRIVATE_CROSSCHECK_PATH", "/../unsafe")
    with pytest.raises(vision.LiveUnavailable):
        crosscheck.settings("private")
