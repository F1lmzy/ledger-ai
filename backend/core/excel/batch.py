"""Stage a single verified input. The caller owns publication."""

from io import BytesIO
from zipfile import ZipFile

from lxml import etree

from . import Workbook, X, numeric


class Unverified(ValueError):
    pass


def invariant(book, name, op):
    sheet = book.sheets[name]
    mutable = set(sheet.formulas)
    if name == op.sheet:
        mutable.add(op.cell_ref)
    for ref in mutable:
        cell = sheet.cells[ref]
        cell.attrib.pop("t", None)
        for child in cell.findall(X + "v"):
            cell.remove(child)
    return etree.tostring(sheet.root, method="c14n")


def verify_package(before, after, op):
    original, result = Workbook(before), Workbook(after)
    if result.value(op.sheet, op.cell_ref) != numeric(op.new_value):
        raise Unverified("Input mismatch")
    changed = set()
    for name, sheet in original.sheets.items():
        if sheet.formulas or name == op.sheet:
            changed.add(sheet.path)
            if invariant(original, name, op) != invariant(result, name, op):
                raise Unverified("Changed worksheet structure or formulas")

    with ZipFile(BytesIO(before)) as a, ZipFile(BytesIO(after)) as b:
        if a.namelist() != b.namelist():
            raise Unverified("Package inventory changed")
        if any(a.read(p) != b.read(p) for p in set(a.namelist()) - changed):
            raise Unverified("Unexpected package change")


def stage(engine, before, op):
    after, decision = engine.patch_and_recalc(before, op)
    if not decision.allowed:
        raise Unverified("Calc or independent formula verification failed")
    verify_package(before, after, op)
    lineage = engine.lineage(after)
    if lineage != decision.details["lineage"]:
        raise Unverified("Formula verification changed")
    return after, dict(input=op.model_dump(mode="json"), lineage=lineage)
