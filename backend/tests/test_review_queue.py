from uuid import UUID, uuid4

from backend.tests.test_product import arrange, matter


def setup(matter):
    db, client, base, _ = matter
    _, target, _ = arrange(
        matter, "Additional closings: [___ days] after Initial Closing.",
        "Additional closings within 90 days of the Initial Closing.",
    )
    body = dict(document_id=str(target.document.id), fact_keys=["additional_closing_days"])
    pid = client.post(base + "/proposals", json=body).raise_for_status().json()["proposal_set_id"]
    return db.proposals[UUID(pid)], client, f"/api/proposals/{pid}"


def test_queue_page_and_source_boundary(matter):
    ps, client, url = setup(matter)
    item = ps.items[0]
    assert item.status == "ready"
    item.citations.append(item.citations[0].model_copy(update={"version_id": uuid4(), "filename": "secret"}))
    ps.items = [item.model_copy(update={"item_id": uuid4()}) for _ in range(503)]
    response = client.get(url + "/queue?offset=500&limit=5").raise_for_status()
    data = response.json()
    assert data["total"] == 503 and len(data["items"]) == 3
    assert data["items"][0]["item_id"] == str(ps.items[500].item_id)
    assert "secret" not in response.text and "prior_operation" not in response.text
    assert data["items"][0]["ranges"][0]["proposed_text"] == "90 days"


def test_competing_recommendations_and_stale_history(matter):
    from concurrent.futures import ThreadPoolExecutor

    ps, client, url = setup(matter)
    vote = dict(item=str(ps.items[0].item_id), revision=0, reason="Negotiated terms")

    def decide(action):
        return client.post(url + "/recommend", json=dict(vote, action=action))

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(decide, ["reject", "accept"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    event = next(r.json() for r in responses if r.is_success)
    assert event["principal"] and event["revision"] == 1
    vote["revision"] = 1
    alternative = decide("request-alternative").raise_for_status().json()
    ps.dependency_fingerprint = "outdated"
    data = client.get(url + "/queue").json()
    assert data["stale"] and data["history"] == [event, alternative]
    vote["revision"] = 2
    assert decide("accept").status_code == 409


def same_paragraph(matter):
    from backend.core.proposals import build_proposal_preview

    db = matter[0]
    agent, target, _ = arrange(
        matter, "Additional closings: [___ days]; next [___ days]; last [___ days].",
        "Additional closings within 90 days of the Initial Closing.",
    )
    ps = build_proposal_preview(
        db, target.document.matter_id, target.document.id, fact_keys=["additional_closing_days"],
    )
    return agent, target, ps


def test_distinct_operations_in_one_paragraph(matter):
    _, _, ps = same_paragraph(matter)
    assert len({i.item_id for i in ps.items}) == 3
    assert [i.ranges[0].start for i in ps.items] == [21, 38, 55]


def test_selection_unit(matter):
    import pytest
    from backend.core.selection import selected, validate_base

    _, target, ps = same_paragraph(matter)
    a, b, c = ps.items
    accept = dict(action="accept", item=str(a.item_id))
    assert selected(ps, [accept]) == [a]
    with pytest.raises(ValueError, match="Missing"):
        selected(ps, [dict(accept, item=str(uuid4()))])
    with pytest.raises(ValueError, match="Overlapping"):
        validate_base(target, ps, [a, a])
    b.status = "branch_review"
    with pytest.raises(ValueError, match="protected"):
        validate_base(target, ps, [b])
    c.ranges[0].old_text = "changed"
    with pytest.raises(ValueError, match="matches"):
        validate_base(target, ps, [c])
    a.fact_key, b.fact_key = "lead_cash", "pool_percent"
    with pytest.raises(ValueError, match="pool_percent"):
        selected(ps, [accept])


def test_partial_word_selection_and_reverification(matter):
    import pytest
    from backend.core.selection import compile_selection
    from backend.core.word.oracle import accept_all, reject_agent_only

    db, client, *_ = matter
    agent, target, ps = same_paragraph(matter)
    before = client.get(f"/api/download/{ps.base_version_id}").content
    events = [
        dict(item=str(i.item_id), action=a)
        for i, a in zip(ps.items, ["accept", "reject", "accept"])
    ]
    after, edits = compile_selection(db, agent.run, ps, events, before)
    assert len(edits) == 2
    assert accept_all(after) == "Additional closings: 90 days; next [___ days]; last 90 days."
    assert reject_agent_only(after) == accept_all(before)
    ps.items[0].citations[0].verbatim_quote = "fabricated"
    with pytest.raises(ValueError, match="gate"):
        compile_selection(db, agent.run, ps, events, before)


def test_replay_lost_acknowledgement(matter):
    ps, client, url = setup(matter)
    db = matter[0]
    event = client.post(url + "/recommend", json=dict(
        revision=0, item=str(ps.items[0].item_id), action="accept", reason="Confirmed",
    )).raise_for_status().json()
    before = set(db.versions)
    first = client.post(url + "/apply", json={"revision": 1}).raise_for_status().json()
    assert client.post(url + "/apply", json={"revision": 1}).json() == first
    vid = UUID(first["version"])
    assert set(db.versions) - before == {vid}
    assert db.versions[vid].parent_version_id == ps.base_version_id
    assert db.versions[vid].metadata_json["recommendations"] == [event]
    assert client.get(url + "/queue").json()["publication"] == first


def test_source_added_after_decision(matter):
    from backend.tests.test_app_integration import _make_pdf
    from evals.benchmark import register

    ps, client, url = setup(matter)
    client.post(url + "/recommend", json=dict(
        revision=0, item=str(ps.items[0].item_id), action="accept", reason="Confirmed",
    )).raise_for_status()
    file = matter[3] / "New.pdf"
    file.write_bytes(_make_pdf(["Additional closings within 60 days of the Initial Closing."]))
    register(client, matter[2], file)
    assert client.post(url + "/apply", json={"revision": 1}).status_code == 409
    assert matter[0].docs[ps.document_id].head_version_id == ps.base_version_id


def test_comment_links_and_oracle(matter, monkeypatch):
    from backend.core.word.links import LINKS, token
    from backend.core.word.oracle import verify_roundtrip
    from backend.core.word.package import COMMENTS, pack, parse, unpack

    monkeypatch.setenv("PUBLIC_URL", "https://example.test")
    ps, client, url = setup(matter)
    item = ps.items[0]
    client.post(url + "/recommend", json=dict(
        revision=0, item=str(item.item_id), action="accept", reason="Confirmed",
    )).raise_for_status()
    vid = client.post(url + "/apply", json={"revision": 1}).raise_for_status().json()["version"]
    before = client.get(f"/api/download/{ps.base_version_id}").content
    after = client.get(f"/api/download/{vid}").content
    parts = unpack(after)
    rels = parse(parts[LINKS])
    ref = item.citations[0]
    key = token(ref.version_id, ref.span_id)
    assert rels[0].get("Target") == f"https://example.test/?matter={ps.matter_id}&evidence={key}"
    assert ref.filename.encode() in parts[COMMENTS]
    assert verify_roundtrip(before, after).passed
    rels[0].set("Target", "https://other.test")
    assert not verify_roundtrip(before, pack(after, {LINKS: rels})).passed
    resolved = client.get(matter[2] + f"/evidence/{key}").raise_for_status().json()
    assert resolved == {"span": str(ref.span_id), "version": str(ref.version_id)}
    assert client.get(matter[2] + f"/evidence/{uuid4()}").status_code == 404


def test_supersede_pending_wording_only(matter):
    ps, client, url = setup(matter)
    original = str(ps.items[0].item_id)
    vote = dict(revision=0, item=original, action="request-alternative", reason="Use capitals")
    client.post(url + "/recommend", json=vote).raise_for_status()
    body = dict(revision=1, item=original, reason="House style", wording="90 DAYS")
    assert client.post(url + "/alternative", json=dict(body, wording="60 days")).status_code == 409
    alt = client.post(url + "/alternative", json=body).raise_for_status().json()
    data = client.get(url + "/queue").json()
    assert data["items"][0]["item_id"] == alt["successor"] != original
    assert data["history"][0]["item"] == original and len(data["history"]) == 2
    assert client.post(url + "/recommend", json=dict(vote, revision=2)).status_code == 404
    vote.update(revision=2, item=alt["successor"], action="accept")
    client.post(url + "/recommend", json=vote).raise_for_status()
    client.post(url + "/apply", json={"revision": 3}).raise_for_status()
    assert ps.items[0].proposed_value == "90 days"
    assert matter[0].docs[ps.document_id].head_version_id != ps.base_version_id


def test_historical_review_binds_result_anchor_and_source(matter):
    ps, client, url = setup(matter)
    original = ps.items[0]
    client.post(url + "/recommend", json=dict(
        revision=0, item=str(original.item_id), action="accept", reason="Confirmed",
    )).raise_for_status()
    vid = client.post(url + "/apply", json={"revision": 1}).raise_for_status().json()["version"]
    base = f"/api/documents/{ps.document_id}/versions/"
    review = client.get(base + vid + "/review").raise_for_status().json()
    edit = review["version"]["metadata_json"]["edits"][0]
    clause = review["clauses"][0]
    assert edit["result_anchor"] == clause["anchor"]["id"]
    assert clause["cited_span_ids"] == [edit["citations"][0]["span_id"]]
    assert edit["citations"][0]["version"] == str(original.citations[0].version_id)
    before = client.get(base + str(ps.base_version_id) + "/review").json()
    assert not before["clauses"][0]["cited_span_ids"]


def test_missing_fact_dependency_rejects_selection(matter):
    import pytest
    from backend.core.selection import verified_intent
    from packages.contracts.domain import EvidenceLink

    agent, _, ps = same_paragraph(matter)
    item = ps.items[0]
    agent.ledger.evidence_links.append(EvidenceLink(
        fact_id=item.fact_id, span_id=uuid4(), relationship="DEPENDS_ON",
    ))
    with pytest.raises(ValueError, match="Missing evidence dependencies"):
        verified_intent(agent, item)


def test_definition_with_downstream_reference_cannot_be_orphaned(matter):
    import pytest
    from backend.core.selection import validate_base

    _, target, ps = same_paragraph(matter)
    clause = target.clauses[0]
    clause.accepted_text = '“Window” means 90 days.'
    downstream = clause.model_copy(deep=True)
    downstream.anchor.id = uuid4()
    downstream.accepted_text = "Notice is due during the Window."
    target.clauses.append(downstream)
    item = ps.items[0]
    change = item.ranges[0]
    change.start, change.end = 1, 7
    change.old_text, change.proposed_text = "Window", "Period"
    with pytest.raises(ValueError, match="references: Window"):
        validate_base(target, ps, [item])
