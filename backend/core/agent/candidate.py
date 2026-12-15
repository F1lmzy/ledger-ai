"""Source-relative Word operations. Identity excludes mutable review state."""

from typing import Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict

from packages.contracts.tools import ProposeClauseRedlineInput


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    document: UUID
    version: UUID
    offset: int
    proposal: ProposeClauseRedlineInput
    dependencies: list[UUID]
    origin: Literal["rule", "planner"]
    disposition: str = "PENDING"

    @property
    def id(self):
        q = self.proposal
        return uuid5(self.version, f"{q.anchor_id}:{self.offset}:{q.model_dump_json()}")

    @classmethod
    def capture(cls, agent, q, offset, origin):
        doc = agent.research.target.document
        return cls(
            document=doc.id, version=doc.head_version_id, offset=offset,
            proposal=q, origin=origin,
            dependencies=sorted(agent.calculation_inputs(q) or ()),
        )

    def attach(self, row):
        row.update(candidate_id=str(self.id), candidate=self.model_dump(mode="json"))

    def check(self, target, row, q):
        doc = target.document
        if (self.document, self.version, self.offset, self.proposal, str(self.id)) != (
            doc.id, doc.head_version_id, row["offset"], q, row["candidate_id"]
        ):
            raise ValueError("Stale Word candidate")
