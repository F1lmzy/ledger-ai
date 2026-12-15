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
