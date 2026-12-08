"""Regenerate the bundled IANA time-zone table from the installed tzdata package."""

from datetime import datetime, timedelta, timezone
from functools import cache
from importlib.resources import files
from io import BytesIO
from pathlib import Path
from struct import Struct
from zoneinfo import ZoneInfo
from zoneinfo._common import load_data

START = -2_208_988_800   # 1900-01-01 UTC
END = 4_133_980_800      # 2101-01-01 UTC
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
DAY = 86_400
HEADER = Struct("<I")
INDEX = Struct("<48sII")
TRANSITION = Struct("<qiB")


@cache
def timeline(data):
    zone = ZoneInfo.from_file(BytesIO(data))
    instants = load_data(BytesIO(data))[1]

    def status(instant):
        local = (EPOCH + timedelta(seconds=instant)).astimezone(zone)
        return int(local.utcoffset().total_seconds()), local.dst() != timedelta(0)

    table = [(START, *status(START))]
    for instant in instants:
        if START < instant < END:
            state = status(instant)
            if state != table[-1][1:]:
                table.append((instant, *state))
    # The TZif footer extrapolates rules after the last explicit transition.
    # An IANA recurring rule has at most one transition per UTC day.
    position = max(START, instants[-1] if instants else START)
    previous = status(position)
    while position < END - 1:
        following = min(position + DAY, END - 1)
        state = status(following)
        if state != previous:
            first, last = position, following
            while last - first > 1:
                middle = (first + last) // 2
                if status(middle) == previous:
                    first = middle
                else:
                    last = middle
            table.append((last, *state))
            previous = state
        position = following
    return tuple(table)


def generate():
    package = files("tzdata")
    zones = sorted(package.joinpath("zones").read_text(encoding="utf-8").splitlines())
    root = package.joinpath("zoneinfo")
    records = bytearray()
    indexes = bytearray()
    positions = {}
    for name in zones:
        encoded = name.encode("ascii")
        if len(encoded) >= 48:
            raise ValueError(f"zone name exceeds the index record width: {name}")
        table = timeline(root.joinpath(*name.split("/")).read_bytes())
        if table not in positions:
            positions[table] = len(records) // TRANSITION.size
            for row in table:
                records.extend(TRANSITION.pack(*row))
        indexes.extend(INDEX.pack(encoded, positions[table], len(table)))
    output = Path(__file__).resolve().parents[1] / "lib" / "zoneinfo.dat"
    output.write_bytes(HEADER.pack(len(zones)) + indexes + records)
    version = package.joinpath("zoneinfo", "tzdata.zi").read_text(encoding="utf-8").splitlines()[0]
    print(f"{version} · {len(zones)} names · {len(records) // TRANSITION.size} transitions · {output.stat().st_size} bytes")


if __name__ == "__main__":
    generate()
