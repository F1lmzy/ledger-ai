"""Build pending, all-or-nothing Exhibit A redlines. Never update a head."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, Field

from backend.core.word.batch import EmptyCell, compile_batch

from .layout import locate_grid
from .models import FinancingInputs
from .settlement import Settlement, SettlementRow, settle


class ProposedCell(BaseModel):
    allocation_id: str
    role: str
    anchor_id: UUID
    text: str
    input_keys: list[str]
    calculation_steps: list[str] = Field(default_factory=list)


class Schedule(BaseModel):
    document_id: UUID
    base_version_id: UUID
    settlement: Settlement
    cells: list[ProposedCell] = Field(default_factory=list)
    tasks: list[str] = Field(default_factory=list)


@dataclass
class Candidate:
    proposal: Schedule
    redline: bytes | None = None


def number(value):
    text = format(value, ",f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def values(row: SettlementRow):
    a = row.allocation
    shares = number(row.shares)
    result = {"holder": a.holder_name, "total": shares}
    if a.kind == "cash":
        result.update(cash="$" + number(a.cash_amount), purchased=shares)
    else:
        result.update(principal="$" + number(a.converted_principal), conversion=shares)
    return result


def _lineage(settlement, deal):
    keys = {"cash:" + c.commitment_id: c.committed_amount.key for c in deal.committed_cash}
    keys.update({"convertible:" + c.instrument_id: c.principal.key for c in deal.convertibles})
    names = [s.name for s in settlement.calculation.steps]
    safe = [n for n in names if n.startswith("safe_")]
    cash = [n for n in names if n in {
        "committed_cash_total", "residual_ownership_fraction", "post_closing_fd", "cash_share_price"
    }]

    def lineage(a, role):
        if role in {"holder", "principal", "cash"}:
            return [keys[a.allocation_id]], []
        if a.kind == "cash":
            steps = safe + cash + ["cash_shares:" + a.allocation_id.split(":", 1)[1]]
        else:
            steps = safe[:2] + [n for n in safe[2:] if n.split(":", 1)[1] == a.allocation_id.split(":", 1)[1]]
        return a.input_keys, steps

    return lineage


def _source_note(ref):
    source = f"\n{ref.filename} {ref.locator}: {ref.quote}"
    if ref.span_id and ref.version_id:
        source += f" /api/sources/{ref.version_id}/spans/{ref.span_id}"
    return source


def propose_schedule(data: bytes, target, deal: FinancingInputs, *, illustration=False, isolated=False) -> Candidate:
    settlement = settle(deal, illustration=illustration)
    proposal = Schedule(
        document_id=target.document.id, base_version_id=target.document.head_version_id,
        settlement=settlement,
    )
    if settlement.status != "RECONCILED":
        proposal.tasks.append("Leave prices, purchaser shares and pool increase bracketed.")
        return Candidate(proposal)
    if deal.currency != "USD":
        proposal.tasks.append("Provide a schedule denominated in " + deal.currency + ".")
        return Candidate(proposal)
    try:
        if isolated:
            import asyncio
            from backend.layout_jobs import layout

            grid = asyncio.run(layout(data, target, "grid"))
        else:
            grid = locate_grid(data, target)
    except ValueError as exc:
        proposal.tasks.append(str(exc))
        return Candidate(proposal)

    if grid.needs_address:
        proposal.tasks.append("Confirm notice addresses for each purchaser.")
    if len(settlement.rows) > len(grid.blanks):
        for row in settlement.rows[len(grid.blanks):]:
            a = row.allocation
            proposal.tasks.append(f"Add blank Exhibit A row for {a.holder_name} ({a.allocation_id}).")
        return Candidate(proposal)

    sources = {s.key: s.evidence for s in settlement.calculation.input_traces}
    lineage = _lineage(settlement, deal)
    intents = []
    for row, cells in zip(settlement.rows, grid.blanks):
        a = row.allocation
        for role, value in values(row).items():
            keys, steps = lineage(a, role)
            refs = [ref for k in keys for ref in sources[k]]
            note = f"Exhibit A — {a.allocation_id}, {a.security_class}"
            if steps:
                note += f" at ${number(a.price_per_share)}; {settlement.policy.share_rounding}"
            note += "".join(_source_note(r) for r in refs)
            proposal.cells.append(ProposedCell(
                allocation_id=a.allocation_id, role=role, anchor_id=cells[role],
                text=value, input_keys=keys, calculation_steps=steps,
            ))
            intents.append((EmptyCell(cells[role], value, refs), note))
    if isolated:
        from backend.word_jobs import compile_word

        redline, failures = asyncio.run(compile_word(data, target, intents))
    else:
        redline, failures = compile_batch(data, target, intents)
    if failures:
        raise ValueError("Reject partial Exhibit A batch")
    return Candidate(proposal, redline)
