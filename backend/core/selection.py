"""Validate one accepted set against the unmodified target and evidence snapshot."""

from collections import defaultdict

from backend.core.financing.graph import pricing_edges
from backend.core.word.anchors import cascade


def group(key):
    edges = pricing_edges({"safe:instrument", "lead_cash"})
    if key in edges or key.startswith(("safe:", "cash:", "cap:", "position:", "safe_", "cash_")):
        return "financing"
    if key in {"exhibit_a", "new_plan_reserve"}:
        return "financing"
    return key


def selected(ps, events):
    actions = {event["item"]: event["action"] for event in events}
    accepted = {key for key, action in actions.items() if action == "accept"}
    items = [i for i in ps.items if str(i.item_id) in accepted]
    if not items or len(items) != len(accepted):
        raise ValueError("Missing or ambiguous accepted operations.")
    if any(group(i.fact_key) == "financing" for i in items):
        missing = [
            i.fact_key for i in ps.items
            if group(i.fact_key) == "financing" and str(i.item_id) not in accepted
        ]
        if missing or (not ps.schedule_terms and "exhibit_a" in ps.impact.affected_facts):
            raise ValueError("Review financing together, including Exhibit A: " + ", ".join(missing))
    return items


def validate_base(target, ps, items):
    doc = target.document
    if doc.id != ps.document_id or doc.head_version_id != ps.base_version_id:
        raise ValueError("Target changed.")
    rows = [(c.anchor, None, c.accepted_text) for c in target.clauses]
    clauses = {c.anchor.id: c for c in target.clauses}
    spans = defaultdict(list)
    for item in items:
        clause = clauses.get(item.anchor_id)
        if not clause or item.document_id != doc.id or item.version_id != ps.base_version_id:
            raise ValueError("Missing target anchor or wrong base.")
        if clause.has_prior_revisions or item.status != "ready":
            raise ValueError("Blocked or protected change; use branch review.")
        if item.text_sha256 != clause.anchor.text_sha256 or len(item.ranges) != 1:
            raise ValueError("Rebuild this proposal against the current paragraph.")
        change = item.ranges[0]
        text = clause.accepted_text
        left, right = change.start, change.end
        if not 0 <= left < right <= len(text) or text[left:right] != change.old_text:
            raise ValueError("Original text no longer matches.")
        warning = cascade(rows, clause.anchor, text, (left, right))
        if warning:
            labels = [*warning.orphaned_terms, *warning.broken_section_refs]
            raise ValueError("Review dependent definitions and references: " + ", ".join(labels))
        spans[item.anchor_id].append((left, right, change.proposed_text))

    projected = []
    for anchor, _, text in rows:
        boundary = len(text)
        for start, end, replacement in sorted(spans[anchor.id], reverse=True):
            if end > boundary:
                raise ValueError("Overlapping changes in paragraph " + anchor.para_id)
            text = text[:start] + replacement + text[end:]
            boundary = start
        projected.append(text)
    return "\n".join(projected)


def verified_intent(agent, item):
    from packages.contracts.tools import CitationRef, ProposeClauseRedlineInput
    from backend.core.word.engine import locate

    fact = agent.effective_facts().get(item.fact_key)
    if not fact or fact.fact_id != item.fact_id or fact.decision_id != item.decision_id:
        raise ValueError("Fact or evidence decision changed.")
    cited = {c.span_id for c in item.citations}
    if not set(fact.dependency_span_ids) <= cited:
        raise ValueError("Missing evidence dependencies for " + item.fact_key)
    change = item.ranges[0]
    refs = []
    for citation in item.citations:
        span = agent.research.spans.get(citation.span_id)
        if not span or span.version_id != citation.version_id:
            raise ValueError("Missing evidence version.")
        refs.append(CitationRef(**citation.model_dump(
            include={"span_id", "verbatim_quote", "citation_kind", "formula_cell_ref"}
        )))
    q = ProposeClauseRedlineInput(
        anchor_id=item.anchor_id, expected_substring=change.old_text,
        replacement_text=change.proposed_text, prefix_ctx=change.prefix_ctx,
        suffix_ctx=change.suffix_ctx, citations=refs, reason="Reviewed " + item.fact_key,
    )
    if list(locate(agent.scope[item.anchor_id].accepted_text, q)) != [change.start]:
        raise ValueError("Ambiguous change location.")
    if failure := agent.verify(q):
        raise ValueError(f"Evidence gate: {failure.error_code}")
    notes = [f"{c.filename}: {c.verbatim_quote}" for c in item.citations]
    return q, "\n".join([q.reason, *notes])


def compile_selection(db, run, ps, events, before):
    from backend.core.agent.research import Research
    from backend.core.word.batch import compile_batch
    from backend.core.word.oracle import verify_roundtrip

    target = db.index[ps.base_version_id]
    items = selected(ps, events)
    if ps.schedule_terms:
        from backend.core.financing.queue import compile_schedule

        return compile_schedule(db, target, ps, items, before)
    expected = validate_base(target, ps, items)
    agent = db.services.agent_factory(db, run)
    agent.ledger = db.ledgers[ps.matter_id]
    agent.research = Research(db.current(ps.matter_id), target, agent.ledger)
    agent.scope = agent.research.clauses
    intents = [verified_intent(agent, i) for i in items]
    if db.services.workflows:
        import asyncio
        from backend.word_jobs import compile_word

        result, failures = asyncio.run(compile_word(before, target, intents))
    else:
        result, failures = compile_batch(before, target, intents)
    if failures:
        raise ValueError("Unsafe selection: " + ", ".join(failures.values()))
    if db.services.workflows:
        from backend.link_jobs import linked

        result = asyncio.run(linked(before, result, target, items))
    else:
        from backend.core.word.links import link_comments

        result = link_comments(before, result, ps.matter_id, target, items)
        report = verify_roundtrip(before, result, expected_text=expected)
        if not report.passed:
            raise ValueError(f"Projection failed: {report.mismatches}")

    edits = [
        dict(anchor=str(i.anchor_id), candidate_id=str(i.item_id), fact=i.fact_key,
             original=q.expected_substring, replacement=q.replacement_text,
             comment=message, citations=[agent.citation(c) for c in q.citations])
        for i, (q, message) in zip(items, intents)
    ]
    return result, edits
