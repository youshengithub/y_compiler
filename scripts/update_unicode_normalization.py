"""Build Y's normalization data from CPython's Unicode 15.0.0 database."""

from pathlib import Path
from struct import Struct
from unicodedata import combining, decomposition, normalize, unidata_version


UNICODE_VERSION = "15.0.0"
HEADER = Struct("<8I")
DECOMPOSITION = Struct("<3I")
COMBINING_CLASS = Struct("<2I")
COMPOSITION = Struct("<3I")
POINT = Struct("<I")
HANGUL_START = 0xAC00
HANGUL_END = 0xD7A4


def generate():
    canonical, compatible, classes, composites = [], [], [], []
    payload = bytearray()
    positions = {}

    def record(point, expansion):
        if expansion not in positions:
            positions[expansion] = len(payload)
            payload.extend(b"".join(POINT.pack(ord(character)) for character in expansion))
        return point, positions[expansion], len(expansion)

    for point in range(0x80, 0x110000):
        if 0xD800 <= point <= 0xDFFF or HANGUL_START <= point < HANGUL_END:
            continue
        character = chr(point)
        if order := combining(character):
            classes.append((point, order))
        if not (mapping := decomposition(character)):
            continue

        nfd = normalize("NFD", character)
        nfkd = normalize("NFKD", character)
        if nfd != character:
            canonical.append(record(point, nfd))
        if nfkd != nfd:
            compatible.append(record(point, nfkd))

        parts = mapping.split()
        if len(parts) == 2 and not parts[0].startswith("<"):
            first, second = (int(part, 16) for part in parts)
            if normalize("NFC", chr(first) + chr(second)) == character:
                composites.append((first, second, point))

    composites.sort()
    indexes = ((canonical, DECOMPOSITION), (compatible, DECOMPOSITION),
               (classes, COMBINING_CLASS), (composites, COMPOSITION))
    fields = []
    offset = HEADER.size
    for rows, layout in indexes:
        fields.extend((offset, len(rows)))
        offset += len(rows) * layout.size
    base = offset
    result = bytearray(HEADER.pack(*fields))
    for rows in (canonical, compatible):
        for point, start, length in rows:
            result.extend(DECOMPOSITION.pack(point, base + start, length))
    for row in classes:
        result.extend(COMBINING_CLASS.pack(*row))
    for row in composites:
        result.extend(COMPOSITION.pack(*row))
    result.extend(payload)
    return bytes(result)


if __name__ == "__main__":
    if unidata_version != UNICODE_VERSION:
        raise SystemExit(f"Unicode {UNICODE_VERSION} is required, got {unidata_version}")
    output = Path(__file__).resolve().parents[1] / "lib" / "unicode_normalization.dat"
    data = generate()
    output.write_bytes(data)
    print(f"Unicode {UNICODE_VERSION} normalization · {len(data)} bytes")
