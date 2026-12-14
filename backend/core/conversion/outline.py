"""Preserve style-linked legal outlines across Word's invisible style separators.

Writer resets a hidden numbered heading and continues its children from the
previous section. Materialize the original labels on the PDF render copy only.
Leave unsupported overrides and mixed manual lists to Writer.
"""

import re
from copy import deepcopy

from lxml import etree as ET

from backend.core.word.package import W, parse


def value(parent, path):
    node = parent.find("/".join(W + t for t in path.split("/")))
    return node.get(W + "val") if node is not None else None


def format_counter(number, fmt):
    if fmt == "decimal":
        return str(number)
    if fmt in ("lowerLetter", "upperLetter"):
        label = chr(65 + (number - 1) % 26) * ((number - 1) // 26 + 1)
    elif fmt in ("lowerRoman", "upperRoman") and number < 4000:
        label = ""
        for amount, symbol in [
            (1000, "M"),
            (900, "CM"),
            (500, "D"),
            (400, "CD"),
            (100, "C"),
            (90, "XC"),
            (50, "L"),
            (40, "XL"),
            (10, "X"),
            (9, "IX"),
            (5, "V"),
            (4, "IV"),
            (1, "I"),
        ]:
            multiple, number = divmod(number, amount)
            label += symbol * multiple
    else:
        raise ValueError("Unsupported counter")
    return label.lower() if fmt.startswith("lower") else label


def labels(root, levels):
    by_style = {value(l, "pStyle"): int(l.get(W + "ilvl")) for l in levels}
    if None in by_style or len(by_style) != len(levels):
        raise ValueError("Unlinked list")
    counters = [0] * len(levels)
    for props in root.iter(W + "pPr"):
        index = by_style.get(value(props, "pStyle"))
        if index is None:
            continue
        if props.getparent().tag != W + "p" or props.find(W + "numPr") is not None:
            raise ValueError("Explicit override")
        level = levels[index]
        counters[index] += 1
        for j in range(index + 1, len(levels)):
            counters[j] = 0

        def replace(match):
            i = int(match[1]) - 1
            if not counters[i]:
                raise ValueError("Discontinuous outline")
            return format_counter(counters[i], value(levels[i], "numFmt"))

        label = re.sub(r"%([1-9])", replace, value(level, "lvlText") or "")
        if not label:
            raise ValueError("Empty label")
        yield props, level, label


def materialize(root, parts):
    if root.find(".//" + W + "specVanish") is None:
        return
    if not {"word/numbering.xml", "word/styles.xml"} <= parts.keys():
        return
    numbering = parse(parts["word/numbering.xml"])
    styles = parse(parts["word/styles.xml"])
    active = {
        s.get(W + "styleId"): value(s, "pPr/numPr/numId")
        for s in styles.iter(W + "style")
    }
    bindings = {
        n.get(W + "numId"): value(n, "abstractNumId")
        for n in numbering.iter(W + "num")
        if n.find(W + "lvlOverride") is None
    }
    for abstract in numbering.iter(W + "abstractNum"):
        levels = abstract.findall(W + "lvl")
        if not levels or not all(
            value(l, "start") == "1" and value(l, "lvlRestart") is None for l in levels
        ):
            continue
        num_id = active.get(value(levels[0], "pStyle"))
        if not num_id or bindings.get(num_id) != abstract.get(W + "abstractNumId"):
            continue
        if any(active.get(value(l, "pStyle")) not in (None, num_id) for l in levels):
            continue
        try:
            planned = list(labels(root, levels))
        except (ValueError, IndexError, TypeError):
            continue
        if not any(
            props.find(W + "rPr/" + W + "specVanish") is not None
            for props, _, _ in planned
        ):
            continue
        for props, level, label in planned:
            ET.SubElement(
                ET.SubElement(props, W + "numPr"), W + "numId", {W + "val": "0"}
            )
            for name in ("tabs", "ind"):
                child = level.find(W + "pPr/" + W + name)
                if child is not None and props.find(W + name) is None:
                    props.append(deepcopy(child))
            run = ET.Element(W + "r")
            ET.SubElement(run, W + "t").text = label
            ET.SubElement(run, W + "tab")
            props.addnext(run)
