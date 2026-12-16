"""Tests for workspace source control graph, clean merge provenance, and non-destructive restore."""

from backend.core.agent.plan import Plan
from backend.core.word.oracle import accept_all
from backend.tests.test_product import arrange, matter
from packages.contracts import tools as t


def test_source_control_graph_clean_merge_and_checkout(matter):
    db, client, base, _ = matter
    agent, target_v1, span = arrange(
        matter,
        "Jurisdiction: [Jurisdiction]. Headquarters: [Headquarters].",
        "Delaware. Austin, Texas.",
    )
    did = target_v1.document.id
    mid = target_v1.document.matter_id
    v1_id = str(target_v1.document.head_version_id)
    anchor_v1 = target_v1.clauses[0].anchor.id

    # Agent Session A drafts [Jurisdiction] -> Delaware on v1 and publishes v2.
    plan_a = Plan(agent, target_v1)
    q_a = t.ProposeClauseRedlineInput(
        anchor_id=anchor_v1,
        expected_substring="[Jurisdiction]",
        prefix_ctx="Jurisdiction: ",
        suffix_ctx=".",
        replacement_text="Delaware",
        reason="Session A jurisdiction",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="Delaware.")],
    )
    plan_a.queue(q_a, plan_a.row(0, target_v1.clauses[0], "[Jurisdiction]", 14, "OPEN_ITEM"), None, origin="planner")
    agent.run.progress_json["model"] = "opencode_go/deepseek-v4.1-flash"
    agent.run.progress_json["reader_agents"] = 2
    agent.run.progress_json["section_agents"] = 1
    client.portal.call(agent.compile, plan_a)
    v2_id = str(db.docs[did].head_version_id)

    # Agent Session B simultaneously drafted [Headquarters] -> Austin, Texas against v1 and merges cleanly onto v2 -> v3.
    plan_b = Plan(agent, target_v1)
    q_b = t.ProposeClauseRedlineInput(
        anchor_id=anchor_v1,
        expected_substring="[Headquarters]",
        prefix_ctx="Headquarters: ",
        suffix_ctx=".",
        replacement_text="Austin, Texas",
        reason="Session B headquarters",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="Austin, Texas.")],
    )
    plan_b.queue(q_b, plan_b.row(0, target_v1.clauses[0], "[Headquarters]", 44, "OPEN_ITEM"), None, origin="planner")
    client.portal.call(agent.compile, plan_b)
    v3_id = str(db.docs[did].head_version_id)

    # Query workspace-level source control graph.
    ws_graph = client.get(f"/api/matters/{mid}/source-control").raise_for_status().json()
    assert ws_graph["summary"]["total_commits"] >= 4
    assert ws_graph["summary"]["conflict_free_merges"] == 1
    assert ws_graph["summary"]["conflicts_total"] == 0

    doc_tree = next(d for d in ws_graph["documents"] if d["document_id"] == str(did))
    assert doc_tree["head_version_id"] == v3_id
    c1, c2, c3 = doc_tree["commits"]
    assert c1["id"] == v1_id and c1["origin"] == "upload" and not c1["is_merge"]
    assert c2["id"] == v2_id and c2["parent_id"] == v1_id and not c2["is_merge"]
    assert c2["reader_agents"] == 2 and c2["model"] == "opencode_go/deepseek-v4.1-flash"
    assert c3["id"] == v3_id
    assert c3["parent_id"] == v2_id
    assert c3["branch_base_id"] == v1_id
    assert c3["is_merge"] is True
    assert c3["conflict_free_merge"] is True
    assert c3["rebase"] == {"rebased": 1, "merged_identical": 0, "conflicts": 0}
    assert c3["edit_summaries"][0]["replacement"] == "Austin, Texas"

    # Non-destructive checkout/restore to v1 creates v4 without erasing v2 or v3.
    restored = client.post(
        f"/api/documents/{did}/checkout",
        json={"version_id": v1_id, "reason": "Rollback to initial template"},
    ).raise_for_status().json()
    assert len(restored["commits"]) == 4
    c4 = restored["commits"][-1]
    assert c4["is_head"] is True
    assert c4["kind"] == "restore"
    assert c4["restored_from_version_id"] == v1_id
    after_restore = client.portal.call(db.read, db.versions[db.docs[did].head_version_id])
    assert "[Jurisdiction]" in accept_all(after_restore)
    assert "[Headquarters]" in accept_all(after_restore)


def test_open_item_notes_include_needed_to_clear_and_prune_when_resolved(matter):
    from backend.core.agent.plan import unresolved
    from backend.core.agent.section_draft import prune_resolved_open_items
    from backend.core.ledger import issue
    from packages.contracts.enums import IssueType

    title, note, needed = unresolved(
        "The Purchasers shall have received from [___________], counsel for the Company, an opinion, dated as of the Closing.",
        ["[___________]"],
    )
    assert title == "Company counsel opinion"
    assert "Company counsel firm name" in needed

    agent, target, span = arrange(
        matter,
        "The Company has reserved [___] shares under the Stock Plan.",
        "Stock Plan reserve: 1,500,000 shares.",
    )
    agent.assumptions = {}
    issue(agent.ledger, IssueType.ROW_RECONCILIATION_MISMATCH, "position:Sam Ruiz:options:0: 15000 vs 25000")
    plan = Plan(agent, target)
    plan.inventory()
    notes = [q for q, _, r in plan.pending if r is None]
    assert notes
    assert "Needed to clear:" in notes[0].explanation
    assert "Sam Ruiz" in notes[0].explanation
    assert notes[0].requested_doc != "Counsel confirmation"

    # Once the slot is resolved by a verified edit, stale open-item notes are pruned.
    row = plan.rows[0]
    q_edit = t.ProposeClauseRedlineInput(
        anchor_id=target.clauses[0].anchor.id,
        expected_substring="[___]",
        prefix_ctx="has reserved ",
        suffix_ctx=" shares",
        replacement_text="1,500,000",
        reason="Verified from Stock Plan",
        citations=[t.CitationRef(span_id=span.id, verbatim_quote="1,500,000")],
    )
    plan.queue(q_edit, row, None, origin="planner")
    prune_resolved_open_items(plan)
    assert not any(r is None for _, _, r in plan.pending)
