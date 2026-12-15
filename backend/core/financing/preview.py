"""Read-only counsel summary; show known subtotals, not invented closing totals."""

from decimal import Decimal

from pydantic import BaseModel

from backend.core.decisions import latest_decisions

from .binding import CurrentSources
from .models import FinancingInputs
from .schedule import number
from .settlement import Settlement, settle
from .terms import current_terms


class CounselPreview(BaseModel):
    deal_name: str
    currency: str
    known_cash: Decimal | None
    additional_ceiling: Decimal | None
    known_principal: Decimal | None
    assumptions: list[str]
    bracketed: list[str]
    settlement: Settlement


def summarize(deal: FinancingInputs, *, illustration=False):
    result = settle(deal, illustration=illustration)
    ceiling = deal.max_additional_cash
    assumptions = [
        f"{s.key}: {s.value}" for s in deal.all_scalars()
        if s.state == "explicit_assumption" or s.authority == "assumption"
    ]
    bracketed = []
    if result.status != "RECONCILED":
        bracketed = [
            "cash and conversion prices", "purchaser shares", "pool increase", "post-close totals"
        ]
    bracketed.extend(s.key for s in deal.all_scalars() if not s.is_resolved)
    bracketed.extend(b.target for b in result.calculation.eligibility.blockers if b.scope == "position")

    def known(terms):
        values = [
            s.value for s in terms if s.is_resolved and s.currency == deal.currency
            and s.unit == "currency" and s.authority != "assumption" and s.state != "explicit_assumption"
        ]
        return sum(values) if values else None

    return CounselPreview(
        deal_name=deal.deal_name, currency=deal.currency,
        known_cash=known(c.committed_amount for c in deal.committed_cash),
        known_principal=known(c.principal for c in deal.convertibles),
        additional_ceiling=known([ceiling]) if ceiling else None,
        assumptions=assumptions, bracketed=bracketed, settlement=result,
    )


def matter_preview(db, mid):
    ledger = db.ledgers[mid]
    sources = CurrentSources(ledger, db.current(mid), latest_decisions(db.reviews, ledger))
    return summarize(current_terms(sources))


def render(preview: CounselPreview):
    summary = preview.settlement
    calc = summary.calculation

    def fmt(n):
        return number(n) if n is not None else "[unconfirmed]"

    lines = [
        f"## Financing review — {summary.status} (not operative language)",
        f"Known subtotals ({preview.currency}): committed cash {fmt(preview.known_cash)}; "
        f"converted principal {fmt(preview.known_principal)}; "
        f"additional ceiling {fmt(preview.additional_ceiling)} (excluded).",
    ]
    if preview.bracketed:
        lines.append("Keep bracketed: " + "; ".join(preview.bracketed) + ".")
    if calc.status == "OK":
        lines.append(
            f"Price {fmt(calc.cash_share_price)}; FD {fmt(calc.post_closing_fd)}; "
            f"pool increase {fmt(calc.pool_increase)}; allocated shares {fmt(summary.total_shares)}."
        )
        lines.append(
            f"Residuals: cash {fmt(summary.cash_residual)}; principal {fmt(summary.principal_residual)}; "
            f"shares {fmt(summary.share_residual)}."
        )
    lines.extend(f"- Assumption: {a}" for a in preview.assumptions)
    lines.extend(f"- {b.target}: {b.message}" for b in calc.eligibility.blockers)
    lines.extend(f"- {msg}" for msg in calc.math_errors + summary.review)
    return "\n".join(lines)
