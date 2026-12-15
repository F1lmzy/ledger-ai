"""Allow-list aggregate offline evidence. Never copy snapshots, hashes, names or event payloads."""

import json
from collections import Counter

from evals.recovery import ROOT


def load(path):
    return json.loads((ROOT / path).read_text())


def summarize():
    assert load("status.json")["status"] == "PASS"
    comparison = load("Recovery_Comparison.json")
    metrics = load("Performance_Report.json")
    restart = load("Restart_Report.json")
    counts = {}
    for label in ("reference", "recovered"):
        events = load(label + "/Events.json")
        kinds = Counter(item["event_type"] for item in events)
        assert kinds["run.completed"] == 1
        counts[label] = {
            "committed_edits": kinds["edit.committed"],
            "events": len(events),
            "seconds": {
                k: round(metrics[label][k], 3)
                for k in (
                    "ingestion",
                    "draft",
                    "pdf",
                    "plan_crash_to_publish",
                    "publish_crash_to_ack",
                )
                if k in metrics[label]
            },
        }
    assert (
        counts["reference"]["committed_edits"] == counts["recovered"]["committed_edits"]
    )
    return {
        "runs": counts,
        "decisions": int(comparison["decisions"]),
        "lost": int(comparison["lost"]),
        "extra": int(comparison["extra"]),
        "matching": {
            k: bool(comparison["matching"][k])
            for k in (
                "accepted",
                "rejected",
                "changes",
                "comments",
                "citations",
                "operations",
                "issues",
                "facts",
            )
        },
        "citation_lookups": int(restart["citation_lookups"]),
        "restart_seconds": round(restart["seconds_to_reopen"], 3),
    }


if __name__ == "__main__":
    print(json.dumps(summarize(), indent=2))
