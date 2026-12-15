from docx.oxml import OxmlElement

from backend.core.financing.examples import build_solstice_inputs
from backend.core.financing.schedule import propose_schedule
from backend.core.word.oracle import accept_all, reject_agent_only, signature, verify_roundtrip
from backend.core.word.package import COMMENTS, DOC, W, parse, unpack
from backend.tests.test_financing_layout import HEADERS, snapshot, template


def test_verified_proposals_preserve_field_and_prior_comment():
    doc, table = template(headers=HEADERS + ["Notes"])
    paragraph = table.cell(1, 6).paragraphs[0]
    doc.add_comment(paragraph.add_run("prior"), text="Keep this", author="Counsel")
    field = OxmlElement("w:fldSimple")
    field.set(W + "instr", "SUM(ABOVE)")
    paragraph._p.append(field)
    data, target = snapshot(doc)
    result = propose_schedule(data, target, build_solstice_inputs())
    assert len(result.proposal.cells) == 12
    assert verify_roundtrip(data, result.redline).passed
    assert reject_agent_only(result.redline) == accept_all(data)
    accepted = accept_all(result.redline)
    assert "1,950,000\n$4,875,000\n\nNorthstar Ventures LP\n\n1,950,000" in accepted
    assert "1,000,000\n\n1,000,000\nBoreal Angels LLC\n$1,000,000\n" in accepted
    assert "1,500,000" not in accepted
    parts = unpack(result.redline)
    assert signature(parse(parts[DOC]).find(".//" + W + "fldSimple")) == signature(field)
    comments = "".join(parse(parts[COMMENTS]).itertext())
    assert "Keep this" in comments and "Summary!B6" in comments


def test_never_emit_illustrations_partial_rows_or_unreconciled_numbers():
    data, target = snapshot(template()[0])
    deal = build_solstice_inputs()
    assert not propose_schedule(data, target, deal, illustration=True).redline
    deal.committed_cash[0].committed_amount.value += 1
    assert not propose_schedule(data, target, deal).redline
    deal = build_solstice_inputs(include_unsupported=True)
    assert not propose_schedule(data, target, deal).proposal.cells
    short = snapshot(template(2)[0])
    result = propose_schedule(*short, build_solstice_inputs())
    assert not result.redline and "Boreal Angels" in result.proposal.tasks[0]
