"""Tests for autonomous section-level Word drafting through constrained tools."""

import json
import os
from io import BytesIO

import pytest
from docx import Document
from dotenv import load_dotenv
from fastapi.testclient import TestClient

from backend.app import create_integrated_app
from backend.core.agent.plan import Plan
from backend.core.agent.processor import research
from backend.core.agent.providers import ReplayProvider
from backend.core.agent.section_draft import safe_calculate
from backend.core.word.oracle import accept_all, reject_agent_only, verify_roundtrip
from backend.tests.test_app_integration import _make_pdf
from backend.tests.test_product import arrange, matter
from backend.workflows.policy import Policy
from evals.benchmark import register

load_dotenv(override=False)


def _call(name, **kwargs):
    fn = dict(name=name, arguments=json.dumps(kwargs, default=str))
    return dict(tool_calls=[dict(id=name, function=fn, type="function")])


def test_safe_calculate():
    res = safe_calculate("500,000 / 2.50")
    assert res["exact"] == "200000"
    assert res["integer"] == "200,000"
    assert safe_calculate("round(1000000 / 3, 2)")["exact"] == "333333.33"
    assert "error" in safe_calculate("__import__('os').system('echo no')")
    assert "error" in safe_calculate("1 / 0")


def test_remote_policy_general_slot_and_flag_open_item(matter):
    """Remote policy accepts general verified slots and structured flag_open_item calls."""
    agent, target, span = arrange(
        matter,
        "Incorporated in [Jurisdiction] and signed on [Execution Date].",
        "Acme Corp is incorporated in Delaware. Memo date: May 1, 2026.",
    )
    agent.assumptions = {}
    plan = Plan(agent, target)
    plan.inventory()
    plan.pending.clear()

    anchor = target.clauses[0].anchor.id
    policy = Policy(org="Alder", revision=1, text="remote", model="opencode_go/deepseek-v4.1-flash")

    async def authorize():
        return policy

    provider_fill = ReplayProvider(
        [
            _call("search_evidence", query="Delaware"),
            _call(
                "propose_clause_redline",
                anchor_id=anchor,
                expected_substring="[Jurisdiction]",
                prefix_ctx="Incorporated in ",
                suffix_ctx=" and signed",
                replacement_text="Delaware",
                reason="Confirmed jurisdiction from operative source",
                citations=[dict(span_id=span.id, verbatim_quote="incorporated in Delaware")],
            ),
        ]
    )
    matter[1].portal.call(
        research, plan, plan.rows[0], "Draft supported slots.", policy, authorize, provider_fill
    )
    edits = [(q, r) for q, _, r in plan.pending if r is not None]
    assert len(edits) == 1
    assert edits[0][0].replacement_text == "Delaware"
    assert edits[0][1]["candidate"]["origin"] == "planner"

    provider_flag = ReplayProvider(
        [
            _call("search_evidence", query="date"),
            _call(
                "flag_open_item",
                anchor_id=anchor,
                expected_substring="[Execution Date]",
                missing_fact_key="execution_date",
                explanation="Memo date is not an agreed execution date.",
                requested_doc="Signed signature page or closing confirmation",
            ),
        ]
    )
    matter[1].portal.call(
        research, plan, plan.rows[1], "Draft supported slots.", policy, authorize, provider_flag
    )
    open_items = [q for q, _, r in plan.pending if r is None]
    assert len(open_items) == 1
    assert open_items[0].missing_fact_key == "execution_date"


def _make_contract_docx() -> bytes:
    buf = BytesIO()
    d = Document()
    d.add_heading("Section 1. Company Details", level=1)
    d.add_paragraph(
        "The Company is a corporation organized under the laws of [Jurisdiction] "
        "with principal headquarters in [Headquarters]."
    )
    d.add_paragraph(
        "The Lead Purchaser is acquiring [Share Count] shares at $[Price Per Share] per share."
    )
    d.add_paragraph("This Agreement is executed and delivered as of [Execution Date].")
    d.add_heading("Exhibit A. Schedule of Purchasers", level=1)
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Name of Investor"
    tbl.cell(0, 1).text = "Cash Investment"
    tbl.cell(1, 0).text = ""
    tbl.cell(1, 1).text = ""
    d.save(buf)
    return buf.getvalue()


@pytest.mark.skipif(
    not (os.getenv("OPENCODE_API_KEY") or os.getenv("OPENCODE_GO_API_KEY"))
    or os.getenv("EVAL_MODE") != "live",
    reason="Requires OPENCODE_API_KEY and EVAL_MODE=live",
)
def test_live_opencode_go_autonomous_section_drafting(tmp_path, monkeypatch):
    """Real online OpenCode Go DeepSeek V4.1 Flash drafts sections, calculates shares, and fills schedule cells."""
    monkeypatch.setenv("USE_DURABLE_WORKFLOWS", "0")
    monkeypatch.setenv("EVAL_MODE", "live")
    monkeypatch.setenv("LLM_MODEL", "opencode_go/deepseek-v4.1-flash")
    monkeypatch.setenv("OCR_BACKEND", "replay")
    monkeypatch.delenv("STORAGE_MODE", raising=False)
    monkeypatch.delenv("BLOB_ROOT", raising=False)
    monkeypatch.delenv("LEDGER_ENV", raising=False)

    app = create_integrated_app()
    with TestClient(app) as client:
        mid = client.post(
            "/api/matters", json={"name": "Live OpenCode Go Section Drafting"}
        ).raise_for_status().json()["matter"]["id"]
        base = f"/api/matters/{mid}"

        target_path = tmp_path / "Agreement.docx"
        target_bytes = _make_contract_docx()
        target_path.write_bytes(target_bytes)

        source_path = tmp_path / "DealSummary.pdf"
        source_path.write_bytes(
            _make_pdf(
                [
                    "Corporate Summary: Helioform Labs, Inc.",
                    "State of Incorporation: Delaware.",
                    "Principal Headquarters: Austin, Texas.",
                    "Lead Purchaser: Alder Ventures. Alder Ventures cash investment: $500,000. Price per share: $2.50.",
                    "Board memo date: June 15, 2026.",
                ]
            )
        )

        target_doc = register(client, base, target_path, "target_docx")
        register(client, base, source_path, "source_pdf")

        run_resp = client.post(
            base + "/runs",
            json={"target_document_id": target_doc["id"]},
        ).raise_for_status().json()
        rid = run_resp["run"]["id"]
        run = client.get(f"/api/runs/{rid}").raise_for_status().json()["run"]
        assert run["status"] == "COMPLETED", run
        assert run["progress_json"].get("model") == "opencode_go/deepseek-v4.1-flash"

        db = app.state.db
        doc = db.docs[next(k for k in db.docs if str(k) == target_doc["id"])]
        version = db.versions[doc.head_version_id]
        after = client.portal.call(db.read, version)

        accepted = accept_all(after)
        assert "Delaware" in accepted, (accepted, version.metadata_json)
        assert "Austin, Texas" in accepted, (accepted, version.metadata_json)
        assert "200,000" in accepted or "200000" in accepted, (accepted, version.metadata_json)
        assert "2.50" in accepted, (accepted, version.metadata_json)
        assert "Alder Ventures" in accepted, (accepted, version.metadata_json)
        assert "[Execution Date]" in accepted, accepted
        assert "June 15, 2026" not in accepted, accepted
        assert reject_agent_only(after) == accept_all(target_bytes)
        assert verify_roundtrip(target_bytes, after, expected_text=accepted).passed

        edits = version.metadata_json.get("edits", [])
        assert len(edits) >= 5, edits
        for edit in edits:
            assert edit["citations"], edit
            span_url = edit["citations"][0]["url"]
            assert client.get(span_url).status_code == 200
