"""Paragraph identity, accepted-view runs and conservative legal dependency scans."""

import re
from collections import Counter
from dataclasses import dataclass
from uuid import uuid5

from packages.contracts.domain import (
    AnchorContextFingerprint,
    CascadeReference,
    CascadeWarning,
    ClauseAnchor,
)

from .package import DOC, PARA_ID, REVISIONS, SPECIAL, W, digest

TERM = re.compile(
    r"""["“]([^"“”\n]{1,100})["”](?=\s*(?:(?:shall\s+)?(?:means?|refers to|has the meaning|is defined)\b|\)))""",
    re.IGNORECASE,
)
NUMBER = r"(?:\d+(?:\.\d+)*|[IVXLCDM]+)(?:\([a-z0-9]+\))*"
SECTION = re.compile(
    rf"^\s*\[?\s*(?:(Section|Article|§)\s*)?({NUMBER})(?=[.:\s)]|$)", re.IGNORECASE
)


@dataclass
class Span:
    run: object
    start: int
    end: int
    protected: bool


def view(p):
    spans = []
    chunks = []
    pos = 0
    for node in p.iter():
        if node.tag not in REVISIONS and node.tag != W + "r":
            continue
        if next(node.iterancestors(W + "p"), None) is not p:
            continue
        if node.tag in REVISIONS:
            spans.append(Span(node, pos, pos, True))
            continue
        ancestors = {a.tag for a in node.iterancestors()}
        if ancestors & {W + "del", W + "moveFrom"}:
            continue
        text = "".join(
            (c.text or "") if c.tag == W + "t" else SPECIAL.get(c.tag, "") for c in node
        )
        if text:
            protected = (
                bool(ancestors & REVISIONS)
                or node.find(".//" + W + "rPrChange") is not None
            )
            spans.append(Span(node, pos, pos + len(text), protected))
            chunks.append(text)
            pos += len(text)
    return "".join(chunks), spans


def heading_level(p):
    props = p.find(W + "pPr")
    if props is None:
        return None
    outline = props.find(W + "outlineLvl")
    if outline is not None and outline.get(W + "val", "9") in "012345678":
        return int(outline.get(W + "val")) + 1
    style = props.find(W + "pStyle")
    match = style is not None and re.fullmatch(
        r"Heading\s*(\d+)", style.get(W + "val", ""), re.IGNORECASE
    )
    return int(match[1]) if match else None


def anchors(root, document_id):
    paras = list(root.iter(W + "p"))
    texts = [view(p)[0] for p in paras]
    hashes = [digest(t.encode()) for t in texts]
    ids = Counter(p.get(PARA_ID) for p in paras)
    counts = Counter(hashes)
    occurrences = Counter()
    path = {}
    for i, (p, text) in enumerate(zip(paras, texts)):
        if level := heading_level(p):
            path = {k: v for k, v in path.items() if k < level}
            path[level] = text
        revisions = [r for r in p.iter() if r.tag in REVISIONS]
        context = AnchorContextFingerprint(
            prev_para_sha256=hashes[i - 1] if i else None,
            next_para_sha256=hashes[i + 1] if i + 1 < len(paras) else None,
            heading_path=list(path.values()),
            defined_terms_introduced=sorted(set(TERM.findall(text))),
            has_prior_revisions=bool(revisions),
            prior_authors=sorted(
                {r.get(W + "author") for r in revisions if r.get(W + "author")}
            ),
        )
        pid = p.get(PARA_ID)
        if not pid or ids[pid] > 1:
            pid = "text:" + hashes[i]
            if counts[hashes[i]] > 1:
                fingerprint = (
                    f"{context.prev_para_sha256}:{context.next_para_sha256}:{path}"
                )
                pid += ":" + digest(fingerprint.encode())
                occurrences[pid] += 1
                pid += f":{occurrences[pid]}"
        yield (
            ClauseAnchor(
                id=uuid5(document_id, DOC + ":" + pid),
                document_id=document_id,
                para_id=pid,
                section_path=" / ".join(path.values()),
                text_sha256=hashes[i],
                context=context,
            ),
            p,
            text,
        )


def affected_terms(text, bounds):
    """A parenthetical alias names its preceding phrase, not the whole paragraph."""
    if bounds is None:
        return set(TERM.findall(text))
    left, right = bounds
    terms = set()
    for match in TERM.finditer(text):
        start, end = match.span()
        if text[end:].lstrip().startswith(")"):
            start = max(text.rfind(mark, 0, start) for mark in (",", ";", ".")) + 1
        else:
            stop = re.search(r"[;.]($|\s)", text[end:])
            end = end + stop.end() if stop else len(text)
        if start < right and end > left:
            terms.add(match[1])
    return terms


def dependencies(terms, removed, bounds=None):
    for term in sorted(terms):
        yield term, re.compile(rf"(?<!\w){re.escape(term)}(?!\w)")
    m = SECTION.match(removed)
    if m and (bounds is None or (m.start() < bounds[1] and m.end() > bounds[0])):
        label = "Article" if (m[1] or "").lower() == "article" else "Section"
        prefix = "Articles?" if label == "Article" else r"(?:Sections?|§§?)"
        yield (
            f"{label} {m[2]}",
            re.compile(rf"{prefix}\s*\[?{re.escape(m[2])}(?!\w|\.\d)", re.IGNORECASE),
        )


def cascade(rows, source, removed, bounds=None):
    refs = []
    terms = affected_terms(removed, bounds)
    matched_terms = set()
    broken = set()
    for key, pattern in dependencies(terms, removed, bounds):
        for anchor, _, text in rows:
            if anchor.id == source.id or not (match := pattern.search(text)):
                continue
            if key in terms:
                matched_terms.add(key)
            else:
                broken.add(key)
            refs.append(
                CascadeReference(
                    anchor_id=anchor.id,
                    para_id=anchor.para_id,
                    section_path=anchor.section_path,
                    matched_term_or_ref=key,
                    snippet=text[max(0, match.start() - 60) : match.end() + 60],
                )
            )
    if refs:
        return CascadeWarning(
            source_anchor_id=source.id,
            orphaned_terms=sorted(matched_terms),
            broken_section_refs=sorted(broken),
            downstream_references=refs,
        )
