"""Read Y integer spellings and preserve signed 64-bit storage."""

import re

from ..ir import I64_MAX


_LITERAL = re.compile(
    r"(?P<sign>[+-])?(?:0[xX](?P<hex>[0-9A-Fa-f](?:_?[0-9A-Fa-f])*)"
    r"|0[bB](?P<binary>[01](?:_?[01])*)|0[oO](?P<octal>[0-7](?:_?[0-7])*)"
    r"|(?P<decimal>[0-9](?:_?[0-9])*))"
)
_BASES = {"hex": 16, "binary": 2, "octal": 8, "decimal": 10}
_BRACKET_LITERAL = re.compile(r"\[([0-9][A-Za-z0-9_]*|true|false)\]")
_CELL_MODULUS = 1 << 64
_CHARACTER_ESCAPES = {
    r"'\n'": 10, r"'\t'": 9, r"'\r'": 13, r"'\0'": 0,
    r"'\a'": 7, r"'\b'": 8, r"'\f'": 12, r"'\v'": 11,
    r"'\\'": 92, r"'\''": 39, r"'\"'": 34,
}


def character_literal(text):
    if len(text) == 3 and text[0] == text[-1] == "'":
        return ord(text[1])
    return _CHARACTER_ESCAPES.get(text)


def integer_literal(text):
    match = _LITERAL.fullmatch(text)
    if match is None:
        raise ValueError(f"invalid integer literal {text!r}")
    spelling = match.lastgroup
    base = _BASES[spelling]
    number = int(match[spelling], base)
    if match["sign"] == "-":
        return -number
    if base != 10 and I64_MAX < number < _CELL_MODULUS:
        return number - _CELL_MODULUS
    return number


def normalize_subscripts(token):
    def convert(match):
        if match[1] in {"true", "false"}:
            return "[1]" if match[1] == "true" else "[0]"
        if match[1].isdigit():
            return match[0]
        try:
            return f"[{integer_literal(match[1])}]"
        except ValueError:
            return match[0]

    return _BRACKET_LITERAL.sub(convert, token)
