"""Materialize only the source documents, never the rubric."""

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from reportlab.pdfgen.canvas import Canvas


def write_inputs(folder, target, paragraphs, sources):
    doc = Document()
    for line in paragraphs:
        if isinstance(line, str):
            doc.add_paragraph(line)
            continue
        prefix, insertion = line
        p = doc.add_paragraph(prefix)
        revision = OxmlElement("w:ins")
        revision.set(qn("w:id"), "89")
        revision.set(qn("w:author"), "Prior Counsel")
        revision.set(qn("w:date"), "2025-02-01T00:00:00Z")
        revision.append(p.add_run(insertion)._r)
        p._p.append(revision)
    doc.save(folder / target)

    for name, lines in sources.items():
        pdf = Canvas(str(folder / name), invariant=1)
        for i, line in enumerate(lines):
            pdf.drawString(50, 750 - i * 24, line)
        pdf.save()
