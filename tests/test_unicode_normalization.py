"""Check the normalization data and compare complete strings with Unicode 15."""

from io import StringIO
from pathlib import Path
from unicodedata import normalize, unidata_version
import unittest
from unittest.mock import patch

from scripts.update_unicode_normalization import (
    COMBINING_CLASS, COMPOSITION, DECOMPOSITION, HEADER, POINT, UNICODE_VERSION, generate,
)
from src.vm import system
from tests.harness import seeded_random
from tests.test_usability import execute


ROOT = Path(__file__).resolve().parents[1]
FORMS = ("NFC", "NFD", "NFKC", "NFKD")
NORMALIZATION_FILTER = '''
    result::Result<int> main() {
        while(true) {
            using auto line=io::read_line()?;
            if(!line.is_some()) { return result::ok<int>(0); }
            text value=line.value()?;
            using auto nfc=unicode::normalize(value)?;
            using auto nfd=unicode::normalize(value,"NFD")?;
            using auto nfkc=unicode::normalize(value,"NFKC")?;
            using auto nfkd=unicode::normalize(value,"NFKD")?;
            println(nfc.view());
            println(nfd.view());
            println(nfkc.view());
            println(nfkd.view());
        }
    }
'''


def inputs_and_expected():
    cases = [
        "", "ascii\0 with tabs\t", "苹果🍐", "é e\u0301", "A\u030a\u0301", "Ω Å K",
        "ẛ\u0323", "\u0344", "\u0958", "\u0f73", "\u0f75", "\u0f81",
        "\u1100\u1161\u11a8 각 힣", "\u1100\u0301\u1161", "\u1112\u1175\u11c2",
        "ءٱلا﷽", "ＡＢＣ ﬀ ﬁ ﬃ ① Ⅷ ㍑", "ﻻ Ⅳ ㌖", "﨎\U0002f800\uffff\U0010ffff",
        "q\u0301\u0300\u0334\u0315\u0323", "\u0301\u0323\u0300\u0334",
        "\u09c7\u09be", "\u0b47\u0b3e", "\U00011099\U000110ba",
        "a\u0327\u030a b\u0305\u0300 c\u0334\u0327\u0301", "😀\0é\0\u0315\u0300",
    ]
    marks = ("\u0315", "\u0300", "\u0323", "\u0334", "\u0345", "\u0301")
    for length in (1, 31, 32, 33, 127, 128, 129, 257):
        sequence = "".join(marks[index % len(marks)] for index in range(length))
        cases.append(sequence + "e\u0315\u0323")
    for syllable in (0xAC00, 0xAC01, 0xAC1B, 0xAC1C, 0xBAD0, 0xD788, 0xD7A3):
        expected = chr(syllable)
        cases.append(expected + normalize("NFD", expected))
    random = seeded_random(226836)
    alphabet = "ABΩΣéK﨎ａﬃ㍑각各🍐\0ᾀ﷽" + "".join(marks)
    for _ in range(36):
        cases.append("".join(random.choices(alphabet, k=random.randrange(24))))
    inputs = "\n".join(cases) + "\n"
    expected = "".join(normalize(form, value) + "\n" for value in cases for form in FORMS)
    return inputs, expected


class UnicodeNormalizationTests(unittest.TestCase):
    def test_indexes_are_sorted_and_the_table_regenerates_exactly(self):
        blob = (ROOT / "lib" / "unicode_normalization.dat").read_bytes()
        groups = HEADER.unpack_from(blob)
        layouts = (DECOMPOSITION, DECOMPOSITION, COMBINING_CLASS, COMPOSITION)
        tables = []
        offset = HEADER.size
        for index, layout in enumerate(layouts):
            start, length = groups[index*2:index*2+2]
            self.assertEqual(start, offset)
            self.assertGreater(length, 800)
            offset += layout.size*length
            tables.append(tuple(layout.iter_unpack(blob[start:offset])))
        for rows in tables[:2]:
            keys = [point for point, _, _ in rows]
            self.assertEqual(keys, sorted(set(keys)))
            for point, position, length in rows:
                with self.subTest(point=point):
                    self.assertGreaterEqual(position, offset)
                    self.assertEqual((position - offset) % POINT.size, 0)
                    self.assertTrue(0 < length <= 18)
                    self.assertLessEqual(position + length*POINT.size, len(blob))
                    for (mapped,) in POINT.iter_unpack(blob[position:position+length*POINT.size]):
                        self.assertLessEqual(mapped, 0x10FFFF)
                        self.assertFalse(0xD800 <= mapped <= 0xDFFF)
        self.assertEqual(tables[2][0][0], 0x300)
        classes = [point for point, order in tables[2]]
        self.assertEqual(classes, sorted(set(classes)))
        self.assertTrue(all(1 <= order <= 255 for _, order in tables[2]))
        composites = [(left, right) for left, right, _ in tables[3]]
        self.assertEqual(composites, sorted(set(composites)))
        if unidata_version == UNICODE_VERSION:
            self.assertEqual(blob, generate())

    def test_all_four_forms_match_python_for_blocking_ordering_and_compatibility(self):
        inputs, expected = inputs_and_expected()
        self.assertEqual(execute(NORMALIZATION_FILTER, stdin=StringIO(inputs)), expected)

    def test_invalid_form_and_allocation_failure_leave_other_results_usable(self):
        source = '''
            result::Status main() {
                println(unicode::normalize("","").error().code);
                println(unicode::normalize("ascii","nfc").error().code);
                using auto retained=unicode::normalize("A\u030a")?;
                auto marks="\u0315\u0300"*32;
                println(unicode::normalize(marks,"NFD").is_ok());
                println(retained.view());
                using auto retried=unicode::normalize(marks,"NFD")?;
                println(len(retried.view()));
                println(retried.view());
                return result::success();
            }
        '''
        call = system.SystemServices._buffer_call
        failures = 0

        def fail_first_scratch_buffer(services, memory, arguments):
            nonlocal failures
            if arguments[0] == system._BUFFER_RESIZE and arguments[4] == 512 and failures == 0:
                failures += 1
                return -1
            return call(services, memory, arguments)

        with patch.object(system.SystemServices, "_buffer_call", fail_first_scratch_buffer):
            expected = "\u0300"*32 + "\u0315"*32
            self.assertEqual(execute(source), f"-1\n-1\nfalse\nÅ\n64\n{expected}\n")
        self.assertEqual(failures, 1)
