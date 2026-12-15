"""Conservative OCC: rebase verified text splices, never overwrite a newer package."""

import asyncio
import json
from collections import Counter
from copy import deepcopy
from difflib import SequenceMatcher
from hashlib import sha256
from types import SimpleNamespace
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.core.excel.workbook import Workbook
from backend.core.ledger import issue
from backend.word_jobs import compile_word
from backend.core.word.oracle import project, revisions
from backend.core.word.package import COMMENTS, DOC, W, parse, unpack
from packages.contracts.tools import ProposeClauseRedlineInput

from backend.access import actor
from .persistence import Stale
from .state import now, require


class Term(BaseModel):
    start: int = Field(ge=0)
    expected: str = Field(pattern=r"^\[[^\[\]\n]{0,160}\]$")
    value: str = Field(min_length=1, max_length=500)


class Edit(BaseModel):
    operation_id: UUID
    base: UUID
    anchor: UUID
    expected: str = Field(min_length=1)
    replacement: str
    author: str = Field(min_length=1, max_length=100)
    dependencies: str
    resolves: UUID | None = None
    terms: list[Term] | None = Field(None, min_length=1, max_length=100)


class Review(BaseModel):
    head: UUID
    action: Literal["reject", "promote", "reconcile"]
    author: str = Field(min_length=1, max_length=100)
    dependencies: str


def fingerprint(db, did):
    if not db.services.workflows:
        from backend.core.decisions import evidence_fingerprint

        return evidence_fingerprint(db, db.docs[did].matter_id)
    versions = db.dependencies()
    versions.pop(str(did), None)
    data = [versions, [r for r in db.reviews if "issue" in r]]
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def relocate(source, clauses):
    anchor = source.anchor
    same_id = [c for c in clauses if c.anchor.id == anchor.id]
    candidates = same_id or [
        c for c in clauses if c.anchor.text_sha256 == anchor.text_sha256
    ]
    if len(candidates) != 1:
        return None
    target = candidates[0]
    a = target.anchor
    if (a.document_id, a.part, a.section_path, a.text_sha256) != (
        anchor.document_id,
        anchor.part,
        anchor.section_path,
        anchor.text_sha256,
    ):
        return None
    if anchor.para_id.startswith("text:") and (
        sum(c.anchor.text_sha256 == a.text_sha256 for c in clauses) != 1
    ):
        return None
    if not same_id and not (
        a.section_path
        or any(
            x and x == y
            for x, y in (
                (a.context.prev_para_sha256, anchor.context.prev_para_sha256),
                (a.context.next_para_sha256, anchor.context.next_para_sha256),
            )
        )
    ):
        return None
    return target


def definitions(item):
    return sorted(
        (term, c.accepted_text)
        for c in item.clauses
        for term in c.anchor.context.defined_terms_introduced
    )


def proposal(clause, old, new):
    return ProposeClauseRedlineInput(
        anchor_id=clause.anchor.id,
        expected_substring=old,
        replacement_text=new,
        is_assumption=True,
        reason="Human amendment; not evidence verified",
    )


async def patch(raw, item, changes, author):
    intents = [(q, q.reason) for q in changes]
    try:
        result, failures = await compile_word(raw, item, intents, "Counsel: " + author)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if failures:
        raise HTTPException(
            409, "Could not safely apply: " + ", ".join(set(failures.values()))
        )
    return result


def carry_review_context(db, parent, version, changed):
    """A verified term splice retains existing comments. Keep their pinned links,
    not copies of agent operations, and require fresh review on the edited clause.
    """
    from .review import approved_fills

    meta = parent.metadata_json
    updates = version.metadata_json.get("anchor_updates", {})
    previous = meta.get("review_links", {})
    links = {updates.get(k, k): deepcopy(v) for k, v in previous.items()}
    for group, field in (("edits", "fill"), ("open_items", "item")):
        for entry in meta.get(group, []):
            anchor = entry.get("result_anchor") or entry.get("anchor")
            if not anchor or not entry.get("citations"):
                continue
            row = links.setdefault(updates.get(anchor, anchor), {})
            row.setdefault(field, []).extend(entry["citations"])
    for finding in db.ledgers[db.docs[version.document_id].matter_id].issues:
        key = str(finding.anchor_id)
        if key in updates:
            links.setdefault(updates[key], {}).setdefault("issues", []).append(str(finding.id))
    version.metadata_json.update(
        review_links=links,
        prior_fill_reviews=[
            updates.get(a, a) for a in approved_fills(db, parent) if a != changed
        ],
    )


async def publish(db, did, before, after, key, metadata):
    run = SimpleNamespace(target_document_id=did, workflow_id=key)
    metadata["verification"] = "Human change; review facts, calculations and citations"
    result = await db.publish(run, before, after, metadata)
    if not result.allowed:
        raise HTTPException(409, result.message)
    version = db.versions[db.docs[did].head_version_id]
    request = metadata.get("request", {})
    anchor = request.get("anchor") if request.get("terms") else None
    if anchor:
        carry_review_context(db, db.versions[version.parent_version_id], version, anchor)
    issue(
        db.ledgers[db.docs[did].matter_id],
        "OPEN_ITEM",
        metadata["verification"] if anchor else f"Counsel review required for {key}: " + metadata["verification"],
        anchor_id=UUID(version.metadata_json.get("anchor_updates", {}).get(anchor, anchor)) if anchor else None,
        identity=key if anchor else "",
    )
    return version


def successor(db, base, head, anchor):
    chain = []
    while head and head != base:
        version = db.versions[head]
        chain.append(version.metadata_json.get("anchor_updates", {}))
        head = version.parent_version_id
    key = str(anchor)
    for updates in reversed(chain):
        key = updates.get(key, key)
    return UUID(key)


def conflict(db, body, head, source, current, message):
    detail = dict(
        operation=str(body.operation_id),
        principal=str(actor().principal),
        base=str(body.base),
        head=str(head),
        original=source.accepted_text,
        current=current.accepted_text if current else None,
        anchor=str(current.anchor.id if current else body.anchor),
        document_id=str(source.anchor.document_id),
        expected=body.expected,
        proposed=body.replacement,
        message=message,
        author=body.author,
        time=now().isoformat(),
    )
    db.reviews.append(detail)
    return JSONResponse({"detail": detail}, status_code=409)


def term_proposals(clause, body):
    """Bind repeated placeholders to the reviewed positions before any Word splice."""
    text = clause.accepted_text
    if body.expected != text:
        raise HTTPException(409, "Clause changed. Reload the draft.")
    boundary = len(text)
    result = text
    changes = []
    for term in sorted(body.terms, key=lambda t: -t.start):
        end = term.start + len(term.expected)
        if end > boundary or text[term.start:end] != term.expected:
            raise HTTPException(422, "Invalid or overlapping term.")
        if not term.value.strip() or not term.value.isprintable() or term.value == term.expected:
            raise HTTPException(422, "Enter a new plain text value.")
        change = proposal(clause, term.expected, term.value)
        change.prefix_ctx = text[max(0, term.start - 100):term.start]
        change.suffix_ctx = text[end:end + 100]
        changes.append(change)
        result = result[:term.start] + term.value + result[end:]
        boundary = term.start
    if result != body.replacement:
        raise HTTPException(422, "Terms do not match the proposed amendment.")
    return changes


async def edit_clause(db, did, body):
    doc = db.docs[did]
    head = doc.head_version_id
    key = f"counsel:{actor().principal}:{body.operation_id}"
    payload = body.model_dump(mode="json", exclude={"terms"} if body.terms is None else set())
    for version in db.versions.values():
        if version.op_batch_id == key:
            if version.metadata_json["request"] != payload:
                raise HTTPException(409, "Operation ID reused for a different edit")
            return version
    for r in db.reviews:
        if r.get("operation") == str(body.operation_id):
            if r.get("principal") != str(actor().principal):
                raise HTTPException(409)
            return JSONResponse({"detail": r}, status_code=409)
    base = require(db.versions, body.base)
    if (
        doc.role != "target_docx"
        or base.document_id != did
        or base.metadata_json.get("branch")
    ):
        raise HTTPException(422, "Choose a canonical Word version")
    if body.resolves:
        related = next(
            (r for r in db.reviews if r.get("operation") == str(body.resolves)), None
        )
        if (
            not related
            or related.get("document_id") != str(did)
            or related["anchor"] != str(body.anchor)
        ):
            raise HTTPException(409, "Select the conflicting clause to re-draft")
        if any(r.get("resolves") == str(body.resolves) for r in db.reviews):
            raise HTTPException(409, "Conflict already resolved")
    target = db.index[head]
    original = db.index[base.id]
    source = require({c.anchor.id: c for c in original.clauses}, body.anchor)
    current_anchor = successor(db, base.id, head, body.anchor)
    same = next((c for c in target.clauses if c.anchor.id == current_anchor), None)
    clause = source if head == base.id else relocate(source, target.clauses)
    if not clause:
        return conflict(
            db, body, head, source, same, "Clause changed, ambiguous or missing"
        )
    if body.dependencies != fingerprint(db, did) or definitions(
        original
    ) != definitions(target):
        return conflict(
            db, body, head, source, same, "Evidence, definitions or decisions changed"
        )
    if (
        body.expected == body.replacement
        or clause.accepted_text.count(body.expected) != 1
    ):
        raise HTTPException(422, "Select a unique, changed passage")
    before = await db.read(db.versions[head])
    changes = (
        term_proposals(clause, body) if body.terms
        else [proposal(clause, body.expected, body.replacement)]
    )
    after = await patch(before, target, changes, body.author)
    return await publish(
        db,
        did,
        before,
        after,
        key,
        dict(origin="counsel", request=payload, rebased=head != base.id),
    )


def word_signature(raw):
    parts = unpack(raw)
    root = parse(parts[DOC])
    revs = Counter(
        (n.tag, n.get(W + "author"), "".join(n.itertext())) for n in revisions(root)
    )
    comments = (
        Counter((n.get(W + "author"), project(n, True)) for n in parse(parts[COMMENTS]))
        if COMMENTS in parts
        else Counter()
    )
    fields = Counter((n.text or "").strip() for n in root.iter(W + "instrText"))
    return {"tracked changes": revs, "comments": comments, "fields": fields}


def context_key(clause):
    a = clause.anchor
    return (
        a.part,
        a.section_path,
        a.context.prev_para_sha256,
        a.context.next_para_sha256,
    )


def structural_diff(original, branch, current):
    left = [c.accepted_text for c in original.clauses]
    right = [c.accepted_text for c in branch.clauses]
    matcher = SequenceMatcher(None, left, right, autojunk=False)
    for op, i, j, m, n in matcher.get_opcodes():
        if op == "equal":
            continue
        present = [relocate(c, current.clauses) for c in original.clauses[i:j]]
        yield {
            "anchor": f"{op} at paragraph {i + 1}",
            "original": "\n".join(left[i:j]),
            "proposed": "\n".join(right[m:n]),
            "current": "\n".join(c.accepted_text for c in present if c),
        }


class Differences(BaseModel):
    warnings: list[str]
    changes: list[dict[str, str]]


def package_diff(role, old, new):
    if role != "target_docx":
        a, b = Workbook(old), Workbook(new)
        left, right = (
            {
                "number formats": Counter(
                    (n, r, bk.read(n, r).number_format)
                    for n, s in bk.sheets.items()
                    for r in s.cells
                    if r in s.formulas or bk.value(n, r) is not None
                ),
                "formulas": Counter(
                    (n, r, e)
                    for n, s in bk.sheets.items()
                    for r, e in s.formulas.items()
                ),
                "sheets": Counter(bk.sheets.keys()),
            }
            for bk in (a, b)
        )
        warnings = [
            k + " changed or lost"
            for k in left
            if left[k] - right[k] or (k != "number formats" and left[k] != right[k])
        ]
        changes = [
            dict(anchor=f"{n}!{r}", original=str(x), proposed=str(y))
            for n in a.sheets.keys() & b.sheets.keys()
            for r in a.sheets[n].cells.keys() | b.sheets[n].cells.keys()
            if (x := a.value(n, r)) != (y := b.value(n, r))
        ]
        return dict(warnings=warnings, changes=changes)
    left, right = word_signature(old), word_signature(new)
    warnings = [k + " changed or lost" for k in left if left[k] - right[k]]
    return dict(warnings=warnings, changes=[])


def compare(original, branch, current, old, new, *, diff=None):
    diff = diff or package_diff(original.document.role, old, new)
    warnings = diff["warnings"]
    native_safe = not warnings
    if original.document.role != "target_docx":
        return dict(**diff, reconcilable=False, native_safe=native_safe)
    changes = []
    parallel = len(original.clauses) == len(branch.clauses)
    old_contexts = Counter(map(context_key, original.clauses))
    new_contexts = Counter(map(context_key, branch.clauses))
    if not parallel:
        warnings.append("Paragraph structure changed; inspect the native file")
        return dict(
            warnings=warnings,
            changes=list(structural_diff(original, branch, current)),
            reconcilable=False,
            native_safe=native_safe,
        )
    for a, b in zip(original.clauses, branch.clauses):
        if a.accepted_text == b.accepted_text:
            continue
        c = relocate(a, current.clauses)
        # ONLYOFFICE can discard all w14 IDs. For explicit text-only replay
        # require an unambiguous unchanged surrounding context on both sides.
        key = context_key(a)
        aligned = (
            key == context_key(b)
            and any(key[2:])
            and old_contexts[key] == new_contexts[key] == 1
        )
        if not c or not a.accepted_text or (a.anchor.id != b.anchor.id and not aligned):
            parallel = False
        same = next((x for x in current.clauses if x.anchor.id == a.anchor.id), None)
        changes.append(
            dict(
                anchor=str(a.anchor.id),
                current=same.accepted_text if same else None,
                destination=str(c.anchor.id) if c else None,
                original=a.accepted_text,
                proposed=b.accepted_text,
            )
        )
    return dict(
        warnings=warnings,
        changes=changes,
        native_safe=native_safe,
        reconcilable=parallel
        and bool(changes)
        and definitions(original) == definitions(current),
    )


async def inspect(store, vid):
    db = await store.workspace(vid=vid)
    v = db.versions[vid]
    if not v.metadata_json.get("branch"):
        raise HTTPException(422, "Not a review branch")
    db = await store.workspace(
        did=v.document_id, heads=True, extra=[vid, v.parent_version_id]
    )
    head = db.docs[v.document_id].head_version_id
    old, new = await asyncio.gather(
        db.read(db.versions[v.parent_version_id]), db.read(v)
    )
    from backend.processing import request

    original = db.index[v.parent_version_id]
    doc = original.document.model_copy(update={"head_version_id": v.parent_version_id})
    raw, _ = await request("compare", doc, old, vid.bytes, new)
    diff = Differences.model_validate_json(raw)
    report = await asyncio.to_thread(
        compare, original, db.index[vid], db.index[head], old, new, diff=diff.model_dump()
    )
    report.update(
        head=head, base=v.parent_version_id, dependencies=fingerprint(db, v.document_id)
    )
    return db, v, new, report


async def reconcile(db, branch, data, report, body):
    head = report["head"]
    before = await db.read(db.versions[head])
    if body.action == "promote":
        if head != branch.parent_version_id or not report["native_safe"]:
            raise HTTPException(
                409, "Diverged or lossy package. Reconcile text or reject and re-draft."
            )
    else:
        if not report["reconcilable"]:
            raise HTTPException(
                409,
                "Overlapping or structural changes. Keep current or re-draft the clause.",
            )
        target = db.index[head]
        clauses = {str(c.anchor.id): c for c in target.clauses}
        changes = [
            proposal(clauses[r["destination"]], r["original"], r["proposed"])
            for r in report["changes"]
        ]
        data = await patch(before, target, changes, body.author)
    return await publish(
        db,
        branch.document_id,
        before,
        data,
        "merge:" + str(branch.id),
        dict(origin=body.action, branch_id=str(branch.id), author=body.author),
    )


def offline_terms(app, store):
    """The in-process integrated app uses the same verified compiler as offline drafting."""
    from backend.core.word.batch import compile_batch

    @app.post("/api/documents/{did}/edits")
    async def edit_terms(did: UUID, body: Edit):
        doc = require(store.docs, did)
        if doc.role != "target_docx" or not body.terms or body.resolves:
            raise HTTPException(422, "Expected scoped Word terms")
        async with store.locks[doc.matter_id]:
            if store.docs[did].head_version_id != body.base or body.dependencies != fingerprint(store, did):
                raise HTTPException(409, "Draft or evidence changed. Refresh before editing.")
            target = store.index[body.base]
            clause = require({c.anchor.id: c for c in target.clauses}, body.anchor)
            changes = term_proposals(clause, body)
            intents = [(q, q.reason) for q in changes]
            before = await store.read(store.versions[body.base])
            after, failures = await asyncio.to_thread(
                compile_batch, before, target, intents, "Counsel: offline"
            )
            if failures:
                raise HTTPException(409, "Could not safely apply all terms.")
            return await publish(
                store, did, before, after, f"counsel:offline:{body.operation_id}",
                dict(origin="counsel", request=body.model_dump(mode="json")),
            )


def collaboration(app, store):
    @app.post("/api/documents/{did}/edits")
    async def edit(did: UUID, body: Edit):
        body.author = actor().display_name
        for _ in range(5):
            db = await store.workspace(did=did, heads=True, extra=[body.base])
            result = await edit_clause(db, did, body)
            if not isinstance(result, JSONResponse) and result.id in db.original:
                return result
            if body.resolves and not isinstance(result, JSONResponse):
                db.reviews.append(
                    dict(
                        resolves=str(body.resolves),
                        action="redraft",
                        principal=str(actor().principal),
                        version=str(result.id),
                    )
                )
            try:
                await db.flush()
                return result
            except Stale:
                continue
        raise Stale()

    @app.post("/api/documents/{did}/conflicts/{operation}/keep")
    async def keep(did: UUID, operation: UUID):
        db = await store.workspace(did=did)
        if not any(
            r.get("operation") == str(operation) and r.get("document_id") == str(did)
            for r in db.reviews
        ):
            raise HTTPException(404)
        if not any(r.get("resolves") == str(operation) for r in db.reviews):
            db.reviews.append(
                dict(
                    resolves=str(operation),
                    action="keep",
                    principal=str(actor().principal),
                    author=actor().display_name,
                    time=now().isoformat(),
                )
            )
            await db.flush()
        return {"action": "keep"}

    @app.get("/api/branches/{vid}")
    async def comparison(vid: UUID):
        return (await inspect(store, vid))[3]

    @app.post("/api/branches/{vid}")
    async def decide(vid: UUID, body: Review):
        who = actor()
        body.author = who.display_name
        principal = str(who.principal)
        db, branch, data, report = await inspect(store, vid)
        for previous in db.reviews:
            if previous.get("branch_id") == str(vid):
                if previous["action"] != body.action or previous.get("principal") != principal:
                    raise HTTPException(409, "Branch already reviewed")
                return previous
        if report["head"] != body.head or report["dependencies"] != body.dependencies:
            raise Stale()
        record = dict(
            branch_id=str(vid),
            principal=principal,
            time=now().isoformat(),
            **body.model_dump(mode="json"),
        )
        if body.action != "reject":
            result = await reconcile(db, branch, data, report, body)
            record["result"] = str(result.id)
        db.reviews.append(record)
        await db.flush()
        return record
