from io import BytesIO

from docx import Document

from .mapping import locate
from .schema import Slot
from .word import read_word


def test_shared_heading_requires_context():
    doc = Document()
    for label in ["Total Shares", "Tranche Shares"]:
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Price"
        table.cell(0, 1).text = label
    data = BytesIO()
    doc.save(data)
    paragraphs = read_word(data.getvalue())
    slot = Slot(anchor="Price", original="")
    assert len(list(locate(slot, paragraphs))) == 2
    qualified = Slot(anchor="Price", original="", row_header="Total Shares")
    assert list(locate(qualified, paragraphs)) == [(2, 0, 0)]
