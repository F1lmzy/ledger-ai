import re

from backend.core.ledger import execution_defects, is_nonbinding_proposal
from packages.contracts import tools as t


def trigrams(text):
    s = "  " + text.casefold() + "  "
    return {s[i : i + 3] for i in range(len(s) - 2)}


def matches(doc, span, f):
    if f is None:
        return True
    return (
        (f.document_ids is None or doc.id in f.document_ids)
        and (f.roles is None or doc.role in f.roles)
        and (f.kinds is None or span.kind in f.kinds)
        and (f.family_id is None or doc.family_id == f.family_id)
        and (f.page is None or getattr(span.locator, "page", None) == f.page)
    )


class Research:
    def __init__(self, documents, target, ledger, read_range=None):
        if (
            target.document.matter_id != ledger.matter_id
            or not target.document.role.startswith("target_")
        ):
            raise ValueError("Invalid drafting target")
        if any(c.anchor.document_id != target.document.id for c in target.clauses):
            raise ValueError("Foreign clause")
        self.target = target
        self.items = list(documents)
        self.ledger = ledger
        self.read_range = read_range
        self.docs = {x.document.id: x.document for x in documents}
        self.clauses = {c.anchor.id: c for c in target.clauses}
        self.sources = {}
        self.spans = {}
        for item in documents:
            doc = item.document
            if doc.matter_id != ledger.matter_id:
                raise ValueError("Foreign document")
            if not doc.role.startswith("source_"):
                continue
            unexecuted = (
                doc.execution_audit.status not in ("fully_executed", "not_applicable")
                or doc.execution_audit.is_blank_form_exhibit
                or any(
                    a.status not in ("fully_executed", "not_applicable")
                    or a.is_blank_form_exhibit
                    for a in item.exhibits.values()
                )
            )
            if unexecuted and not is_nonbinding_proposal(item):
                continue
            for s in item.spans:
                if s.version_id != doc.head_version_id or s.id in self.sources:
                    raise ValueError("Stale or duplicate evidence")
                if s.kind == "docx_comment":
                    continue
                self.sources[s.id] = doc
                self.spans[s.id] = s

    def search_evidence(self, q):
        hits = []
        terms = trigrams(q.query)
        for sid, s in self.spans.items():
            doc = self.sources[sid]
            if not matches(doc, s, q.filters):
                continue
            score = len(terms & trigrams(s.text)) / len(terms)
            if q.query.casefold() in s.text.casefold():
                score += 1
            if score > 0.15:
                hits.append(
                    t.EvidenceSearchHit(
                        span=s, document_id=doc.id, filename=doc.filename, score=score
                    )
                )
        return t.SearchEvidenceOutput(
            hits=sorted(hits, key=lambda h: -h.score)[: q.limit]
        )

    def get_span(self, q):
        doc = self.sources[q.span_id]
        return t.GetSpanOutput(
            span=self.spans[q.span_id], document_id=doc.id, filename=doc.filename
        )

    def list_documents(self, q):
        return t.ListDocumentsOutput(
            documents=[d for d in self.docs.values() if not q.role or d.role == q.role]
        )

    def get_family_delta_table(self, q):
        tables = {x.family_id: x for x in self.ledger.family_deltas}
        return t.GetFamilyDeltaTableOutput(delta_table=tables[q.family_id])

    def get_clause(self, q):
        c = self.clauses[q.anchor_id]
        views = {
            "accepted": c.accepted_text,
            "rejected": c.rejected_text,
            "raw_revisions": c.raw_html,
        }
        if views[q.view] is None:
            raise ValueError("Unavailable projection")
        return t.GetClauseOutput(
            anchor=c.anchor, view=q.view, text=views[q.view], prior_comments=c.comments
        )

    def get_defined_term_usages(self, q):
        if q.document_id and q.document_id != self.target.document.id:
            raise ValueError("Wrong target")
        usages = []
        for c in self.clauses.values():
            a = c.anchor
            if re.search(r"(?<!\w)" + re.escape(q.term) + r"(?!\w)", c.accepted_text):
                usages.append(
                    t.DefinedTermUsage(
                        anchor_id=a.id,
                        para_id=a.para_id,
                        section_path=a.section_path,
                        snippet=c.accepted_text,
                        is_definition=q.term in a.context.defined_terms_introduced,
                    )
                )
        return t.GetDefinedTermUsagesOutput(term=q.term, usages=usages)

    def get_workbook_range(self, q):
        doc = self.docs[q.document_id or self.target.document.id]
        if not self.read_range or not doc.role.endswith("_xlsx"):
            raise ValueError("Workbook unavailable")
        cells = self.read_range(doc, q.sheet, q.cell_range)
        return t.GetWorkbookRangeOutput(
            document_id=doc.id, sheet=q.sheet, cell_range=q.cell_range, cells=cells
        )
