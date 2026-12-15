"""Run only inside the archived Phase 3 checkout against the disposable database."""
import asyncio
from uuid import UUID

from fastapi.testclient import TestClient

from backend.app import app
from backend.workflows.jobs import advance
from evals.lifecycle import word
from evals.phase3 import assign, create, queue, upload


def user(name):
    return TestClient(app, headers={"x-local-user": name})


def main():
    lead = user("partner")
    mid = create(lead, "Synthetic 004")
    for subject, role in (("counsel", "contributor"), ("viewer", "viewer"), ("counsel", "revoke")):
        pid = user(subject).get("/api/me").raise_for_status().json()["principal"]
        assign(lead, mid, pid, role)
    upload(lead, mid, word("Closing is on Friday."), "source_docx")
    did = upload(lead, mid, word("Synthetic draft."))["id"]
    done = queue(lead, mid, did)
    assert asyncio.run(advance(UUID(done), 0))
    assert lead.get("/api/runs/" + done).json()["run"]["status"] == "COMPLETED"
    partial = queue(lead, mid, did, "full")
    assert not asyncio.run(advance(UUID(partial), 0))


if __name__ == "__main__":
    main()
