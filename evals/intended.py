"""Fixed Helioform regression expectations. Never derive these from the job report."""
from collections import Counter

import pytest

from backend.core.word.oracle import project, verify_roundtrip
from backend.core.word.package import COMMENTS, DOC, W, pack, parse, unpack
from .benchmark import ROOM
from .product import draft, report

# Paragraphs start at 1. Character positions start at 0 in the original accepted view.
# Review these decisions against the transaction before changing this baseline.
COMPANY = 'Helioform Technologies, Inc.'
LEAD = 'Alderline Capital'
EDITS = (
    (4, 12, '[___]', 'A'),
    (9, 229, '[___]', 'A'),
    (9, 291, '[___]', 'A'),
    (9, 950, '[___]', 'A'),
    (12, 432, '[___]', 'A'),
    (19, 75, '[___]', 'A'),
    (21, 55, '[___]', 'A'),
    (21, 250, '[__]', 'A'),
    (68, 38, '[____]', '0.00001'),
    (68, 87, '[_________]', '9,000,000'),
    (69, 150, '[___]', 'A'),
    (71, 25, '[__________]', '1,500,000'),
    (71, 155, '[insert Plan Year and Name]', 'Helioform 2026 Equity Incentive'),
    (71, 563, '[__________]', '80,000'),
    (73, 222, '[monthly]', 'monthly'),
    (231, 86, '[______]', '4'),
    (287, 206, '[name of lead Purchaser]', LEAD),
    (287, 345, '[name of lead Purchaser]', LEAD),
    (287, 520, '[name of lead Purchaser]', LEAD),
    (318, 58, '[___]', 'A'),
    (319, 9, '[Insert Company Name]', COMPANY),
    (327, 11, '[Insert Investor Name]', LEAD),
    (344, 0, '', LEAD),
    (347, 0, '', '$12,000,000'),
    (386, 80, '[___]', 'A'),
    (386, 173, '[Company name]', COMPANY),
)


def expected_body(original):
    paragraphs = [project(p, True) for p in parse(unpack(original)[DOC]).iter(W + 'p')]
    assert len(paragraphs) == 407
    for number, start, old, new in sorted(EDITS, reverse=True):
        text = paragraphs[number - 1]
        end = start + len(old)
        assert text[start:end] == old and (old or not text), f'Input changed at {number}:{start}'
        paragraphs[number - 1] = text[:start] + new + text[end:]
    return paragraphs


def check_body(expected, candidate):
    root = parse(unpack(candidate)[DOC])
    actual = [project(p, True) for p in root.iter(W + 'p')]
    assert len(actual) == len(expected), 'Paragraph count changed'
    for number, (wanted, found) in enumerate(zip(expected, actual), 1):
        assert found == wanted, f'Unexpected text in paragraph {number}'


def test_review_threads():
    parts = unpack(draft())
    comments = parse(parts[COMMENTS])
    notes = {
        c.get(W + 'id'): project(c, True) for c in comments
        if c.get(W + 'author') == 'ledger-ai' and project(c, True).startswith('Agent Open Item')
    }
    found = {}
    for i, p in enumerate(parse(parts[DOC]).iter(W + 'p'), 1):
        ids = [r.get(W + 'id') for r in p.iter(W + 'commentReference')]
        matches = [key for key in ids if key in notes]
        assert len(matches) <= 1, f'Multiple open comments at paragraph {i}'
        if matches:
            found[i] = matches[0]
    assert Counter(found.values()) == Counter(notes.keys())
    assert len(notes) == report('Run_Summary')['progress']['open_comments']
    for i in (219, 229, 231, 247, 267):
        assert 'Closing scope' in notes[found[i]]


def test_actual_footer():
    name = 'word/footer5.xml'
    original = next(ROOM.glob('*.docx')).read_bytes()
    before = parse(unpack(original)[name])
    after = parse(unpack(draft())[name])
    expected = project(before, True).replace('Series [___]', 'Series A')
    assert 'Signature Page to Series A' in expected
    assert project(after, True) == expected
    assert project(after, False) == project(before, False)


def test_exact_changes():
    original = next(ROOM.glob('*.docx')).read_bytes()
    candidate = draft()
    check_body(expected_body(original), candidate)
    edits = report('Citation_Report')
    actual = Counter((e['paragraph'], e['offset'], e['original'], e['replacement']) for e in edits)
    assert actual == Counter(EDITS), 'Missing, duplicate or unexpected edit in the report'
    check = verify_roundtrip(original, candidate)
    assert check.passed, check.mismatches


@pytest.mark.parametrize('number', [4, 347])
def test_detect_unexpected_text(number):
    original = next(ROOM.glob('*.docx')).read_bytes()
    candidate = draft()
    root = parse(unpack(candidate)[DOC])
    paragraph = list(root.iter(W + 'p'))[number - 1]
    node = next(paragraph.iter(W + 't'))
    node.text = (node.text or '') + ' EXTRA'
    damaged = pack(candidate, {DOC: root})
    with pytest.raises(AssertionError, match=rf'^Unexpected text in paragraph {number}\b'):
        check_body(expected_body(original), damaged)
