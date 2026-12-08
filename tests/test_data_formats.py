"""Unicode and streaming boundaries for the CSV and JSON libraries."""

import base64
import csv
from io import StringIO
from json import dumps, loads
from urllib.parse import quote, quote_plus
from zlib import crc32
import unittest

from src.artifacts import work_directory
from tests.harness import seeded_random
from tests.test_usability import execute


def points(text):
    return "".join(f":{ord(character)}" for character in text)


def json_events(value):
    if isinstance(value, dict):
        yield "1"
        for key, child in value.items():
            yield "5" + points(key)
            yield from json_events(child)
        yield "2"
    elif isinstance(value, list):
        yield "3"
        for child in value:
            yield from json_events(child)
        yield "4"
    elif isinstance(value, str):
        yield "6" + points(value)
    elif value is True:
        yield "8"
    elif value is False:
        yield "9"
    elif value is None:
        yield "10"
    else:
        yield "7" + points(dumps(value))


def y_path(path):
    return dumps(str(path), ensure_ascii=False)


def csv_buffer_contract(directory):
    original = directory / "输入🍐.csv"
    output = directory / "输出🍐.csv"
    original.write_bytes("ab,甲🍐\r\n".encode("utf-8-sig"))
    output.write_bytes(b"old")
    source = r'''
        #include <csv_writer.y>
        int main() {
            CsvReader reader;
            reader.init();
            println(reader.open(INPUT_PATH,bom=true));
            int short_output[1]=[77];
            int adjacent[2]=[88,89];
            int count[1]=[55];
            println(reader.next(short_output,3,count));
            println(short_output[0]);
            println(adjacent[0]);
            println(adjacent[1]);
            println(count[0]);
            int field[5]=[21,22,23,24,25];
            println(reader.next(field,5,field[1:2]));
            println(field[0]);
            println(field[1]);
            println(reader.next(field,5,count[:0]));
            reader.init();
            println(reader.next(field,5,count));
            println(count[0]);
            println(field[0]);
            println(field[1]);
            println(reader.row_ended());
            println(reader.next(field,5,count));
            println(count[0]);
            println(field[0]);
            println(field[1]);
            println(reader.row_ended());
            println(reader.next(field,5,count));
            println(reader.close());

            CsvWriter writer;
            writer.init();
            println(writer.begin(OUTPUT_PATH,bom=true));
            println(writer.write_field(short_output,2));
            println(writer.write_field("a,\"b\"\r\n🍐\0"));
            writer.init();
            println(writer.write_field(""));
            println(writer.end_row());
            println(writer.write_field("新"));
            println(writer.commit());
            println(writer.abort());
            return 0;
        }
    '''
    source = source.replace("INPUT_PATH", y_path(original)).replace("OUTPUT_PATH", y_path(output))
    expected = [
        "0", "-2", "77", "88", "89", "55", "-1", "21", "22", "-1", "1", "2", "97", "98", "0",
        "1", "2", str(ord("甲")), str(ord("🍐")), "1", "0", "0",
        "0", "-3", "0", "0", "0", "0", "0", "0",
    ]
    return source, "\n".join(expected) + "\n", output


def assert_csv_buffer_output(test, output):
    test.assertTrue(output.read_bytes().startswith(b"\xef\xbb\xbf"))
    with output.open(encoding="utf-8-sig",newline="") as stream:
        test.assertEqual(list(csv.reader(stream)), [['a,"b"\r\n🍐\0', ""], ["新"]])
    test.assertEqual(list(output.parent.glob(".yc-tmp-*")), [])


def typed_csv_contract(directory):
    destination = directory / "表格🍐.csv"
    abandoned = directory / "保留.csv"
    invalid = directory / "非法.csv"
    destination.write_bytes(b"old")
    abandoned.write_bytes(b"retain")
    invalid.write_bytes(b'ok,"never closed')
    records = {
        "DESTINATION": y_path(destination),
        "ABANDONED": y_path(abandoned),
        "INVALID": y_path(invalid),
        "LONG_FIELD": dumps("🍐" * 257, ensure_ascii=False),
    }
    source = r'''
        result::Status main() {
            using auto writer=csv::create(DESTINATION,bom=true)?;
            text good[3]=["头","引号,\"引\"\r\n🍐\0",""];
            text long_row[2]=["uncommitted",LONG_FIELD];
            println(writer.write_row(long_row).error().code);
            writer.write_row(good)?;
            writer.write_row(good[:0])?;
            using auto old=fs::read_text(DESTINATION)?;
            println(old.view());
            writer.finish()?;
            {
                using auto unused=csv::create(ABANDONED)?;
                unused.write_row(good)?;
            }

            auto reader=csv::open(DESTINATION)?;
            using auto row=reader.read_row()?;
            using auto empty=reader.read_row()?;
            using auto eof=reader.read_row()?;
            reader.close();
            println(row.is_some());
            println(row.size());
            using auto first=row.get(0)?;
            println(first.view());
            using auto second=row.get(1)?;
            bool correct=second.view()=="引号,\"引\"\r\n🍐\0";
            println(correct);
            using auto last=row.get(-1)?;
            println(len(last.view()));
            println(row.get(3).is_ok());
            println(empty.is_some());
            println(empty.size());
            println(eof.is_some());
            println(eof.size());

            using auto plain=csv::open(DESTINATION,bom=false)?;
            using auto unsniffed=plain.read_row()?;
            using auto opening=unsniffed.get(0)?;
            println(text::byte_size(opening.view()));
            println(opening.view()[0]==u8"\ufeff");

            auto failed=csv::open(INVALID)?;
            println(failed.read_row().error().code);
            println(failed.read_row().error().code);
            failed.close();
            failed.open(DESTINATION,true)?;
            using auto resumed=failed.read_row()?;
            println(resumed.size());
            failed.close();
            println(csv::open("bad\0name").is_ok());
            return result::success();
        }
    '''
    for marker, value in records.items():
        source = source.replace(marker,value)
    expected = [
        "-4", "old", "true", "3", "头", "true", "0", "false", "true", "1",
        "false", "0", "6", "1", "-3", "-1", "3", "false",
    ]
    return source, "\n".join(expected) + "\n", destination, abandoned


def assert_typed_csv_output(test, destination, abandoned):
    with destination.open(encoding="utf-8-sig",newline="") as stream:
        test.assertEqual(list(csv.reader(stream)), [["头", '引号,"引"\r\n🍐\0', ""], [""]])
    test.assertTrue(destination.read_bytes().startswith(b"\xef\xbb\xbf"))
    test.assertEqual(abandoned.read_bytes(), b"retain")
    test.assertEqual(list(destination.parent.glob(".yc-tmp-*")), [])


def delimited_csv_contract(directory):
    inputs = []
    outputs = []
    expected_rows = []
    cases = ((";", True), ("\t", False), ("|", False), (",", True))
    for index, (separator, bom) in enumerate(cases):
        original = directory / f"原始梨{index}.csv"
        destination = directory / f"输出🍐{index}.csv"
        rows = [
            ["plain,comma", f"quoted{separator}separator", '雪🍐"有引号"\r\n下一行', ""],
            ["", "X" * 1000 + separator + "雪" * 5, "\0", "最后"],
            ["", "连续", "", ""],
        ]
        with original.open("w", encoding="utf-8-sig" if bom else "utf-8", newline="") as stream:
            csv.writer(stream, delimiter=separator).writerows(rows)
        original.write_bytes(original.read_bytes()[:-2])  # Last empty field arrives at EOF.
        destination.write_bytes(b"old")
        inputs.append(original)
        outputs.append(destination)
        expected_rows.append(rows)

    sentinel = directory / "不能覆盖.csv"
    sentinel.write_bytes(b"unchanged")
    invalid = ("", "::", "🍐", '"', "\0", "\n", "\r")
    actions = []
    for index, (separator, bom) in enumerate(cases):
        actions.append(f"copy_table({y_path(inputs[index])},{y_path(outputs[index])},"
                       f"{dumps(separator)},{str(bom).lower()})?;")
    for field in invalid:
        spelling = dumps(field, ensure_ascii=False)
        actions.append(f"println(csv::open({y_path(inputs[0])},delimiter={spelling}).error().code);")
        actions.append(f"println(csv::create({y_path(sentinel)},delimiter={spelling}).error().code);")

    source = r'''
        result::Status copy_table(text source,text destination,text separator,bool bom) {
            using auto reader=csv::open(source,delimiter=separator,bom=bom)?;
            using auto writer=csv::create(destination,delimiter=separator,bom=bom)?;
            int rows=0;
            while(true) {
                using auto row=reader.read_row()?;
                if(!row.is_some()) { break; }
                using auto first=row.get(0)?;
                using auto second=row.get(1)?;
                using auto third=row.get(2)?;
                using auto fourth=row.get(3)?;
                text fields[4]=[first.view(),second.view(),third.view(),fourth.view()];
                writer.write_row(fields)?;
                rows++;
            }
            writer.finish()?;
            println(rows);
            return result::success();
        }

        result::Status main() {
    ''' + "\n".join(actions) + r'''
            auto reader=csv::open(SEMICOLON,delimiter=";")?;
            defer reader.close();
            println(reader.open(SEMICOLON,true,"too long").error().code);
            using auto semicolon=reader.read_row()?;
            println(semicolon.size());
            reader.close();
            reader.open(COMMA,true)?;
            using auto comma=reader.read_row()?;
            println(comma.size());
            return result::success();
        }
    '''
    source = source.replace("SEMICOLON", y_path(inputs[0])).replace("COMMA", y_path(inputs[-1]))
    expected = ["3"] * len(cases) + ["-3"] * (2 * len(invalid)) + ["-3", "4", "4"]
    return source, "\n".join(expected) + "\n", outputs, sentinel, expected_rows, cases


def assert_delimited_csv_files(test, outputs, sentinel, expected_rows, cases):
    for destination, rows, (separator, bom) in zip(outputs, expected_rows, cases, strict=True):
        with destination.open(encoding="utf-8-sig", newline="") as stream:
            test.assertEqual(list(csv.reader(stream, delimiter=separator, strict=True)), rows)
        actual = destination.read_bytes()
        test.assertEqual(actual.startswith(b"\xef\xbb\xbf"), bom)
        if separator != ",":
            test.assertIn(("plain,comma" + separator).encode(), actual)
    test.assertEqual(sentinel.read_bytes(), b"unchanged")
    test.assertEqual(list(sentinel.parent.glob(".yc-tmp-*")), [])


JSON_BUFFER_CONTRACT = r'''
    #include <json.y>
    #include <json_writer.y>
    int main() {
        JsonReader reader;
        int truncated[1]=[49];
        println(reader.init(truncated,2));
        println(reader.next());
        println(reader.error_index());
        int invalid_point[4]=[49,32,-1,120];
        println(reader.init(invalid_point,4));
        println(reader.next());
        println(reader.next());
        println(reader.error_index());
        println(reader.init("{\"甲🍐\":\"a\\u0000b\",\"\":false}"));
        println(reader.next());
        println(reader.text_equals("甲🍐"));
        println(reader.next());
        println(reader.text_equals("甲🍐"));
        println(reader.next());
        println(reader.text_equals("a\0b"));
        int small[2]=[55,66];
        int adjacent[2]=[77,88];
        println(reader.copy_text(small,4));
        println(small[0]);
        println(small[1]);
        println(adjacent[0]);
        println(adjacent[1]);
        int exact[4];
        println(reader.copy_text(exact,4));
        println(exact[1]);
        println(exact[3]);
        println(reader.next());
        println(reader.text_equals(""));
        println(reader.next());
        println(reader.next());
        println(reader.next());

        JsonWriter writer;
        writer.init();
        println(writer.begin_object());
        println(writer.key(truncated,2));
        println(writer.key("中🍐"));
        println(writer.write_string(truncated,2));
        println(writer.write_string("源\0\"\n"));
        println(writer.key(""));
        println(writer.write_string(""));
        println(writer.end_object());
        println(writer.copy_to(small,1024));
        println(small[0]);
        println(small[1]);
        println(adjacent[0]);
        println(adjacent[1]);
        int output[64];
        int written=writer.copy_to(output,len(output));
        for(int index=0;index<written;index++) { out(output[index]); }
        out(10);
        return 0;
    }
'''

JSON_BUFFER_EXPECTED = [
    "-1", "-1", "0", "0", "7", "-1", "2",
    "0", "1", "false", "5", "true", "6", "true", "-2", "55", "66", "77", "88",
    "3", "0", "0", "5", "true", "9", "2", "0",
    "0", "-1", "0", "-1", "0", "0", "0", "0", "-2", "55", "66", "77", "88",
]


TYPED_JSON_VALUE = "🍐" * 1100 + 'é"\0\\\n终'


def typed_json_contract(directory):
    good = directory / "数据🍐.json"
    invalid = directory / "invalid.json"
    missing = directory / "missing" / "value.json"
    destination = directory / "输出.json"
    good.write_text(dumps({"values": list(range(1500))}), encoding="utf-8")
    invalid.write_bytes(b'["\xc3a"]')
    destination.write_text('{"old": true}', encoding="utf-8")
    locations = {
        "LONG_VALUE": dumps(TYPED_JSON_VALUE, ensure_ascii=False),
        "TOO_LONG": dumps(" " * 4096 + "0"),
        "GOOD_PATH": y_path(good),
        "INVALID_PATH": y_path(invalid),
        "MISSING_PATH": y_path(missing),
        "OUTPUT_PATH": y_path(destination),
    }
    source = r'''
        void report(json::Validation check) {
            println(f"{check.valid} {check.error_index} {check.input_error}");
        }
        result::Result<int> main() {
            report(json::validate("{\"甲🍐\": [1, -0, 5e1000, true, false, null, \"\"]}")?);
            report(json::validate("{\"🍐\":[1,]}")?);
            report(json::validate(" true null ")?);
            report(json::validate("")?);
            println(json::validate(TOO_LONG).error().code);
            using auto decoded=json::unquote(" \"甲\\uD83C\\uDF50\\u0000\\r\\t\"\n")?;
            bool matches=decoded.view()=="甲🍐\0\r\t";
            println(matches);
            using auto empty=json::unquote("\"\"")?;
            println(len(empty.view()));
            println(json::unquote("\"bad\" true").is_ok());
            println(json::unquote("\"\\ud800\"").is_ok());
            println(json::unquote("42").is_ok());
            report(json::validate_file(GOOD_PATH)?);
            report(json::validate_file(INVALID_PATH)?);
            println(json::validate_file(MISSING_PATH).is_ok());
            println(json::validate_file("bad\0path").is_ok());
            json::write_string_file(OUTPUT_PATH,LONG_VALUE)?;
            report(json::validate_file(OUTPUT_PATH)?);
            println(json::write_string_file(MISSING_PATH,"bad").is_ok());
            return result::ok(0);
        }
    '''
    for key, value in locations.items():
        source = source.replace(key, value)
    return source, destination


TYPED_JSON_EXPECTED = [
    "true -1 0", "false 8 0", "false 6 0", "false 0 0", "-2",
    "true", "0", "false", "false", "false", "true -1 0", "false 2 -2", "false",
    "false", "true -1 0", "false",
]


def codec_buffer_program():
    return """
    #include <base64.y>
    #include <url_codec.y>

    int main() {
        let data=[0,255,32];
        int output[7]=[901,31,32,33,34,35,902];
        auto target=output[1:-1];
        auto small=target[:2];
        UrlComponentCodec url;

        if (base64_encode(data,4,target,5)!=BASE64_INVALID || base64_encode(data,3,small,2)!=BASE64_SHORT
            || base64_encode(data,3,small,5)!=BASE64_INVALID) { return 1; }
        if (hex_encode(data,4,target,5)!=HEX_BAD || hex_encode(data,3,target,5)!=HEX_SHORT
            || hex_encode(data,2,small,5)!=HEX_BAD) { return 2; }
        if (url.encode(data,4,target,5)!=URL_CODEC_INVALID || url.encode(data,3,small,2)!=URL_CODEC_SHORT
            || url.encode(data,3,small,5)!=URL_CODEC_INVALID) { return 3; }
        if (output[0]!=901 || output[1]!=31 || output[2]!=32 || output[3]!=33 || output[4]!=34
            || output[5]!=35 || output[6]!=902) { return 4; }

        if (base64_encode(data,3,target,5)!=4 || target[4]!=0
            || base64_decode(target,4,small,2)!=BASE64_SHORT || target[0]!='A') { return 5; }
        if (base64_decode(target,4,target,3)!=3 || target[0]!=0 || target[1]!=255 || target[2]!=32) { return 6; }
        if (hex_encode(data,2,target,5)!=4 || target[0]!='0' || target[3]!='f' || target[4]!=0
            || hex_decode(target[:3],4,small,2)!=HEX_BAD) { return 7; }
        if (hex_decode(target,4,small,1)!=HEX_SHORT || small[0]!='0'
            || hex_decode(target,4,target,2)!=2 || target[1]!=255) { return 8; }
        if (url.encode(data,1,target,5)!=3 || target[0]!='%' || target[3]!=0
            || url.decode(target[:2],3,small,2)!=URL_CODEC_INVALID) { return 9; }
        if (url.decode(target,3,small,1)!=URL_CODEC_SHORT || target[0]!='%'
            || url.decode(target,3,target,2)!=1 || target[0]!=0 || target[1]!=0) { return 10; }

        auto empty_input=data[:0];
        auto empty_output=target[:0];
        if (base64_encode(empty_input,0,target,1)!=0 || base64_decode(empty_input,0,empty_output,0)!=0
            || hex_encode(empty_input,0,target,1)!=0 || hex_decode(empty_input,0,empty_output,0)!=0
            || url.encode(empty_input,0,target,1)!=0 || url.decode(empty_input,0,target,1)!=0
            || url.decode(empty_input,0,empty_output,0)!=URL_CODEC_SHORT) { return 11; }
        if (output[0]!=901 || output[6]!=902) { return 12; }
        println("codec bounds ok");
        return 0;
    }
    """


def typed_encoding_program(directory):
    random = seeded_random(642605)
    payload = random.randbytes(1800)
    message = "x" * 767 + "梨🍐 /+ \0-é\n" + "席" * 350
    (directory / "input.bin").write_bytes(payload)
    (directory / "message.txt").write_bytes(message.encode())
    cases = ((3, 0), (1, 1), (3, 2), (5, 3), (0, 767), (1, 768), (2, 769), (7, 1500))
    expected = []
    checks = []
    for index, (start, length) in enumerate(cases):
        uppercase = bool(index % 2)
        checks.append(f'check(sample.slice({start},{length})?,{str(uppercase).lower()})?;')
        value = payload[start:start + length]
        hex_value = value.hex()
        expected.extend((base64.b64encode(value).decode(), hex_value.upper() if uppercase else hex_value,
                         str(crc32(value)), str(crc32(value))))

    invalid_base64 = ("A", "A===", "AB==", "AAB=", "AA=A", "AAAA=", "AAAA\n", "鸭AA", "AA\0=",
                      base64.b64encode(bytes(574)).decode() + "AAAA")
    invalid_hex = ("a", "aZ", "０a", "00 00", "00\0f")
    invalid_url = ("%", "%A", "%G1", "%FF", "%E5%86", "中文")
    for name, invalid in (("from_base64", invalid_base64), ("from_hex", invalid_hex), ("url_unquote", invalid_url)):
        for value in invalid:
            argument = dumps(value, ensure_ascii=False).replace(r"\u0000", r"\x00")
            checks.append(f'println(encoding::{name}({argument}).is_ok());')
            expected.append("false")

    source = r"""
    import std.encoding;
    #embed Example "input.bin"
    #embed Unicode "message.txt"

    result::Status check(bytes::Span data,bool uppercase) {
        using auto base64=encoding::to_base64(data)?;
        println(base64.view());
        using auto hex=encoding::to_hex(data,uppercase=uppercase)?;
        println(hex.view());
        using auto first=encoding::from_base64(base64.view())?;
        using auto second=encoding::from_hex(hex.view())?;
        println(first.view().crc32()?);
        println(second.view().crc32()?);
        return result::success();
    }

    result::Status main() {
        auto sample=Example;
    """ + "\n".join(checks) + r"""
        using auto original=text::from_utf8(Unicode)?;
        using auto quoted=encoding::url_quote(original.view())?;
        println(quoted.view());
        using auto restored=encoding::url_unquote(quoted.view())?;
        println(restored.view());
        using auto plus=encoding::url_unquote("+%20%2b%00")?;
        println(plus.view());

        using auto output=bytes::with_capacity(0)?;
        let input=[2,3,4];
        output.append(input)?;
        println(output.append([8,256,9]).is_ok());
        println(output.size());
        auto invalid=bytes::Span(0,0,0);
        println(encoding::to_hex(invalid).is_ok());
        int values[4]=[90,91,92,93];
        println(output.view().read_into(values[1:3],start=2).is_ok());
        output.view().read_into(values[1:3],start=1)?;
        output.view().read_into(values[:0],start=3)?;
        println(values[0]); println(values[1]); println(values[2]); println(values[3]);
        return result::success();
    }
    """
    expected.extend((quote(message, safe=""), message, "+ +\0", "false", "3", "false", "false", "90", "3", "4", "93"))
    return source, "\n".join(expected) + "\n"


def form_quoting_program():
    rng = seeded_random(3986)
    alphabet = "abcXYZ ~!@#$%^&*()_+-=/\0\n\t雪🍐é\u0301"
    values = ["", "a b+c", "+ +  +", "a~b*c?d=雪", "".join(map(chr, range(128))),
              "x" * 767 + " +梨🍐\t" + "席" * 320]
    values.extend("".join(rng.choices(alphabet, k=rng.randrange(45))) for _ in range(36))
    malformed = ("%", "%A", "%G1", "%+0", "%A+", "+%2", "%FF", "%E5%86", "%ED%A0%80", "%C0%80", "中文+")
    snippets = [f'roundtrip(u8{dumps(value, ensure_ascii=False)})?;' for value in values]
    snippets.extend(f'println(encoding::url_unquote_plus({dumps(value, ensure_ascii=False)}).is_ok());'
                    for value in malformed)
    source = r'''
        import std.encoding;

        result::Status roundtrip(text value) {
            using auto form=encoding::url_quote_plus(value)?;
            using auto plain=encoding::url_quote(value)?;
            println(form.view());
            println(plain.view());
            using auto decoded=encoding::url_unquote_plus(form.view())?;
            using auto original=encoding::url_unquote(plain.view())?;
            bool same_form=decoded.view()==value;
            bool same_plain=original.view()==value;
            println(same_form);
            println(same_plain);
            return result::success();
        }

        result::Status main() {
            using auto form=encoding::url_unquote_plus("+%2b%20+%25%00")?;
            using auto plain=encoding::url_unquote("+%2b%20+%25%00")?;
            bool same_form=form.view()==u8" +  %\u0000";
            bool same_plain=plain.view()==u8"++ +%\u0000";
            println(same_form);
            println(same_plain);
    ''' + "\n".join(snippets) + '''
            return result::success();
        }
    '''
    expected = ["true", "true"]
    for value in values:
        expected.extend((quote_plus(value, safe=""), quote(value, safe=""), "true", "true"))
    expected.extend(["false"] * len(malformed))
    return source, "\n".join(expected) + "\n"


class DataFormatTests(unittest.TestCase):
    def test_typed_encoders_match_python_across_chunk_boundaries(self):
        with work_directory("yc encoding ") as directory:
            source, output = typed_encoding_program(directory)
            self.assertEqual(execute(source, directory / "codec.y"), output)

    def test_url_form_quoting_matches_python_and_preserves_legacy_plus(self):
        source, expected = form_quoting_program()
        self.assertEqual(execute(source), expected)

    def test_codec_buffers_validate_slice_extents_and_keep_adjacent_cells(self):
        self.assertEqual(execute(codec_buffer_program()), "codec bounds ok\n")

    def test_typed_csv_reads_owned_rows_and_rejects_an_entire_invalid_row(self):
        with work_directory("yc csv text ") as directory:
            source, expected, destination, abandoned = typed_csv_contract(directory)
            self.assertEqual(execute(source), expected)
            assert_typed_csv_output(self, destination, abandoned)

    def test_typed_csv_roundtrips_custom_delimiters_and_preserves_failed_destinations(self):
        with work_directory("yc csv delimiter ") as directory:
            source, expected, outputs, sentinel, rows, cases = delimited_csv_contract(directory)
            self.assertEqual(execute(source), expected)
            assert_delimited_csv_files(self, outputs, sentinel, rows, cases)

    def test_csv_buffer_bounds_and_initialization_preserve_pending_data(self):
        with work_directory("yc csv bounds ") as directory:
            source, expected, output = csv_buffer_contract(directory)
            self.assertEqual(execute(source), expected)
            assert_csv_buffer_output(self, output)

    def test_json_acceptance_matches_python_on_generated_documents_and_mutations(self):
        random = seeded_random(151001)
        alphabet = ' \t+-,_[{}]":\\01259efrun🍐甲'

        def make_value(depth):
            shape = random.randrange(4)
            if depth and shape == 2:
                return [make_value(depth-1) for _ in range(random.randrange(5))]
            if depth and shape == 3:
                return {"".join(random.choices(alphabet, k=random.randrange(10))): make_value(depth-1)
                        for _ in range(random.randrange(5))}
            return random.choice((True, False, None, random.randrange(-10**30, 10**30),
                                  random.random()*1e40, '引号"\n零\0🍐'))

        def reject_constant(spelling):
            raise ValueError(spelling)

        def accepted(document):
            try:
                value = loads(document, parse_constant=reject_constant, object_pairs_hook=list)
                dumps(value, ensure_ascii=False).encode("utf-8")
                return "true"
            except (ValueError, UnicodeError):
                return "false"

        documents = ["", "null", "  1e1000 ", "01", "NaN", r'"\ud800"', r'"\ud83c\udf50"', "\ufeff[]"]
        for _ in range(72):
            value = dumps(make_value(3), ensure_ascii=bool(random.randrange(2)))
            at = random.randrange(len(value))
            documents.extend([value, value[:at] + value[at+1:], value[:at] + random.choice(alphabet) + value[at:],
                              "".join(random.choices(alphabet, k=random.randrange(1,25)))])

        source = '''
            result::Result<int> main() {
                while(true) {
                    using auto line=io::read_line()?;
                    if(!line.is_some()) { return result::ok(0); }
                    let check=json::validate(line.value()?)?;
                    println(check.valid);
                }
            }
        '''
        lines = execute(source, stdin=StringIO("\n".join(documents) + "\n")).splitlines()
        self.assertEqual(len(lines), len(documents))
        for document, reported in zip(documents, lines, strict=True):
            self.assertEqual(reported, accepted(document), document)

    def test_json_memory_bounds_and_direct_text_api(self):
        lines = execute(JSON_BUFFER_CONTRACT).splitlines()
        self.assertEqual(lines[:-1], JSON_BUFFER_EXPECTED)
        self.assertEqual(loads(lines[-1]), {"中🍐": "源\0\"\n", "": ""})

    def test_typed_json_handles_complete_values_and_atomic_utf8_output(self):
        with work_directory("yc json text ") as directory:
            source, destination = typed_json_contract(directory)
            lines = execute(source).splitlines()
            self.assertEqual(lines, TYPED_JSON_EXPECTED)
            self.assertEqual(loads(destination.read_text(encoding="utf-8")), TYPED_JSON_VALUE)
            self.assertEqual(list(directory.glob(".yc-tmp-*")), [])

    def test_csv_streams_reference_rows_with_quoted_newlines_and_unicode(self):
        random = seeded_random(35891)
        rows = [
            ["", 'a,"b"', "one\r\ntwo\nthree\r", "尾🍐"], ["\0", "", ""],
            ["é" * 512, "a" * 1024, "b" * 1022 + '"\n'],
        ]
        for _ in range(35):
            rows.append(["".join(random.choices('甲🦊xy,"\r\n\0', k=random.randrange(45)))
                         for _ in range(random.randint(1, 6))])
        with work_directory("yc csv ") as directory:
            path = directory / "表格🍐.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as file:
                csv.writer(file).writerows(rows)
            actual = execute('''
                #include <csv.y>
                int main() {
                    CsvReader input;
                    input.init();
                    int location[4096]=FILENAME;
                    if(input.open_with_bom(location,PATH_LENGTH)!=0) { return 1; }
                    int field[1025];
                    int length[1];
                    int status=input.next(field,1025,length);
                    while(status==CSV_FIELD) {
                        outnum(input.row_ended());
                        for(int i=0;i<length[0];i++) { out(58); outnum(field[i]); }
                        out(10);
                        status=input.next(field,1025,length);
                    }
                    println(status);
                    println(input.next(field,1025,length));
                    println(input.close());
                    return 0;
                }
                '''.replace("FILENAME", y_path(path)).replace("PATH_LENGTH", str(len(str(path))))
            ).splitlines()
        expected = [f"{int(index+1 == len(row))}{points(field)}"
                    for row in rows for index, field in enumerate(row)]
        self.assertEqual(actual, expected + ["0", "0", "0"])

    def test_csv_short_buffers_and_invalid_fields_leave_committed_data_intact(self):
        with work_directory("yc csv limits ") as directory:
            path = directory / "limits.csv"
            path.write_bytes('山🍐,ok,'.encode() + b"x" * 1025 + b"\r\n")
            actual = execute('''
                #include <csv.y>
                int main() {
                    CsvReader input;
                    input.init();
                    int location[4096]=FILENAME;
                    println(input.open(location,PATH_LENGTH));
                    int field[1025];
                    field[0]=77;
                    int length[1]=[91];
                    println(input.next(field,2,length));
                    println(field[0]);
                    println(length[0]);
                    println(input.next(field,3,length));
                    println(length[0]);
                    println(field[0]);
                    println(field[1]);
                    println(input.next(field,3,length));
                    println(input.next(field,1025,length));
                    println(input.next(field,1025,length));
                    println(length[0]);
                    println(field[0]);
                    println(input.close());
                    return 0;
                }
                '''.replace("FILENAME", y_path(path)).replace("PATH_LENGTH", str(len(str(path))))
            ).splitlines()
        self.assertEqual(actual, ["0", "-2", "77", "91", "1", "2", str(ord("山")), str(ord("🍐")),
                                  "1", "-4", "-4", "2", str(ord("o")), "0"])

    def test_json_events_match_python_for_large_utf8_and_escaped_documents(self):
        random = seeded_random(76017)
        value = {
            "meta": {"name": "山🍐\0", "enabled": True, "unused": None, "": {}},
            "rows": [{"id": index, "label": "".join(random.choices("山🍐e\u0301\t\n\0", k=28)),
                      "selected": bool(index % 2), "sample": [2**63 - 1, -2**63, 1.25, -4.5e52, [], {}]}
                     for index in range(21)],
        }
        with work_directory("yc json ") as directory:
            source = '''
                #include <json.y>
                int print_events(int location[],int length) {
                    JsonReader input;
                    if(input.open_file(location,length)!=0) { return -1; }
                    int cells[4097];
                    int event=input.next();
                    while(event>JSON_END) {
                        outnum(event);
                        if(event==JSON_KEY || event==JSON_STRING || event==JSON_NUMBER) {
                            int count=input.copy_text(cells,4097);
                            for(int index=0;index<count;index++) { out(58); outnum(cells[index]); }
                        }
                        out(10);
                        event=input.next();
                    }
                    println(event);
                    println(input.close());
                    return event;
                }
                int main() {
                    int escaped[4096]=ESCAPED_PATH;
                    int raw[4096]=RAW_PATH;
                    print_events(escaped,ESCAPED_LENGTH);
                    print_events(raw,RAW_LENGTH);
                    return 0;
                }
                '''
            for placeholder, escaped in (("ESCAPED", True), ("RAW", False)):
                path = directory / (placeholder + "🍐.json")
                path.write_text(dumps(value, ensure_ascii=escaped, indent=2), encoding="utf-8")
                source = source.replace(placeholder + "_PATH", y_path(path))
                source = source.replace(placeholder + "_LENGTH", str(len(str(path))))
            actual = execute(source).splitlines()
        self.assertEqual(actual, (list(json_events(value)) + ["0", "0"]) * 2)

    def test_json_bad_tokens_fail_and_the_reader_can_open_the_next_document(self):
        bad = [
            b"", b'{} extra', b"[1,]", b'{"k":1,}', b'{"k" 1}', b"[01]", b"1.", b"2e+",
            b"truf", b'"\\ud800"', b'"\\udc00"', b'"\\u00x0"', b'"a\nb"', b'"\xc2b"',
            b"[" * 65 + b"0" + b"]" * 65, b'"' + b"a" * 4097 + b'"',
        ]
        with work_directory("yc json errors ") as directory:
            path = directory / "clean.json"
            path.write_bytes(b'{"a":[2,3],"b":"ok"}')
            body = []
            for index, payload in enumerate(bad):
                broken = directory / f"bad-{index}.json"
                broken.write_bytes(payload)
                size = len(str(broken))
                body.append(f"{{ int location[{size+1}]={y_path(broken)}; probe(&input,location,{size}); }}")
            body += [f"int location[4096]={y_path(path)};", f"probe(&input,location,{len(str(path))});", "return 0;"]
            source = '''
                #include <json.y>
                void probe(ref JsonReader input,int location[],int length) {
                    if(input.open_file(location,length)!=0) {
                        println("cannot open");
                        return;
                    }
                    int event=input.next();
                    while(event>JSON_END) { event=input.next(); }
                    println(event);
                    bool failed=input.error_index()>=0;
                    println(failed);
                    println(input.close());
                }
                int main() {
                    JsonReader input;
                ''' + "\n".join(body) + "\n}\n"
            actual = execute(source).splitlines()
        self.assertEqual(actual, ["-1", "true", "0"] * len(bad) + ["0", "false", "0"])

    def test_json_stream_accepts_exact_token_and_nesting_limits(self):
        with work_directory("yc json max ") as directory:
            path = directory / "边界.json"
            path.write_text("[" * 64 + '"🍐' + "a" * 4094 + '终"' + "]" * 64, encoding="utf-8")
            source = '''
                #include <json.y>
                int main() {
                    JsonReader reader;
                    println(reader.open_file(FILE_PATH));
                    int event=reader.next();
                    int opened=0;
                    while(event==JSON_ARRAY) { opened++; event=reader.next(); }
                    println(opened);
                    println(event);
                    int output[4097];
                    output[0]=123;
                    println(reader.copy_text(output[:4096],len(output)));
                    println(output[0]);
                    println(reader.copy_text(output,len(output)));
                    println(output[0]);
                    println(output[4095]);
                    println(output[4096]);
                    int closed=0;
                    while(reader.next()==JSON_ARRAY_END) { closed++; }
                    println(closed);
                    println(reader.next());
                    println(reader.close());
                    return 0;
                }
            '''.replace("FILE_PATH", y_path(path))
            self.assertEqual(execute(source).splitlines(), [
                "0", "64", "6", "-2", "123", "4096", str(ord("🍐")), str(ord("终")),
                "0", "64", "0", "0",
            ])


if __name__ == "__main__":
    unittest.main()
