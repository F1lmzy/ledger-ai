"""Independent, read-only text projections. Never use the compiler's run map."""

from packages.contracts.domain import RedlineVerificationResult

from .package import (
    COMMENT_REL,
    COMMENT_TYPE,
    COMMENTS,
    DOC,
    RELS,
    REVISIONS,
    SPECIAL,
    TYPES,
    W,
    digest,
    parse,
    unpack,
)

ADDED = {W + "ins", W + "moveTo"}
REMOVED = {W + "del", W + "moveFrom"}


def project(root, accept, author=None, prior=()):
    def visit(node):
        if node.tag in ADDED | REMOVED:
            targeted = author is None or (
                node.get(W + "author") == author and node.get(W + "id") not in prior
            )
            keep = accept if targeted else True
            if keep != (node.tag in ADDED):
                return ""
        if node.tag in (W + "t", W + "delText"):
            return node.text or ""
        if node.tag in SPECIAL:
            return SPECIAL[node.tag]
        return "".join(
            visit(c) for c in node if c.tag not in (W + "p", W + "pPr", W + "rPr")
        )

    # Row insertions live under trPr, not around the paragraphs. Rejecting
    # one removes its separators too, including those in nested tables.
    hidden = set()
    if not accept:
        for row in root.iter(W + "tr"):
            mark = row.find(W + "trPr/" + W + "ins")
            if mark is None:
                continue
            if author is None or (
                mark.get(W + "author") == author and mark.get(W + "id") not in prior
            ):
                hidden.update(row.iter(W + "p"))
    return "\n".join(visit(p) for p in root.iter(W + "p") if p not in hidden)


def accept_all(data):
    return project(parse(unpack(data)[DOC]), True)


def reject_all(data):
    return project(parse(unpack(data)[DOC]), False)


def accept_agent_only(data, agent_author="ledger-ai"):
    return project(parse(unpack(data)[DOC]), True, agent_author)


def reject_agent_only(data, agent_author="ledger-ai"):
    return project(parse(unpack(data)[DOC]), False, agent_author)


def signature(n):
    return (n.tag, sorted(n.attrib.items()), n.text, tuple(signature(c) for c in n))


def revisions(root):
    return [n for n in root.iter() if n.tag in REVISIONS]


def preserved(before, after, author):
    old = revisions(before)
    ids = {r.get(W + "id") for r in old}
    retained = []
    seen = set()
    for n in revisions(after):
        rid = n.get(W + "id")
        if rid in ids:
            retained.append(signature(n))
        elif not rid or rid in seen or n.get(W + "author") != author:
            return False
        seen.add(rid)
    return retained == [signature(r) for r in old]


def additions(old, new, name):
    before = list(parse(old[name])) if name in old else []
    after = list(parse(new[name])) if name in new else []
    if list(map(signature, before)) != list(map(signature, after[: len(before)])):
        return None
    return after[len(before) :]


def comments_intact(old, new, before, after, author):
    extra = additions(old, new, COMMENTS)
    if extra is None or any(n.get(W + "author") != author for n in extra):
        return False
    for name in ("commentRangeStart", "commentRangeEnd", "commentReference"):
        ids = [n.get(W + "id") for n in before.iter(W + name)]
        current = [n.get(W + "id") for n in after.iter(W + name)]
        for n in extra:
            cid = n.get(W + "id")
            if cid not in current or cid in ids:
                return False
            current.remove(cid)
        if current != ids:
            return False
    return True


def valid_links(old, new):
    from .links import LINKS, R, TYPE, origin
    from .package import REL
    import re

    if old.get(LINKS) == new.get(LINKS):
        return True
    if LINKS not in new or COMMENTS not in new or not (base := origin()):
        return False
    rels = additions(old, new, LINKS)
    notes = additions(old, new, COMMENTS)
    if not rels or not notes:
        return False
    ids = [n.get("Id") for n in parse(new[LINKS])]
    refs = [h.get(R + "id") for c in notes for h in c.iter(W + "hyperlink")]
    pattern = re.escape(base) + r"/\?matter=[0-9a-f-]{36}&evidence=[0-9a-f-]{36}"
    return len(set(ids)) == len(ids) and refs == [r.get("Id") for r in rels] and all(
        r.tag == REL + "Relationship" and r.get("TargetMode") == "External"
        and r.get("Type") == TYPE and re.fullmatch(pattern, r.get("Target", ""))
        for r in rels
    )


def untouched(old, new, author="ledger-ai"):
    from .signature import mirrored_footers
    from .links import LINKS

    if not valid_links(old, new):
        return False
    mirrors = {}
    if COMMENTS in new and old[DOC] != new[DOC]:
        mirrors = mirrored_footers(old, parse(new[DOC]), parse(new[COMMENTS]), author)
    for name, expected in mirrors.items():
        if name not in new:
            return False
        before, after = parse(old[name]), parse(new[name])
        if signature(after) != signature(expected) or not preserved(before, after, author):
            return False
        if project(after, False) != project(before, False):
            return False
    for name in (old.keys() | new.keys()) - {DOC, COMMENTS, RELS, TYPES, LINKS} - mirrors.keys():
        if name not in old or name not in new or digest(old[name]) != digest(new[name]):
            return False
    for name, attr, value in (
        (RELS, "Type", COMMENT_REL),
        (TYPES, "ContentType", COMMENT_TYPE),
    ):
        if old.get(name) == new.get(name):
            continue
        extra = additions(old, new, name)
        if not extra or len(extra) != 1 or extra[0].get(attr) != value:
            return False
    return True


def verify_roundtrip(
    original_docx_bytes,
    patched_docx_bytes,
    *,
    agent_author="ledger-ai",
    expected_text=None,
):
    old, new = unpack(original_docx_bytes), unpack(patched_docx_bytes)
    before, after = parse(old[DOC]), parse(new[DOC])
    prior = {n.get(W + "id") for n in revisions(before)}
    accepted = project(after, True, agent_author, prior)
    rejected = project(after, False, agent_author, prior)
    final = project(after, True)
    baseline = project(after, False)
    hashes = untouched(old, new, agent_author)
    intact = preserved(before, after, agent_author)
    checks = {
        "untouched_zip_hashes": hashes,
        "prior_revisions": intact,
        "comments": comments_intact(old, new, before, after, agent_author),
        "reject_agent_only": rejected == project(before, True),
        "reject_all": baseline == project(before, False),
        "accept_agent_only": accepted == final,
        "accept_all": expected_text is None or final == expected_text,
    }
    failures = [name for name, ok in checks.items() if not ok]
    return RedlineVerificationResult(
        passed=not failures,
        untouched_zip_hashes_match=hashes,
        prior_revisions_intact=intact,
        accept_agent_only_text=accepted,
        reject_agent_only_text=rejected,
        accept_all_text=final,
        reject_all_text=baseline,
        mismatches=failures,
    )
