import itertools
import re
from collections import Counter
from uuid import uuid5

from packages.contracts.domain import FamilyDeltaRow, FamilyDeltaTable


def fields_for(text):
    fields = dict(re.findall(r"(?m)^\s*([A-Za-z ]{2,40}):[ \t]+([^\n]+)", text))
    flat = " ".join(text.split())
    patterns = {
        "parties": r"([\w .,'-]{2,65})\s*\([“\"](?:Purchaser|Employee|Investor|Optionee)[”\"]\)",
        "counts": r"[\d,]+(?:\.\d+)?\s+shares",
        "dates": r"\b[A-Z][a-z]+ \d{1,2}, \d{4}\b|\b\d{4}-\d\d-\d\d\b",
        "vesting": r"[^.]{0,100}\bvest(?:ing|s)?\b[^.]{0,150}",
        "acceleration": r"[^.]{0,100}\b(?:accelerat\w*|change in control|double.trigger|single.trigger)\b[^.]{0,200}",
    }
    for name, pattern in patterns.items():
        values = list(dict.fromkeys(re.findall(pattern, flat, re.IGNORECASE)))
        if values:
            fields[name] = values
    return fields


def structure(text, fields):
    # Ordered token shingles retain clause structure while masking variable slots.
    for key, value in fields.items():
        if isinstance(value, str):
            text = text.replace(key + ": " + value, key + ": SLOT")
    tokens = re.findall(r"[^\W\d_]+|\d+", text.casefold())
    tokens = ["#" if t.isdigit() else t for t in tokens]
    return Counter(itertools.pairwise(tokens)) or Counter(tokens)


_SHAPE_CACHE: dict[tuple[object, object], tuple[dict, Counter]] = {}


def group_families(matter_id, indexed, threshold=0.95):
    groups = []
    for item in sorted(
        indexed, key=lambda i: (i.document.filename, str(i.document.id))
    ):
        cache_key = (item.document.head_version_id, tuple(sorted(item.fields.items())) if item.fields else ())
        cached = _SHAPE_CACHE.get(cache_key) if item.document.head_version_id else None
        if cached is not None:
            fields, shape = cached
        else:
            text = "\n".join(s.text for s in item.spans)
            fields = fields_for(text) | item.fields
            shape = structure(text, fields)
            if item.document.head_version_id:
                if len(_SHAPE_CACHE) > 512:
                    _SHAPE_CACHE.clear()
                _SHAPE_CACHE[cache_key] = (fields, shape)
        if not shape:
            continue
        for baseline, members in groups:
            similarity = (
                2 * (baseline & shape).total() / (baseline.total() + shape.total())
            )
            if similarity >= threshold:
                members.append((item.document, fields))
                break
        else:
            groups.append((shape, [(item.document, fields)]))

    for _, members in groups:
        if len(members) < 2:
            continue
        first, base = members[0]
        family_id = str(uuid5(matter_id, str(first.id)))
        rows = []
        for doc, fields in members:
            differences = sorted(
                k for k in base.keys() | fields.keys() if base.get(k) != fields.get(k)
            )
            if doc.execution_audit != first.execution_audit:
                differences.append("execution_audit")
            rows.append(
                FamilyDeltaRow(
                    document_id=doc.id,
                    filename=doc.filename,
                    fields=fields,
                    execution_audit=doc.execution_audit,
                    differs_from_baseline=differences,
                )
            )
        yield FamilyDeltaTable(
            family_id=family_id,
            matter_id=matter_id,
            template_label=first.filename,
            similarity_threshold=threshold,
            baseline_fields=base,
            rows=rows,
        )
