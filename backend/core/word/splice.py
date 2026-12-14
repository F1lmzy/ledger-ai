"""Compile token-level Myers edits into isolated Word revisions."""

from datetime import UTC, datetime
import itertools
import re
from copy import deepcopy

from diff_match_patch import diff_match_patch
from lxml import etree as ET

from .package import W, next_id

SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def edits(old, new, offset):
    # Encode each distinct word, punctuation mark or whitespace group as one
    # symbol. Disable line heuristics and deadlines for a shortest edit script.
    symbols = {}

    def encode(text):
        tokens = re.findall(r"\w+|\s+|[^\w\s]", text)
        return "".join(symbols.setdefault(t, chr(len(symbols))) for t in tokens)

    a, b = encode(old), encode(new)
    tokens = list(symbols)
    engine = diff_match_patch()
    engine.Diff_Timeout = 0
    start = offset
    added = ""
    for op, chunk in engine.diff_main(a, b, False):
        text = "".join(tokens[ord(c)] for c in chunk)
        if op == 1:
            added += text
            continue
        if op == 0:
            if added or start != offset:
                yield start, offset, added
            added = ""
            start = offset + len(text)
        offset += len(text)
    if added or start != offset:
        yield start, offset, added


SPECIAL_TAGS = {
    "\t": "tab",
    "\n": "br",
    "‑": "noBreakHyphen",
    "\xad": "softHyphen",
}


def write_text(run, text, deleted=False):
    for item in re.split(r"([\t\n‑\xad])", text):
        if item in SPECIAL_TAGS:
            ET.SubElement(run, W + SPECIAL_TAGS[item])
        elif item:
            node = ET.SubElement(run, W + ("delText" if deleted else "t"))
            node.set(SPACE, "preserve")
            node.text = item


def fragment(run, text, deleted=False):
    result = ET.Element(W + "r", attrib=run.attrib)
    props = run.find(W + "rPr")
    if props is not None:
        result.append(deepcopy(props))
    write_text(result, text, deleted)
    return result


def revision(kind, run, ids, author):
    change = ET.Element(W + kind, {W + "id": str(next(ids)), W + "author": author})
    change.set(W + "date", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    change.append(run)
    return change


def split_run(span, text, left, right, changes, ids, author):
    run = span.run
    cuts = {span.start, span.end, left, right}
    for a, b, _ in changes:
        cuts.update((a, b))
    cuts = sorted(x for x in cuts if span.start <= x <= span.end)
    nodes = []
    selected = []
    for x, y in itertools.pairwise(cuts):
        target = left <= x < right
        for a, _, value in changes:
            if a == x and value and target:
                nodes.append(revision("ins", fragment(run, value), ids, author))
                selected.append(nodes[-1])
        deleted = any(a <= x < b for a, b, _ in changes)
        part = fragment(run, text[x:y], deleted)
        nodes.append(revision("del", part, ids, author) if deleted else part)
        if target:
            selected.append(nodes[-1])
        if y == right:
            for a, _, value in changes:
                if a == right and value:
                    nodes.append(revision("ins", fragment(run, value), ids, author))
                    selected.append(nodes[-1])
    for n in nodes:
        run.addprevious(n)
    run.getparent().remove(run)
    return selected


def splice(spans, text, left, right, replacement, ids, author):
    changes = list(edits(text[left:right], replacement, left))
    selected = []
    for span in spans:
        if (
            not any(
                a < span.end
                and b > span.start
                or value
                and (span.start <= a < span.end or a == right == span.end)
                for a, b, value in changes
            )
            and left <= span.start
            and span.end <= right
        ):
            selected.append(span.run)
            continue
        selected.extend(split_run(span, text, left, right, changes, ids, author))
    return selected


def add_comment(p, selected, comments, author, message):
    root = p.getroottree().getroot()
    cid = str(next_id(root, comments))
    attrs = {W + "id": cid}
    body = ET.SubElement(comments, W + "comment", {**attrs, W + "author": author})
    body.set(W + "date", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    write_text(ET.SubElement(ET.SubElement(body, W + "p"), W + "r"), message)

    def boundary(node):
        while node.getparent() is not p:
            node = node.getparent()
        return node

    first, last = boundary(selected[0]), boundary(selected[-1])
    first.addprevious(ET.Element(W + "commentRangeStart", attrs))
    end = ET.Element(W + "commentRangeEnd", attrs)
    last.addnext(end)
    ref = ET.Element(W + "r")
    ET.SubElement(ref, W + "commentReference", attrs)
    end.addnext(ref)
