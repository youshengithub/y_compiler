"""Time-zone table integrity and local calendar conversion."""

from datetime import datetime, timedelta, timezone
from json import dumps
from pathlib import Path
from struct import Struct
from time import time_ns
import unittest
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tests.harness import seeded_random
from tests.test_usability import execute


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
START = -2_208_988_800_000
END = 4_133_980_800_000
COUNT = Struct("<I")
INDEX = Struct("<48sII")
TRANSITION = Struct("<qiB")


def utc_text_program():
    minimum = datetime(1, 1, 1, tzinfo=timezone.utc)
    maximum = datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=timezone.utc)
    low = (minimum - EPOCH) // timedelta(milliseconds=1)
    high = (maximum - EPOCH) // timedelta(milliseconds=1)
    random = seeded_random(30819)
    instants = [low, high, -86400001, -86400000, -1001, -1000, -1, 0, 1, 1000, 1001]
    instants += [(datetime(year, 3, 1, tzinfo=timezone.utc) - EPOCH) // timedelta(milliseconds=1)
                 for year in (4, 100, 400, 1582, 1900, 1970, 2000, 2100, 2400)]
    instants += [random.randint(low, high) for _ in range(29)]

    def spelling(instant):
        return (EPOCH + timedelta(milliseconds=instant)).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    accepted = [(spelling(value), value) for value in instants]
    accepted.extend((("1970-01-01T00:00:00Z", 0), ("1970-01-01T00:00:00.1Z", 100),
                     ("1969-12-31T23:59:59.99Z", -10), ("1969-12-31T23:59:59.999Z", -1)))
    invalid = (
        "", "2024-02-30T00:00:00Z", "1900-02-29T00:00:00Z", "2024-02-29T24:00:00Z",
        "2024-02-29T12:60:00Z", "2024-02-29T12:00:60Z", "0000-01-01T00:00:00Z",
        "2024-00-29T12:00:00Z", "2024-13-29T12:00:00Z", "2024-02-00T12:00:00Z",
        "2024-02-29t12:00:00Z", "2024-02-29T12:00:00z", "2024-02-29T12:00:00.0000Z",
        "2024-02-29T12:00:00.Z", "2024-02-29T12:00:00+00:00", "2024-02-29T12:00:00Z\0",
        "2024-02-29T12:00:00\0", "２０２４-02-29T12:00:00Z", " 2024-02-29T12:00:00Z",
    )
    check = '''
    result::Status show(text date) {
        auto instant=time::parse_utc(date)?;
        println(instant);
        using auto rendered=time::format_utc(instant)?;
        println(rendered.view());
        return result::success();
    }
    result::Status main() {
    '''
    lines = [f"show({dumps(date, ensure_ascii=False)})?;" for date, _ in accepted]
    lines.extend(f"println(time::parse_utc({dumps(date, ensure_ascii=False)}).error().code);" for date in invalid)
    invalid_times = (low - 1, high + 1, -(1 << 63), (1 << 63) - 1)
    lines.extend(f"println(time::format_utc({millis}).error().code);" for millis in invalid_times)
    expected = [item for _, instant in accepted for item in (str(instant), spelling(instant))]
    expected.extend(["-1"] * len(invalid) + ["-2"] * len(invalid_times))
    return check + "\n".join(lines) + "\nreturn result::success();\n}\n", "\n".join(expected) + "\n"


def iso_offset_program():
    random = seeded_random(851750)
    naive_epoch = EPOCH.replace(tzinfo=None)
    min_local = datetime(1, 1, 1)
    max_local = datetime(9999, 12, 31, 23, 59, 59, 999000)
    millisecond = timedelta(milliseconds=1)
    cases = [(local, offset) for local in (min_local, max_local, datetime(2000, 2, 29), naive_epoch)
             for offset in (-1439, -345, -1, 0, 1, 345, 1439)]
    for _ in range(55):
        local = min_local + timedelta(milliseconds=random.randrange((max_local - min_local) // millisecond + 1))
        cases.append((local, random.randint(-1439, 1439)))

    def parts(local, offset):
        delta = timedelta(minutes=offset)
        millis = (local - naive_epoch - delta) // millisecond
        rendered = local.replace(tzinfo=timezone(delta)).isoformat(timespec="milliseconds")
        return rendered, millis

    accepted = []
    for local, offset in cases:
        spelling, millis = parts(local, offset)
        accepted.append((spelling, offset, millis))
    accepted.extend((
        ("1970-01-01t00:00:00.1z", 0, 100),
        ("1969-12-31T18:14:59.99-05:45", -345, -10),
        ("1970-01-01T00:00:00-00:00", 0, 0),
        ("1970-01-01T05:30:00+05:30", 330, 0),
    ))
    expected = []
    calls = []
    for spelling, offset, millis in accepted:
        local = naive_epoch + timedelta(milliseconds=millis, minutes=offset)
        rendered, _ = parts(local, offset)
        calls.append(f"check({dumps(spelling)},{offset})?;")
        expected.extend((str(millis), rendered if offset else rendered.removesuffix("+00:00") + "Z", str(millis)))

    invalid = (
        "2024-02-29T00:00:00", "2024-02-29T00:00:00+05", "2024-02-29T00:00:00+0530",
        "2024-02-29T00:00:00+24:00", "2024-02-29T00:00:00-01:60", "2024-02-29T00:00:00+05-30",
        "2024-02-29T00:00:00+ 5:30", "2024-02-29T00:00:00+05:٣٠", "2024-02-29T00:00:00−05:30",
        "2024-02-30T00:00:00+00:00", "2024-02-29T00:00:60+05:30", "2024-02-29T24:00:00+00:00",
        "2024-02-29T00:00:00.1234Z", "2024-02-29T00:00:00.+05:30", "2024-02-29T00:00:00Z\0",
        "2024-02-29 00:00:00+05:30", "0000-01-01T00:00:00Z", "x" * 30,
    )
    for spelling in invalid:
        calls.append(f"println(time::parse_iso({dumps(spelling,ensure_ascii=False)}).error().code);")
        expected.append("-1")
    invalid_offsets = ((0,-1440,-1),(0,1440,-1),(0,-(1<<63),-1),(0,(1<<63)-1,-1),
                       (-(1<<63),-1,-2),((1<<63)-1,1,-2),
                       (parts(min_local,0)[1],-1,-2),(parts(max_local,0)[1],1,-2))
    for millis, offset, code in invalid_offsets:
        calls.append(f"println(time::format_iso({millis},offset_minutes={offset}).error().code);")
        expected.append(str(code))
    source = """
    result::Status check(text local,int offset) {
        auto instant=time::parse_iso(local)?;
        println(instant);
        using auto rendered=time::format_iso(instant,offset_minutes=offset)?;
        println(rendered.view());
        println(time::parse_iso(rendered.view())?);
        return result::success();
    }
    result::Status main(){
    """ + "\n".join(calls) + "\nreturn result::success();\n}\n"
    return source, "\n".join(expected) + "\n"


def timezone_comparison_program():
    names = ("UTC", "Etc/GMT+12", "America/New_York", "US/Eastern", "Asia/Kathmandu",
             "Australia/Lord_Howe", "Pacific/Apia", "Europe/Dublin", "Africa/Abidjan")
    zones = {name: ZoneInfo(name) for name in names}
    cases = [(name, instant) for name in names for instant in (START, -1, 0, END - 1)]
    examples = (
        ("Asia/Kathmandu", datetime(1985, 12, 31, 18, 30, tzinfo=timezone.utc)),
        ("Pacific/Apia", datetime(2011, 12, 30, 10, tzinfo=timezone.utc)),
        ("Europe/Dublin", datetime(2023, 10, 29, 1, tzinfo=timezone.utc)),
        ("Australia/Lord_Howe", datetime(2023, 4, 1, 15, tzinfo=timezone.utc)),
        ("America/New_York", datetime(2024, 11, 3, 6, tzinfo=timezone.utc)),
    )
    for name, transition in examples:
        instant = (transition - EPOCH) // timedelta(milliseconds=1)
        cases += [(name, instant + offset) for offset in (-1001, -1, 0, 1, 999, 1000)]
    random = seeded_random(13521)
    cases += [(random.choice(names), random.randint(START, END - 1)) for _ in range(27)]
    source = '''
    import std.zoneinfo as zone;
    result::Status show(text name,int instant) {
        auto value=zone::at(name,instant)?;
        auto d=value.local;
        println(f"{value.unix_millis}:{value.offset_seconds}:{value.daylight}:{d.year}:{d.month}:{d.day}:{d.hour}:{d.minute}:{d.second}:{d.millisecond}");
        return result::success();
    }
    result::Status main() {
    '''
    lines, expected = [], []
    for name, instant in cases:
        lines.append(f"show({dumps(name)},{instant})?;")
        local = (EPOCH + timedelta(milliseconds=instant)).astimezone(zones[name])
        daylight = str(local.dst() != timedelta(0)).lower()
        offset = local.utcoffset() // timedelta(seconds=1)
        expected.append(f"{instant}:{offset}:{daylight}:{local.year}:{local.month}:{local.day}:"
                        f"{local.hour}:{local.minute}:{local.second}:{local.microsecond // 1000}")
    invalid = (("UTC", START - 1, -1), ("UTC", END, -1), ("utc", 0, -2),
               ("America/New_York/", 0, -2), ("UT\0C", 0, -2), ("A" * 48, 0, -2))
    for name, instant, code in invalid:
        lines.append(f"println(zone::at({dumps(name)},{instant}).error().code);")
        expected.append(str(code))
    return source + "\n".join(lines) + "\nreturn result::success();\n}\n", "\n".join(expected) + "\n"


class CalendarContractTests(unittest.TestCase):
    def test_utc_text_is_exact_across_negatives_leap_centuries_and_calendar_limits(self):
        source, expected = utc_text_program()
        self.assertEqual(execute(source), expected)

    def test_iso_offsets_match_calendar_and_validate_timezone_boundaries(self):
        source, expected = iso_offset_program()
        self.assertEqual(execute(source), expected)

    def test_utc_now_uses_host_milliseconds(self):
        before = time_ns() // 1_000_000
        value = int(execute("outnum(time::now_millis());"))
        after = time_ns() // 1_000_000
        self.assertLessEqual(before - 1, value)
        self.assertLessEqual(value, after + 1)

    def test_embedded_zone_indexes_cover_sorted_names_and_valid_transition_ranges(self):
        path = Path(__file__).resolve().parents[1] / "lib" / "zoneinfo.dat"
        table = path.read_bytes()
        count, = COUNT.unpack_from(table)
        self.assertGreater(count, 100)
        transition_base = COUNT.size + count * INDEX.size
        indexes = tuple(INDEX.iter_unpack(table[COUNT.size:transition_base]))
        transitions = tuple(TRANSITION.iter_unpack(table[transition_base:]))
        names = []
        ranges = set()
        for name, first, length in indexes:
            with self.subTest(name=name):
                decoded = name.rstrip(b"\0").decode("ascii")
                self.assertTrue(decoded and "\0" not in decoded)
                self.assertGreater(length, 0)
                self.assertLessEqual(first + length, len(transitions))
                self.assertEqual(transitions[first][0], START // 1000)
                names.append(decoded)
                ranges.add((first, first + length))
        self.assertEqual(names, sorted(set(names)))
        self.assertIn("UTC", names)
        consumed = 0
        for first, end in sorted(ranges):
            self.assertEqual(first, consumed)
            previous = None
            for timestamp, offset, daylight in transitions[first:end]:
                self.assertLess(timestamp, END // 1000)
                self.assertLess(abs(offset), 86400)
                self.assertIn(daylight, (0, 1))
                if previous is not None:
                    self.assertGreater(timestamp, previous[0])
                    self.assertNotEqual((offset, daylight), previous[1:])
                previous = timestamp, offset, daylight
            consumed = end
        self.assertEqual(consumed, len(transitions))

    def test_time_zone_calendars_match_python_at_epoch_limits_and_transitions(self):
        try:
            source, expected = timezone_comparison_program()
        except ZoneInfoNotFoundError as error:
            self.skipTest(f"requires Python IANA time zone data: {error}")
        self.assertEqual(execute(source), expected)


if __name__ == "__main__":
    unittest.main()
