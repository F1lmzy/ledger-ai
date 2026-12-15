from .findings import cited, finding
from .schema import Evidence


def test_same_value_different_role():
    ref = Evidence(file="terms.pdf", location="p1", quote="Investment: $750,000")
    note = "terms.pdf · p.1 · native: “Investment: $750,000” [span]"
    assert cited(ref, [note])
    assert not cited(ref, [note.replace("Investment", "Facility")])
    assert not cited(ref, [note.replace("p.1", "p.2")])


def test_defined_term_quote_boundary_is_not_part_of_the_role():
    ref = Evidence(file="Terms.pdf", location="p1", quote="Fund (“Buyer”")
    note = "Terms.pdf · p.1 · native: “Fund (“Buyer” [id]"
    assert cited(ref, [note])
    assert not cited(ref, [note.replace("Buyer", "Seller")])
    assert not cited(ref, ["Other" + note])


def test_formula_range_and_numeric_boundaries():
    ref = Evidence(file="cap.xlsx", location="Summary!C15", quote="80000")
    note = "cap.xlsx · Summary!C15 =SUM(C4:C14): “80000” [span]"
    assert cited(ref, [note])
    assert not cited(ref, [note.replace("80000", "180000")])
    assert not cited(ref, [note.replace("C15", "C150")])


def test_source_lines_still_require_exact_file_location_and_role():
    cash = Evidence(file="Terms.pdf", location="p1", quote="Investment: $750,000")
    line = "Confirmed.\nSource: Terms.pdf (p. 1) — “Investment: $750,000”"
    assert cited(cash, [line])
    for token, wrong in [("Investment", "Facility"), ("p. 1", "p. 10"), ("Terms.pdf", "Other Terms.pdf")]:
        assert not cited(cash, [line.replace(token, wrong)])
    cell = Evidence(file="Cap (final).xlsx", location="Summary!C15", quote="80000")
    line = "Source: Cap (final).xlsx (Summary!C15) — “80000”"
    assert cited(cell, [line])
    assert not cited(cell, [line.replace("C15", "C150")])


def test_holder_and_link_not_just_aggregate():
    issue = dict(issue_type="ROW_RECONCILIATION_MISMATCH", severity="BLOCKING",
                 state="OPEN", description="Mei Chen: 25 vs 15", fact_id="f")
    link = dict(fact_id="f", metadata_json={"version_id": "v"}, span_id="s")
    ledger = dict(issues=[issue], evidence_links=[link, dict(link, fact_id="other")])

    def lookup(v, s):
        assert (v, s) == ("v", "s")
        loc = dict(kind="xlsx", sheet="Awards", cell_ref="B3")
        return dict(filename="cap.xlsx", span=dict(locator=loc, text="25"))

    assert not finding("Sam Ruiz", ledger, lookup).value
    match = finding("Mei Chen", ledger, lookup)
    assert [r.location for r in match.links] == ["Awards!B3"]
    ledger["issues"].append(issue)
    assert finding("Mei Chen", ledger, lookup).error == "ambiguous_issue"
