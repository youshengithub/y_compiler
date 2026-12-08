"""Map editor positions to Python string offsets."""

import re


_LINE_ENDING = re.compile(r"\r\n|\r|\n")


def line_starts(text):
    return (0, *(ending.end() for ending in _LINE_ENDING.finditer(text)))


def line_text(text, starts, line):
    end = starts[line + 1] if line + 1 < len(starts) else len(text)
    return text[starts[line]:end].rstrip("\r\n")


def utf16_units(text):
    return len(text) if text.isascii() else len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def position_offset(text, position, starts=None):
    line, units = position["line"], position["character"]
    if type(line) is not int or type(units) is not int or line < 0 or units < 0:
        raise ValueError("invalid editor position")
    if starts is None:
        starts = line_starts(text)
    if line >= len(starts):
        return len(text)
    start = starts[line]
    content = line_text(text, starts, line)
    if content.isascii():
        return start + min(units, len(content))
    for offset, character in enumerate(content):
        units -= 1 + (ord(character) > 0xFFFF)
        if units < 0:
            return start + offset
    return start + len(content)
