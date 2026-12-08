"""Evaluate a read-only subset of Y expressions in a paused frame."""

from functools import lru_cache
from operator import ne
from pathlib import Path
import re

from ..frontend.float_literals import decimal_float_bits, float_literal_bits
from ..frontend.inference import call_arguments, expression_children, unwrap_value
from ..frontend.parser import Compiler
from ..frontend.preprocessor import Preprocesser
from ..ir import BINARY, COMPARISONS, F64_BINARY, fits_i64
from . import float64


_COMPARE = {">": COMPARISONS["GREATER"], "<": COMPARISONS["LESS"], "==": COMPARISONS["EQUAL"],
            ">=": COMPARISONS["GE"], "<=": COMPARISONS["LE"], "!=": ne}
_WRAPPERS = {"VALUE", "OP", "OPN", "UNARY", "FACTOR", "PREDICATE_VALUE", "COND_ATOM"}
_SYNTAX = _WRAPPERS | set(BINARY) | {
    "NEG", "NOT", "CONST", "REAL_LITERAL", "FLOATBITS", "BOOLEAN_LITERAL", "REGS", "VAR", "ARRIDX",
    "SUBSCRIPTS", "COND", "LOGICAL_AND", "JUDGE", "TERNARY", "CALL", "TOKEN", "ARG", "tARG",
}
_CASTS = {"to_real", "to_int", "real_bits", "real_from_bits"}
_INDEX_NAME = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")


@lru_cache(maxsize=128)
def parse(expression):
    if len(expression) > 4096:
        raise ValueError("debug expression is too long")
    compiler = Compiler(trace=None)
    grammar = Path(__file__).resolve().parents[1] / "frontend" / "grammar.txt"
    compiler.construct_componets(str(grammar))
    wrapped = Preprocesser().normalize_code(f"outnum({expression});")
    try:
        valid, statements = compiler.ana2(wrapped)
    except RecursionError as error:
        raise ValueError("debug expression is nested too deeply") from error
    if not valid or len(statements) != 1 or statements[0].rule != "$OUTNUM$;":
        raise ValueError("invalid Y debug expression")
    root = next(expression_children(next(expression_children(statements[0]))))
    pending = [root]
    while pending:
        node = pending.pop()
        if (node.name not in _SYNTAX or node.name == "CALL"
                and (node.rule != "$TOKEN$($ARG$)" or node.oplist[0] not in _CASTS)):
            raise ValueError(f"{node.source!r} is not a read-only debug expression")
        pending.extend(expression_children(node))
    return root


def _checked(value):
    if isinstance(value, int) and not fits_i64(value):
        raise ValueError("integer overflow in debug expression")
    return value


def _index(value):
    if not isinstance(value, int):
        raise ValueError("debug array indices must be integers")
    return f"[{int(value)}]"


def evaluate(root, lookup):
    def visit(node):
        kind = node.name
        if kind in _WRAPPERS:
            return visit(next(expression_children(node)))
        if kind == "CONST":
            return _checked(int(node.oplist[0]))
        if kind == "REAL_LITERAL":
            return float64.value(decimal_float_bits(node.source))
        if kind == "FLOATBITS":
            return float_literal_bits(node.source)
        if kind == "BOOLEAN_LITERAL":
            return node.oplist[0] == "true"
        if kind in {"VAR", "REGS"}:
            name = _INDEX_NAME.sub(lambda match: _index(lookup(match[1])), node.oplist[0])
            return lookup(name)
        children = tuple(expression_children(node))
        if kind == "ARRIDX":
            base, indices = children
            name = _INDEX_NAME.sub(lambda match: _index(lookup(match[1])), base.oplist[0])
            return lookup(name + "".join(_index(visit(index)) for index in Compiler._linked_items([indices])))
        if kind == "TERNARY":
            return visit(children[1 if visit(children[0]) else 2])
        if kind == "COND":
            return bool(visit(children[0]) or visit(children[1])) if len(children) > 1 else visit(children[0])
        if kind == "LOGICAL_AND":
            return bool(visit(children[0]) and visit(children[1])) if len(children) > 1 else visit(children[0])
        if kind == "JUDGE" and len(children) == 1:
            result = visit(children[0])
            return not result if node.rule.startswith("!") else result
        if kind == "CALL":
            arguments = call_arguments(node, Compiler._linked_items)
            if len(arguments) != 1:
                raise ValueError(f"{node.oplist[0]} requires one argument")
            result = visit(arguments[0])
            if node.oplist[0] == "to_real":
                return float(result)
            if node.oplist[0] == "to_int":
                return float64.unary("F2I", float64._bits(result)) if isinstance(result, float) else int(result)
            if node.oplist[0] == "real_from_bits" and isinstance(result, int):
                return float64.value(result)
            if node.oplist[0] == "real_bits" and isinstance(result, float):
                return float64._bits(result)
            raise ValueError(f"{node.oplist[0]} requires an {'integer' if node.oplist[0] == 'real_from_bits' else 'real'} value")
        first = visit(children[0])
        if kind == "NEG":
            return _checked(-first)
        if kind == "NOT":
            if isinstance(first, float):
                raise ValueError("bitwise complement requires an integer debug value")
            return not first if isinstance(first, bool) else ~first
        second = visit(children[1])
        real = isinstance(first, float) or isinstance(second, float)
        if kind == "JUDGE":
            compare = _COMPARE[node.rule.removeprefix("$OP$").removesuffix("$OP$")]
            return compare(float(first), float(second)) if real else compare(first, second)
        if real:
            if (operation := F64_BINARY.get("F" + kind)) is None:
                raise ValueError("this debug operator requires integer operands")
            return float64.value(float64.binary(operation, float64._bits(float(first)), float64._bits(float(second))))
        try:
            return _checked(BINARY[kind](first, second))
        except ZeroDivisionError as error:
            raise ValueError("division by zero in debug expression") from error

    try:
        result = visit(unwrap_value(root))
    except RecursionError as error:
        raise ValueError("debug expression is nested too deeply") from error
    return int(result) if isinstance(result, bool) else result
