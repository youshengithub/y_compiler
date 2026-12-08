"""Reference comparisons for Unicode text, UTF-8, and integer conversion."""

from json import dumps
from math import isfinite
from struct import pack
import unittest
from unittest.mock import patch

from src.vm.runner import Runner
from src.vm.system import _ByteBuffer
from tests.harness import seeded_random
from tests.test_usability import execute


MIN = -(1 << 63)
MAX = (1 << 63) - 1


def bounded_delimiter_split_program():
    random = seeded_random(1180)
    pairs = [("", "梨"), ("梨", "梨"), ("\0\0甲\0", "\0"), ("🍐甲🍐🍐", "🍐"),
             ("ababa", "aba"), ("long remainder", "not present"), ("a::b::", "::")]
    for _ in range(15):
        delimiter = random.choice(("桃", "aa", "梨🍐", ">", "\0"))
        fields = ["".join(random.choices("a梨🍐\0", k=random.randrange(6))) for _ in range(random.randrange(7))]
        pairs.append((delimiter.join(fields), delimiter))
    source = r'''
    result::Status verify(text value,text delimiter,int maximum) {
        using auto listed=split(value,delimiter,maxsplit=maximum)?;
        println(len(listed));
        for(auto item in listed) { println("[" + item + "]"); }
        using auto streamed=text::split(value,delimiter,maximum)?;
        while(streamed.next()?) { println("[" + streamed.value()? + "]"); }
        println(streamed.value().is_ok());
        return result::success();
    }
    result::Status main() {
    '''
    statements = []
    expected = []
    for value, delimiter in pairs:
        for maximum in (MIN, -1, 0, 1, 2, 3, MAX):
            statements.append(f"verify({literal(value)},{literal(delimiter)},{maximum})?;")
            parts = value.split(delimiter, maximum)
            rendered = [f"[{item}]" for item in parts]
            expected.extend((str(len(parts)), *rendered, *rendered, "false"))
    statements.extend(('println(split("text", "", maxsplit=0).is_ok());',
                       'println(text::split("", "", 0).is_ok());',
                       'return result::success();', '}'))
    expected.extend(("false", "false"))
    return source + "\n".join(statements), "\n".join(expected) + "\n"


TEXT_BUILDER_CONTRACT = r'''
    #include <cli_table.y>
    #include <slices.y>
    import std.io as io;
    int main() {
        StringBuilder builder;
        builder.init();
        int narrow[1]=[65];
        int adjacent[2]=[89,90];
        io::println(builder.append(narrow,2));
        io::println(builder.length());
        io::println(builder.append("甲🍐\0"));
        io::println(builder.append_char(55296));
        io::println(builder.length());
        int short_output[1]=[77];
        int guard_cells[2]=[88,89];
        io::println(builder.copy_to(short_output,4));
        io::println(short_output[0]);
        io::println(guard_cells[0]);
        io::println(guard_cells[1]);
        int output[4];
        io::println(builder.copy_to(output,4));
        io::println(output[0]);
        io::println(output[1]);
        io::println(output[2]);
        io::println(output[3]);

        builder.init();
        builder.append("ab");
        builder.cells[2]=67;
        builder.cells[3]=68;
        io::println(builder.append(builder.cells[:4],4));
        io::println(builder.copy_to(builder.cells[1:8],7));
        for(int index=1;index<=6;index++) { out(builder.cells[index]); }
        out(10);
        io::println(builder.cells[7]);

        let input=[3,5,7];
        int copied[3];
        io::println(copy_slice(copied,input));
        io::println(copied[2]);
        io::println(copy_slice(copied[:1],input));
        io::println(copied[0]);

        TextColumns row;
        io::println(row.init(1));
        io::println(row.append(narrow,2,3,0));
        io::println(row.append("🍐",3));
        io::println(row.append("\t",4));
        io::println(row.append("乙",3,true));
        io::println(row.copy_to(short_output,100));
        io::println(short_output[0]);
        io::println(guard_cells[0]);
        int rendered[8];
        io::println(row.copy_to(rendered,len(rendered)));
        for(int index=0;index<7;index++) { out(rendered[index]); }
        out(10);
        return 0;
    }
'''

TEXT_BUILDER_OUTPUT = "\n".join([
    "-1", "0", "3", "-1", "3", "-2", "77", "88", "89", "3", str(ord("甲")), str(ord("🍐")),
    "0", "0", "4", "6", "ababCD", "0", "3", "7", "-1", "3",
    "0", "-1", "0", "-1", "0", "-2", "77", "88", "7", "🍐     乙", "",
])


DYNAMIC_BUILDER_CONTRACT = r'''
    result::Status main() {
        using auto builder=text::Builder();
        using auto empty=builder.build()?;
        println(len(empty.view()));
        println(builder.byte_size());
        builder.append("甲🍐\0")?;
        using auto first=builder.build()?;
        for(int index=0;index<300;index++) { builder.append("é尾🍐")?; }
        using auto full=builder.build()?;
        println(builder.byte_size());
        println(len(full.view()));
        builder.clear();
        builder.clear();
        println(builder.byte_size());
        builder.append("新")?;
        using auto replacement=builder.build()?;
        println(first.view());
        println(full.view());
        println(replacement.view());

        using auto packed=bytes::allocate(1)?;
        let prior=packed.view();
        packed.append_text("雪\0🍐")?;
        println(prior.size());
        println(packed.size());
        using auto packed_text=text::from_utf8(packed.view())?;
        println(packed_text.view());
        return result::success();
    }
'''
_BUILT_TEXT = "甲🍐\0" + "é尾🍐" * 300
DYNAMIC_BUILDER_OUTPUT = "\n".join([
    "0", "0", str(len(_BUILT_TEXT.encode())), str(len(_BUILT_TEXT)), "0",
    "甲🍐\0", _BUILT_TEXT, "新", "1", str(len("\0雪\0🍐".encode())), "\0雪\0🍐", "",
])


def line_split_program():
    random = seeded_random(60848)
    endings = ("\n", "\r", "\r\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
    non_endings = ("🍐", "\0", "a", "甲", "e\u0301", "\t", "\x1f", "\u2003")
    values = ["", "plain🍐\0", "\r\r\n\n", "\r\n\nend", "a\r\nb\rc\n", "".join(endings)]
    values.extend(f"{ending}甲{ending}🍐{ending}" for ending in endings)
    values.extend("".join(random.choices(endings + non_endings, k=random.randrange(36))) for _ in range(30))
    statements, expected = [], []
    for value in values:
        for keepends in (False, True):
            statements.append(f"check({literal(value)},{str(keepends).lower()})?;")
            parts = value.splitlines(keepends)
            rendered = [f"{len(part)}:{len(part.encode())}:[{part}]" for part in parts]
            expected.extend((str(len(parts)), *rendered, "false", *rendered, "false", "false"))
    statements.extend((
        r'using auto defaults=splitlines("梨\r\n桃\n")?;',
        'using auto last=defaults.get(1)?; println(last.view());',
        r'using auto tabbed=splitlines("a\tb",keepends=true)?;',
        'using auto only=tabbed.get(0)?; println(only.view());',
        r'auto long_text="🍐\r\n" * 401;',
        'using auto stream=text::lines(long_text)?;',
        'int count=0; while(stream.next()?) { count+=len(stream.value()?); }',
        'println(count);',
    ))
    expected.extend(("桃", "a\tb", "401"))
    helpers = """
    void print_line(text value) {
        println(f"{len(value)}:{byte_len(value)}:[{value}]");
    }
    result::Status check(text source,bool keepends) {
        using auto collected=splitlines(source,keepends=keepends)?;
        println(len(collected));
        for(auto item in collected) { print_line(item); }
        using auto stream=text::lines(source,keepends)?;
        println(stream.value().is_ok());
        while(stream.next()?) { print_line(stream.value()?); }
        println(stream.value().is_ok());
        println(stream.next()?);
        return result::success();
    }
    """
    return program(helpers, statements), "\n".join(expected) + "\n"


def strip_and_affix_program():
    random = seeded_random(70568)
    whitespace = "\t\n\v\f\r \u0085\u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
    whitespace += "\u2028\u2029\u202f\u205f\u3000"
    alphabet = ("甲", "a", "b", "é", "e\u0301", "\0", " ", "\t", "🍐", "\u0085", "\x1c", "\U0010ffff")
    ascii_mask = "0123456789abcdefghijklmnopqrstuvwxyz"
    large_mask = ascii_mask + "甲🍐\U0010ffff\0"
    cases = [
        ("", ""), ("", large_mask), ("甲", ""), (" \u2000", " "), ("\u2000 🍐 \u3000", whitespace),
        ("\x1c梨\x1f", "\x1c\x1f"), ("\t\r\nx\t\r\n", "\r\n"), ("🍐\0甲\0🍐", "🍐\0"),
        ("é e\u0301 é", "é"), ("青青青青青", "青青"), ("甲桃甲桃", "甲桃"),
        ("甲甲", "甲甲甲"), ("ab🍐c", ascii_mask), ("a\x7f", ascii_mask + "\x7f"),
        ("\U0010ffffab\U0010ffff\0", large_mask), ("abc🍐🍐de", large_mask),
        ("a" * 500 + "\0x\0" + "🍐" * 400, large_mask.replace("x", "")),
    ]
    for _ in range(24):
        candidate = "".join(random.choices(alphabet, k=random.randrange(6)))
        body = "".join(random.choices(alphabet, k=random.randrange(18)))
        source = (candidate if random.randrange(2) else "") + body + (candidate if random.randrange(2) else "")
        cases.append((source, candidate))
    statements, expected = [], []
    for source, mask in cases:
        statements.append(f"check({literal(source)},{literal(mask)})?;")
        values = (source, source.strip(whitespace), source.lstrip(whitespace), source.rstrip(whitespace),
                  source.strip(mask), source.lstrip(mask), source.rstrip(mask),
                  source.removeprefix(mask), source.removesuffix(mask))
        expected.extend(f"{len(item)}:{len(item.encode())}:[{item}]" for item in values)
    helpers = """
    void record(text value) {
        println(f"{len(value)}:{byte_len(value)}:[{value}]");
    }
    result::Status check(text source,text mask) {
        using auto copied=text::copy(source)?;
        using auto trim=text::strip(source)?;
        using auto head=text::lstrip(source)?;
        using auto tail=text::rstrip(source)?;
        using auto custom=text::strip(source,characters=mask)?;
        using auto custom_head=text::lstrip(source,mask)?;
        using auto custom_tail=text::rstrip(source,mask)?;
        using auto no_prefix=text::removeprefix(source,mask)?;
        using auto no_suffix=text::removesuffix(source,mask)?;
        record(copied.view()); record(trim.view()); record(head.view()); record(tail.view());
        record(custom.view()); record(custom_head.view()); record(custom_tail.view());
        record(no_prefix.view()); record(no_suffix.view());
        return result::success();
    }
    """
    return program(helpers, statements), "\n".join(expected) + "\n"


def literal(value):
    return dumps(value, ensure_ascii=False)


def program(helpers, statements):
    return helpers + "\nresult::Status main() {\n" + "\n".join(statements) + "\nreturn result::success();\n}\n"


def digits(value, base):
    if value == 0:
        return "0"
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    result = []
    while value:
        value, digit = divmod(value, base)
        result.append(alphabet[digit])
    return "".join(reversed(result))


def decimal_text_program():
    random = seeded_random(17523)
    valid = [
        "0", "-0", "+.5", "10.", "1_234.5_6e+0_2", "\u2009-1.25\u3000", "\r\n+2.5\t",
        "1.7976931348623157e308", "4.9406564584124654e-324", "2.2250738585072014e-308",
        "-1e-99999", "9007199254740993", "1.00000000000000011102230246251565404236316680908203125",
        "0" * 240 + "1.5", "\u3000" * 140 + "2e1",
    ]
    for _ in range(64):
        whole = "_".join(random.choices("0123456789", k=random.randint(1, 16)))
        fraction = "_".join(random.choices("0123456789", k=random.randint(1, 20)))
        valid.append(f"{random.choice(('-', '+', ''))}{whole}.{fraction}e{random.randint(-340, 285)}")
    invalid = [
        "", " ", "\u3000", ".",
        "--2", "1e", "1e+", "1 2", "1\u20092", "8\0", "\u200b3", "1.2ms",
        "_1", "2_", "1__2", "1_.5", "1._5", "1e_3", "1e-_3", "0x1p4",
        "NaN", "+inf", "-Infinity", "１.５", "1.7976931348623159e308",
    ]
    check = """
    void check(text value) {
        auto parsed=strings::parse_real(value);
        if(parsed.is_ok()) { println(real_bits(parsed.value())); }
        else { println(parsed.error().code); }
    }
    """
    commands = [f"check({literal(value)});" for value in (*valid, *invalid)]
    commands += ['auto value="1_2"+"3.5";', "check(value);", "check(value[2:]);",
                 'using auto formatted=f"{4}.{5}";', "check(formatted.view());"]
    expected = []
    dynamic_expected = ("123.5", "23.5", "4.5")
    for value in (*valid, *dynamic_expected):
        number = float(value)
        expected.append(str(int.from_bytes(pack("<d", number), "little", signed=True)) if isfinite(number) else "-1")
    expected[-len(dynamic_expected):-len(dynamic_expected)] = ["-1"] * len(invalid)
    return program("import std.text as strings;\n" + check, commands), "\n".join(expected) + "\n"


def text_order_program():
    random = seeded_random(30653)
    words = ("", "\0", "a", "a\0", "a\0b", "a\0c", "A", "e\u0301", "é",
             "\x7f", "\x80", "\u07ff", "\u0800", "\uffff", "\U00010000", "盆", "🐈", "\U0010ffff")
    pairs = [(word, words[(index + 1) % len(words)]) for index, word in enumerate(words)]
    pairs += [(words[-1], words[-1]), ("short", "shorter"), ("prefix🐈", "prefix")]
    for _ in range(30):
        prefix = random.choice(words)
        left, right = ("".join(random.choices(words, k=random.randrange(5))) for _ in range(2))
        pairs.append((prefix + left, prefix + right))

    cases = [f"check({literal(left)},{literal(right)});" for left, right in pairs]
    cases.extend((
        'outnum("" < "a");out(10);', 'outnum("a" <= "a");out(10);',
        'outnum("a" >= u8"a");out(10);', 'outnum(("甲") > "a");out(10);',
        'text sample="猫";', 'outnum("狗" < sample);out(10);', 'outnum(sample > "狗");out(10);',
        'outnum(fetch(1) < fetch(2));out(10);', 'println(calls);',
    ))
    checks = """
    import std.text as strings;
    int calls=0;
    text fetch(int id) {
        calls=calls*10+id;
        if(id==1) { return "0"; }
        return "1";
    }
    void check(text left,text right) {
        outnum(strings::compare(left,right));out(32);
        outnum(left<right);out(32);outnum(left<=right);out(32);
        outnum(left>right);out(32);outnum(left>=right);out(32);
        outnum(left==right);out(32);outnum(left!=right);out(10);
    }
    """
    expected = [" ".join(map(str, ((left > right) - (left < right), int(left < right), int(left <= right),
                                    int(left > right), int(left >= right), int(left == right), int(left != right))))
                for left, right in pairs]
    expected.extend(("1", "1", "1", "1", "1", "1", "1", "12"))
    return program(checks, cases), "\n".join(expected) + "\n"


def text_count_program():
    random = seeded_random(65987)
    pattern = "a" * 90 + "🍐"
    values = [
        ("", ""), ("", "a"), ("ababab", "aba"), ("aaaaa", "aa"), ("abc", "abcde"),
        ("\0甲\0甲\0", "\0甲"), ("é e\u0301 é", "é"), ("🧪e\u0301", ""),
        (pattern * 10 + "a" * 180, pattern), ("a" * 450 + "\0", pattern), ("🍐" * 1000, "🍐" * 83),
    ]
    alphabet = ("a", "aa", "甲", "梨", "🍐", "e\u0301", "𐍈", "\0")
    for _ in range(48):
        needle = "".join(random.choices(alphabet, k=random.randrange(6)))
        source = "".join(random.choices((*alphabet, needle), k=random.randrange(25)))
        values.append((source, needle))
    source = 'import std.text as strings;\n'
    statements = [f"println(strings::count({literal(value)},{literal(needle)}));" for value, needle in values]
    statements += ['auto joined="甲🍐"+"甲🍐甲";', 'println(strings::count(joined[1:],"🍐"));']
    expected = [str(text.count(needle)) for text, needle in values] + ["2"]
    return program(source, statements), "\n".join(expected) + "\n"


def text_partition_program():
    random = seeded_random(41790)
    long_needle = "a" * 96 + "梨"
    pairs = [
        ("", ""), ("", "a"), ("abc🍐", ""), ("🍐", "🍐"), ("甲🍐", "甲🍐"), ("ababa", "aba"),
        ("α🍐🍐🍐乙", "🍐🍐"), ("🍐\0甲\0🍐", "\0"), ("A\0甲\0B", "\0甲\0"),
        ("e\u0301|é|e\u0301", "é"), ("start::middle::", "::"), ("::end", "::"),
        ("甲ab🍐","needle longer than source"), ("🍐 " + long_needle * 2 + "a" * 90, long_needle),
        ("a" * 190 + "🍐", long_needle), ("a" * 220, "a" * 90),
    ]
    alphabet = ("a", "aba", "甲", "🍐", "e\u0301", "\0", "𝄞")
    for _ in range(44):
        needle = "".join(random.choices(alphabet, k=random.randrange(10)))
        source = "".join(random.choices((*alphabet, needle), k=random.randrange(36)))
        pairs.append((source, needle))

    checks = r'''
        result::Status inspect(text source,text needle) {
            println(text::find(source,needle).value_or(-1));
            println(text::rfind(source,needle).value_or(-1));
            if(len(needle)==0) {
                println(text::partition(source,needle).error().code);
                println(text::rpartition(source,needle).error().code);
                return result::success();
            }
            using auto left=text::partition(source,needle)?;
            using auto right=text::rpartition(source,needle)?;
            println(left.before());
            println(left.separator());
            println(left.after());
            println(right.before());
            println(right.separator());
            println(right.after());
            return result::success();
        }

        result::Result<text::Partition> copied_pieces() {
            using auto source=text::copy("甲🍐乙🍐丙")?;
            using auto delimiter=text::copy("🍐")?;
            return text::rpartition(source.view(),delimiter.view());
        }

        int find_with_direction(text source,text needle,int direction) {
            asm("TFIND $0 $1 $2\n");
            return EAX;
        }
    '''
    commands = [f"inspect({literal(source)},{literal(needle)})?;" for source, needle in pairs]
    commands.extend((
        'using auto copied=copied_pieces()?;',
        'println(copied.before()); println(copied.separator()); println(copied.after());',
        'println(find_with_direction("中a中a","a",0));',
        'println(find_with_direction("中a中a","a",-9223372036854775808));',
    ))
    expected = []
    for source, needle in pairs:
        expected.extend((str(source.find(needle)), str(source.rfind(needle))))
        if needle:
            expected.extend((*source.partition(needle), *source.rpartition(needle)))
        else:
            expected.extend(("-2", "-2"))
    expected.extend(("甲🍐乙", "🍐", "丙", "1", "3"))
    return program(checks, commands), "\n".join(expected) + "\n"


def text_join_program():
    random = seeded_random(61372)
    cases = [("", ["", "🍐", "é"]), ("，", ["", "", "终", ""]), ("\0", ["汉", "", "🍐", "尾\0"]),
             ("\r\n", ["第一行", "第二行"]), ("ignored", ["🍐only"]), ("长·分隔🧪", ["a" * 512, "🍐" * 370])]
    alphabet = ("梨", "🍐", "\0", " ", "e\u0301", "𝄞")
    for _ in range(24):
        delimiter = "".join(random.choices(alphabet, k=random.randrange(4)))
        parts = ["".join(random.choices(alphabet, k=random.randrange(13))) for _ in range(random.randint(1, 12))]
        cases.append((delimiter, parts))
    checks = '''
        result::Status check(text separator,const text parts[]) {
            using auto joined=text::join(separator,parts)?;
            println(joined.view());
            println(text::byte_size(joined.view()));
            return result::success();
        }
        result::Result<text::OwnedText> from_local_text() {
            using auto first=text::copy("梨")?;
            using auto delimiter=text::copy("⚙")?;
            return text::join(delimiter.view(),[first.view(),"反复"]);
        }
    '''
    statements = [f"check({literal(separator)},[{','.join(map(literal, parts))}])?;" for separator, parts in cases]
    statements.extend((
        'text available[4]=["零","甲","","末"];',
        'check("ignored",available[:0])?;',
        'check("=",available[1:])?;',
        'using auto owned=from_local_text()?;',
        'println(owned.view());',
    ))
    expected = []
    for separator, parts in (*cases, ("ignored", []), ("=", ["甲", "", "末"])):
        joined = separator.join(parts)
        expected.extend((joined, str(len(joined.encode()))))
    expected.append("梨⚙反复")
    return program(checks, statements), "\n".join(expected) + "\n"


def repeated_text_program():
    random = seeded_random(2650)
    cases = [("", MAX), ("甲🍐\0", MIN), ("雪", -1), ("🍐", 0), ("é", 1), ("𐍈\0", 8), ("x", 4100)]
    for _ in range(35):
        cases.append(("".join(random.choices("中🍐 \u0301𐍈\0ab", k=random.randrange(8))), random.randrange(-8, 14)))
    calls, expected = [], []
    for value, count in cases:
        calls.append(f"check({literal(value)},{count})?;")
        output = value * count
        expected.extend((output, output, output, str(len(output)), str(len(output.encode()))))
    calls.extend((
        'println("甲" * 3);', 'println(3 * "梨");', 'println("x" * true);', 'println("x" * false);',
        'println(text::repeat("字",9223372036854775807).is_ok());',
        'println(text::repeat("🍐",67108865).is_ok());',
        'println(text::repeat("\\0",268435457).is_ok());',
        'println(len("梨" * 100000));',
        'println(select_text() * select_count());', 'println(trace);',
        'trace=0;', 'println(select_count() * select_text());', 'println(trace);',
    ))
    expected.extend(("甲甲甲", "梨梨梨", "x", "", "false", "false", "false", "100000", "甲甲", "12", "甲甲", "21"))
    helpers = r"""
    int trace;
    text select_text() { trace=trace*10+1; return "甲"; }
    int select_count() { trace=trace*10+2; return 2; }
    result::Status check(text sample,int count) {
        auto regular=sample * count;
        auto reversed=count * sample;
        using auto owned=text::repeat(sample,count)?;
        println(regular);
        println(reversed);
        println(owned.view());
        println(len(regular));
        println(byte_len(regular));
        return result::success();
    }
    """
    return program(helpers, calls), "\n".join(expected) + "\n"


def whitespace_split_program():
    random = seeded_random(783251)
    whitespace = "\t\n\v\f\r \u0085\u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
    whitespace += "\u2028\u2029\u202f\u205f\u3000"
    values = ["", whitespace, "苹果", "  梨🍐  杏 ", whitespace.join("ABC"),
              " ".join(f"r{char}s" for char in whitespace), "a\u200bb\ufeffc", "\0A\u3000B\0"]
    for _ in range(35):
        values.append("".join(random.choices(whitespace + "甲🍐éaz\u0301\0", k=random.randrange(36))))
    calls, expected = [], []
    for value in values:
        for limit in (-3, 0, 1, 2, 10):
            calls.append(f"check({literal(value)},{limit})?;")
            parts = value.split(maxsplit=limit)
            expected.extend((str(len(parts)), *parts, "false", *parts, "false", "false"))
    for point in range(0x1C, 0x20):
        # Y's whitespace follows the Unicode property, as does text::trim.
        value = f"甲{chr(point)}乙"
        calls.append(f"check({literal(value)},-1)?;")
        expected.extend(("1", value, "false", value, "false", "false"))
    calls.extend(('using auto direct=split("    one\\ttwo   ")?;',
                  'using auto explicit=split("a,,b,",",")?;',
                  'println(direct.size());', 'println(explicit.size());'))
    expected.extend(("2", "4"))
    helpers = """
    result::Status check(text source,int limit) {
        using auto list=split(source,maxsplit=limit)?;
        println(list.size());
        for (auto word in list) { println(word); }
        using auto stream=text::words(source,maxsplit=limit)?;
        println(stream.value().is_ok());
        while(stream.next()?) { println(stream.value()?); }
        println(stream.value().is_ok());
        println(stream.next()?);
        return result::success();
    }
    """
    return program(helpers, calls), "\n".join(expected) + "\n"


class TextBoundaryTests(unittest.TestCase):
    def test_dynamic_text_builder_grows_and_preserves_independent_snapshots(self):
        self.assertEqual(execute(DYNAMIC_BUILDER_CONTRACT), DYNAMIC_BUILDER_OUTPUT)

    def test_dynamic_text_builder_preserves_previous_content_after_growth_failure(self):
        old = "a" * 240
        addition = "🍐" * 10
        original_reserve = _ByteBuffer.reserve
        rejected = []

        def reject_once(buffer, capacity):
            if capacity == 280 and not rejected:
                rejected.append(capacity)
                raise MemoryError
            return original_reserve(buffer, capacity)

        source = f'''
            result::Status main() {{
                using auto builder=text::Builder();
                builder.append({literal(old)})?;
                println(builder.append({literal(addition)}).is_ok());
                println(builder.byte_size());
                using auto preserved=builder.build()?;
                println(preserved.view());
                builder.append({literal(addition)})?;
                println(builder.byte_size());
                using auto extended=builder.build()?;
                println(extended.view());
                return result::success();
            }}
        '''
        with patch.object(_ByteBuffer, "reserve", reject_once):
            self.assertEqual(execute(source), f"false\n240\n{old}\n280\n{old}{addition}\n")
        self.assertEqual(rejected, [280])

    def test_text_builders_validate_spans_and_copy_overlapping_cells(self):
        self.assertEqual(execute(TEXT_BUILDER_CONTRACT), TEXT_BUILDER_OUTPUT)

    def assert_records(self, source, statements, expected):
        actual = execute(program(source, statements)).split("\n")
        self.assertEqual(len(actual), len(expected) + 1, actual[-8:])
        self.assertEqual(actual[-1], "")
        for index, (received, wanted) in enumerate(zip(actual, expected)):
            with self.subTest(record=index):
                self.assertEqual(received, wanted)

    def test_index_and_slices_match_python_code_points(self):
        random = seeded_random(30508)
        checks, expected = [], []
        sources = ["", "山", "e\u0301", "梨\0🧪", "𐍈🧑‍🔬é", "AB甲乙AB", "零🦊🐈📚\0"]
        bounds = (None, MIN, -25, -6, -2, -1, 0, 1, 2, 6, 25, MAX)
        steps = (None, MIN, -25, -3, -2, -1, 1, 2, 3, 25, MAX)
        for source in sources:
            checks.append(f"show({literal(source)});")
            expected.extend((source, str(len(source)), str(len(source.encode("utf-8")))))
            for index in range(-len(source), len(source)):
                checks.append(f"point({literal(source)},{index});")
                expected.append(source[index])
            for start, stop, stride in [(None, None, None), (None, None, -1), (0, 0, 1),
                                        (None, -1, -1), (MAX, MIN, MIN), (MIN, MAX, MAX)]:
                parts = ["" if value is None else str(value) for value in (start, stop, stride)]
                checks.append(f"println(({literal(source)})[{':'.join(parts)}]);")
                expected.append(source[slice(start, stop, stride)])
            for _ in range(15):
                start, stop = random.choice(bounds), random.choice(bounds)
                stride = random.choice(steps)
                parts = ["" if value is None else str(value) for value in (start, stop, stride)]
                checks.append(f"println(({literal(source)})[{':'.join(parts)}]);")
                expected.append(source[slice(start, stop, stride)])
            for start, stop, stride in [(MIN, MAX, MAX), (MAX, MIN, MIN), (-4, -1, 2), (5, -6, -2)]:
                checks.append(f"stride({literal(source)},{start},{stop},{stride});")
                expected.extend(source[slice(first, last, stride)] for first, last in
                                [(start, stop), (None, stop), (start, None), (None, None)])
        functions = """
        void show(text value) {
            println("" + value + "");
            println(len(value));
            println(byte_len(value));
        }
        void point(text value, int index) {
            println(value[index]);
        }
        void stride(text value, int first, int last, int step) {
            println(value[first:last:step]);
            println(value[:last:step]);
            println(value[first::step]);
            println(value[::step]);
        }
        """
        self.assert_records(functions, checks, expected)

    def test_utf8_accepts_scalar_boundaries_and_rejects_complete_invalid_inputs(self):
        good = [
            b"", b"\0", b"A\0B", b"\r\n\t\0", "\u007f\u0080\u07ff\u0800".encode(),
            "\ud7ff\ue000\uffff\U00010000\U0010ffff".encode(), "e\u0301\u200d🏳️‍🌈字".encode(),
        ]
        bad = [
            b"\x80", b"\xbf", b"\xc0\x80", b"\xc1\xbf", b"\xc2", b"\xc2A",
            b"\xe0\x9f\xbf", b"\xe2", b"\xe2\x82", b"\xe2A\xac",
            b"\xed\xa0\x80", b"\xed\xbf\xbf", b"\xf0\x8f\xbf\xbf",
            b"\xf0", b"\xf0\x90", b"\xf0\x90\x80", b"\xf4\x90\x80\x80",
            b"\xf5\x80\x80\x80", b"\xf8", b"\xfe", b"\xff", b"ok\0bad\xe2\x82",
        ]
        random = seeded_random(53147)
        candidates = good + bad + [random.randbytes(random.randrange(1, 9)) for _ in range(33)]
        checks, expected = [], []
        for value in candidates:
            raw = "".join("\\x%02x" % byte for byte in value)
            checks.append(f'check(b"{raw}")?;')
            try:
                decoded = value.decode("utf-8")
            except UnicodeDecodeError:
                expected.append("invalid")
            else:
                expected.append(f"ok:{len(decoded)}" + "".join(f":{ord(point)}" for point in decoded))
        self.assert_records(
            '''
            result::Status check(bytes::Span source) {
                auto decoded=text::from_utf8(source);
                if(!decoded.is_ok()) {
                    println("invalid");
                    return result::success();
                }
                using auto value=decoded.value();
                out("ok:");
                outnum(len(value.view()));
                for(auto point in value.view()) { out(58); outnum(point); }
                out(10);
                return result::success();
            }
            ''',
            checks,
            expected,
        )

    def test_qualified_index_and_variable_stride_have_distinct_meanings(self):
        source = '''
        namespace first { int step=1; }
        int main() {
            text value="甲乙丙丁";
            int first=3;
            int step=-2;
            int begin=1;
            int by=2;
            auto values=[10,20,30,40];
            println(value[first::step]);
            println(values[first::step]);
            println(value[(first)::step]);
            println(value[begin::by]);
            println(("甲乙丙丁")[begin::by]);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "乙\n20\n丁乙\n乙丁\n乙丁\n")

    def test_parse_integer_covers_every_base_and_signed_boundary(self):
        cases = []
        for radix in range(2, 37):
            for number in (0, -17, MAX, MIN, MAX + 1, MIN - 1):
                value = digits(abs(number), radix)
                spelling = "\u3000" + ("-" if number < 0 else "+") + "_".join(value.upper()) + "\u2009"
                cases.append((spelling, radix, str(number) if MIN <= number <= MAX else "error:-2"))
        cases += [
            ("0b101", 0, "5"), ("-0o711", 0, "-457"), ("+0Xaff", 0, "2815"),
            ("0B101", 2, "5"), ("0o17", 8, "15"), ("0xff", 16, "255"),
            ("0x", 0, "error:-1"), ("0x1", 10, "error:-1"), ("1__2", 10, "error:-1"),
            ("", 10, "error:-1"), (" ", 10, "error:-1"), ("+", 10, "error:-1"),
            (" - 3", 10, "error:-1"), ("7_", 10, "error:-1"), ("9\0", 10, "error:-1"),
            ("9 1", 10, "error:-1"), ("\u200b9", 10, "error:-1"),
            ("9223372036854775808!", 10, "error:-1"), ("9", 1, "error:-3"),
            ("9", 37, "error:-3"), ("9", MIN, "error:-3"),
        ]
        self.assert_records(
            '''
            void check(text source,int base) {
                auto number=text::parse_int(source,base);
                if(number.is_ok()) { println(number.value()); }
                else { println(f"error:{number.error().code}"); }
            }
            ''',
            [f"check({literal(value)},{base});" for value, base, _ in cases],
            [expected for _, _, expected in cases],
        )

    def test_split_preserves_empty_fields_and_invalidates_current_value(self):
        random = seeded_random(503)
        pairs = [("", "🧪"), ("aaaaa", "aa"), ("ababa", "aba"), ("\0甲\0\0乙\0", "\0"),
                 ("🍐e\u0301🍐e\u0301", "🍐e\u0301"), ("whole", "absent")]
        for _ in range(18):
            parts = ["".join(random.choices("ab梨🍐", k=random.randrange(8))) for _ in range(random.randrange(6))]
            delimiter = random.choice(("a", "b梨", "🍐🍐", "\0"))
            pairs.append((delimiter.join(parts), delimiter))
        statements, expected = [], []
        for value, delimiter in pairs:
            statements.append(f"check({literal(value)},{literal(delimiter)})?;")
            expected.extend(("false", *value.split(delimiter), "false", "false"))
        statements.append('println(text::split("content","").error().code);')
        expected.append("-2")
        self.assert_records(
            """
            result::Status check(text value,text delimiter) {
                using auto parts=text::split(value,delimiter)?;
                println(parts.value().is_ok());
                while(parts.next()?) { println(parts.value()?); }
                println(parts.value().is_ok());
                println(parts.next()?);
                return result::success();
            }
            """,
            statements,
            expected,
        )

    def test_text_repetition_matches_python_and_preserves_operand_order(self):
        source, expected = repeated_text_program()
        self.assertEqual(execute(source), expected)

    def test_checked_repetition_reports_allocation_failure_and_preserves_other_text(self):
        source = r"""
            result::Status main(){
                using auto before=text::repeat("山🍐",2)?;
                println(text::repeat("乙木",3).is_ok());
                println(before.view());
                using auto recovered=text::repeat("青",4)?;
                println(recovered.view());
                return result::success();
            }
        """
        acquire = Runner._own_text
        attempts = 0

        def fail_a_copy(runner, value, owners):
            nonlocal attempts
            if value.value == "乙木乙木乙木":
                attempts += 1
                raise MemoryError()
            return acquire(runner, value, owners)

        with patch.object(Runner, "_own_text", fail_a_copy):
            self.assertEqual(execute(source), "false\n山🍐山🍐\n青青青青\n")
        self.assertEqual(attempts, 1)

    def test_whitespace_split_and_stream_match_python_and_unicode_boundaries(self):
        source, expected = whitespace_split_program()
        self.assertEqual(execute(source), expected)

    def test_delimiter_split_limits_match_python_in_lists_and_streamed_fields(self):
        source, expected = bounded_delimiter_split_program()
        self.assertEqual(execute(source), expected)

    def test_line_split_matches_python_with_all_endings_and_keeps_utf8_counts(self):
        source, expected = line_split_program()
        self.assertEqual(execute(source), expected)

    def test_line_stream_retries_the_same_line_and_invalidates_previous_value(self):
        source = r'''
            result::Status main() {
                using auto lines=text::lines("甲\r\n🍐\u2028last",keepends=true)?;
                println(lines.next()?);
                println(lines.value()?);
                println(lines.next().is_ok());
                println(lines.value().is_ok());
                println(lines.next()?);
                println(lines.value()?);
                println(lines.next()?);
                println(lines.value()?);
                println(lines.next()?);
                println(lines.next()?);
                println(lines.value().is_ok());
                return result::success();
            }
        '''
        own = Runner._own_text
        attempts = 0

        def fail_first_attempt(runner, value, owners):
            nonlocal attempts
            if value.value == "🍐\u2028":
                attempts += 1
                if attempts == 1:
                    raise MemoryError()
            return own(runner, value, owners)

        with patch.object(Runner, "_own_text", fail_first_attempt):
            self.assertEqual(execute(source), "true\n甲\r\n\nfalse\nfalse\ntrue\n🍐\u2028\ntrue\nlast\nfalse\nfalse\nfalse\n")
        self.assertEqual(attempts, 2)

    def test_strip_masks_and_affixes_match_python_in_both_directions(self):
        source, expected = strip_and_affix_program()
        self.assertEqual(execute(source), expected)

    def test_checked_strip_reports_copy_failure_and_keeps_other_owners_valid(self):
        source = """
            result::Status main() {
                using auto copy=text::copy("雪🍐")?;
                println(text::lstrip("ab🍐","ab").error().code);
                println(copy.view());
                using auto stripped=text::lstrip("ab🍐","ab")?;
                println(stripped.view());
                return result::success();
            }
        """
        own = Runner._own_text
        attempts = 0

        def fail_first_target(runner, value, owners):
            nonlocal attempts
            if value.value == "🍐":
                attempts += 1
                if attempts == 1:
                    raise MemoryError()
            return own(runner, value, owners)

        with patch.object(Runner, "_own_text", fail_first_target):
            self.assertEqual(execute(source), "-1\n雪🍐\n🍐\n")
        self.assertEqual(attempts, 2)

    def test_delimiter_split_retries_remainder_without_decrementing_limit_twice(self):
        source = '''
            result::Status main() {
                using auto fields=text::split("梨:桃:尾:",":",1)?;
                println(fields.next()?);
                println(fields.value()?);
                println(fields.next().is_ok());
                println(fields.value().is_ok());
                println(fields.next()?);
                println(fields.value()?);
                println(fields.next()?);
                return result::success();
            }
        '''
        own = Runner._own_text
        attempts = 0

        def fail_first_tail(runner, value, owners):
            nonlocal attempts
            if value.value == "桃:尾:":
                attempts += 1
                if attempts == 1:
                    raise MemoryError()
            return own(runner, value, owners)

        with patch.object(Runner, "_own_text", fail_first_tail):
            self.assertEqual(execute(source), "true\n梨\nfalse\nfalse\ntrue\n桃:尾:\nfalse\n")
        self.assertEqual(attempts, 2)

    def test_word_iterator_retries_the_same_field_after_failed_allocation(self):
        source = """
            result::Status main(){
                using auto words=text::words("  梨  桃")?;
                println(words.next().is_ok());
                println(words.value().is_ok());
                println(words.next()?);
                println(words.value()?);
                println(words.next()?);
                println(words.value()?);
                println(words.next()?);
                return result::success();
            }
        """
        own_text = Runner._own_text
        attempts = 0

        def fail_first(runner, value, owners):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise MemoryError()
            return own_text(runner, value, owners)

        with patch.object(Runner, "_own_text", fail_first):
            self.assertEqual(execute(source), "false\nfalse\ntrue\n梨\ntrue\n桃\nfalse\n")
        self.assertEqual(attempts, 3)

    def test_parse_real_reads_text_without_buffers_and_matches_binary64(self):
        source, expected = decimal_text_program()
        self.assertEqual(execute(source), expected)

    def test_text_relations_follow_unicode_code_point_order(self):
        source, expected = text_order_program()
        self.assertEqual(execute(source), expected)

    def test_count_uses_nonoverlapping_matches_and_places_empty_needles_at_code_point_boundaries(self):
        source, expected = text_count_program()
        self.assertEqual(execute(source), expected)

    def test_partitions_and_reverse_find_match_python_for_unicode_and_overlaps(self):
        source, expected = text_partition_program()
        self.assertEqual(execute(source), expected)

    def test_direct_join_matches_python_and_owns_the_result(self):
        source, expected = text_join_program()
        self.assertEqual(execute(source), expected)

    def test_direct_join_frees_its_builder_after_a_failed_growth(self):
        input_text = "a" * 254
        original_reserve = _ByteBuffer.reserve
        rejected = []
        cleaned_before_retry = []

        def reject_once(buffer, capacity):
            if capacity == 259:
                if not rejected:
                    rejected.append(buffer)
                    raise MemoryError()
                cleaned_before_retry.append((rejected[0].size, len(rejected[0].data)))
            return original_reserve(buffer, capacity)

        source = f'''
            result::Status main() {{
                let first={literal(input_text)};
                println(text::join("=", [first,"🍐"]).is_ok());
                using auto retry=text::join("=", [first,"🍐"])?;
                println(retry.view());
                return result::success();
            }}
        '''
        with patch.object(_ByteBuffer, "reserve", reject_once):
            self.assertEqual(execute(source), f"false\n{input_text}=🍐\n")
        self.assertEqual(len(rejected), 1)
        self.assertEqual(cleaned_before_retry, [(0, 0)])

    def test_partition_frees_partial_copies_on_allocation_failure_and_can_be_retried(self):
        source = '''
            result::Status main() {
                using auto saved=text::copy("kept")?;
                using auto pieces=text::Partition();
                println(pieces.capture("甲🍐乙","🍐").is_ok());
                println(pieces.before());
                using auto checkpoint=text::copy("checkpoint")?;
                pieces.capture("甲🍐乙","🍐")?;
                println(pieces.before());
                println(pieces.separator());
                println(pieces.after());
                println(saved.view());
                println(checkpoint.view());
                return result::success();
            }
        '''
        acquire = Runner._own_text
        for rejected in ("甲", "🍐", "乙"):
            with self.subTest(rejected=rejected):
                attempts = 0
                live_text = []

                def fail_first_target(runner, value, owners):
                    nonlocal attempts
                    if value.value == "checkpoint":
                        live_text.extend(item.value for item in owners.values())
                    if value.value == rejected:
                        attempts += 1
                        if attempts == 1:
                            raise MemoryError()
                    return acquire(runner, value, owners)

                with patch.object(Runner, "_own_text", fail_first_target):
                    self.assertEqual(execute(source), "false\n\n甲\n🍐\n乙\nkept\ncheckpoint\n")
                self.assertEqual(attempts, 2)
                self.assertEqual(live_text, ["kept"])


if __name__ == "__main__":
    unittest.main()
