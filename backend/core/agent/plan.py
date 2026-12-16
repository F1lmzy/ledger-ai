"""Clause-level decisions, not document regeneration. Inventory every bracket start."""

import re
from collections import defaultdict
from decimal import Decimal

from .candidate import Candidate
from .structure import annotate, bracket_ends, structure
from .subscription import binding_for
from backend.core.word.batch import EmptyCell
from packages.contracts import tools as t

SLOT = re.compile(r"\[[^\[\]\n]{0,160}\]")
MATERIAL = re.compile(
    r"_|^(\[)?(?:insert|specify|list|name|date|execution date|days|price|amount|company name|state|jurisdiction)\b",
    re.I,
)
SHADOW = re.compile(
    r"convert into (?:the number of |an aggregate of )?shares of Series\s*$|Convertible Securities.{0,70}shares of Series\s*$",
    re.I,
)
LABELS = {
    "company": "Company identity",
    "lead": "Lead purchaser only; confirm the exact signing vehicle and add separate blocks for other purchasers.",
    "lead_cash": "Proposed lead cash commitment; confirm execution and wire instructions.",
    "plan_reserve": "Existing plan ceiling, before any financing increase. Confirm amendments and the closing bring-down.",
    "options_outstanding": "Workbook aggregate only. Reconcile individual awards to the board consent before signing.",
    "common_outstanding": "Workbook snapshot only. Confirm intervening issuances and obtain fully executed founder records.",
    "common_par": "Current charter; confirm unchanged in the Restated Certificate.",
    "employee_frequency": "Proposed employee schedule. Confirm existing exceptions on the Disclosure Schedule.",
    "board_size": "Count the designated director roles; exclude the observer.",
}


def key_for(text, m):
    left = text[: m.start()].casefold()
    right = text[m.end() :].casefold()
    slot = m[0].casefold()
    if re.search(r"series\s*$", left) and "_" in slot:
        if (
            SHADOW.search(left)
            or "being issued" in right[:55]
            or "convert into" in left[-110:]
        ):
            return None
        return "series"
    if slot in ("[company name]", "[insert company name]"):
        return "company"
    if slot in ("[name of lead purchaser]", "[insert investor name]"):
        return "lead"
    if "plan year and name" in slot:
        return "plan_name"
    if "common stock, $" in left[-20:] and "par value" in right[:20]:
        return "common_par"
    if (
        "shares of which are issued and outstanding" in right[:55]
        and "common stock" in left
    ):
        return "common_outstanding"
    if left.endswith("has reserved ") and "stock plan" in right:
        return "plan_reserve"
    if left.endswith("options to purchase ") and "shares have been granted" in right:
        return "options_outstanding"
    if slot == "[monthly]" and left.endswith("employees, "):
        return "employee_frequency"
    if "authorized size of the board of directors shall be" in left[-60:]:
        return "board_size"
    if "additional closings" in text.casefold() and "days" in slot:
        return "additional_closing_days"


def unresolved(text, slots):
    lower = text.casefold()
    rules = (
        ("made as of" in lower or "dated as of [date]" in lower or "effective as of" in lower,
         "Execution date",
         "Missing agreed execution date; source document dates do not establish signing.",
         "Agreed closing/signing date or executed signature pages"),
        ("purchase price of" in lower and "per share" in lower,
         "Issue prices",
         "Cannot compute issue price until round size, closing capitalization, Preferred par, shadow-series designation, and SAFE principals are reconciled.",
         "Reconciled Cap Table, SAFE conversion schedule, and Restated Certificate"),
        ("additional closings" in lower,
         "Additional closings",
         "Missing additional closing share ceiling and approval threshold.",
         "Agreed additional closing share cap and Company/lead approval terms"),
        ("preferred stock" in lower and "par value" in lower,
         "Preferred authorization",
         "Missing Preferred Stock authorized share count, par value, and series designations (current charter is common-only).",
         "Filed Restated Certificate of Incorporation and conversion schedule"),
        ("common stock" in lower and "par value" in lower,
         "Common authorization",
         "Missing immediately pre-closing authorized Common Stock count under the Restated Certificate (do not carry forward old charter count automatically).",
         "Filed Restated Certificate of Incorporation"),
        ("stock plan" in lower and "has reserved" in lower,
         "Plan reconciliation",
         "Missing restricted stock issuance count and verified remaining pool availability; reconcile individual grants before signing.",
         "Exercise history, promised grants list, and reconciled option ledger"),
        ("board of directors shall" in lower or "individual director" in lower,
         "Director designations",
         "Missing individual director names and indemnification parties (board seat count alone does not establish names).",
         "Final list of designated directors and Indemnification Agreement parties"),
        ("reasonable fees" in lower,
         "Expense cap",
         "Missing Lead Purchaser counsel firm name and agreed legal fee dollar cap (Term Sheet states reasonable fees without a dollar ceiling).",
         "Lead counsel firm name and written fee cap confirmation"),
        ("opinion, dated" in lower and "counsel for the company" in lower,
         "Company counsel opinion",
         "Missing Company counsel firm name for the closing legal opinion.",
         "Company counsel firm name and confirmation of opinion requirement"),
        ("side letter" in lower or "management rights letter" in lower,
         "Side letters",
         "Missing list of Purchasers receiving a Management Rights Letter or side letter.",
         "Final list of Management Rights Letter / side-letter recipients"),
        ("transaction agreements" in lower and "list any other agreements" in lower,
         "Ancillary agreements",
         "Missing list of any additional closing agreements (such as Indemnification Agreements or side letters) included in Transaction Agreements.",
         "Closing checklist of ancillary Transaction Agreements"),
        ("convertible" in lower,
         "Conversion",
         "Cannot finalize convertible security conversion counts until each instrument principal, conversion price, and holder consent is reconciled.",
         "Reconciled SAFE/note schedule, signed instruments, and shadow-series terms"),
        ("vesting" in lower,
         "Vesting exceptions",
         "Missing consultant vesting duration and pre-existing acceleration exceptions.",
         "Consultant vesting terms and Disclosure Schedule §2.2(d) exceptions"),
        ("amended, terminated or waived" in lower or "otherwise waived by purchasers" in lower,
         "Waiver thresholds",
         "Missing Purchaser voting percentage required for pre-closing waivers or post-closing amendments.",
         "Agreed SPA amendment and closing-waiver voting thresholds"),
        ("tranche" in lower,
         "Tranche alternative",
         "Missing confirmation of whether a mandatory second tranche applies (plus Determination Date and Milestone terms).",
         "Counsel election to keep or delete the Tranche block and Milestones"),
        ("minimum of" in lower,
         "Minimum closing",
         "Missing minimum share closing condition (a proposed lead commitment alone does not establish a closing minimum).",
         "Counsel confirmation of minimum closing share threshold or deletion"),
        ("financial statements" in lower,
         "Financial records",
         "Missing audited/unaudited financial statement dates, Balance Sheet Date, and reporting period.",
         "Company financial statements and agreed Balance Sheet Date"),
        ("in excess" in lower,
         "Disclosure thresholds",
         "Missing materiality dollar thresholds for material contracts and liabilities.",
         "Agreed materiality thresholds and Disclosure Schedule"),
        ("dispute" in lower or "state courts of [state]" in lower or "code of civil procedure" in lower or "district of [_____]" in lower,
         "Venue",
         "Missing agreed litigation/arbitration forum and state (governing law alone does not establish venue).",
         "Agreed venue state and litigation vs. arbitration election"),
        ("name of company counsel" in lower,
         "Conflict waiver",
         "Missing Company counsel firm name and informed conflict-waiver consent.",
         "Company counsel firm name and written conflict waiver consent"),
        ("withdrawn effective" in lower,
         "Registration history",
         "Missing withdrawn registration statement date (if none was withdrawn, delete the optional representation).",
         "Confirmation of prior SEC registration withdrawal or deletion"),
    )
    for matched, title, note, needed in rules:
        if matched:
            return title, note, needed
    slot_list = ", ".join(dict.fromkeys(slots))[:90]
    return (
        "Counsel selection",
        f"Missing operative source value for {slot_list} in “{text.strip()[:90]}…”.",
        f"Operative document or counsel instruction specifying {slot_list}",
    )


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
        if key in ("common_outstanding", "options_outstanding", "plan_reserve", "lead_cash"):
            value = f"{Decimal(value):,.0f}"
        return "$" + value if key == "lead_cash" else value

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
        if label := LABELS.get(row["fact"]):
            message = label + "\n" + message
        self.pending.append((q, message, row))

    def schedule(self, i, layout):
        cell = layout[i]["cell"]
        key = cell.get("lead_key")
        if not key:
            return
        if key == "lead":
            self.notes[cell["header_index"]].append((
                "Exhibit A",
                "Confirm legal names, addresses and signing holders. Add separate SAFE rows "
                "and allocate shares only after resolving the conversion schedule.",
                ["lead", "lead_cash", "additional_limit"],
            ))
        clause = self.target.clauses[i]
        row = self.row(i, clause, "", 0, "OPEN_ITEM", key)
        if result := self.get(key):
            context = "lead investor" if key == "lead" else "lead investment"
            q = EmptyCell(clause.anchor.id, *result, context)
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
        if not key and MATERIAL.search(m[0]) and "security" not in self.facts:
            if result := self.agent.literal(text, m):
                return "literal", result
        if m[0] in self.agent.assumptions:
            # Literal assumption keys are safe only when unique across the target.
            occurrences = sum(p.accepted_text.count(m[0]) for p in self.target.clauses)
            if occurrences == 1:
                return "assumption", (str(self.agent.assumptions[m[0]]), [])
        return key, None

    def decide_slot(self, i, c, m):
        key, resolved = self.resolve(c.accepted_text, m)
        if resolved:
            previous = len(self.pending)
            self.propose(i, c, m, key, resolved)
            return len(self.pending) == previous
        if MATERIAL.search(m[0]):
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
            if fact.fact_key == "additional_closing_days":
                lines = [s for s in span.text.splitlines() if quote in s and len(s) <= 200]
                if len(lines) == 1:
                    quote = lines[0]
            ref = t.CitationRef(span_id=span.id, verbatim_quote=quote)
            if self.agent.gate.verify_citation(ref, span).allowed:
                yield ref

    def references(self, fact):
        for ref in self.citation_refs(fact):
            yield self.agent.reference(ref)

    def instruction(self, i, text, slots):
        title, note, needed = unresolved(text, slots)
        cited_keys = []
        window = self.facts.get("additional_closing_days")
        if (window and window.status == "conflicting"
                and re.search(r"additional closings?|closing window", text, re.I)):
            title = "Closing window conflict"
            cited_keys.append(window.fact_key)
            vals = " vs ".join(str(v) for v in (window.metadata_json or {}).get("values", ()))
            note = f"Conflicting closing window periods ({vals or 'competing periods'}).\n" + "\n".join(self.references(window))
            needed = "Counsel decision selecting the operative closing window period"
        if title == "Conversion":
            for f in self.facts.values():
                if f.fact_key.startswith("safe:") and f.status == "conflicting":
                    note += (
                        f" Resolve {f.fact_key[5:]} principal conflict: "
                        + " vs ".join(f.metadata_json["values"])
                        + "."
                    )
                    cited_keys.append(f.fact_key)
                    note += "".join("\n" + source for source in self.references(f))
        if title == "Plan reconciliation":
            mismatches = [
                iss.description
                for iss in self.agent.ledger.issues
                if iss.issue_type == "ROW_RECONCILIATION_MISMATCH"
            ]
            if mismatches:
                note += " Reconcile option grant mismatches: " + "; ".join(mismatches[:5]) + "."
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
            if "Tranche Closing Condition” means" in text:
                self.notes[i].append(
                    (
                        "Cascade review",
                        "A strike of the tranche alternative affects the closing mechanics, default remedy, termination, defined terms and Exhibit A. Review them together.",
                        [],
                    )
                )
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
        if not re.search(r"additional closings?", c.accepted_text, re.I):
            if "[" in c.accepted_text:
                self.notes[i].append((
                    "Protected revision", "Preserve prior counsel edits. Confirm any "
                    "conflicting terms separately from the proposed fill.", [],
                ))
            return
        f = self.facts.get("additional_closing_days")
        if not f or f.status != "conflicting":
            return
        for ref in self.references(f):
            note = (
                f"Preserve counsel’s window pending instructions. Reconcile with {ref}"
            )
            self.notes[i].append(("Protected revision", note, ["additional_closing_days"]))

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


NOTE_KEYS = {
    "Issue prices": ["post_money", "pool_percent", "conversion"],
    "Plan reconciliation": ["pool_percent"],
    "Common authorization": ["authorized_common_current"],
    "Expense cap": ["fees"],
    "Vesting exceptions": ["founder_vesting"],
    "Additional closings": ["additional_limit"],
    "Director designations": ["board", "observer"],
    "Conversion": ["conversion"],
}
