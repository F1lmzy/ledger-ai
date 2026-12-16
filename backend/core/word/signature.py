"""Mirror the cited execution-clause series into an exact signature caption.

Word does not support review comments in footers. Keep the shared citation
on the execution clause and derive only the matching footer revision pair.
"""
import re
from itertools import count

from lxml import etree as ET

from .anchors import view
from .package import DOC, W, next_id, parse
from .splice import fragment

NOTICE = 'Series designation also governs the matching signature-page footer.'
CAPTION = re.compile(r'\[Signature Page to Series (\[_+\]) Preferred Stock Purchase Agreement\]', re.I)


def _execution_change(parts, body, comments, author):
    marked = {
        c.get(W + 'id') for c in comments
        if c.get(W + 'author') == author and NOTICE in ''.join(c.itertext())
    }
    if not marked:
        return
    prior = {n.get(W + 'id') for n in parse(parts[DOC]).iter(W + 'ins')}
    for ref in body.iter(W + 'commentReference'):
        if ref.get(W + 'id') not in marked:
            continue
        p = ref.getparent().getparent()
        text = view(p)[0]
        if 'in witness whereof' not in text.lower():
            continue
        for ins in p.findall(W + 'ins'):
            if ins.get(W + 'id') in prior or ins.get(W + 'author') != author:
                continue
            value = ''.join(ins.itertext())
            if not re.fullmatch(r'[A-Z][A-Z0-9-]{0,15}', value):
                continue
            if re.search(r'Series\s+' + re.escape(value) + r' Preferred Stock Purchase Agreement', text, re.I):
                return value, ins.get(W + 'date')


def _replace(run, match, value, date, author, ids):
    left, right = match.span(1)
    run.addprevious(fragment(run, match.string[:left]))
    for kind, content in [('del', match[1]), ('ins', value)]:
        revision = ET.Element(W + kind, {
            W + 'id': str(next(ids)), W + 'author': author, W + 'date': date,
        })
        revision.append(fragment(run, content, deleted=kind == 'del'))
        run.addprevious(revision)
    run.addprevious(fragment(run, match.string[right:]))
    run.getparent().remove(run)


def mirrored_footers(parts, body, comments, author):
    change = _execution_change(parts, body, comments, author)
    if not change:
        return {}
    roots = {name: parse(data) for name, data in parts.items()
             if re.fullmatch(r'word/footer\d+\.xml', name)}
    ids = count(next_id(body, comments, *roots.values()))
    changes = {}
    for name, root in roots.items():
        for p in root.iter(W + 'p'):
            match = CAPTION.fullmatch(view(p)[0])
            runs = p.findall(W + 'r')
            if not match or len(runs) != 1:
                continue
            run = runs[0]
            if any(n.tag not in {W + 'rPr', W + 't'} for n in run):
                continue
            if run.findtext(W + 't') != match.string:
                continue
            _replace(run, match, *change, author, ids)
            changes[name] = root
    return changes
