from io import BytesIO

from pypdf import PdfReader, PdfWriter

from backend.core.conversion.distribution import LABEL, review_pdf, serialize, text_page


def test_label_outside_every_page():
    pdf = PdfWriter()
    for text in ("First", "Second"):
        text_page(pdf, 612, 792, [text])
    original = serialize(pdf)
    pages = PdfReader(BytesIO(review_pdf(original))).pages
    assert len(pages) == 2
    for page, text in zip(pages, ("First", "Second")):
        assert text in page.extract_text()
        assert LABEL in page.extract_text()
        assert page.cropbox.height == 816
    assert LABEL not in PdfReader(BytesIO(original)).pages[0].extract_text()


def test_clean_only_includes_accepted_text():
    from docx import Document
    from backend.core.conversion.clean import clean_pdf
    from backend.core.word.package import W, DOC, pack, unpack, parse
    from lxml.etree import SubElement

    doc = Document()
    doc.core_properties.author = "Private author"
    paragraph = doc.add_paragraph("Notice ")
    doc.add_comment(paragraph.runs[0], text="Internal note", author="Private counsel")
    stream = BytesIO()
    doc.save(stream)
    original = stream.getvalue()
    root = parse(unpack(original)[DOC])
    p = root.find(".//" + W + "p")
    for change, tag, value in [("del", "delText", "Secret"), ("ins", "t", "required.")]:
        revision = SubElement(p, W + change, {W + "author": "Prior lawyer"})
        SubElement(SubElement(revision, W + "r"), W + tag).text = value
    output = clean_pdf(pack(original, {DOC: root}))
    pdf = PdfReader(BytesIO(output))
    assert pdf.pages[0].extract_text().strip() == "Notice required."
    assert not pdf.pages[0].annotations and not pdf.attachments
    assert not pdf.metadata.author
    assert all(word not in output for word in (b"Secret", b"Private", b"Internal", b"Prior"))


def test_clean_refuses_hidden_and_field_results():
    import pytest
    from docx import Document
    from docx.oxml import OxmlElement
    from backend.core.conversion.clean import clean_pdf

    for hidden in (True, False):
        doc = Document()
        p = doc.add_paragraph("Notice")
        if hidden:
            p.add_run("Internal note").font.hidden = True
        else:
            p._p.append(OxmlElement("w:fldSimple"))
        data = BytesIO()
        doc.save(data)
        with pytest.raises(ValueError, match="plain Word"):
            clean_pdf(data.getvalue())
