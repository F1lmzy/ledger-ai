"""A pending schedule group bound to a 5A evidence and decision snapshot."""

from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid5

from pydantic import BaseModel

from backend.core.dependencies import ImpactReport, compute_impact

from .binding import CurrentSources
from .graph import allocation_edges
from .models import FinancingInputs
from .schedule import Schedule, propose_schedule
from .terms import current_terms


class PendingSchedule(BaseModel):
    group_id: UUID
    matter_id: UUID
    dependency_fingerprint: str
    schedule: Schedule
    impact: ImpactReport
    affected_cells: list[UUID]
    unaffected_inputs: list[str]


@dataclass
class Review:
    pending: PendingSchedule
    redline: bytes | None


def review_schedule(
    data: bytes, target, ledger, documents, reviewed: FinancingInputs, *, decisions=(), changed=(), isolated=False
) -> Review:
    """Rebuild on every review. A changed fingerprint invalidates the entire prior group."""
    sources = CurrentSources(ledger, documents, decisions)
    if target not in sources.docs or target.document.role != "target_docx":
        raise ValueError("Expected current matter target")
    deal = current_terms(sources, reviewed)
    candidate = propose_schedule(data, target, deal, isolated=isolated)
    schedule = candidate.proposal
    keys = [s.key for s in deal.all_scalars() if s is not deal.max_additional_cash]
    impact = compute_impact(
        ledger, sources.docs, fact_keys=changed or keys, decisions=decisions,
        extra_fact_edges=allocation_edges(deal),
    )
    affected = set(impact.affected_facts)
    hits = [c.anchor_id for c in schedule.cells if affected.intersection(c.input_keys)]
    usable = [s.key for s in deal.all_scalars() if s.is_resolved and s.key not in affected
              and s.state != "explicit_assumption"]
    digest = sha256(data)
    digest.update(impact.dependency_fingerprint.encode())
    digest.update(deal.model_dump_json().encode())
    digest.update(schedule.model_dump_json().encode())
    fingerprint = digest.hexdigest()
    pending = PendingSchedule(
        group_id=uuid5(schedule.base_version_id, "exhibit-a:v1:" + fingerprint),
        matter_id=ledger.matter_id, dependency_fingerprint=fingerprint,
        schedule=schedule, impact=impact, affected_cells=hits, unaffected_inputs=usable,
    )
    return Review(pending, candidate.redline)
