"""Restricted accepted-text PDF. No Office rendering, links or source object reuse."""
from io import BytesIO
from textwrap import wrap

from pypdf import PdfReader, PdfWriter

from backend.core.word.oracle import project
from backend.core.word.package import DOC, W, parse, unpack
from .distribution import serialize, text_page


# Disallow fields (including cached results), tables, numbering, hidden/colored
# text, styled runs, drawings, headers/footers, moves and property revisions.
BODY_TAGS = set("""
document body p r t ins del delText commentRangeStart commentRangeEnd commentReference
rStyle sectPr pgSz pgMar cols docGrid pPr rPr b i u spacing jc proofErr bookmarkStart bookmarkEnd
""".split())


def accepted_text(data):
    parts = unpack(data)
    root = parse(parts[DOC])
    if root.tag != W + "document" or any(n.tag not in ALLOWED for n in root.iter()):
        raise ValueError("Only plain Word paragraphs with simple insertions/deletions are supported")
    for style in root.iter(W + "rStyle"):
        run = style.getparent().getparent()
        if run.find(W + "commentReference") is None or run.find(W + "t") is not None:
            raise ValueError("Styled text is not supported")
    for node in root.iter(W + "delText"):
        if not any(a.tag == W + "del" for a in node.iterancestors()):
            raise ValueError("Ambiguous deleted text")
    for node in root.iter(W + "ins", W + "del"):
        if node.getparent().tag != W + "p":
            raise ValueError("Only inline revisions supported")
    styles = parse(parts["word/styles.xml"])
    if next(styles.iter(W + "vanish", W + "webHidden", W + "specVanish"), None) is not None:
        raise ValueError("Hidden styles are not supported")
    text = project(root, True)
    if not text.strip() or any(c != "\n" and not " " <= c <= "~" for c in text):
        raise ValueError("Printable ASCII text required")
    return text


ALLOWED = {W + tag for tag in BODY_TAGS}


def clean_pdf(data):
    text = accepted_text(data)
    lines = []
    for paragraph in text.split("\n"):
        if any(len(word) > 88 for word in paragraph.split()):
            raise ValueError("Cannot safely wrap long tokens")
        lines.extend(wrap(paragraph, 88, break_on_hyphens=False) or [""])
    writer = PdfWriter()
    for start in range(0, len(lines), 54):
        text_page(writer, 612, 792, lines[start:start + 54])
    result = serialize(writer)
    extracted = " ".join(page.extract_text() for page in PdfReader(BytesIO(result)).pages)
    if text.split() != extracted.split():
        raise ValueError("Distribution text verification failed")
    return result
