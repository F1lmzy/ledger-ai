"""Demonstrations of multi-agent document reading, simultaneous AI drafting sessions,
conflict-aware rebasing, and durable checkpoint crash recovery."""

import asyncio
import json
import os
from io import BytesIO
from uuid import UUID

import pytest
from docx import Document
from dotenv import load_dotenv
from fastapi.testclient import TestClient

from backend.api.state import now
from backend.app import create_integrated_app
from backend.core.agent.arbitrate import rebase_plan
from backend.core.agent.plan import Plan
from backend.core.agent.providers import ReplayProvider
from backend.core.agent.section_draft import draft_sections
from backend.core.word.oracle import accept_all, reject_agent_only, verify_roundtrip
from backend.tests.test_app_integration import _make_pdf
from backend.tests.test_product import arrange, matter
from backend.workflows.policy import Policy
from evals.benchmark import register
from packages.contracts import api as a
from packages.contracts import domain as d
from packages.contracts import tools as t
from uuid import uuid4

load_dotenv(override=False)


def _tool_call(name, **kwargs):
    fn = dict(name=name, arguments=json.dumps(kwargs, default=str))
    return dict(tool_calls=[dict(id=name, function=fn, type="function")])


def test_durable_checkpoint_replay_skips_completed_agents(matter):
    """If a worker crashes mid-run, resuming replays journaled reader & section agents with zero duplicate LLM calls."""
    agent, target, span = arrange(
        matter,
        "The Company is organized in [Jurisdiction].",
        "State of Incorporation: Delaware.",
    )
    agent.assumptions = {}
    anchor = target.clauses[0].anchor.id
    policy = Policy(org="Alder", revision=1, text="remote", model="opencode_go/deepseek-v4.1-flash")

    journal_store: dict[str, dict] = {}
    llm_invocations = {"reader": 0, "section": 0}
    crash_once = {"armed": True}

    async def authorize():
        return policy

    async def checkpoint(key, work):
        if key in journal_store:
            return journal_store[key]
        res = await work(authorize)
        journal_store[key] = res
        if key.startswith('["reader-v1"') and crash_once["armed"]:
            crash_once["armed"] = False
            raise RuntimeError("Simulated worker crash after reader checkpoint")
        return res

    def provider_factory(_plan, ctx):
        if "reader_doc" in ctx:
            llm_invocations["reader"] += 1
            return ReplayProvider(
                [
                    {
                        "content": json.dumps(
                            [
                                {
                                    "fact_key": "jurisdiction",
                                    "value": "Delaware",
                                    "span_id": str(span.id),
                                    "verbatim_quote": "State of Incorporation: Delaware.",
                                }
                            ]
                        )
                    }
                ]
            )
        llm_invocations["section"] += 1
        return ReplayProvider(
            [
                _tool_call(
                    "propose_clause_redline",
                    anchor_id=anchor,
                    expected_substring="[Jurisdiction]",
                    prefix_ctx="organized in ",
                    suffix_ctx=".",
                    replacement_text="Delaware",
                    reason="From verified Deal Brief",
                    citations=[dict(span_id=span.id, verbatim_quote="State of Incorporation: Delaware.")],
                ),
                {},
            ]
        )

    # Attempt 1: reader completes and checkpoints, then worker crashes before section runs.
    plan1 = Plan(agent, target)
    with pytest.raises(RuntimeError, match="Simulated worker crash"):
        matter[1].portal.call(
            draft_sections, plan1, None, "", policy, checkpoint, provider_factory
        )
    assert llm_invocations == {"reader": 1, "section": 0}

    # Attempt 2: worker resumes — reader replays from journal (0 extra calls), section completes.
    plan2 = Plan(agent, target)
    matter[1].portal.call(
        draft_sections, plan2, None, "", policy, checkpoint, provider_factory
    )
    assert llm_invocations == {"reader": 1, "section": 1}
    edits = [q for q, _, row in plan2.pending if row is not None]
    assert len(edits) == 1 and edits[0].replacement_text == "Delaware"


def test_simultaneous_sessions_rebase_and_conflict_resolution(matter):
    """Session B rebases non-conflicting edits onto Session A's HEAD and flags true conflicts without corrupting A."""
    db, client, base, _ = matter
    agent_a, target_v1, span = arrange(
        matter,
        "Jurisdiction: [Jurisdiction]. Headquarters: [Headquarters]. Fee cap: [Cap].",
        "Delaware. Austin, Texas. Cap $50,000 or $75,000.",
    )
    doc_id = target_v1.document.id
    anchor_v1 = target_v1.clauses[0].anchor.id
    before_v1 = client.portal.call(agent_a.commit.read_head)

    # Session A drafts [Jurisdiction] -> Delaware and [Cap] -> $50,000 on v1, and publishes v2.
    plan_a = Plan(agent_a, target_v1)
    q_jur = t.ProposeClauseRedlineInput(
        anchor_id=anchor_v1,
        expected_substring="[Jurisdiction]",
        prefix_ctx="Jurisdiction: ",
        suffix_ctx=".",
        replacement_text="Delaware",
        reason="Session A jurisdiction",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="Delaware.")],
    )
    q_cap_a = t.ProposeClauseRedlineInput(
        anchor_id=anchor_v1,
        expected_substring="[Cap]",
        prefix_ctx="Fee cap: ",
        suffix_ctx=".",
        replacement_text="$50,000",
        reason="Session A fee cap",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="$50,000")],
    )
    plan_a.queue(q_jur, plan_a.row(0, target_v1.clauses[0], "[Jurisdiction]", 14, "OPEN_ITEM"), None, origin="planner")
    plan_a.queue(q_cap_a, plan_a.row(0, target_v1.clauses[0], "[Cap]", 69, "OPEN_ITEM"), None, origin="planner")
    client.portal.call(agent_a.compile, plan_a)

    # Session B was drafted simultaneously against v1:
    # - [Headquarters] -> Austin, Texas (NON-CONFLICTING with Session A)
    # - [Cap] -> $75,000 (CONFLICTS with Session A's $50,000)
    plan_b = Plan(agent_a, target_v1)
    q_hq = t.ProposeClauseRedlineInput(
        anchor_id=anchor_v1,
        expected_substring="[Headquarters]",
        prefix_ctx="Headquarters: ",
        suffix_ctx=".",
        replacement_text="Austin, Texas",
        reason="Session B headquarters",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="Austin, Texas.")],
    )
    q_cap_b = t.ProposeClauseRedlineInput(
        anchor_id=anchor_v1,
        expected_substring="[Cap]",
        prefix_ctx="Fee cap: ",
        suffix_ctx=".",
        replacement_text="$75,000",
        reason="Session B competing fee cap",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="$75,000")],
    )
    plan_b.queue(q_hq, plan_b.row(0, target_v1.clauses[0], "[Headquarters]", 44, "OPEN_ITEM"), None, origin="planner")
    plan_b.queue(q_cap_b, plan_b.row(0, target_v1.clauses[0], "[Cap]", 69, "OPEN_ITEM"), None, origin="planner")

    # Compile Session B — Pipeline.compile detects HEAD moved v1 -> v2 and rebases automatically!
    client.portal.call(agent_a.compile, plan_b)

    doc = db.docs[doc_id]
    v3 = db.versions[doc.head_version_id]
    after_v3 = client.portal.call(db.read, v3)
    accepted = accept_all(after_v3)

    # Both Session A and Session B's non-conflicting edits are present in v3!
    assert "Delaware" in accepted
    assert "Austin, Texas" in accepted
    assert "$50,000" in accepted
    assert "$75,000" not in accepted
    assert verify_roundtrip(before_v1, after_v3, expected_text=accepted).passed
    assert any(r.get("code") == "SIMULTANEOUS_CONFLICT" for r in v3.metadata_json.get("rejected", []))
    assert agent_a.run.progress_json["rebase"] == {"rebased": 1, "merged_identical": 0, "conflicts": 1}


def _make_multi_section_docx() -> bytes:
    buf = BytesIO()
    d = Document()
    d.add_heading("Section 1. Company Identity", level=1)
    d.add_paragraph(
        "The Company is [Company Name], a corporation organized under the laws of [Jurisdiction] "
        "with principal headquarters in [Headquarters]."
    )
    d.add_heading("Section 2. Financing Terms", level=1)
    d.add_paragraph(
        "The Lead Purchaser is purchasing [Share Count] shares at $[Price Per Share] per share. "
        "Company counsel fees are capped at [Expense Cap]."
    )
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
def test_live_simultaneous_opencode_go_multi_doc_sessions(tmp_path, monkeypatch):
    """Two simultaneous live OpenCode Go DeepSeek V4.1 Flash sessions read 3 PDFs in parallel,
    draft different sections concurrently, rebase cleanly, and handle cross-document conflicts."""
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
            "/api/matters", json={"name": "Simultaneous Multi-Agent Live Demo"}
        ).raise_for_status().json()["matter"]["id"]
        base = f"/api/matters/{mid}"

        target_path = tmp_path / "SPA.docx"
        target_bytes = _make_multi_section_docx()
        target_path.write_bytes(target_bytes)

        # Three separate source PDFs — multiple Reader Agents will read all 3 in parallel!
        charter = tmp_path / "Charter.pdf"
        charter.write_bytes(
            _make_pdf(
                [
                    "Certificate of Incorporation of Helioform Labs, Inc.",
                    "State of Incorporation: Delaware. Principal Headquarters: Austin, Texas.",
                ]
            )
        )
        terms = tmp_path / "TermSheet.pdf"
        terms.write_bytes(
            _make_pdf(
                [
                    "Series A Term Sheet. Lead Purchaser: Alder Ventures.",
                    "Alder Ventures cash investment: $500,000. Price per share: $2.50.",
                    "Legal Expense Cap: $50,000.",
                ]
            )
        )
        side_letter = tmp_path / "SideLetter.pdf"
        side_letter.write_bytes(
            _make_pdf(
                [
                    "Investor Side Letter: Legal Expense Cap: $75,000.",
                ]
            )
        )

        target_doc = register(client, base, target_path, "target_docx")
        register(client, base, charter, "source_pdf")
        register(client, base, terms, "source_pdf")
        register(client, base, side_letter, "source_pdf")

        db = app.state.db
        tid = UUID(target_doc["id"])

        async def run_two_simultaneous_sessions():
            req_a = a.StartRunRequest(
                target_document_id=tid,
                instruction="Focus on drafting Section 1 (Company Identity): Company Name, Jurisdiction, and Headquarters.",
            )
            req_b = a.StartRunRequest(
                target_document_id=tid,
                instruction="Focus on drafting Section 2 (Financing Terms) and Exhibit A schedule cells. Flag or log any Expense Cap conflict between TermSheet.pdf and SideLetter.pdf.",
            )
            run_a = d.WorkflowRun(
                id=uuid4(),
                workflow_id=f"sim-a-{uuid4().hex[:8]}",
                matter_id=UUID(mid),
                target_document_id=tid,
                created_at=now(),
                updated_at=now(),
            )
            run_b = d.WorkflowRun(
                id=uuid4(),
                workflow_id=f"sim-b-{uuid4().hex[:8]}",
                matter_id=UUID(mid),
                target_document_id=tid,
                created_at=now(),
                updated_at=now(),
            )
            db.runs[run_a.id] = run_a
            db.runs[run_b.id] = run_b
            # Launch BOTH AI drafting sessions simultaneously!
            await asyncio.gather(db.execute(run_a, req_a), db.execute(run_b, req_b))
            return run_a, run_b

        run_a, run_b = client.portal.call(run_two_simultaneous_sessions)

        assert run_a.status == "COMPLETED", (run_a.status, run_a.error_message)
        assert run_b.status == "COMPLETED", (run_b.status, run_b.error_message)
        assert run_a.progress_json.get("reader_agents") == 3
        assert run_b.progress_json.get("reader_agents") == 3
        # Whichever session finished second automatically rebased onto the first session's HEAD!
        assert "rebase" in run_a.progress_json or "rebase" in run_b.progress_json

        doc = db.docs[tid]
        head_v = db.versions[doc.head_version_id]
        after = client.portal.call(db.read, head_v)
        accepted = accept_all(after)

        # Verify merged output from BOTH simultaneous AI sessions across all 3 PDFs!
        assert "Helioform Labs, Inc." in accepted, accepted
        assert "Delaware" in accepted, accepted
        assert "Austin, Texas" in accepted, accepted
        assert "200,000" in accepted or "200000" in accepted, accepted
        assert "2.50" in accepted, accepted
        # Cross-document Expense Cap conflict ($50,000 vs $75,000) must not be silently guessed.
        assert "[Expense Cap]" in accepted, accepted
        assert reject_agent_only(after) == accept_all(target_bytes)
        assert verify_roundtrip(target_bytes, after, expected_text=accepted).passed
