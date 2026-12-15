"""Version 1: one legal decision may require several Word occurrences."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Slot(Record):
    anchor: Text  # Unique substring of the original accepted paragraph
    original: Text | Literal[""]  # Empty means first data cell below the header
    row_header: Text | None = None  # Another heading in the same table row
    after: str = ""  # Immediate left context to distinguish identical blanks


class Evidence(Record):
    file: Text
    location: Text  # e.g. p1 or Sheet!B3
    quote: Text  # Include the legal role, not just the number


class Decision(Record):
    key: Text
    material: bool
    action: Literal["fill", "calculate", "preserve", "flag_conflict", "abstain"]
    slots: tuple[Slot, ...] = ()
    subject: Text | None = None  # Ledger-only conflict, keyed by holder
    answers: tuple[Text, ...] = ()
    disputed: tuple[Text, ...] = ()  # Values a holder finding must contrast
    requires: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def consistent(self):
        writes = self.action in {"fill", "calculate"}
        conflict = self.action == "flag_conflict"
        if writes != bool(self.answers):
            raise ValueError("only fills and calculations require answers")
        if writes and not self.requires:
            raise ValueError("unsupported answer")
        if conflict and len(set(self.requires)) < 2:
            raise ValueError("conflict needs competing evidence")
        if bool(self.slots) == bool(self.subject) or (self.subject and not conflict):
            raise ValueError("provide Word slots or a ledger conflict subject")
        if self.subject and len(set(self.disputed)) < 2:
            raise ValueError("holder issue needs competing values")
        if self.disputed and not self.subject:
            raise ValueError("disputed values require a subject")
        if any(s.original in self.answers for s in self.slots):
            raise ValueError("answer cannot be the original placeholder")
        return self


class Case(Record):
    version: Literal[1]
    name: Text
    authorship: Literal["engineer", "counsel-reviewed"]
    target: Text
    sources: tuple[Text, ...] = Field(min_length=1)
    instruction: Text
    decisions: tuple[Decision, ...] = Field(min_length=1)
    other_blanks: tuple[Text, ...] = ()  # Unscored literal placeholders in a partial sample
    other_columns: tuple[Text, ...] = ()
    forbidden: tuple[Text, ...] = ()  # Additional protected original passages

    @model_validator(mode="after")
    def unique(self):
        groups = {
            "file": (self.target, *self.sources),
            "key": [d.key for d in self.decisions],
            "slot": [s for d in self.decisions for s in d.slots],
            "subject": [d.subject for d in self.decisions if d.subject],
        }
        for kind, values in groups.items():
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate {kind}")
        for d in self.decisions:
            if any(r.file not in self.sources and not (
                d.action == "flag_conflict" and r.file == self.target
                and r.location == "original" and d.slots
            ) for r in d.requires):
                raise ValueError("unknown evidence source")
            if d.answers and any(s.anchor in p and s.original in p
                                 for s in d.slots for p in self.forbidden):
                raise ValueError("protected answer range")
        return self
