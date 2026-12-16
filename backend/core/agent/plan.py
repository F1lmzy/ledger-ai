"""Clause-level decisions, not document regeneration. Inventory every bracket start."""

import re
from collections import defaultdict
from decimal import Decimal

from .candidate import Candidate
from .structure import annotate, bracket_ends, structure
from .subscription import binding_for
from backend.core.rules import PROFILE
from backend.core.word.batch import EmptyCell
from backend.core.word.signature import NOTICE
from packages.contracts import tools as t

SLOT = re.compile(r"\[[^\[\]\n]{0,160}\]")
MATERIAL = re.compile(
    r"_|^(\[)?(?:insert|specify|list|name|date|execution date|days|price|amount|company name|state|jurisdiction)\b",
    re.I,
)
LABELS = PROFILE.labels
NOTES = {rule.title: rule for rule in PROFILE.notes}
NOTE_KEYS = {rule.title: rule.facts for rule in PROFILE.notes if rule.facts}


# A corporate domicile is not a choice of forum. Reserve these elections
# for counsel, even when a source contains the proposed place verbatim.
FORUM = re.compile(
    r"\b(?:arbitration|personal jurisdiction|judicial district|choice of forum|"
    r"exclusive jurisdiction|state courts? of|code of civil procedure|venue)\b", re.I,
)


# Timing of conversion is not timing of an opinion, board requirement,
# minimum sale or the purchaser's obligation to close.
CLOSING_CHOICE = re.compile(
    r"\[\s*(?:initial(?:/applicable)?|applicable)\s*\](?=\s*Closing\b)", re.I
)
CONDITION = re.compile(
    r"obligations? of (?:each purchaser|the company)|opinion,? dated|"
    r"board of directors shall|minimum of .{0,80}shares must be sold", re.I,
)


def closing_election(text, start, end):
    return bool(CONDITION.search(text)) and any(
        match.start() < end and match.end() > start
        for match in CLOSING_CHOICE.finditer(text)
    )


def key_for(text, m):
    # First match wins, including explicit exclusions (null keys).
    for rule in PROFILE.slots:
        if rule.matches(text, m):
            return rule.key
    return None


def unresolved(text, slots):
    lower = text.casefold()
    for rule in PROFILE.notes:
        if rule.matches(lower):
            return rule.title, rule.note, rule.needed
    slot_list = ", ".join(dict.fromkeys(slots))[:90]
    return (
        "Counsel selection",
        f"Missing operative source value for {slot_list} in “{text.strip()[:90]}…”.",
        f"Operative document or counsel instruction specifying {slot_list}",
    )


def _citation_quote(fact, span, quote):
    window = PROFILE.closing_window
    if not window or fact.fact_key != window.key:
        return quote
    lines = [line for line in span.text.splitlines() if quote in line and len(line) <= 200]
    return lines[0] if len(lines) == 1 else quote


class Plan:
    def __init__(self, agent, target):
        self.agent, self.target = agent, target
        self.rows, self.pending = [], []
        self.links = defaultdict(list)
        for l in agent.ledger.evidence_links:
            self.links[l.fact_id].append(l)
        self.facts = {f.fact_key: f for f in agent.ledger.facts}
        self.effective = agent.effective_facts() if hasattr(agent, "effective_facts") else {}
        self.prior_ops = self._load_prior_ops()
        self.notes = defaultdict(list)
        self.note_refs = {}
        self.rejected = []

    def _load_prior_ops(self):
        state = getattr(self.agent, "state", None)
        doc = getattr(self.target, "document", None)
        if not state or not doc or doc.head_version_id not in getattr(state, "versions", {}):
            return {}
        from backend.core.proposals import prior_operations

        return prior_operations(state, doc.id, doc.head_version_id)[0]

    def _previously_reviewed(self, c):
        if c.has_agent_revisions or c.anchor.id in self.prior_ops:
            return True
        if not any(x["author"] == "ledger-ai" for x in c.comments):
            return False
        state = getattr(self.agent, "state", None)
        doc = getattr(self.target, "document", None)
        if not state or not doc or doc.head_version_id not in getattr(state, "versions", {}):
            return True
        cur = doc.head_version_id
        while cur and cur in state.versions:
            v = state.versions[cur]
            if v.parent_version_id and (v.metadata_json or {}).get("origin") not in {"counsel", "onlyoffice", "promote", "reconcile"}:
                return True
            cur = v.parent_version_id
        return False

    def _revisit_warranted(self, c, revisit_anchors):
        if revisit_anchors and c.anchor.id in revisit_anchors:
            return True
        if c.has_agent_revisions:
            return False
        return any(self.resolve(c.accepted_text, m)[1] is not None for m in SLOT.finditer(c.accepted_text))

    def _format(self, key, raw):
        value = str(raw)
        style = PROFILE.formats.get(key)
        if style:
            value = f"{Decimal(value):,.0f}"
        return "$" + value if style == "currency" else value

    def _ref(self, span, quote=None):
        loc = span.locator
        formula = getattr(loc, "formula", None)
        return t.CitationRef(
            span_id=span.id,
            verbatim_quote=quote or span.text,
            formula_cell_ref=f"{loc.sheet}!{loc.cell_ref}" if formula else None,
            citation_kind="CALCULATED_LINEAGE" if formula else "VERBATIM",
        )

    def get(self, key):
        ef = self.effective.get(key)
        if ef and ef.effective_status == "selected_evidence" and ef.effective_value is not None:
            refs = []
            for opt in ef.supporting_evidence:
                s = self.agent.research.spans.get(opt.span_id)
                if not s or s.version_id != opt.version_id:
                    return None
                refs.append(self._ref(s, opt.quote))
            for sid in ef.dependency_span_ids:
                if any(r.span_id == sid for r in refs):
                    continue
                if not (s := self.agent.research.spans.get(sid)):
                    return None
                refs.append(self._ref(s))
            return (self._format(key, ef.effective_value), refs) if refs else None
        f = self.facts.get(key)
        if not f or f.status not in ("verified", "calculated"):
            return None
        refs = []
        for link in self.links[f.id]:
            if link.relationship not in ("SUPPORTS", "DEPENDS_ON") or any(
                r.span_id == link.span_id for r in refs
            ):
                continue
            s = self.agent.research.spans.get(link.span_id)
            if not s:
                return None
            refs.append(self._ref(s, link.metadata_json.get("quote")))
        if refs:
            return self._format(key, f.normalized_value), refs

    def row(self, i, c, token, offset, status, key=""):
        row = dict(
            paragraph=i + 1,
            anchor=str(c.anchor.id),
            original=token,
            offset=offset,
            disposition=status,
            fact=key,
            context=c.accepted_text[max(0, offset - 50) : offset + 90],
        )
        self.rows.append(row)
        return row

    def propose(self, i, c, m, key, resolved):
        value, refs = resolved
        text = c.accepted_text
        q = t.ProposeClauseRedlineInput(
            anchor_id=c.anchor.id,
            expected_substring=m[0],
            replacement_text=value,
            prefix_ctx=text[max(0, m.start() - 56) : m.start()],
            suffix_ctx=text[m.end() : m.end() + 38],
            reason=(
                "Counsel-authorized value for " + m[0] + ": " + value
                if key == "assumption"
                else LABELS.get(key, "Match the governing source.")
            ),
            citations=refs,
            is_assumption=key == "assumption",
        )
        row = self.row(i, c, m[0], m.start(), "OPEN_ITEM", key)
        if key == "subscription_units":
            from .subscription import allocation

            if allocation(self.agent, text, m) != (value, refs):
                raise ValueError("Allocation changed")
            row["calculation"] = "Subscriber investment / unit price (exact units)"
            self.queue(q, row, self.agent.verify_sources(q))
        else:
            self.queue(q, row, self.agent.verify(q))

    def queue(self, q, row, failure, origin="rule"):
        if failure:
            self.rejected.append(
                dict(
                    paragraph=row["paragraph"],
                    proposed=q.replacement_text,
                    code=failure.error_code,
                    reason=failure.message,
                )
            )
            return
        if isinstance(q, t.ProposeClauseRedlineInput):
            candidate = Candidate.capture(self.agent, q, row["offset"], origin)
            candidate.attach(row)
            q = candidate.proposal
        message = self.agent.comment(q)
        if "calculation" in row:
            message = row["calculation"] + "\n" + message
            row["candidate"]["dependencies"] = sorted({str(r.span_id) for r in q.citations})
        if PROFILE.signature_series and row["fact"] == PROFILE.signature_series:
            clause = self.target.clauses[row["paragraph"] - 1]
            if "in witness whereof" in clause.accepted_text.lower():
                message += "\n" + NOTICE
        if label := LABELS.get(row["fact"]):
            message = label + "\n" + message
        self.pending.append((q, message, row))

    def schedule(self, i, layout):
        cell = layout[i]["cell"]
        key = cell.get("lead_key")
        schedule = PROFILE.schedule
        if not schedule or key not in schedule.contexts:
            return
        if key == schedule.note_key:
            self.notes[cell["header_index"]].append((
                schedule.title, schedule.note, schedule.facts,
            ))
        clause = self.target.clauses[i]
        row = self.row(i, clause, "", 0, "OPEN_ITEM", key)
        if result := self.get(key):
            q = EmptyCell(clause.anchor.id, *result, schedule.contexts[key])
            self.queue(q, row, self.agent.verify(q))

    def resolve(self, text, m):
        key = key_for(text, m)
        if key and key in self.facts:
            ef = self.effective.get(key)
            if ef and ef.effective_status == "explicit_assumption" and ef.effective_value is not None:
                return "assumption", (self._format(key, ef.effective_value), [])
            return key, self.get(key)
        if not key and (binding := binding_for(self.agent, text, m)):
            return binding
        if not key and MATERIAL.search(m[0]) and PROFILE.security_fact not in self.facts:
            if result := self.agent.literal(text, m):
                return "literal", result
        if m[0] in self.agent.assumptions:
            # Literal assumption keys are safe only when unique across the target.
            occurrences = sum(p.accepted_text.count(m[0]) for p in self.target.clauses)
            if occurrences == 1:
                return "assumption", (str(self.agent.assumptions[m[0]]), [])
        return key, None

    def decide_slot(self, i, c, m):
        if closing_election(c.accepted_text, m.start(), m.end()):
            if m[0] not in self.agent.assumptions:
                self.row(i, c, m[0], m.start(), "OPEN_ITEM", "closing election")
                return True
        if FORUM.search(c.accepted_text) and m[0] not in self.agent.assumptions:
            self.row(i, c, m[0], m.start(), "OPEN_ITEM", "forum election")
            return True
        key, resolved = self.resolve(c.accepted_text, m)
        if resolved:
            previous = len(self.pending)
            self.propose(i, c, m, key, resolved)
            return len(self.pending) == previous
        if key or MATERIAL.search(m[0]):
            self.row(i, c, m[0], m.start(), "OPEN_ITEM", key or "")
            return True
        self.row(
            i,
            c,
            m[0],
            m.start(),
            "INTENTIONALLY_UNCHANGED",
            "optional language; counsel election",
        )
        return False

    def citation_refs(self, fact):
        for link in self.links[fact.id]:
            if link.relationship not in ("SUPPORTS", "CONTRADICTS"):
                continue
            span = self.agent.research.spans.get(link.span_id)
            quote = link.metadata_json.get("quote") or link.metadata_json.get("value")
            if not span or not quote:
                continue
            quote = _citation_quote(fact, span, quote)
            ref = t.CitationRef(span_id=span.id, verbatim_quote=quote)
            if self.agent.gate.verify_citation(ref, span).allowed:
                yield ref

    def references(self, fact):
        for ref in self.citation_refs(fact):
            yield self.agent.reference(ref)

    def instruction(self, i, text, slots):
        if FORUM.search(text):
            self.notes[i].append((
                "Forum election",
                "Confirm arbitration, venue, court jurisdiction and procedural rules. "
                "Incorporation and registered office do not establish agreement.",
                [], "Counsel's dispute-resolution instructions",
            ))
            return
        timing = {m[0] for m in CLOSING_CHOICE.finditer(text)}
        if CONDITION.search(text) and timing.intersection(slots):
            self.notes[i].append((
                "Closing scope", "Confirm whether this condition applies at the initial "
                "closing only or also at later closings. Conversion timing does not decide this.",
                [], "Counsel confirmation of closing conditions",
            ))
            slots = [s for s in slots if s not in timing]
            if not slots:
                return
        title, note, needed = unresolved(text, slots)
        cited_keys = []
        timing_rule = PROFILE.closing_window
        window = timing_rule and self.facts.get(timing_rule.key)
        if window and window.status == "conflicting" and timing_rule.pattern.search(text):
            title = "Closing window conflict"
            cited_keys.append(window.fact_key)
            vals = " vs ".join(str(v) for v in (window.metadata_json or {}).get("values", ()))
            note = f"Conflicting closing window periods ({vals or 'competing periods'}).\n" + "\n".join(self.references(window))
            needed = "Counsel decision selecting the operative closing window period"
        rule = NOTES.get(title)
        if rule and rule.conflict_prefix:
            for f in self.facts.values():
                if f.fact_key.startswith(rule.conflict_prefix) and f.status == "conflicting":
                    note += (
                        f" Resolve {f.fact_key.removeprefix(rule.conflict_prefix)} {rule.conflict_label} conflict: "
                        + " vs ".join(f.metadata_json["values"])
                        + "."
                    )
                    cited_keys.append(f.fact_key)
                    note += "".join("\n" + source for source in self.references(f))
        if rule and rule.issue_type:
            mismatches = [
                iss.description
                for iss in self.agent.ledger.issues
                if iss.issue_type == rule.issue_type
            ]
            if mismatches:
                note += f" {rule.issue_prompt}: " + "; ".join(mismatches[:5]) + "."
        self.notes[i].append((title, note, [*NOTE_KEYS.get(title, []), *cited_keys], needed))

    def inventory(self, data=None, revisit_anchors=None, *, layout=None):
        if data:
            layout = list(structure(data, self.target))
        for i, c in enumerate(self.target.clauses):
            text = c.accepted_text
            if not text:
                if layout and layout[i]["cell"]:
                    self.schedule(i, layout)
                    if not any(r["paragraph"] == i + 1 for r in self.rows):
                        self.row(i, c, "", 0, "OPEN_ITEM", layout[i]["cell"]["header"])
                continue
            self.prior(i, c)
            reviewed = self._previously_reviewed(c)
            if reviewed and not self._revisit_warranted(c, revisit_anchors):
                self.row(
                    i, c, text[:90], 0, "INTENTIONALLY_UNCHANGED", "previously reviewed"
                )
                continue
            unresolved_slots = []
            ends = bracket_ends(text)
            matches = {m.start(): m for m in SLOT.finditer(text)}
            for start in re.finditer(r"\[", text):
                m = matches.get(start.start())
                if not m:
                    self.row(
                        i,
                        c,
                        text[start.start() : ends.get(start.start(), len(text))],
                        start.start(),
                        "INTENTIONALLY_UNCHANGED",
                        "optional block",
                    )
                    continue
                if self.decide_slot(i, c, m):
                    unresolved_slots.append(m[0])
            if unresolved_slots and not reviewed:
                self.instruction(i, text, unresolved_slots)
            cascade = PROFILE.cascade
            if cascade and cascade.pattern.search(text):
                self.notes[i].append((cascade.title, cascade.note, cascade.facts))
        self.add_notes()
        if layout:
            annotate(self.rows, layout)

    def prior(self, i, c):
        if not c.has_prior_revisions:
            return
        self.row(
            i,
            c,
            c.accepted_text[:120],
            0,
            "CONFLICT_REQUIRES_COUNSEL",
            "prior revision",
        )
        window = PROFILE.closing_window
        if not window or not window.pattern.search(c.accepted_text):
            if "[" in c.accepted_text:
                self.notes[i].append((
                    "Protected revision", "Preserve prior counsel edits. Confirm any "
                    "conflicting terms separately from the proposed fill.", [],
                ))
            return
        f = self.facts.get(window.key)
        if not f or f.status != "conflicting":
            return
        for ref in self.references(f):
            note = (
                f"Preserve counsel’s window pending instructions. Reconcile with {ref}"
            )
            self.notes[i].append(("Protected revision", note, [window.key]))

    def add_notes(self):
        self.note_refs = {}
        for i, entries in self.notes.items():
            c = self.target.clauses[i]
            if any(x["author"] == "ledger-ai" for x in c.comments) or any(
                o["kind"] == "open_item" for o in self.prior_ops.get(c.anchor.id, ())
            ):
                continue
            lines = []
            refs = []
            needed_docs = []
            for entry in entries:
                title, note, keys = entry[0], entry[1], entry[2]
                needed = entry[3] if len(entry) > 3 else ""
                if needed and needed not in needed_docs:
                    needed_docs.append(needed)
                lines.append(title + ": " + note)
                for key in keys:
                    if (f := self.facts.get(key)) and f.status in ("verified", "calculated", "conflicting"):
                        for cref in self.citation_refs(f):
                            if not any(r.span_id == cref.span_id and r.verbatim_quote == cref.verbatim_quote for r in refs):
                                refs.append(cref)
                            if f.status in ("verified", "calculated"):
                                lines.append(self.agent.reference(cref))
                                break
            requested = "; ".join(needed_docs) if needed_docs else "Counsel confirmation"
            if needed_docs:
                lines.append("Needed to clear: " + requested)
            q = t.FlagOpenItemInput(
                anchor_id=c.anchor.id,
                expected_substring=c.accepted_text,
                missing_fact_key=entries[0][0],
                explanation="\n".join(lines),
                requested_doc=requested,
            )
            self.note_refs[id(q)] = refs
            self.pending.append((q, "Agent Open Item · " + q.explanation, None))
