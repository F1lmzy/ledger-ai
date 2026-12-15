"""Eligibility checks for supported preferred-financing instruments and conflicts."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.core.ledger.rows import Position, reconcile_rows

from .entities import normalize_entity_name
from .models import FinancingInputs, PositionConflict, PricingScalar

SUPPORTED_INSTRUMENT_FAMILY = "post_money_valuation_cap_safe"
SUPPORTED_PRICE_BASIS = "post_money_cap_pre_financing_pool"


class EligibilityBlocker(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    scope: Literal["deal", "instrument", "holder", "cash", "position"]
    target: str
    message: str
    fact_keys: list[str] = Field(default_factory=list)
    blocks_scenario: bool = False


class InstrumentEligibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: str
    holder: str
    supported: bool
    eligible: bool
    blocker_codes: list[str] = Field(default_factory=list)


class EligibilityReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    eligible_for_definitive: bool
    eligible_for_scenario: bool
    blockers: list[EligibilityBlocker] = Field(default_factory=list)
    instrument_statuses: dict[str, InstrumentEligibility] = Field(default_factory=dict)
    preserved_verified_facts: dict[str, PricingScalar] = Field(default_factory=dict)


def detect_position_conflicts(
    schedule: list[Position], records: list[Position]
) -> list[PositionConflict]:
    """Detect row-level holder mismatches even when aggregate totals match."""
    s_tot, r_tot = defaultdict(Decimal), defaultdict(Decimal)
    for p in schedule:
        s_tot[p.security_type.casefold()] += p.amount
    for p in records:
        r_tot[p.security_type.casefold()] += p.amount
    out = []
    for sched, rec in reconcile_rows(schedule, records):
        ref = sched or rec
        sec = ref.security_type
        out.append(PositionConflict(
            holder_name=ref.holder_name, security_type=sec,
            schedule_amount=sched.amount if sched else None,
            record_amount=rec.amount if rec else None,
            schedule_span_id=sched.span_id if sched else None,
            record_span_id=rec.span_id if rec else None,
            aggregate_equal=s_tot[sec.casefold()] == r_tot[sec.casefold()],
        ))
    return out


def _validate_sources(inputs, add):
    required = [
        (inputs.common_outstanding, "shares"), (inputs.options_outstanding, "shares"),
        (inputs.plan_reserve, "shares"), (inputs.post_money_valuation, "currency"),
        (inputs.target_pool_percent, "percent"),
    ]
    required.extend((c.committed_amount, "currency") for c in inputs.committed_cash)
    for c in inputs.convertibles:
        required.append((c.principal, "currency"))
        if c.valuation_cap:
            required.append((c.valuation_cap, "currency"))

    for s, unit in required:
        if not s.is_resolved:
            continue
        if s.unit != unit or (unit == "currency" and not s.currency):
            add("INVALID_UNIT", "deal", s.key, f"Require {unit} with applicable currency.", [s.key], True)
        if s.state == "explicit_assumption" or s.authority == "assumption":
            add("ASSUMPTION_ONLY", "deal", s.key, "Confirm assumption with evidence.", [s.key])
        elif not any(e.filename and e.locator and e.quote for e in s.evidence):
            add("MISSING_SOURCE", "deal", s.key, "Identify source and exact location.", [s.key])
        if s.state == "selected_evidence" and not s.decision_id:
            add("MISSING_DECISION", "deal", s.key, "Identify the selecting decision.", [s.key])

    holders = [c.holder for c in [*inputs.committed_cash, *inputs.convertibles]]
    counts = Counter(normalize_entity_name(h.canonical_name) for h in holders)
    for h in holders:
        name = normalize_entity_name(h.canonical_name)
        if not name or (counts[name] > 1 and not (h.decision_id and h.entity_id and h.is_resolved)):
            add("DUPLICATE_HOLDER", "holder", h.canonical_name,
                "Identify each same-name holder by entity ID and counsel decision.")

    identifiers = {
        "facts": [s.key for s in inputs.all_scalars()],
        "instruments": [c.instrument_id for c in inputs.convertibles],
        "commitments": [c.commitment_id for c in inputs.committed_cash],
    }
    for name, keys in identifiers.items():
        if len(set(keys)) != len(keys) or any(not k.strip() for k in keys):
            add("INVALID_IDENTIFIER", "deal", name, f"Require unique nonempty {name}.", keys, True)


def evaluate_eligibility(inputs: FinancingInputs) -> EligibilityReport:
    """Validate supported instrument family, approvals, definitions and conflicts."""
    blockers: list[EligibilityBlocker] = []
    preserved = {s.key: s for s in inputs.all_scalars() if s.is_resolved and s.state != "explicit_assumption" and s.authority != "assumption"}

    def add(code, scope, target, message, keys=(), scenario=False):
        blockers.append(EligibilityBlocker(
            code=code, scope=scope, target=target, message=message,
            fact_keys=list(keys), blocks_scenario=scenario,
        ))

    _validate_sources(inputs, add)

    def check_ccy(sc: PricingScalar, scope, target):
        if sc.currency and sc.currency != inputs.currency:
            add("CURRENCY_MISMATCH", scope, target, f"{sc.key} uses {sc.currency}, expected {inputs.currency}.", [sc.key], True)

    for sc in (inputs.common_outstanding, inputs.options_outstanding, inputs.plan_reserve, inputs.post_money_valuation, inputs.target_pool_percent):
        if not sc.is_resolved:
            add(f"UNRESOLVED_{sc.state.upper()}", "deal", sc.key, sc.unresolved_reason or f"{sc.key} is {sc.state}.", [sc.key], True)
        elif sc.unit == "currency":
            check_ccy(sc, "deal", sc.key)

    if inputs.capitalization_date is None:
        add("MISSING_CAPITALIZATION_DATE", "deal", "capitalization_date", "Confirm capitalization bring-down date before definitive pricing.")
    if not inputs.security_class:
        add("MISSING_SHARE_DEFINITION", "deal", "security_class", "Confirm authorized financing security class definition.")
    if inputs.rounding_policy is None:
        add("MISSING_ROUNDING_POLICY", "deal", "rounding_policy", "Select an explicit fractional-share rounding policy.")
    if not inputs.committed_cash:
        add("MISSING_COMMITTED_CASH", "cash", "committed_cash", "At least one committed cash purchaser is required.", (), True)

    for c in inputs.committed_cash:
        if not c.security_class or c.security_class != inputs.security_class:
            add("CASH_CLASS_MISMATCH", "cash", c.commitment_id, "Confirm cash share class.")
        if not c.holder.is_resolved:
            add("AMBIGUOUS_ENTITY_MATCH", "holder", c.holder.raw_name or c.holder.canonical_name,
                f"Ambiguous entity match for {c.holder.canonical_name}: {c.holder.candidate_names}.", [c.committed_amount.key])
        if not c.committed_amount.is_resolved or c.committed_amount.value <= 0:
            add("UNRESOLVED_COMMITTED_CASH", "cash", c.commitment_id,
                f"Committed cash for {c.holder.canonical_name} is unresolved or non-positive.", [c.committed_amount.key], True)
        else:
            check_ccy(c.committed_amount, "cash", c.commitment_id)

    statuses: dict[str, InstrumentEligibility] = {}
    for conv in inputs.convertibles:
        codes: list[str] = []
        supported = (
            conv.instrument_family == SUPPORTED_INSTRUMENT_FAMILY
            and conv.discount_rate is None and not conv.has_mfn and not conv.has_accrued_interest
        )
        if not supported:
            codes.append("UNSUPPORTED_INSTRUMENT")
            add("UNSUPPORTED_INSTRUMENT", "instrument", conv.instrument_id,
                f"{conv.holder.canonical_name} ({conv.instrument_family}) is outside supported post-money cap SAFEs.", [conv.principal.key], True)
        if not conv.holder.is_resolved:
            codes.append("AMBIGUOUS_ENTITY_MATCH")
            add("AMBIGUOUS_ENTITY_MATCH", "holder", conv.instrument_id, f"Resolve ambiguous entity for {conv.holder.canonical_name}.", [conv.principal.key])
        if not conv.principal.is_resolved or conv.principal.value <= 0:
            code = "CONFLICTING_PRINCIPAL" if conv.principal.state == "conflicting" else "MISSING_PRINCIPAL"
            codes.append(code)
            add(code, "instrument", conv.instrument_id,
                conv.principal.unresolved_reason or f"Principal for {conv.holder.canonical_name} is {conv.principal.state}.",
                [conv.principal.key], True)
        else:
            check_ccy(conv.principal, "instrument", conv.instrument_id)
        if supported and (conv.valuation_cap is None or not conv.valuation_cap.is_resolved or conv.valuation_cap.value <= 0):
            codes.append("MISSING_VALUATION_CAP")
            cap_key = conv.valuation_cap.key if conv.valuation_cap else conv.principal.key
            add("MISSING_VALUATION_CAP", "instrument", conv.instrument_id, f"Valuation cap unresolved for {conv.holder.canonical_name}.", [cap_key], True)
        elif conv.valuation_cap is not None:
            check_ccy(conv.valuation_cap, "instrument", conv.instrument_id)
        if supported and conv.price_basis != SUPPORTED_PRICE_BASIS:
            codes.append("UNSPECIFIED_PRICE_BASIS")
            add("UNSPECIFIED_PRICE_BASIS", "instrument", conv.instrument_id, f"Price basis must be {SUPPORTED_PRICE_BASIS}.", [conv.principal.key])
        if not conv.approvals_complete or conv.approval_missing:
            codes.append("MISSING_APPROVALS")
            missing = ", ".join(conv.approval_missing) or "board/charter/holder consent"
            add("MISSING_APPROVALS", "instrument", conv.instrument_id, f"Missing approvals for {conv.holder.canonical_name}: {missing}.", [conv.principal.key])
        if not conv.share_definition_complete or not conv.security_class:
            codes.append("MISSING_SHARE_DEFINITION")
            add("MISSING_SHARE_DEFINITION", "instrument", conv.instrument_id, f"Share definition incomplete for {conv.holder.canonical_name}.", [conv.principal.key])
        statuses[conv.instrument_id] = InstrumentEligibility(
            instrument_id=conv.instrument_id, holder=conv.holder.canonical_name,
            supported=supported, eligible=not codes, blocker_codes=codes,
        )

    for pc in inputs.position_conflicts:
        note = " (equal aggregates, swapped holders)" if pc.aggregate_equal else ""
        add("ROW_RECONCILIATION_CONFLICT", "position", pc.holder_name,
            f"{pc.holder_name} ({pc.security_type}): {pc.schedule_amount} vs {pc.record_amount}{note}.",
            [f"position:{pc.holder_name}:{pc.security_type}"])

    return EligibilityReport(
        eligible_for_definitive=not blockers,
        eligible_for_scenario=not any(b.blocks_scenario for b in blockers),
        blockers=blockers, instrument_statuses=statuses, preserved_verified_facts=preserved,
    )
