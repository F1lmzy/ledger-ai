from uuid import UUID

from backend.tests.test_app_integration import _make_pdf
from backend.tests.test_product import matter
from evals.benchmark import register


def test_live_decision_changes_read_only_preview_and_preserves_raw_ledger(matter, monkeypatch):
    db, client, base, root = matter
    sheet = root / "Term Sheet.pdf"
    sheet.write_bytes(_make_pdf([
        "Company: Winter, Inc., a Delaware corporation",
        "Securities: Series A Preferred Stock",
        '$500 from Pine ("Lead Investor")',
        "Up to $100 from other investors",
        "$5000 post-money valuation",
    ]))
    register(client, base, sheet)
    for amount in ("200", "250"):
        path = root / f"SAFE {amount}.pdf"
        path.write_bytes(_make_pdf([f'payment by River (the "Investor") of ${amount}']))
        record = register(client, base, path)
    snapshots = []
    monkeypatch.setattr(
        "backend.core.ledger.report.scenarios",
        lambda ledger, items: snapshots.append(ledger.matter_id) or [],
    )
    client.get(base + "/closing-issues").raise_for_status()
    assert len(snapshots) == 1
    before = client.get(base + "/financing-preview").raise_for_status().json()
    assert before["known_principal"] is None and before["known_cash"] == "500"
    assert before["additional_ceiling"] == "100"
    assert "safe:River" in before["bracketed"]

    ledger = db.ledgers[UUID(base.split("/")[-1])]
    fact = next(f for f in ledger.facts if f.fact_key == "safe:River")
    issue = next(i for i in ledger.issues if i.fact_id == fact.id)
    span = db.index[UUID(record["head_version_id"])].spans[0]
    client.post(f"/api/issues/{issue.id}/resolve", json={
        "resolution_note": "Use signed principal", "evidence_span_ids": [str(span.id)],
    }).raise_for_status()
    after = client.get(base + "/financing-preview").raise_for_status().json()
    assert after["known_principal"] == "250" and after["settlement"]["status"] == "BLOCKED"
    assert "safe:River" not in after["bracketed"]
    assert "purchaser shares" in after["bracketed"]
    assert fact.normalized_value is None and not db.proposals
    report = client.get(base + "/closing-issues").raise_for_status().text
    assert "Financing review — BLOCKED" in report and "converted principal 250" in report
    assert snapshots == [ledger.matter_id]  # No stale instrument-only sensitivity after selection.
