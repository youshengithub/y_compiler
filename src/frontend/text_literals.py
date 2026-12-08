"""Decode escape sequences in typed text and byte literals."""

import re

from .integer_literals import character_literal


_HEX = re.compile(r"[0-9A-Fa-f]+")
_HEX_DIGITS = {"x": 2, "u": 4, "U": 8}


def decode_text_literal(spelling, *, binary=False):
    kind = "byte literal" if binary else "text"
    multiline = not binary and spelling.startswith('"""')
    delimiter = 3 if multiline else 1
    value = spelling[delimiter:-delimiter]
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    if binary and not value.isascii():
        raise ValueError("use hexadecimal escapes for non-ASCII bytes")
    if "\\" not in value:
        return value
    pieces = []
    cursor = 0
    while (start := value.find("\\", cursor)) != -1:
        pieces.append(value[cursor:start])
        if start + 1 == len(value):
            raise ValueError(f"incomplete {kind} escape")
        escape = value[start + 1]
        cursor = start + 2
        if multiline and escape == "\n":
            continue
        point = character_literal(f"'\\{escape}'")
        if point is None and escape in _HEX_DIGITS and (not binary or escape == "x"):
            end = cursor + _HEX_DIGITS[escape]
            digits = value[cursor:end]
            if len(digits) != _HEX_DIGITS[escape] or _HEX.fullmatch(digits) is None:
                raise ValueError(f"invalid \\{escape} escape in {kind}")
            point = int(digits, 16)
            cursor = end
        if point is None:
            raise ValueError(f"unknown {kind} escape \\{escape}")
        if point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
            raise ValueError("text escape is outside the Unicode scalar range")
        pieces.append(chr(point))
    pieces.append(value[cursor:])
    return "".join(pieces)
