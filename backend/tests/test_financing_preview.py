from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.preview import render, summarize


def test_counsel_reconciliation_and_scenario_labels():
    deal = build_solstice_inputs()
    preview = summarize(deal)
    assert not preview.bracketed
    text = render(preview)
    assert "RECONCILED" in text
    assert "committed cash 6,500,000" in text and "ceiling 1,500,000 (excluded)" in text
    assert "Price 2.5; FD 13,000,000" in text and "allocated shares 3,600,000" in text
    assert "Residuals: cash 0; principal 0; shares 0" in text

    deal.convertibles[0].principal.state = "explicit_assumption"
    scenario = summarize(deal, illustration=True)
    assert scenario.known_principal is None and "purchaser shares" in scenario.bracketed
    assert "ILLUSTRATION_ONLY" in render(scenario)
    assert "Assumption: safe:Boreal Angels LLC: 1000000" in render(scenario)


def test_missing_and_unverified_are_not_zero_or_a_ceiling_commitment():
    deal = build_solstice_inputs()
    deal.convertibles[0].principal.state = "conflicting"
    deal.committed_cash.clear()
    preview = summarize(deal)
    assert preview.known_cash is preview.known_principal is None
    assert preview.additional_ceiling == 1500000
    text = render(preview)
    assert "Keep bracketed" in text and "safe:Boreal Angels LLC" in text
    assert "Residuals:" not in text
