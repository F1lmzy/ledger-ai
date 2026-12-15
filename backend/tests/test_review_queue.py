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
