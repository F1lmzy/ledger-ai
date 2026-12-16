"""Trusted deployment rules. Never select a profile from uploaded document content."""

import os
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, model_validator


def _pattern(value: str):
    try:
        return re.compile(value, re.I)
    except (TypeError, re.error) as exc:
        raise ValueError("Invalid rule expression") from exc


Pattern = Annotated[re.Pattern[str], BeforeValidator(_pattern)]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Slot(Rule):
    key: str | None
    slot: Pattern | None = None
    left: Pattern | None = None
    right: Pattern | None = None
    text: Pattern | None = None

    def matches(self, text, match):
        return (
            (not self.slot or self.slot.search(match[0]))
            and (not self.left or self.left.search(text[:match.start()]))
            and (not self.right or self.right.search(text[match.end():]))
            and (not self.text or self.text.search(text))
        )


class Message(Rule):
    title: str
    note: str
    facts: list[str] = []


class Note(Message):
    needed: str
    all: list[str] = []
    any: list[str] = []
    conflict_prefix: str = ""
    conflict_label: str = ""
    issue_type: str = ""
    issue_prompt: str = ""

    def matches(self, lower):
        return all(s.casefold() in lower for s in self.all) and (
            not self.any or any(s.casefold() in lower for s in self.any)
        )


class Schedule(Message):
    note_key: str
    columns: dict[str, str]
    contexts: dict[str, str]


class Cascade(Message):
    pattern: Pattern


class Window(Rule):
    key: str
    pattern: Pattern


class Selector(Rule):
    filename: Pattern | None = None
    sample: Pattern | None = None

    def matches(self, name, sample):
        return (not self.filename or self.filename.search(name)) and (
            not self.sample or self.sample.search(sample)
        )


class Document(Selector):
    patterns: dict[str, Pattern]

    @model_validator(mode="after")
    def check_patterns(self):
        if any(p.groups < 1 for p in self.patterns.values()):
            raise ValueError("Each extraction needs a value capture")
        return self


class Instrument(Selector):
    holder: Pattern
    principal: str = ""
    amounts: dict[str, Pattern] = {}

    @model_validator(mode="after")
    def check_patterns(self):
        if self.holder.groups < (2 if self.principal else 1):
            raise ValueError("Missing holder or principal capture")
        if any(p.groups < 1 for p in self.amounts.values()):
            raise ValueError("Missing amount capture")
        return self


class Workbook(Rule):
    holder: str
    required: list[str]
    totals: list[str]
    columns: dict[str, str]
    per_holder: dict[str, str] = {}


class Profile(Rule):
    version: Literal[1]
    slots: list[Slot]
    notes: list[Note]
    documents: list[Document]
    labels: dict[str, str] = {}
    formats: dict[str, Literal["integer", "currency"]] = {}
    instruments: list[Instrument] = []
    normalize_title: list[str] = []
    board_counts: dict[str, str] = {}
    workbook: Workbook | None = None
    schedule: Schedule | None = None
    cascade: Cascade | None = None
    closing_window: Window | None = None
    signature_series: str | None = None
    security_fact: str | None = None

    @model_validator(mode="after")
    def check_bindings(self):
        if any(not (s.slot or s.left or s.right or s.text) for s in self.slots):
            raise ValueError("Unconditional slot mapping")
        if len({n.title for n in self.notes}) != len(self.notes):
            raise ValueError("Duplicate note title")
        if self.schedule:
            keys = set(self.schedule.columns.values())
            if self.schedule.note_key not in keys or not keys <= self.schedule.contexts.keys():
                raise ValueError("Invalid schedule note key or context")
        return self


def load_profile():
    path = os.getenv("LEDGER_RULES_PATH") or Path(__file__).parents[1] / "config/financing.json"
    return Profile.model_validate_json(Path(path).read_bytes())


PROFILE = load_profile()
