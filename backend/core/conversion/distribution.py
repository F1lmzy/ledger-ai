"""Build fresh text streams, never interpolate document text as PDF commands."""
from io import BytesIO

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def text_page(writer, width, height, lines):
    page = writer.add_blank_page(width, height)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Courier"),
    })
    page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/Body"): font})
    commands = ["BT /Body 10 Tf 14 TL", f"18 {height - 15} Td"]
    for line in lines:
        commands.append(f"<{line.encode('ascii').hex()}> Tj T*")
    stream = DecodedStreamObject()
    stream.set_data(("\n".join(commands) + "\nET").encode())
    page.replace_contents(stream)
    return page


def serialize(writer):
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


LABEL = "REVIEW DRAFT - NOT FOR DISTRIBUTION"


def review_pdf(data):
    """Add a margin outside the rendered page. Do not cover or reflow text."""
    writer = PdfWriter()
    for original in PdfReader(BytesIO(data)).pages:
        page = writer.add_page(original)
        if page.rotation:
            page.transfer_rotation_to_content()
        box = page.cropbox
        top = float(box.top)
        width = max(float(box.width), 260)
        box.top = top + 24
        box.right = float(box.left) + width
        page.mediabox.upper_right = box.upper_right
        strip = text_page(PdfWriter(), width, 24, [LABEL])
        page.merge_translated_page(strip, float(box.left), top)
    return serialize(writer)
