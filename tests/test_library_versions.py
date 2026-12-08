"""Version range boundaries used by the Y library mirror and project locks."""

import unittest

from src.library_versions import parse_requirement, release_precedence


class LibraryVersionTests(unittest.TestCase):
    def test_comparison_limits_can_be_combined(self):
        candidates = ("1.1.9", "1.2.0", "1.2.1", "1.9.2+local", "1.9.2-preview", "2.0.0")
        for requirement, expected in (
            (">=1.2.0, <2.0.0", ("1.2.0", "1.2.1", "1.9.2+local")),
            ("> 1.2.0, <=1.2.1", ("1.2.1",)),
            ("^1.2.0, <=1.2.0", ("1.2.0",)),
            ("~1.2.0, >=2.0.0", ()),
            ("1.9.2-preview", ("1.9.2-preview",)),
        ):
            with self.subTest(requirement=requirement):
                constraint = parse_requirement(requirement)
                self.assertEqual(tuple(filter(constraint.matches, candidates)), expected)

    def test_caret_preserves_zero_major_boundaries(self):
        self.assertTrue(parse_requirement("^0.0.3").matches("0.0.3"))
        self.assertFalse(parse_requirement("^0.0.3").matches("0.0.4"))
        self.assertTrue(parse_requirement("^0.2.0").matches("0.2.9"))
        self.assertFalse(parse_requirement("^0.2.0").matches("0.3.0"))

    def test_invalid_clauses_are_rejected(self):
        for invalid in ("", ">=1.2", "<01.2.3", ">=1.2.0,", "^1.2.0 || ~2.0.0", "<2.0.0-preview..2"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "comma-separated"):
                parse_requirement(invalid)

    def test_prerelease_uses_numeric_precedence_and_explicit_core_opt_in(self):
        versions = ("1.9.9", "2.0.0-alpha", "2.0.0-alpha.1", "2.0.0-alpha.beta",
                    "2.0.0-beta", "2.0.0-beta.2", "2.0.0-beta.11", "2.0.0-rc.1", "2.0.0")
        self.assertEqual(tuple(sorted(reversed(versions), key=release_precedence)), versions)
        self.assertEqual(release_precedence("2.0.0-beta.11"), release_precedence("2.0.0-beta.11+rebuild"))
        for requirement, expected in (
            (">=1.9.9, <2.0.0", ("1.9.9",)),
            ("<2.0.0-beta", versions[:4]),
            (">=2.0.0-beta.2, <2.0.0", versions[5:-1]),
            ("^2.0.0-beta.2", versions[5:]),
        ):
            with self.subTest(requirement=requirement):
                self.assertEqual(tuple(filter(parse_requirement(requirement).matches, versions)), expected)
        self.assertFalse(parse_requirement("^2.0.0-beta").matches("2.1.0-beta"))
        self.assertIsNone(release_precedence("2.0.0-beta.01"))
        with self.assertRaisesRegex(ValueError, "numeric prerelease identifier"):
            parse_requirement(">=2.0.0-01")
