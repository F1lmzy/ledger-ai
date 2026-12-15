"""Targeted human recommendation, stale selection and lead-only publication."""
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.phase3 import assign
from evals.review import seed


def review(lead, contributor):
    with TemporaryDirectory() as folder:
        case = seed(lead, Path(folder))
    principal = contributor.get("/api/me").raise_for_status().json()["principal"]
    assign(lead, case["mid"], principal, "contributor")
    path = "/api/proposals/" + case["pid"]
    page = contributor.get(path + "/queue").raise_for_status().json()
    assert not page["lead"] and page["writable"]
    first, second = page["items"][:2]

    def vote(item, revision, action):
        body = dict(item=item["item_id"], reason="Synthetic review", revision=revision, action=action)
        contributor.post(path + "/recommend", json=body).raise_for_status()

    vote(first, 0, "accept")
    vote(second, 1, "reject")
    assert lead.post(path + "/apply", json=dict(revision=1)).status_code == 409
    selection = dict(revision=2)
    assert contributor.post(path + "/apply", json=selection).status_code == 403
    receipt = lead.post(path + "/apply", json=selection).raise_for_status().json()
    assert lead.post(path + "/apply", json=selection).json() == receipt
    history = lead.get("/api/documents/" + case["did"] + "/history").raise_for_status().json()
    assert history["head"] == receipt["version"] and len(history["versions"]) == 2
    assert lead.get("/api/documents/" + case["did"] + "/readiness").json()["status"] == "review"
    print("PASS: targeted proposal, stale 409, lead-only publication; complex draft in review")
