"""JSON node access, ownership and numeric conversion on real documents."""

from json import dumps, loads
from pathlib import Path
from struct import pack
import unittest

from src.artifacts import work_directory
from src.cli import compile_source
from src.frontend.preprocessor import SourceError
from tests.harness import seeded_random
from tests.test_usability import execute


ROOT = Path(__file__).resolve().parents[1]
SERIALIZE_VALUE = "梨🍐\0\t\n\r\\\"é\u2028" * 170
SERIALIZE_INPUT = '{"x":[1e1000, -0.0, -9223372036854775809, "雪\\u0000",true,false,null],"x":{}}'


def document_contract(directory):
    large = directory / "数据🍐.json"
    invalid = directory / "损坏.json"
    count = 600
    large.write_text(dumps([{"key": index, "内容": f"记录 {index}🍐", "active": index % 2 == 0}
                           for index in range(count)], ensure_ascii=False), encoding="utf-8")
    invalid.write_bytes(b'[{"x":"\xf0\x9f"}]')
    source = r'''
        import std.text as strings;
        result::Result<strings::OwnedText> independent_text() {
            using auto file=json::parse("\"保留🍐\\u0000\"")?;
            let root=file.root()?;
            return root.as_text();
        }
        result::Status main() {
            using auto document=json::parse("{\"duplicate\":\"先\",\"\":{},\"values\":[-9223372036854775808,1.25e2,1e1000,-0.0,true,false,null,\"山🍐\\u0000尾\"],\"duplicate\":\"后\"}")?;
            let root=document.root()?;
            println(root.is_object());
            println(root.size()?);
            let first=root.at(0)?;
            using auto first_key=first.key()?;
            using auto first_text=first.as_text()?;
            println(first_key.view());
            println(first_text.view());
            let selected=root.get("duplicate")?;
            using auto winner=selected.as_text()?;
            println(winner.view());
            let empty=root.get("")?;
            println(empty.size()?);
            println(empty.at(0).is_ok());
            println(root.get("missing").is_ok());
            println(root.at(-9223372036854775808).is_ok());
            let values=root.get("values")?;
            println(values.is_array());
            println(values.size()?);
            println(values.get("0").is_ok());
            let smallest=values.at(0)?;
            println(smallest.as_int()?);
            let fraction=values.at(1)?;
            println(fraction.is_number());
            println(fraction.as_real()?);
            println(fraction.as_int().is_ok());
            let huge=values.at(2)?;
            println(huge.as_real().is_ok());
            using auto number=huge.number_text()?;
            println(number.view());
            let signed_zero=values.at(3)?;
            println(real_bits(signed_zero.as_real()?));
            let enabled=values.at(4)?;
            println(enabled.is_bool());
            println(enabled.as_bool()?);
            let disabled=values.at(5)?;
            println(disabled.as_bool()?);
            let nothing=values.at(6)?;
            println(nothing.is_null());
            println(nothing.as_bool().is_ok());
            println(nothing.size().is_ok());
            let label=values.at(-1)?;
            println(label.is_string());
            using auto decoded=label.as_text()?;
            println(len(decoded.view()));
            println(decoded.view()[2]);
            println(label.key().is_ok());
            println(values.at(8).is_ok());
            println(values.at(-9).is_ok());
            println(json::parse("[] extra").is_ok());
            println(json::parse("[1,]").is_ok());
            println(json::parse_file(INVALID_PATH).is_ok());
            println(json::parse_file(MISSING_PATH).is_ok());
            using auto independent=independent_text()?;
            println(len(independent.view()));
            println(independent.view()[3]);
            using auto external=json::parse_file(LARGE_PATH)?;
            let rows=external.root()?;
            println(rows.size()?);
            let tail=rows.at(-1)?;
            let tail_key=tail.get("key")?;
            println(tail_key.as_int()?);
            let tail_label=tail.get("内容")?;
            using auto tail_text=tail_label.as_text()?;
            println(tail_text.view());
            let tail_active=tail.get("active")?;
            println(tail_active.as_bool()?);
            using auto unicode=json::parse(UNICODE_KEYS)?;
            let keys=unicode.root()?;
            let escaped=keys.get("梨")?;
            let composed=keys.get("é")?;
            let decomposed=keys.get(u8"e\u0301")?;
            let supplementary=keys.get("🍐")?;
            let nul=keys.get(u8"a\u0000b")?;
            let prefix=keys.get("a")?;
            println(escaped.as_int()?);
            println(composed.as_int()?);
            println(decomposed.as_int()?);
            println(supplementary.as_int()?);
            println(nul.as_int()?);
            println(prefix.as_int()?);
            return result::success();
        }
    '''
    unicode_keys = r'{"梨":1,"\u68a8":2,"\u00e9":3,"e\u0301":4,"\ud83c\udf50":5,"🍐":6,"a\u0000b":7,"a":8}'
    source = source.replace("UNICODE_KEYS", dumps(unicode_keys, ensure_ascii=False))
    for marker, path in (("INVALID_PATH", invalid), ("LARGE_PATH", large),
                         ("MISSING_PATH", directory / "不存在.json")):
        source = source.replace(marker, dumps(str(path), ensure_ascii=False))
    expected = [
        "true", "4", "duplicate", "先", "后", "0", "false", "false", "false",
        "true", "8", "false", str(-(1 << 63)), "true", "125", "false", "false", "1e1000",
        str(-(1 << 63)), "true", "true", "false", "true", "false", "false", "true",
        "4", "\0", "false", "false", "false", "false", "false", "false", "false", "4", "\0",
        str(count), str(count-1), f"记录 {count-1}🍐", "false", "2", "3", "4", "6", "7", "8",
    ]
    return source, "\n".join(expected) + "\n"


def serialization_contract(directory):
    original = directory / "原始🍐.json"
    destination = directory / "输出🍐.json"
    original.write_text(dumps({"records": [{"index": index, "items": [index, False, "甲🍐\0"]}
                                            for index in range(170)]}, ensure_ascii=False), encoding="utf-8")
    destination.write_text('{"old": true}', encoding="utf-8")
    mappings = {
        "INPUT_JSON": dumps(SERIALIZE_INPUT, ensure_ascii=False),
        "LONG_TEXT": dumps(SERIALIZE_VALUE, ensure_ascii=False),
        "NESTED": dumps("[" * 64 + "0" + "]" * 64),
        "LONG_NUMBER": dumps("9" * 4096),
        "SOURCE_PATH": dumps(str(original), ensure_ascii=False),
        "OUTPUT_PATH": dumps(str(destination), ensure_ascii=False),
        "DIRECTORY_PATH": dumps(str(directory), ensure_ascii=False),
    }
    source = r'''
        import std.text as strings;

        result::Result<strings::OwnedText> emit_and_close(text source) {
            using auto document=json::parse(source)?;
            return json::stringify(document.root()?);
        }

        result::Status main() {
            using auto quoted=json::stringify(LONG_TEXT)?;
            println(quoted.view());
            using auto small=emit_and_close(INPUT_JSON)?;
            println(small.view());
            using auto deep=emit_and_close(NESTED)?;
            println(deep.view());
            using auto digits=emit_and_close(LONG_NUMBER)?;
            println(len(digits.view()));
            println(digits.view()[0]);
            println(digits.view()[-1]);

            using auto source=json::parse_file(SOURCE_PATH)?;
            let root=source.root()?;
            println(json::write_file(DIRECTORY_PATH,root).is_ok());
            json::write_file(OUTPUT_PATH,root)?;
            let checked=json::validate_file(OUTPUT_PATH)?;
            println(checked.valid);
            using auto rendered=json::stringify(root)?;
            println(rendered.view());
            return result::success();
        }
    '''
    for marker, value in mappings.items():
        source = source.replace(marker,value)
    return source, original, destination


def assert_serialized_document(test, actual, original, destination):
    quoted, small, nested, length, first, last, directory, valid, rendered, empty = actual.split("\n")
    test.assertEqual(loads(quoted), SERIALIZE_VALUE)
    test.assertEqual(small, SERIALIZE_INPUT.replace(", ", ","))
    test.assertEqual(nested, "[" * 64 + "0" + "]" * 64)
    test.assertEqual((length, first, last, directory, valid, empty), ("4096", "9", "9", "false", "true", ""))
    test.assertEqual(loads(rendered), loads(original.read_text(encoding="utf-8")))
    test.assertEqual(destination.read_text(encoding="utf-8"), rendered)
    test.assertEqual(list(destination.parent.glob(".yc-tmp-*")), [])


def json_file_bom_contract(directory):
    files = {
        "SIGNED": "\ufeff {\"name\":\"\ufeff梨🍐\"}\r\n".encode(),
        "UNSIGNED": "[\"\ufeff\"]".encode(),
        "DOUBLE": "\ufeff\ufeff[]".encode(),
        "AFTER_SPACE": " \ufeff[]".encode(),
        "TRAILING": "[]\ufeff".encode(),
        "ONLY_BOM": "\ufeff".encode(),
        "MALFORMED": "\ufeff [\"雪\",?]".encode(),
        "TRUNCATED": b"\xef\xbb",
        "BAD_UTF8": b"\xef\xbb\xbf\xf0\x9f",
    }
    source = r'''
        result::Status report(text path) {
            let check=json::validate_file(path)?;
            println(check.valid);
            println(check.error_index);
            println(check.input_error);
            return result::success();
        }

        result::Status main() {
            report(SIGNED)?;
            using auto document=json::parse_file(SIGNED)?;
            let root=document.root()?;
            let label=root.get("name")?;
            using auto value=label.as_text()?;
            println(value.view());
            report(UNSIGNED)?;
            report(DOUBLE)?;
            report(AFTER_SPACE)?;
            report(TRAILING)?;
            report(ONLY_BOM)?;
            report(MALFORMED)?;
            report(TRUNCATED)?;
            report(BAD_UTF8)?;
            println(json::parse_file(DOUBLE).is_ok());
            println(json::parse_file(BAD_UTF8).is_ok());
            let raw=json::validate(u8"\ufeff[]")?;
            println(raw.valid);
            println(raw.error_index);
            return result::success();
        }
    '''
    for marker, contents in files.items():
        path = directory / f"{marker.lower()}🍐.json"
        path.write_bytes(contents)
        source = source.replace(f"({marker})", f"({dumps(str(path), ensure_ascii=False)})")
    expected = (
        "true\n-1\n0\n\ufeff梨🍐\ntrue\n-1\n0\n"
        "false\n1\n0\nfalse\n1\n0\nfalse\n2\n0\nfalse\n1\n0\n"
        "false\n7\n0\nfalse\n0\n-2\nfalse\n1\n-2\nfalse\nfalse\nfalse\n0\n"
    )
    return source, expected


def scalar_serialization_contract(directory):
    bits = [0, 1, 0x8000000000000000, 0x8000000000000001, 0x000FFFFFFFFFFFFF,
            0x0010000000000000, 0x3FF0000000000000, 0x4008000000000000,
            0x7FEFFFFFFFFFFFFF, 0xFFEFFFFFFFFFFFFF]
    rng = seeded_random(8259)
    for _ in range(128):
        candidate = rng.getrandbits(64)
        if (candidate >> 52) & 0x7FF != 0x7FF:
            bits.append(candidate)
    text = "雪🍐\0\"\\\t\n"
    destinations = {key: directory / f"{key.lower()}梨.json"
                    for key in ("BOOLEAN", "INTEGER", "REAL", "TEXT", "LEGACY", "PROTECTED")}
    source = r'''
        result::Status main() {
            using auto lowest=json::stringify(-9223372036854775808)?;
            using auto largest=json::stringify(9223372036854775807)?;
            using auto yes=json::stringify(true)?;
            using auto no=json::stringify(false)?;
            using auto quoted=json::stringify(TEXT_VALUE)?;
            println(lowest.view());
            println(largest.view());
            println(yes.view());
            println(no.view());
            println(quoted.view());
            let patterns=[REAL_VALUES];
            for(auto bit_pattern in patterns) {
                using auto encoded=json::stringify(real_from_bits(bit_pattern))?;
                println(encoded.view());
            }

            json::write_file(BOOLEAN_PATH,false)?;
            json::write_file(INTEGER_PATH,-9223372036854775808)?;
            json::write_file(REAL_PATH,-0.0)?;
            json::write_file(TEXT_PATH,TEXT_VALUE)?;
            json::write_string_file(LEGACY_PATH,TEXT_VALUE)?;
            let not_number=real_from_bits(0x7ff8000000000001);
            let positive_infinity=real_from_bits(0x7ff0000000000000);
            let negative_infinity=real_from_bits(0xfff0000000000000);
            let invalids=[not_number,positive_infinity,negative_infinity];
            for(auto value in invalids) {
                let encoded=json::stringify(value);
                let written=json::write_file(PROTECTED_PATH,value);
                println(encoded.is_ok());
                println(written.is_ok());
            }
            return result::success();
        }
    '''
    source = source.replace("REAL_VALUES", ",".join(hex(pattern) for pattern in bits))
    source = source.replace("TEXT_VALUE", dumps(text, ensure_ascii=False))
    for key, path in destinations.items():
        source = source.replace(f"{key}_PATH", dumps(str(path), ensure_ascii=False))
    return source, destinations, bits, text


def assert_scalar_encodings(test, actual, destinations, bits, text):
    lowest, largest, yes, no, quoted, *remaining = actual.splitlines()
    test.assertEqual([lowest, largest, yes, no], [str(-(1 << 63)), str((1 << 63) - 1), "true", "false"])
    test.assertEqual(loads(quoted), text)
    test.assertEqual(len(remaining), len(bits) + 6)
    for encoded, pattern in zip(remaining[:len(bits)], bits, strict=True):
        number = loads(encoded)
        test.assertIs(type(number), float)
        test.assertEqual(pack(">d", number), pattern.to_bytes(8, "big"))
    test.assertEqual(remaining[len(bits):], ["false"] * 6)
    expected_files = {"BOOLEAN": b"false", "INTEGER": str(-(1 << 63)).encode(), "REAL": b"-0.0",
                      "TEXT": quoted.encode(), "LEGACY": quoted.encode(), "PROTECTED": b'"keep"'}
    for key, expected in expected_files.items():
        test.assertEqual(destinations[key].read_bytes(), expected)
    test.assertEqual(list(destinations["PROTECTED"].parent.glob(".yc-tmp-*")), [])


def array_serialization_contract(directory):
    destinations = {key: directory / f"{key.lower()}🍐.json"
                    for key in ("INTEGER", "FLAGS", "REAL", "TEXT", "PROTECTED")}
    source = r'''
        result::Status main() {
            int numbers[5]=[73,-9223372036854775808,0,9223372036854775807,18];
            using auto integer_array=json::stringify(numbers[1:4])?;
            using auto empty_array=json::stringify(numbers[:0])?;
            using auto flag_array=json::stringify([false,true,false])?;
            using auto real_array=json::stringify([-0.0,5.0,0.25])?;
            let labels=[u8"梨🍐",u8"引号\"和\u0000\u2028"];
            using auto text_array=json::stringify(labels)?;
            println(integer_array.view());
            println(empty_array.view());
            println(flag_array.view());
            println(real_array.view());
            println(text_array.view());
            println(numbers[0]);
            println(numbers[4]);
            json::write_file(INTEGER_PATH,numbers[1:4])?;
            json::write_file(FLAGS_PATH,[false,true,false])?;
            json::write_file(REAL_PATH,[-0.0,5.0,0.25])?;
            json::write_file(TEXT_PATH,labels)?;

            real values[300];
            for(int index=0;index<len(values);index++) { values[index]=1234.5; }
            values[len(values)-1]=real_from_bits(0x7ff8000000000000);
            println(json::stringify(values).is_ok());
            println(json::write_file(PROTECTED_PATH,values).is_ok());
            return result::success();
        }
    '''
    for key, path in destinations.items():
        source = source.replace(f"{key}_PATH", dumps(str(path), ensure_ascii=False))
    return source, destinations


def assert_array_encodings(test, actual, destinations):
    integers, empty, flags, reals, quoted, first, last, bad_text, bad_file, ending = actual.split("\n")
    test.assertEqual(loads(integers), [-(1 << 63), 0, (1 << 63) - 1])
    test.assertEqual(empty, "[]")
    test.assertEqual(flags, "[false,true,false]")
    test.assertEqual(reals, "[-0.0,5.0,0.25]")
    test.assertEqual(loads(quoted), ["梨🍐", '引号"和\0\u2028'])
    test.assertEqual((first, last, bad_text, bad_file, ending), ("73", "18", "false", "false", ""))
    expected_files = {"INTEGER": integers.encode(), "FLAGS": flags.encode(), "REAL": reals.encode(),
                      "TEXT": quoted.encode(), "PROTECTED": b'{"keep":true}'}
    for key, expected in expected_files.items():
        test.assertEqual(destinations[key].read_bytes(), expected)
    test.assertEqual(list(destinations["PROTECTED"].parent.glob(".yc-tmp-*")), [])


class JsonDocumentTests(unittest.TestCase):
    def test_stringify_preserves_order_numeric_spelling_and_large_unicode_values(self):
        with work_directory("yc json encoding ") as directory:
            source, original, destination = serialization_contract(directory)
            assert_serialized_document(self, execute(source), original, destination)

    def test_standalone_validation_can_print_its_result(self):
        source = '''
            result::Status main() {
                let inspection=json::validate("")?;
                inspection.print();
                return result::success();
            }
        '''
        self.assertEqual(execute(source), "Validation(valid=false, error_index=0, input_error=0)\n")

    def test_parse_reads_nested_values_and_keeps_owned_text_after_closing(self):
        with work_directory("yc json document ") as directory:
            source, expected = document_contract(directory)
            self.assertEqual(execute(source), expected)

    def test_file_accepts_one_leading_utf8_bom_and_preserves_error_offsets(self):
        with work_directory("yc json bom ") as directory:
            source, expected = json_file_bom_contract(directory)
            self.assertEqual(execute(source), expected)

    def test_scalar_serialization_preserves_binary64_bits_and_rejects_nonfinite_values(self):
        with work_directory("yc json numbers ") as directory:
            source, destinations, bits, text = scalar_serialization_contract(directory)
            destinations["PROTECTED"].write_bytes(b'"keep"')
            assert_scalar_encodings(self, execute(source), destinations, bits, text)

    def test_array_serialization_checks_overloads_slices_and_failed_atomic_writes(self):
        with work_directory("yc json array ") as directory:
            source, destinations = array_serialization_contract(directory)
            destinations["PROTECTED"].write_bytes(b'{"keep":true}')
            assert_array_encodings(self, execute(source), destinations)

    def test_values_cannot_escape_their_owning_document(self):
        source = '''
            result::Result<json::Value> escape() {
                using auto document=json::parse("null")?;
                let child=document.root()?;
                return result::ok(child);
            }
            int main() { return 0; }
        '''
        with self.assertRaisesRegex(SourceError, "cannot return a view"):
            compile_source(ROOT / "json-escape.y", source_text=source)


if __name__ == "__main__":
    unittest.main()
