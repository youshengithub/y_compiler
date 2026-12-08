"""Generate the bundled default case mappings using CPython's Unicode 15.0.0 data."""

from itertools import groupby
from pathlib import Path
from struct import Struct
from unicodedata import unidata_version


UNICODE_VERSION = "15.0.0"
HEADER = Struct("<8I")
MAPPING = Struct("<II")
CONTEXT = Struct("<IIB")
SCALAR_LIMIT = 0x110000
OPERATIONS = (str.lower, str.upper, str.casefold)


def scalar(value):
    return not 0xD800 <= value <= 0xDFFF


def case_context(value):
    if not scalar(value):
        return 0
    character = chr(value)
    # A significant cased character makes the following sigma final alone.
    # An ignored character leaves the preceding cased character in effect.
    if (character + "Σ").lower().endswith("ς"):
        return 1
    if ("A" + character + "Σ").lower().endswith("ς"):
        return 2
    return 0


def generate():
    payload = bytearray()
    positions = {}
    indexes = []
    for transform in OPERATIONS:
        actions = []
        # The runtime handles ASCII mappings directly.
        for point in range(128, SCALAR_LIMIT):
            if not scalar(point):
                continue
            original = chr(point)
            mapped = transform(original)
            if mapped == original:
                continue
            encoded = mapped.encode("utf-8")
            offset = positions.get(encoded)
            if offset is None:
                offset = len(payload)
                positions[encoded] = offset
                payload.extend(bytes((len(encoded),)) + encoded)
            actions.append((point, offset))
        indexes.append(actions)

    context = []
    for kind, run in groupby(range(SCALAR_LIMIT), key=case_context):
        first = next(run)
        last = max(run, default=first)
        if kind:
            context.append((first, last, kind))

    description = []
    offset = HEADER.size
    for actions in indexes:
        description.extend((offset, len(actions)))
        offset += len(actions) * MAPPING.size
    description.extend((offset, len(context)))
    payload_start = offset + len(context) * CONTEXT.size
    mappings = (MAPPING.pack(point, payload_start + start)
                for actions in indexes for point, start in actions)
    return b"".join((HEADER.pack(*description), *mappings,
                     *(CONTEXT.pack(*row) for row in context), payload))


if __name__ == "__main__":
    if unidata_version != UNICODE_VERSION:
        raise SystemExit(f"Unicode {UNICODE_VERSION} is required, got {unidata_version}")
    output = Path(__file__).resolve().parents[1] / "lib" / "unicode_case.dat"
    data = generate()
    output.write_bytes(data)
    print(f"Unicode {UNICODE_VERSION} · {len(data)} bytes")
