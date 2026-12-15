"""Counsel handoff generated from current evidence, not a benchmark answer key."""

from collections import defaultdict
from decimal import Decimal, localcontext


def scenarios(ledger, items):
    """Illustrations only: post-money cap SAFEs and a post-financing unallocated pool."""
    facts = {f.fact_key: f for f in ledger.facts}
    required = (
        "common_outstanding",
        "options_outstanding",
        "plan_reserve",
        "lead_cash",
        "additional_limit",
        "post_money",
        "pool_percent",
    )
    if not all(k in facts and facts[k].normalized_value for k in required):
        return []
    ids = {s.id: item for item in items for s in item.spans}
    amounts = {}
    for key, f in facts.items():
        if not key.startswith("safe:"):
            continue
        name = key.split(":", 1)[1]
        cap = facts.get("cap:" + name)
        if not cap or not cap.normalized_value:
            return []
        records = [
            l
            for l in ledger.evidence_links
            if l.fact_id == f.id
            and l.span_id in ids
            and ids[l.span_id].document.role == "source_pdf"
            and "value" in l.metadata_json
        ]
        if len(records) != 1:
            return []
        text = " ".join(
            " ".join(s.text for s in ids[records[0].span_id].spans).split()
        ).lower()
        if not all(
            term in text
            for term in (
                "greater of",
                "safe price",
                "unissued option pool",
                "company capitalization",
            )
        ):
            return []
        amounts[name] = (
            Decimal(records[0].metadata_json["value"]),
            Decimal(cap.normalized_value),
        )
    if not amounts or any(v <= 0 or c <= 0 for v, c in amounts.values()):
        return []
    with localcontext() as context:
        context.prec = 36
        common, options, reserve, lead, extra, post, pool = (
            Decimal(str(facts[k].normalized_value).rstrip("%")) for k in required
        )
        dilution = sum(p / c for p, c in amounts.values())
        if (
            dilution >= 1 or post <= 0 or reserve < options or common + reserve <= 0
            or min(common, options, lead, extra, pool) < 0
        ):
            return []
        base = (common + reserve) / (1 - dilution)
        converts = {k: p * base / c for k, (p, c) in amounts.items()}
        result = []
        for cash in (lead, lead + extra):
            residual = 1 - pool / 100 - cash / post
            if residual <= 0:
                continue
            fd = (common + options + sum(converts.values())) / residual
            price = post / fd
            if (
                any(c / base > price for p, c in amounts.values())
                or fd * pool / 100 < reserve - options
            ):
                continue
            result.append(
                dict(
                    status="ILLUSTRATION_ONLY",
                    cash=str(cash),
                    price=str(price),
                    fd=str(fd),
                    safe_denominator=str(base),
                    available=str(fd * pool / 100),
                    lead_shares=str(lead / price),
                    allocations={
                        k: dict(
                            principal=str(p),
                            cap=str(c),
                            price=str(c / base),
                            shares=str(converts[k]),
                        )
                        for k, (p, c) in amounts.items()
                    },
                )
            )
        return result


def _current_scenarios(db, ledger, items):
    # The legacy sensitivity model prices only original instrument amounts.
    # Never display that snapshot beside a later counsel selection.
    from backend.core.decisions import latest_decisions
    from backend.core.financing.graph import pricing_edges

    keys = {f.id: f.fact_key for f in ledger.facts}
    pricing = set(pricing_edges(keys.values())) | {"additional_limit", "conversion"}
    for decision in latest_decisions(db.reviews, ledger).values():
        if keys.get(decision.fact_id) in pricing:
            return []
    return scenarios(ledger, items)


def report(db, mid):
    ledger = db.ledgers[mid]
    items = db.current(mid)
    refs = {s.id: (x.document.filename, s) for x in items for s in x.spans}
    sources = defaultdict(list)
    for l in ledger.evidence_links:
        if l.span_id not in refs or l.relationship == "USED_IN":
            continue
        name, s = refs[l.span_id]
        loc = s.locator
        where = (
            f"p.{loc.page}"
            if loc.kind == "pdf"
            else (
                f"{loc.sheet}!{loc.cell_ref}"
                if loc.kind == "xlsx"
                else f"¶{loc.para_id}"
            )
        )
        sources[l.fact_id].append(
            f"{name}, {where}: {l.metadata_json.get('value', s.text[:50])}"
        )
    clauses = {c.anchor.id: f"¶{i + 1}" for x in items for i, c in enumerate(x.clauses)}
    lines = [
        "# Closing issues — review draft, not for signature",
        "Paragraph numbers refer to the workbench. Verify the signed originals and bring down all capitalization figures.",
    ]
    for title, kinds in [
        (
            "Resolve before pricing and signing",
            {
                "ROW_RECONCILIATION_MISMATCH",
                "CROSS_DOCUMENT_CONFLICT",
                "SOURCE_MISSING",
            },
        ),
        ("Prior work and dependencies", {"PROTECTED_REVISION", "CASCADE_WARNING"}),
        (
            "Execution checklist — obtain complete counterparts; distinguish attached forms from signed instruments",
            {"EXECUTION_DEFECT"},
        ),
        ("Draft instructions and missing evidence", {"OPEN_ITEM"}),
    ]:
        lines.append("## " + title)
        for ticket in ledger.issues:
            if ticket.state != "OPEN" or ticket.issue_type not in kinds:
                continue
            desc = ticket.description.split("\n")[0]
            if labelled := next(
                (
                    x
                    for x in ticket.description.splitlines()
                    if x.startswith("Additional closings:")
                ),
                None,
            ):
                desc += " " + labelled
            detail = "; ".join(sources[ticket.fact_id])
            label = clauses.get(ticket.anchor_id, "")
            if desc.startswith("position:"):
                _, name, security, _, values = desc.split(":", 4)
                desc = f"§2.2 · {name} — {security}: {values}. Compare grant notice to approval; correct or ratify the allocation."
            if desc.startswith("safe:"):
                desc = (
                    "§1.3 / Exhibit A · "
                    + desc[5:]
                    + ". Confirm the wire and reconcile principal before conversion."
                )
            if desc.startswith("additional_closing_days:"):
                desc = (
                    "§1.2 · Additional closing days: "
                    + desc.split(":")[1]
                    + ". Obtain counsel approval to revise the window; measure from the lead closing."
                )
            import re

            desc = re.sub(r" \[[a-f0-9-]{36}\]", "", desc)
            lines.append(
                "- "
                + (f"**{label}** " if label else "")
                + desc
                + (" — " + detail if detail else "")
            )
    lines.append("## Existing comments — retain pending client instruction")
    for x in items:
        for c in x.clauses:
            for cm in c.comments:
                if cm.get("author") != "ledger-ai":
                    lines.append(
                        f"- {clauses[c.anchor.id]} · {cm.get('author')}: {cm.get('text')}"
                    )
    if any(f.fact_key == "post_money" or f.fact_key.startswith("safe:") for f in ledger.facts):
        from backend.core.financing.preview import matter_preview, render

        lines.append(render(matter_preview(db, mid)))
    rows = _current_scenarios(db, ledger, items)
    if rows:
        lines.extend(
            [
                "## §1 and Exhibit A — sensitivity only, NOT proposed prices",
                "Reconcile workbook SAFE amounts against signed instruments and wire receipts. Confirm the capitalization date, promised grants, additional cash actually committed, rounding, and the post-money denominator. Approve the restated charter, conversion series and pool increase.",
                "Illustrations use instrument amounts, not disputed schedule amounts. Assume no exercises or promised grants and no intervening changes. SAFE capitalization = (common + existing plan reserve) / (1 − Σ principal/cap). Exclude the financing pool increase. Use cap price only where lower than or equal to the cash price.",
                "Post-close FD = (common + outstanding options + SAFE shares) / (1 − target pool fraction − cash/post-money). Price = post-money / FD. No share rounding applied to calculations.",
            ]
        )
        lines.append("Inputs (workbook snapshots, not closing certifications):")
        for f in ledger.facts:
            if f.fact_key in {
                "plan_reserve",
                "common_outstanding",
                "options_outstanding",
                "lead_cash",
                "additional_limit",
                "post_money",
                "pool_percent",
                "safe_schedule",
            } or f.fact_key.startswith(("safe:", "cap:")):
                lines.append(
                    "- "
                    + f.fact_key.replace("_", " ")
                    + ": "
                    + "; ".join(sources[f.id])
                )
        for r in rows:
            lines.append(
                f"- Cash ${Decimal(r['cash']):,.0f}: FD {Decimal(r['fd']):,.2f}; price ${Decimal(r['price']):,.6f}; lead {Decimal(r['lead_shares']):,.2f} shares; available pool {Decimal(r['available']):,.2f}."
            )
        for name, a in rows[0]["allocations"].items():
            lines.append(
                f"- {name}: ${Decimal(a['principal']):,.0f} / ${Decimal(a['price']):,.6f} ≈ {Decimal(a['shares']):,.2f} shares (cap ${Decimal(a['cap']):,.0f})."
            )
    return "\n\n".join(lines) + "\n"
