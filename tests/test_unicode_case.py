"""Compare the bundled Unicode case mapping with Python and validate its data."""

from io import StringIO
from pathlib import Path
from unicodedata import unidata_version
import unittest

from scripts.update_unicode_case import CONTEXT, HEADER, MAPPING, UNICODE_VERSION, generate
from tests.harness import seeded_random
from tests.test_usability import execute


ROOT = Path(__file__).resolve().parents[1]
UNICODE_FILTER = '''
    result::Result<int> main() {
        while(true) {
            using auto line=io::read_line()?;
            if(!line.is_some()) { return result::ok(0); }
            text value=line.value()?;
            using auto lower=unicode::lower(value)?;
            using auto upper=unicode::upper(value)?;
            using auto fold=unicode::casefold(value)?;
            println(lower.view());
            println(upper.view());
            println(fold.view());
        }
    }
'''


def inputs_and_expected():
    cases = [
        "", "A b XYZ 123", "Straße CAFÉ Fﬃ", "İ I ı i", "ΜΆΪΟΣ", "Α\u0345Σ αΣ\u0345α",
        "Σ ΣΣ ΣΣΣ", "αΣⸯβ:αΣⸯ", "αΣ'β αΣ'.", "ΑΣ̂Α αΣ́ | Σ\u0345",
        "ᾀἌ\u0345 ", "ΐΰ\u0345", "ẞß", "ꭰᎠ", "𐐀𐐨𐐧𐑏", "𞤀𞤢𞤡𞥃",
        "城市🍐\0abc", "ＡＢＣａｂｃ", "ẛ\u0307 K Å ſ", "\uffff\U0010ffff",
        "AΣ" + "\u0345" * 128 + "a" + " AΣ" + "\u0345" * 128,
        "Ä🍐ß𐐀" * 400,
    ]
    random = seeded_random(234947)
    alphabet = "AzıKßẞςσΣΑά\u0345\u0301.:'^\x00🍐甲ﬃꭰᾀ𐐀𞤢"
    for _ in range(36):
        cases.append("".join(random.choices(alphabet, k=random.randrange(55))))
    for separator in ("", "-", ".", "\u0345", "\u0301", "🍐", "\0", "'"):
        for following in ("", "Σ", "A", "\u0345A", "甲"):
            cases.append("AΣ" + separator + following)
    inputs = "\n".join(cases) + "\n"
    expected = "".join(f"{value.lower()}\n{value.upper()}\n{value.casefold()}\n" for value in cases)
    return inputs, expected


class UnicodeCaseTests(unittest.TestCase):
    def test_table_has_sorted_indexes_complete_utf8_and_reproducible_contents(self):
        content = (ROOT / "lib" / "unicode_case.dat").read_bytes()
        lower, lower_count, upper, upper_count, fold, fold_count, context, context_count = HEADER.unpack_from(content)
        self.assertEqual(lower, HEADER.size)
        self.assertEqual(upper, lower + lower_count*MAPPING.size)
        self.assertEqual(fold, upper + upper_count*MAPPING.size)
        self.assertEqual(context, fold + fold_count*MAPPING.size)
        payload = context + context_count*CONTEXT.size

        for first, count in ((lower, lower_count), (upper, upper_count), (fold, fold_count)):
            self.assertGreater(count, 1000)
            previous = 127
            for number in range(count):
                point, offset = MAPPING.unpack_from(content, first + number*MAPPING.size)
                self.assertLess(previous, point)
                self.assertLessEqual(point, 0x10FFFF)
                self.assertFalse(0xD800 <= point <= 0xDFFF)
                self.assertTrue(payload <= offset < len(content))
                size = content[offset]
                self.assertTrue(0 < size <= 12)
                self.assertLessEqual(offset+1+size, len(content))
                self.assertNotEqual(content[offset+1:offset+1+size].decode("utf-8"), chr(point))
                previous = point
        previous = -1
        for number in range(context_count):
            first, last, kind = CONTEXT.unpack_from(content, context + number*CONTEXT.size)
            self.assertTrue(previous < first <= last <= 0x10FFFF)
            self.assertIn(kind, (1, 2))
            previous = last
        if unidata_version == UNICODE_VERSION:
            self.assertEqual(content, generate())

    def test_default_case_conversion_matches_python_for_contexts_and_expansions(self):
        inputs, expected = inputs_and_expected()
        self.assertEqual(execute(UNICODE_FILTER, stdin=StringIO(inputs)), expected)


if __name__ == "__main__":
    unittest.main()
