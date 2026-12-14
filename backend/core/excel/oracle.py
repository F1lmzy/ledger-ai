"""Restricted arithmetic interpreter. Never evaluate workbook code or trust cached precedents."""

import operator
from decimal import ROUND_HALF_UP, Decimal, localcontext

from openpyxl.formula.tokenizer import Tokenizer

from .workbook import refs

OPS = {
    "+": (1, operator.add),
    "-": (1, operator.sub),
    "*": (2, operator.mul),
    "/": (2, operator.truediv),
}
TOLERANCE = Decimal("0.000001")


class DecimalMismatch(ValueError):
    pass


def scalar(value):
    if value is None:
        return Decimal(0)
    if not isinstance(value, Decimal):
        raise TypeError("Expected a numeric operand")
    return value


class Expression:
    def __init__(self, formula, lookup):
        self.tokens = [t for t in Tokenizer(formula).items if t.type != "WHITE-SPACE"][
            ::-1
        ]
        self.lookup = lookup

    def parse(self, minimum=0):
        left = self.atom()
        while self.tokens:
            token = self.tokens[-1]
            if token.type == "OPERATOR-POSTFIX" and token.value == "%":
                self.tokens.pop()
                left = scalar(left) / 100
                continue
            if token.type != "OPERATOR-INFIX" or token.value not in OPS:
                break
            priority, op = OPS[token.value]
            if priority < minimum:
                break
            self.tokens.pop()
            left = op(scalar(left), scalar(self.parse(priority + 1)))
        return left

    def atom(self):
        token = self.tokens.pop()
        if token.subtype == "NUMBER":
            return Decimal(token.value)
        if token.subtype == "RANGE":
            return self.lookup(token.value)
        if token.type == "OPERATOR-PREFIX":
            sign = {"+": operator.pos, "-": operator.neg}[token.value]
            return sign(scalar(self.atom()))
        if token.subtype != "OPEN":
            raise ValueError("Unsupported formula operand")
        args = [self.parse()]
        while self.tokens[-1].type == "SEP":
            self.tokens.pop()
            args.append(self.parse())
        if self.tokens.pop().subtype != "CLOSE":
            raise ValueError("Unsupported expression")
        return function(token.value.upper(), args)


def function(name, args):
    if name == "(" and len(args) == 1:
        return args[0]
    if name == "ROUND(" and len(args) == 2:
        return scalar(args[0]).quantize(
            Decimal(1).scaleb(-int(scalar(args[1]))), rounding=ROUND_HALF_UP
        )
    values = [
        v
        for arg in args
        for v in (arg if isinstance(arg, list) else [arg])
        if isinstance(v, Decimal)
    ]
    if name == "SUM(":
        return sum(values, Decimal(0))
    if name == "AVERAGE(":
        return sum(values, Decimal(0)) / len(values)
    if name in ("MIN(", "MAX("):
        return (min if name == "MIN(" else max)(values, default=Decimal(0))
    raise ValueError(f"Unsupported function: {name}")


class Oracle:
    def __init__(self, book):
        self.book = book
        self.values = {}
        self.active = set()
        self.lineage = {}

    def solve(self, sheet, ref):
        key = (sheet, ref)
        if key in self.values:
            return self.values[key]
        if key in self.active:
            raise ValueError("Circular formula")
        formula = self.book.sheets[sheet].formulas.get(ref)
        if formula is None:
            return self.book.value(sheet, ref)
        self.active.add(key)
        precedents = []

        def lookup(area):
            prefix, bang, address = area.rpartition("!")
            name = prefix.strip("'").replace("''", "'") if bang else sheet
            cells = list(refs(address.replace("$", "")))
            precedents.extend(f"{name}!{c}" for c in cells)
            values = [self.solve(name, c) for c in cells]
            return values[0] if len(values) == 1 else values

        expr = Expression(formula, lookup)
        result = scalar(expr.parse())
        if expr.tokens or not result.is_finite():
            raise ValueError("Unsupported or non-finite formula")
        self.active.remove(key)
        self.values[key] = result
        self.lineage[f"{sheet}!{ref}"] = {
            "formula": formula,
            "inputs": precedents,
            "decimal": str(result),
        }
        return result

    def evaluate(self):
        with localcontext() as context:
            context.prec = 40
            for name, sheet in self.book.sheets.items():
                for ref in sheet.formulas:
                    self.solve(name, ref)

    def verify(self):
        self.evaluate()
        for (name, ref), expected in self.values.items():
            actual = self.book.value(name, ref)
            if not isinstance(actual, Decimal) or abs(actual - expected) > TOLERANCE:
                raise DecimalMismatch(
                    f"{name}!{ref}: expected {expected}, got {actual}"
                )
        return self.lineage
