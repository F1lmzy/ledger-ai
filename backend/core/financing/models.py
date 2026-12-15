"""Typed financing inputs with independent unresolved states and entity matching."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.core.decisions import AuthorityKind

InputState = Literal[
    "verified", "calculated", "selected_evidence", "explicit_assumption",
    "missing", "conflicting", "invalid_decision", "ambiguous_entity",
    "unapproved", "unsupported",
]
RESOLVED_STATES = frozenset({"verified", "calculated", "selected_evidence", "explicit_assumption"})
UnitKind = Literal["currency", "shares", "percent", "price_per_share", "ratio"]
ShareRoundingMode = Literal["floor_whole", "half_up_whole", "half_even_whole", "exact_unrounded"]
PriceBasis = Literal["post_money_cap_pre_financing_pool", "other", "unspecified"]


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    span_id: UUID | None = None
    version_id: UUID | None = None
    document_id: UUID | None = None
    filename: str
    locator: str = ""
    formula: str | None = None
    quote: str = ""
    value: str | None = None


class PricingScalar(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    value: Decimal | None = None
    unit: UnitKind
    currency: str | None = None
    as_of: date | None = None
    security_class: str | None = None
    authority: AuthorityKind = "none"
    state: InputState = "missing"
    evidence: list[EvidenceRef] = Field(default_factory=list)
    decision_id: UUID | None = None
    unresolved_reason: str | None = None

    @property
    def is_resolved(self) -> bool:
        return self.state in RESOLVED_STATES and self.value is not None


class HolderIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical_name: str
    raw_name: str = ""
    entity_id: str | None = None
    match_state: Literal["exact", "resolved_decision", "ambiguous"] = "exact"
    candidate_names: list[str] = Field(default_factory=list)
    decision_id: UUID | None = None

    @property
    def is_resolved(self) -> bool:
        if not self.canonical_name.strip():
            return False
        if self.match_state == "exact":
            return True
        return self.match_state == "resolved_decision" and self.decision_id is not None


class CashCommitment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commitment_id: str
    holder: HolderIdentity
    security_class: str
    committed_amount: PricingScalar
    is_lead: bool = False


class ConvertibleInstrument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: str
    holder: HolderIdentity
    instrument_family: str
    security_class: str = ""
    principal: PricingScalar
    valuation_cap: PricingScalar | None = None
    discount_rate: Decimal | None = None
    has_mfn: bool = False
    has_accrued_interest: bool = False
    price_basis: PriceBasis = "unspecified"
    approvals_complete: bool = False
    share_definition_complete: bool = False
    approval_missing: list[str] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class PositionConflict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    holder_name: str
    security_type: str
    schedule_amount: Decimal | None = None
    record_amount: Decimal | None = None
    schedule_span_id: UUID | None = None
    record_span_id: UUID | None = None
    aggregate_equal: bool = False


class RoundingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    share_rounding: ShareRoundingMode
    price_decimals: int | None = None
    price_rounding: Literal["ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN"] = (
        "ROUND_HALF_UP"
    )
    cash_residual_treatment: Literal[
        "refund_excess_cash", "adjust_cash_to_rounded_shares", "require_counsel_review"
    ] = "require_counsel_review"


class FinancingInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    matter_id: UUID | None = None
    deal_name: str
    currency: str = "USD"
    capitalization_date: date | None = None
    security_class: str = ""
    common_outstanding: PricingScalar
    options_outstanding: PricingScalar
    plan_reserve: PricingScalar
    post_money_valuation: PricingScalar
    target_pool_percent: PricingScalar
    committed_cash: list[CashCommitment] = Field(default_factory=list)
    max_additional_cash: PricingScalar | None = None
    convertibles: list[ConvertibleInstrument] = Field(default_factory=list)
    rounding_policy: RoundingPolicy | None = None
    position_conflicts: list[PositionConflict] = Field(default_factory=list)

    def committed_cash_total(self) -> Decimal:
        return sum(
            (c.committed_amount.value for c in self.committed_cash if c.committed_amount.is_resolved),
            Decimal("0"),
        )

    def converted_principal_total(self) -> Decimal:
        return sum(
            (c.principal.value for c in self.convertibles if c.principal.is_resolved),
            Decimal("0"),
        )

    def all_scalars(self) -> list[PricingScalar]:
        out = [
            self.common_outstanding,
            self.options_outstanding,
            self.plan_reserve,
            self.post_money_valuation,
            self.target_pool_percent,
        ]
        if self.max_additional_cash is not None:
            out.append(self.max_additional_cash)
        out.extend(c.committed_amount for c in self.committed_cash)
        for conv in self.convertibles:
            out.append(conv.principal)
            if conv.valuation_cap is not None:
                out.append(conv.valuation_cap)
        return out
