"""Evaluate integer expressions in preprocessor conditions and declarations."""

import operator
import re
from itertools import chain

from ..ir import I64_MAX, I64_MIN
from .integer_literals import character_literal, integer_literal


_TOKEN = re.compile(r"\s+|'(?:\\[^\r\n]|[^'\\\r\n])*'|[A-Za-z_0-9]+|"
                    r"&&|\|\||<<|>>|<=|>=|==|!=|[(),!~+*/%<>&^|\-]|(?P<invalid>.)")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PRECEDENCE = {symbol: level for level, group in enumerate((
    ("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", "<=", ">", ">="),
    ("<<", ">>"), ("+", "-"), ("*", "/", "%"),
), 1) for symbol in group}
_UNARY = {"+": operator.pos, "-": operator.neg, "!": operator.not_, "~": operator.invert}
_BINARY = {
    "+": operator.add, "-": operator.sub, "*": operator.mul,
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
    "==": operator.eq, "!=": operator.ne, "&": operator.and_, "^": operator.xor, "|": operator.or_,
}


def _tokens(text, context):
    for match in _TOKEN.finditer(text):
        if match.lastgroup == "invalid":
            raise ValueError(f"unexpected token {match[0]!r} in {context}")
        if not match[0].isspace():
            yield match[0]


def _macro_arguments(take, name, count):
    arguments = [[]]
    depth = 0
    while (token := take()) is not None:
        if token == ")" and depth == 0:
            if arguments == [[]] and count == 0:
                return []
            if len(arguments) != count:
                raise ValueError(f"macro {name!r} expects {count} arguments, got {len(arguments)}")
            return arguments
        if token == "," and depth == 0:
            arguments.append([])
            continue
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        arguments[-1].append(token)
    raise ValueError(f"unterminated invocation of macro {name!r}")


def _substituted_tokens(body, replacements, context):
    for token in _tokens(body, context):
        yield from replacements.get(token, (token,))


def _expanded_tokens(tokens, macros, defined, functions, context, disabled=()):
    active = set(disabled)
    inputs = [(None, iter(tokens))]

    def take():
        while inputs:
            name, frame = inputs[-1]
            token = next(frame, None)
            if token is not None:
                return token
            inputs.pop()
            active.discard(name)
        return None

    while inputs:
        token = take()
        if token is None:
            return
        if token == "defined":
            operand = take()
            parenthesized = operand == "("
            if parenthesized:
                operand = take()
            if operand is None or _NAME.fullmatch(operand) is None or (parenthesized and take() != ")"):
                raise ValueError("defined expects a macro name")
            yield "1" if operand in defined else "0"
        elif token in macros and token not in active:
            active.add(token)
            inputs.append((token, _tokens(macros[token], context)))
        elif token in functions:
            recursive = token in active
            following = take()
            if following != "(":
                if following is not None:
                    name, frame = inputs[-1]
                    inputs[-1] = (name, chain((following,), frame))
                yield token
                continue
            if recursive:
                raise ValueError(f"recursive function macro: {token}")
            parameters, body = functions[token]
            arguments = _macro_arguments(take, token, len(parameters))
            expanded = (tuple(_expanded_tokens(argument, macros, defined, functions, context, active))
                        for argument in arguments)
            replacements = dict(zip(parameters, expanded))
            active.add(token)
            inputs.append((token, _substituted_tokens(body, replacements, context)))
        else:
            yield token


def _checked(value, context):
    if not I64_MIN <= value <= I64_MAX:
        raise ValueError(f"{context} is outside the signed 64-bit range")
    return int(value)


def _binary(operator_name, left, right, context, constant):
    if operator_name in {"/", "%"}:
        if right == 0:
            raise ValueError(f"division by zero in {context}")
        if constant:
            return _checked(left // right if operator_name == "/" else left % right, context)
        quotient = abs(left) // abs(right)
        if (left < 0) != (right < 0):
            quotient = -quotient
        return _checked(quotient if operator_name == "/" else left - quotient * right, context)
    if operator_name in {"<<", ">>"}:
        if not 0 <= right < 64:
            raise ValueError("conditional shift count must be between 0 and 63")
        return _checked(left << right if operator_name == "<<" else left >> right, context)
    if operator_name == "&&":
        return int(bool(left) and bool(right))
    if operator_name == "||":
        return int(bool(left) or bool(right))
    return _checked(_BINARY[operator_name](left, right), context)


class _Expression:
    def __init__(self, tokens, context, constant):
        self._tokens = tokens
        self.context = context
        self.constant = constant
        self.current = next(tokens, None)

    def take(self):
        previous, self.current = self.current, next(self._tokens, None)
        return previous

    def prefix(self, evaluate):
        token = self.take()
        if token is None:
            raise ValueError(f"expected an operand in {self.context}")
        if self.constant and token == "-" and self.current and self.current[0].isdigit():
            value = integer_literal("-" + self.take())
            return _checked(value, self.context) if evaluate else 0
        if token in _UNARY:
            value = self.prefix(evaluate)
            if self.constant and token == "!" and evaluate:
                return not value if isinstance(value, bool) else _checked(~value, self.context)
            return _checked(_UNARY[token](value), self.context) if evaluate else 0
        if token == "(":
            value = self.expression(1, evaluate)
            if self.take() != ")":
                raise ValueError(f"missing ')' in {self.context}")
            return value
        if _NAME.fullmatch(token):
            if self.constant:
                if token in {"true", "false"}:
                    return token == "true"
                raise ValueError(f"unknown constant {token!r}")
            return 0
        if token.startswith("'") and (character := character_literal(token)) is not None:
            return character if evaluate else 0
        if token[0].isdigit():
            value = integer_literal(token)
            return value if evaluate else 0
        raise ValueError(f"unexpected token {token!r} in {self.context}")

    def expression(self, minimum, evaluate):
        value = self.prefix(evaluate)
        while _PRECEDENCE.get(self.current, 0) >= minimum:
            operation = self.take()
            right_is_used = evaluate and not (operation == "&&" and not value or operation == "||" and value)
            right = self.expression(_PRECEDENCE[operation] + 1, right_is_used)
            if evaluate:
                value = _binary(operation, _checked(value, self.context), _checked(right, self.context),
                                self.context, self.constant)
        return value


def _evaluate(text, macros, defined, functions, *, constant=False):
    context = "constant expression" if constant else "conditional expression"
    tokens = _expanded_tokens(_tokens(text, context), macros, defined, functions, context)
    parser = _Expression(tokens, context, constant)
    result = parser.expression(1, True)
    if parser.current is not None:
        raise ValueError(f"unexpected token {parser.current!r} in {context}")
    return _checked(result, context)


def evaluate_condition(text, macros, defined, functions):
    return bool(_evaluate(text, macros, defined, functions))


def evaluate_constant(text, macros, functions):
    return _evaluate(text, macros, macros.keys() | functions.keys(), functions, constant=True)
