"""Durable input gate. Never invoke the interactive agent's commit callback."""

import re

from backend.core.evidence.claims import supports
from backend.core.excel import Workbook, X, check_links, numeric, patch, refs

from .research import Research


class InvalidInput(ValueError):
    pass


def check_target(doc, op):
    if (doc.role != "target_xlsx" or doc.id != op.document_id
            or doc.head_version_id != op.version_id):
        raise InvalidInput("Expected the current Excel draft version")


def inspect(data, op):
    book = Workbook(data)
    sheet = book.sheets.get(op.sheet)
    if not sheet or sheet.root.find(X + "sheetProtection") is not None:
        raise InvalidInput("Missing or protected sheet")
    if next(refs(op.cell_ref)) != op.cell_ref:
        raise InvalidInput("Invalid cell")
    check_links(book)
    cell = book.read(op.sheet, op.cell_ref)
    fmt = cell.number_format or ""
    if fmt != "General" and not re.fullmatch(r"[$€£]?(?:#,##)?0(?:\.0+)?", fmt):
        raise InvalidInput("Unsupported number format")
    value = numeric(op.new_value)
    if value < 0 or len(value.normalize().as_tuple().digits) > 15 or value > 10**15:
        raise InvalidInput("Expected a nonnegative Excel number")
    # Exercise the engine precondition, array, merge and metadata guards on a copy.
    patch(book, op)
    return fmt[0] if fmt[0] in "$€£" else ""


def verify(agent, documents, target, ledger, data, op):
    check_target(target.document, op)
    unit = inspect(data, op)
    agent.ledger = ledger
    agent.research = Research(documents, target, ledger)
    blocked = agent.blocked_evidence()
    for ref in op.citations:
        span = agent.research.spans.get(ref.span_id)
        if not span or ref.span_id in blocked or ref.citation_kind != "VERBATIM":
            raise InvalidInput("Expected current independent source evidence")
        if agent.research.sources[span.id].role != "source_pdf":
            raise InvalidInput("Expected a PDF source")
        if not agent.gate.verify_citation(ref, span).allowed:
            raise InvalidInput("Invalid citation")
        quote = ref.verbatim_quote.strip()
        amount = re.fullmatch(r"[^0-9$€£+%()−-]*?([$€£]?\d+(?:\.\d+)?)", quote)
        claim = unit + format(numeric(op.new_value), "f")
        if (quote != span.text.strip() or not amount
                or not supports(claim, [(amount[1], amount[1])])
                or not supports(claim, [(quote, span.text)])):
            raise InvalidInput("Expected one matching amount and currency")
