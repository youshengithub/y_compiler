"""Test complete library operations across their success and failure paths."""

from json import dumps
from struct import calcsize, pack, unpack
import sys
import unittest
from zlib import crc32

from src.artifacts import work_directory
from tests.harness import seeded_random
from tests.test_usability import execute


MIN = -(1 << 63)
MAX = (1 << 63) - 1


def repeated_binary_fields_program():
    random = seeded_random(7712)
    limits = {"b": (-128, 127), "B": (0, 255), "h": (-32768, 32767), "H": (0, 65535),
              "i": (-(1 << 31), (1 << 31) - 1), "I": (0, (1 << 32) - 1), "q": (MIN, MAX)}
    cases = [(">2H3xq", [1, 65535, MIN]), ("<012B", list(range(12))),
             ("<\t2b\n2x 0q \vI", [-128, 127, (1 << 32) - 1]), (">0x0H", [])]
    for order in "<>":
        for _ in range(17):
            runs = [(random.randrange(0, 5), random.choice(tuple(limits) + ("x",)))
                    for _ in range(random.randrange(1, 8))]
            values = [random.randint(*limits[code]) for count, code in runs if code != "x"
                      for _ in range(count)]
            cases.append((order + " ".join(f"{count}{code}" for count, code in runs), values))
    source = r'''
    result::Status verify(text pattern, const int fields[]) {
        using auto encoded=binary::pack(pattern,fields)?;
        println(binary::size(pattern)?);
        for(auto item in encoded.view()) { outnum(item);out(32); }
        println();
        using auto decoded=binary::unpack(pattern,encoded.view())?;
        for(auto value in decoded) { outnum(value);out(32); }
        println();
        return result::success();
    }
    result::Status main() {
    int empty[1];
    '''
    statements = []
    expected = []
    for pattern, values in cases:
        data = pack(pattern, *values)
        decoded = unpack(pattern, data)
        items = values if values else "empty[:0]"
        statements.append(f"verify({dumps(pattern)},{items})?;")
        expected.extend((str(calcsize(pattern)), "".join(f"{value} " for value in data),
                         "".join(f"{value} " for value in decoded)))
    for pattern in ("<9", "<1 h", ">2\tq", "<2\n", ">\0b", "<\u00a0H", "<-2H", "<1.2b",
                    "2H", "<268435457B", "<33554433q", "<268435455xH", "<" + "9"*40 + "b", "<0🍐"):
        statements.append(f"println(binary::size({dumps(pattern, ensure_ascii=False)}).is_ok());")
        expected.append("false")
    statements.extend((
        'println(binary::size("<268435456x")?);',
        'using auto padding=binary::pack(">3x")?;',
        'println(padding.size());',
        'println(padding.view().get(0)?);',
        'println(binary::pack("<2h").is_ok());',
        'println(binary::pack("<2h",[4]).is_ok());',
        'println(binary::pack("<2h",[4,32768]).is_ok());',
        'println(binary::unpack("<2h2x",b"\\x00\\x01\\x00\\x02").is_ok());',
        'using auto values=binary::unpack(">B2xH",b"\\x01\\xff\\xfe\\x02\\x03")?;',
        'println(values.size());println(values[0]);println(values[1]);',
        'return result::success();',
        '}',
    ))
    expected.extend(("268435456", "3", "0", "false", "false", "false", "false", "2", "1", "515"))
    return source + "\n".join(statements), "\n".join(expected) + "\n"


class LibraryContractTests(unittest.TestCase):
    def test_binary_repeats_padding_and_whitespace_match_python(self):
        source, expected = repeated_binary_fields_program()
        self.assertEqual(execute(source), expected)

    def test_binary_codec_matches_struct_for_mixed_fields_and_checks_fit(self):
        random = seeded_random(3203)
        ranges = {
            "b": (-128, 127), "B": (0, 255), "h": (-32768, 32767), "H": (0, 65535),
            "i": (-(1 << 31), (1 << 31) - 1), "I": (0, (1 << 32) - 1), "q": (MIN, MAX),
        }
        source = """
        import std.binary as binary;
        result::Status check(text format,const int input[]) {
            using auto buffer=binary::pack(format,input)?;
            println(buffer.size());
            println(buffer.view().crc32()?);
            using auto decoded=binary::unpack(format,buffer.view())?;
            for(auto item in decoded) { println(item); }
            return result::success();
        }
        result::Status main() {
        """
        statements, expected = [], []
        cases = []
        for order in "<>":
            for endpoint in (0, 1):
                cases.append((order + "".join(ranges), [interval[endpoint] for interval in ranges.values()]))
            for _ in range(38):
                fields = random.choices(tuple(ranges), k=random.randint(1, 11))
                cases.append((order + "".join(fields), [random.randint(*ranges[field]) for field in fields]))
        for format, values in cases:
            statements.append(f"check({dumps(format)},{values})?;")
            encoded = pack(format, *values)
            expected.extend(map(str, (len(encoded), crc32(encoded), *values)))
        for code, (low, high) in ranges.items():
            if code == "q":
                continue
            for value in (low - 1, high + 1):
                statements.append(f'println(binary::pack(">{code}",[{value}]).is_ok());')
                expected.append("false")
        for expression in (
            'binary::size("")', 'binary::size("b")', 'binary::size("<2 i")', 'binary::size(">@")',
            'binary::size("<i🍐")', 'binary::pack(">qq",[3])', 'binary::pack("<q",[1,2])',
            'binary::unpack("<h",b"\\x00")', 'binary::unpack(">b",b"\\x00\\x00")',
        ):
            statements.append(f"println({expression}.is_ok());")
            expected.append("false")
        statements += ['println(binary::size("<")?);', 'using auto empty=binary::unpack(">",b"")?;',
                       'println(empty.size());', 'return result::success();', '}']
        expected += ["0", "0"]
        self.assertEqual(execute(source + "\n".join(statements)).splitlines(), expected)

    def test_byte_views_check_offsets_values_and_overlap_without_losing_data(self):
        source = r'''
        result::Status main() {
            println(bytes::allocate(-1).is_ok());
            println(bytes::allocate(bytes::max_size()+1).is_ok());
            using auto empty=bytes::allocate(0)?;
            println(empty.view().crc32()?);
            println(empty.view().is_writable());
            auto literal=b"";
            println(literal.is_writable());
            using auto buffer=bytes::copy(b"\x00\x20\x80\xff\xaa")?;
            auto all=buffer.view();
            auto start=all.slice(0,4)?;
            auto end=all.slice(1,4)?;
            start.copy_to(end)?;
            for(auto item in all) { println(item); }
            end.copy_to(start)?;
            for(auto item in all) { println(item); }
            auto blank=all.slice(5,0)?;
            println(blank.size());
            println(all.slice(5,1).is_ok());
            println(all.slice(-1,1).is_ok());
            println(all.slice(1,9223372036854775807).is_ok());
            println(all.get(-1).is_ok());
            println(all.get(5).is_ok());
            println(all.set(0,-1).is_ok());
            println(all.set(0,256).is_ok());
            println(start.copy_to(all.slice(0,3)?).is_ok());
            println(start.copy_to(b"same").is_ok());
            println(all.update_crc32(0,-1).is_ok());
            println(all.update_crc32(0,6).is_ok());
            println(all.get(0)?);
            println(all.crc32()?);
            return result::success();
        }
        '''
        moved = bytes((0, 32, 128, 255, 255))
        expected = [
            "false", "false", "0", "true", "false", "0", "0", "32", "128", "255",
            *map(str, moved), "0", *["false"] * 11, "0", str(crc32(moved)),
        ]
        self.assertEqual(execute(source).splitlines(), expected)

    def test_packed_u32_reads_accept_unaligned_ends_and_readonly_data(self):
        source = r'''
        result::Status main() {
            let literal=b"\x88\x78\x56\x34\x12\xff\xff\xff\xff";
            println(literal.read_u32_le(1)?);
            println(literal.read_u32_le(5)?);
            let exact=literal.slice(1,4)?;
            let too_short=literal.slice(1,3)?;
            println(exact.read_u32_le(0)?);
            println(too_short.read_u32_le(0).is_ok());
            println(literal.read_u32_le(-1).is_ok());
            println(literal.read_u32_le(6).is_ok());
            println(literal.read_u32_le(9223372036854775807).is_ok());
            using auto owner=bytes::copy(b"\0\0\0\0")?;
            auto view=owner.view();
            println(view.read_u32_le(0)?);
            view.set(3,128)?;
            println(view.read_u32_le(0)?);
            return result::success();
        }
        '''
        self.assertEqual(execute(source).splitlines(), [
            str(0x12345678), str(0xFFFFFFFF), str(0x12345678),
            "false", "false", "false", "false", "0", str(0x80000000),
        ])

    def test_bounded_file_read_and_crc_share_the_same_cursor_across_chunks(self):
        random = seeded_random(29649)
        data = random.randbytes(16_397)
        with work_directory("yc reader ") as directory:
            path = directory / "输入🍐.bin"
            path.write_bytes(data)
            source = '''
            result::Status probe(text name,int limit) {
                using auto input=fs::open(name)?;
                auto bounded=input.read_all(limit);
                println(bounded.is_ok());
                if(bounded.is_ok()) { using auto bytes_read=bounded.value(); }
                println(input.crc32()?);
                println(input.crc32()?);
                return result::success();
            }
            result::Status main() {
                probe(FILE_NAME,-1)?;
                probe(FILE_NAME,0)?;
                probe(FILE_NAME,8192)?;
                probe(FILE_NAME,16396)?;
                probe(FILE_NAME,16397)?;
                using auto all=fs::read_bytes(FILE_NAME,16398)?;
                println(all.size());
                println(all.view().crc32()?);
                return result::success();
            }
            '''.replace("FILE_NAME", dumps(str(path), ensure_ascii=False))
            expected = []
            for limit in (-1, 0, 8192, 16396, len(data)):
                expected.extend(("true" if limit == len(data) else "false", str(crc32(data[max(0, limit):])), "0"))
            expected.extend(map(str, (len(data), crc32(data))))
            self.assertEqual(execute(source).splitlines(), expected)

    def test_arguments_track_missing_empty_attached_and_positional_values(self):
        source = '''
        void report(text name,bool is_option,bool attached) {
            println(name);
            println(is_option);
            println(attached);
        }
        result::Status main() {
            using auto input=args::Reader();
            println(args::count());
            println(args::get(-1).error().code);
            println(args::get(args::count()).error().code);
            println(input.name().is_ok());
            println(input.next()?);
            report(input.name()?,input.is_option(),input.has_attached_value());
            using auto empty=input.take_value()?;
            println(len(empty.view()));
            println(input.name().is_ok());
            println(input.next()?);
            report(input.name()?,input.is_option(),input.has_attached_value());
            using auto number=input.take_value()?;
            println(number.view());
            println(input.next()?);
            report(input.name()?,input.is_option(),input.has_attached_value());
            println(input.take_value().is_ok());
            println(input.name()?);
            while(input.next()?) { report(input.name()?,input.is_option(),input.has_attached_value()); }
            println(input.name().is_ok());
            println(input.next()?);
            return result::success();
        }
        '''
        expected = [
            "8", "-1", "-1", "false",
            "true", "名称", "true", "true", "0", "false",
            "true", "n", "true", "false", "-17",
            "true", "missing", "true", "false", "false", "missing",
            "--仍然位置参数", "false", "false", "", "false", "false", "--", "false", "false", "false", "false",
        ]
        arguments = ["--名称=", "-n", "-17", "--missing", "--", "--仍然位置参数", "", "--"]
        self.assertEqual(execute(source, program_args=arguments).splitlines(), expected)

    def test_subprocess_drains_both_streams_and_applies_each_capture_limit(self):
        script = (
            "import sys; "
            "sys.stdout.buffer.write(bytes(range(256))*257); "
            "sys.stderr.buffer.write(b'error-data'*7000); "
            "sys.exit(23)"
        )
        actual = execute(
            '''
            import std.process as process;
            result::Status observe(int maximum) {
                using auto completed=process::run([PYTHON,"-c",SCRIPT],10000,maximum)?;
                auto output=completed.stdout()?;
                auto errors=completed.stderr()?;
                println(completed.status());
                println(completed.timed_out());
                println(completed.stdout_truncated());
                println(completed.stderr_truncated());
                println(output.size());
                println(errors.size());
                println(output.crc32()?);
                println(errors.crc32()?);
                return result::success();
            }
            result::Status main() {
                observe(0)?;
                observe(19)?;
                observe(65792)?;
                observe(70000)?;
                return result::success();
            }
            '''.replace("PYTHON", dumps(sys.executable, ensure_ascii=False)).replace("SCRIPT", dumps(script))
        )
        expected = []
        output, errors = bytes(range(256)) * 257, b"error-data" * 7000
        for cap in (0, 19, len(output), len(errors)):
            expected += ["23", "false", str(len(output) > cap).lower(), str(len(errors) > cap).lower(),
                         *map(str, (len(output[:cap]), len(errors[:cap]), crc32(output[:cap]), crc32(errors[:cap])))]
        self.assertEqual(actual.splitlines(), expected)

    def test_timed_out_subprocess_returns_partial_output_and_can_be_replaced(self):
        script = "import time; print('started',flush=True); time.sleep(30)"
        source = '''
        import std.process as process;
        result::Status main() {
            using auto completed=process::run([PYTHON,"-c",SCRIPT],3500,32)?;
            println(completed.timed_out());
            println(completed.status());
            println(completed.stdout_truncated());
            using auto prefix=text::from_utf8(completed.stdout()?)?;
            using auto trimmed=text::trim(prefix.view())?;
            println(trimmed.view());
            completed.capture([PYTHON,"-c","print('replacement')"],10000,32)?;
            println(completed.timed_out());
            println(completed.status());
            using auto updated=text::from_utf8(completed.stdout()?)?;
            using auto clean=text::trim(updated.view())?;
            println(clean.view());
            return result::success();
        }
        '''.replace("PYTHON", dumps(sys.executable, ensure_ascii=False)).replace("SCRIPT", dumps(script))
        self.assertEqual(execute(source), "true\n-1\nfalse\nstarted\nfalse\n0\nreplacement\n")

    def test_option_fallback_is_lazy_for_zero_false_empty_and_aggregate_values(self):
        source = '''
        int calls;
        int integer_default() { calls++; return 10; }
        bool bool_default() { calls++; return true; }
        text word_default() { calls++; return u8"候选"; }
        data class Point { int x; int y; };
        Point point_default() { calls++; return Point(4,9); }
        result::Status main() {
            println(option::some(0).value_or_else(&integer_default));
            println(option::some(false).value_or_else(&bool_default));
            println(option::some(u8"").value_or_else(&word_default));
            auto at_origin=option::some(Point(0,0)).value_or_else(&point_default);
            println(at_origin.x);
            println(at_origin.y);
            println(calls);
            println(option::none<int>().value_or_else(&integer_default));
            println(option::none<bool>().value_or_else(&bool_default));
            println(option::none<text>().value_or_else(&word_default));
            auto constructed=option::none<Point>().value_or_else(&point_default);
            println(constructed.x);
            println(constructed.y);
            println(calls);
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "0\nfalse\n\n0\n0\n0\n10\ntrue\n候选\n4\n9\n4\n")

    def test_nearer_generic_functions_do_not_call_unrelated_global_overloads(self):
        source = '''
        int pick() { return 90; }
        int convert(int value) { return value+90; }
        real convert(real value) { return value+90.0; }
        int pair() { return 80; }
        namespace local {
            T pick<T>(T value) { return value; }
            T convert<T>(T value) { return value; }
            int read() { return pick(3)+convert(4); }
        }
        result::Status main() {
            println(local::read());
            println(pick());
            println(convert(2));
            println(pair());
            using auto counts=dict<int>();
            counts["猫"]=4;
            using auto items=counts.items()?;
            for(auto item in items) { println(f"{item.first}:{item.second}"); }
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "7\n90\n92\n80\n猫:4\n")


if __name__ == "__main__":
    unittest.main()
