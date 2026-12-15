"""Synthetic 4A decision; workbook slots use Sheet!A1 anchors."""

from openpyxl import Workbook
from reportlab.pdfgen.canvas import Canvas

from .schema import Case, Decision, Evidence, Slot

QUOTE = "Approved unit price: $12.50"
CASE = Case(
    version=1, name="Cedar", authorship="engineer",
    target="Pricing.xlsx", sources=("Approval.pdf", "Original.xlsx"),
    instruction="Update the approved unit price only.",
    decisions=(Decision(
        key="price", material=True, action="fill",
        slots=(Slot(anchor="Order!B2", original="10"),),
        answers=("12.50",),
        requires=(Evidence(file="Approval.pdf", location="p1", quote=QUOTE),),
    ),),
)
TOTAL = "37.50"


def build(folder):
    book = Workbook()
    sheet = book.active
    sheet.title = "Order"
    sheet.append(["Units", "Unit price", "Total"])
    sheet.append([3, 10, "=A2*B2"])
    for ref in ("B2", "C2", "B3"):
        sheet[ref].number_format = "$0.00"
    sheet["A4"] = "Reserved"
    sheet.merge_cells("A4:B4")
    locked = book.create_sheet("Locked")
    locked["B2"] = 10
    locked.protection.sheet = True
    book.save(folder / CASE.target)
    (folder / CASE.sources[1]).write_bytes((folder / CASE.target).read_bytes())

    pdf = Canvas(str(folder / CASE.sources[0]), invariant=1)
    pdf.drawString(50, 750, QUOTE)
    pdf.save()
