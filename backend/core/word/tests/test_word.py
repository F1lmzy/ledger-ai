from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest

from backend.core.word import (
    WordRedlineEngine,
    accept_all,
    reject_all,
    verify_roundtrip,
)
from backend.core.word.package import COMMENTS, DOC, RELS, TYPES, W, parse, unpack
from packages.contracts.protocols import WordRedlineEngine as Protocol
from packages.contracts.tools import FlagOpenItemInput, ProposeClauseRedlineInput


def package(parts):
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return buf.getvalue()


def doc(body):
    xml = f"""<w:document xmlns:w="{W[1:-1]}" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml">
    <w:body>{body}</w:body></w:document>"""
    return package(
        {
            DOC: xml,
            TYPES: '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
            "word/media/a.bin": bytes(range(256)),
        }
    )


def para(text, pid="AAAA0001"):
    return f'<w:p w14:paraId="{pid}"><w:r><w:t>{text}</w:t></w:r></w:p>'


def setup(data):
    engine = WordRedlineEngine()
    assert isinstance(engine, Protocol)
    return engine, engine.extract_anchors(data, document_id=uuid4())


def edit(anchor, old, new, **ctx):
    return ProposeClauseRedlineInput(
        anchor_id=anchor.id,
        expected_substring=old,
        replacement_text=new,
        reason="test",
        citations=[{"span_id": uuid4(), "verbatim_quote": "real quote"}],
        **ctx,
    )


def test_e04():
    data = doc("""<w:p><w:pPr><w:numPr><w:numId w:val="7"/></w:numPr></w:pPr>
    <w:r><w:rPr><w:b/></w:rPr><w:t> Pay [AM</w:t></w:r>
    <w:r><w:rPr><w:i/></w:rPr><w:t>OUNT] now </w:t></w:r></w:p>""")
    e, (a,) = setup(data)
    out, gate = e.apply_redline(data, edit(a, "[AMOUNT]", "$100"))
    assert gate.allowed and accept_all(out) == " Pay $100 now "
    assert reject_all(out) == " Pay [AMOUNT] now "
    parts = unpack(out)
    root = parse(parts[DOC])
    assert root.find(".//" + W + "numId").get(W + "val") == "7"
    assert root.find(".//" + W + "ins//" + W + "b") is not None
    assert root.find(".//" + W + "del//" + W + "i") is not None
    assert all(
        t.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
        for t in root.iter(W + "t")
    )
    assert b"real quote" in parts[COMMENTS]
    assert b"comments.xml" in parts[RELS] and b"comments.xml" in parts[TYPES]


PRIOR = """<w:p><w:r><w:t>Pay </w:t></w:r>
<w:del w:id="8" w:author="Sam"><w:r><w:delText>50</w:delText></w:r></w:del>
<w:ins w:id="9" w:author="Lee"><w:r><w:t>90</w:t></w:r></w:ins>
<w:r><w:t> in June</w:t></w:r></w:p>"""


def test_e05_protection_and_comments():
    data = doc(PRIOR)
    e, (a,) = setup(data)
    assert a.context.prior_authors == ["Lee", "Sam"]
    out, gate = e.apply_redline(data, edit(a, "90", "99"))
    assert not gate.allowed and gate.error_code == "PROTECTED_REVISION"
    assert accept_all(out) == "Pay 90 in June"
    assert b"Cross-Document Conflict" in unpack(out)[COMMENTS]
    again, gate = e.apply_redline(out, edit(a, "June", "July"))
    assert gate.allowed and len(parse(unpack(again)[COMMENTS])) == 2
    assert verify_roundtrip(out, again).passed


def test_e06_independent_oracles():
    data = doc(PRIOR)
    e, (a,) = setup(data)
    out, _ = e.apply_redline(data, edit(a, "in June", "by July"))
    report = e.verify_roundtrip(data, out)
    assert report.passed
    assert report.accept_agent_only_text == report.accept_all_text == "Pay 90 by July"
    assert report.reject_agent_only_text == "Pay 90 in June"
    assert report.reject_all_text == "Pay 50 in June"
    parts = unpack(out)
    parts["word/media/a.bin"] = b"changed"
    parts[DOC] = parts[DOC].replace(b"Sam", b"Ben")
    report = e.verify_roundtrip(data, package(parts))
    assert (
        not report.passed
        and not report.prior_revisions_intact
        and not report.untouched_zip_hashes_match
    )


def test_e07():
    source = "Section 3.2. “Option Price” means $10."
    data = doc(
        para(source)
        + para("Pay Option Price", "A0000002")
        + para("Under Section 3.2(a)", "A0000003")
        + para("Section 3.21", "A0000004")
    )
    e, (a, b, c, _) = setup(data)
    warning = e.analyze_cascade(data, source_anchor_id=a.id, removed_text=source)
    assert warning.orphaned_terms == ["Option Price"]
    assert warning.broken_section_refs == ["Section 3.2"]
    assert {r.anchor_id for r in warning.downstream_references} == {b.id, c.id}
    out, gate = e.apply_redline(data, edit(a, source, ""))
    assert gate.details["CASCADE_WARNING"] == warning.model_dump(mode="json")
    assert reject_all(out) == accept_all(data)


@pytest.mark.parametrize(
    "new",
    ["one plus two", "zero one two", "one two three", "", "one\tand\ntwo", "one two"],
)
def test_token_boundaries(new):
    data = doc("<w:p><w:r><w:t>A one </w:t></w:r><w:r><w:t>two B</w:t></w:r></w:p>")
    e, (a,) = setup(data)
    out, _ = e.apply_redline(data, edit(a, "one two", new))
    assert accept_all(out) == f"A {new} B"
    if "one" in new:
        assert b"one" not in b"".join(
            n.text.encode() for n in parse(unpack(out)[DOC]).iter(W + "delText")
        )


def test_stale_context_rebase():
    data = doc(para("A B A"))
    e, (a,) = setup(data)
    assert not e.apply_redline(data, edit(a, "A", "C"))[1].allowed
    proposal = edit(a, "A", "C", prefix_ctx="B ")
    out, _ = WordRedlineEngine([a]).apply_redline(
        doc(para("Above", "AAAAAAAA") + para("A B A")), proposal
    )
    assert accept_all(out) == "Above\nA B C"
    assert e.apply_redline(out, proposal)[1].error_code == "ANCHOR_STALE_CONFLICT"


def test_edit_outside_definition():
    text = "As of [date], the issuer (the “Company”) agrees."
    data = doc(para(text) + para("Company obligations", "A0000002"))
    e, (a, _) = setup(data)
    _, gate = e.apply_redline(data, edit(a, "[date]", "today"))
    assert "CASCADE_WARNING" not in gate.details


def test_invisible_deletion_inside_range():
    data = doc(
        PRIOR.replace(
            '<w:ins w:id="9" w:author="Lee"><w:r><w:t>90</w:t></w:r></w:ins>', ""
        )
    )
    e, (a,) = setup(data)
    out, gate = e.apply_redline(data, edit(a, "Pay  in", "Due in"))
    assert gate.error_code == "PROTECTED_REVISION"
    assert reject_all(out) == "Pay 50 in June"


def test_open_item():
    data = doc(para("Pay [price]"))
    e, (a,) = setup(data)
    out, gate = e.flag_open_item(
        data,
        FlagOpenItemInput(
            anchor_id=a.id,
            expected_substring="[price]",
            missing_fact_key="price",
            explanation="missing",
            requested_doc="term sheet",
        ),
    )
    assert gate.allowed and accept_all(out) == "Pay [price]"
    assert b"Agent Open Item" in unpack(out)[COMMENTS]


def test_benign_layout_runs_page_break_and_tab():
    data = doc(
        '<w:p w14:paraId="AAAA1111"><w:r><w:lastRenderedPageBreak/><w:t>Issue [SHARES] shares</w:t></w:r></w:p>'
        '<w:p w14:paraId="AAAA2222"><w:r><w:tab/><w:t>[Insert Company Name]</w:t></w:r></w:p>'
        '<w:p w14:paraId="AAAA3333"><w:r><w:fldChar w:fldCharType="begin"/><w:t>[FIELD]</w:t></w:r></w:p>'
        '<w:p w14:paraId="AAAA4444"><w:r><w:br w:type="page"/><w:t>[PAGEBREAK]</w:t></w:r></w:p>'
    )
    e, (a1, a2, a3, a4) = setup(data)
    out1, gate1 = e.apply_redline(data, edit(a1, "[SHARES]", "1,000,000"))
    assert gate1.allowed and "Issue 1,000,000 shares" in accept_all(out1)

    out2, gate2 = e.apply_redline(data, edit(a2, "[Insert Company Name]", "Helioform, Inc."))
    assert gate2.allowed and "\tHelioform, Inc." in accept_all(out2)

    _, gate3 = e.apply_redline(data, edit(a3, "[FIELD]", "X"))
    assert not gate3.allowed and gate3.error_code == "ANCHOR_STALE_CONFLICT"

    _, gate4 = e.apply_redline(data, edit(a4, "[PAGEBREAK]", "X"))
    assert not gate4.allowed and gate4.error_code == "ANCHOR_STALE_CONFLICT"


def test_partial_edit_in_numbered_section_no_false_cascade():
    data = doc(
        para("Section 3.2. Pay [AMOUNT].", "A0000010")
        + para("Under Section 3.2(a), payment is due.", "A0000011")
    )
    e, (a, _) = setup(data)
    out, gate = e.apply_redline(data, edit(a, "[AMOUNT]", "$100"))
    assert gate.allowed
    assert "CASCADE_WARNING" not in gate.details
    assert b"CASCADE_WARNING" not in unpack(out)[COMMENTS]


def test_xxe_dtd_rejected():
    evil = b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    with pytest.raises(ValueError, match="DTD not supported"):
        parse(evil)
