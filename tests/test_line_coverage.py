"""Verify source coverage through standalone and project execution."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from src.artifacts import work_directory


ROOT = Path(__file__).resolve().parents[1]
_TIMEOUT_SCALE = int(os.environ.get("Y_COVERAGE_TEST_TIMEOUT_SCALE", "1"))
if _TIMEOUT_SCALE < 1:
    raise ValueError("Y_COVERAGE_TEST_TIMEOUT_SCALE must be a positive integer")
_PROJECT_TIMEOUT = 60 * _TIMEOUT_SCALE


class LineCoverageTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(work_directory("yc source coverage "))
        self.program = self.directory / "程序.y"
        self.report = self.directory / "输出.info"

    def cli(self, *arguments):
        return subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "main.py"), *map(str, arguments)],
                              cwd=self.directory, capture_output=True, timeout=120 * _TIMEOUT_SCALE)

    def write_program(self, program, name=None):
        target = self.program if name is None else self.directory / name
        target.write_text(program, encoding="utf-8")
        return target

    def covered_lines(self):
        files = {}
        lines = None
        for record in self.report.read_text(encoding="utf-8").splitlines():
            if record.startswith("SF:"):
                self.assertIsNone(lines)
                name = Path(record[3:])
                self.assertNotIn(name, files)
                lines = files[name] = {}
                found = hit = None
            elif record.startswith("DA:"):
                line, count = map(int, record[3:].split(","))
                self.assertNotIn(line, lines)
                lines[line] = count
            elif record.startswith("LF:"):
                found = int(record[3:])
            elif record.startswith("LH:"):
                hit = int(record[3:])
            elif record == "end_of_record":
                self.assertEqual(found, len(lines))
                self.assertEqual(hit, sum(count > 0 for count in lines.values()))
                lines = None
            else:
                self.fail(f"unexpected LCOV line {record!r}")
        self.assertIsNone(lines)
        return files

    def test_hot_and_untaken_lines_match_between_source_cache_and_debug_ir(self):
        helper = self.write_program(
            "void emit(int high) {\n"
            "    if(high) {\n"
            "        out(65);\n"
            "    } else {\n"
            "        out(66);\n"
            "    }\n"
            "}\n",
            "包含.y",
        )
        self.write_program('#include "包含.y"\n'
                           'int main() {\n'
                           '    int index=0;\n'
                           '    while(index<3) {\n'
                           '        emit(1);\n'
                           '        index++;\n'
                           '    }\n'
                           '    out(10);\n'
                           '    return 0;\n'
                           '}\n')
        cache = self.directory / "cache"
        intermediate = self.directory / "recorded.ir"
        options = ("--coverage", self.report, "--cache-dir", cache)
        source = self.cli("run", "--vm", self.program, *options)
        self.assertEqual((source.returncode, source.stdout, source.stderr), (0, b"AAA\n", b""))
        first = self.report.read_bytes()
        lines = self.covered_lines()
        self.assertEqual((lines[helper][3], lines[helper][5], lines[self.program][5]), (3, 0, 3))
        self.assertNotIn(1, lines[self.program])

        cached = self.cli("run", "--vm", self.program, *options)
        self.assertEqual((cached.returncode, cached.stdout, self.report.read_bytes()), (0, b"AAA\n", first))
        self.assertEqual(len(list((cache / "ir").glob("*.bin"))), 1)
        saved = self.cli(self.program, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        raw = self.cli(intermediate, "--from-ir", "--coverage", self.report)
        self.assertEqual((raw.returncode, raw.stdout, raw.stderr, self.report.read_bytes()), (0, b"AAA\n", b"", first))

    def test_report_on_runtime_failure_contains_only_statements_reached_before_error(self):
        self.write_program(
            "int main() {\n"
            "    out(65);\n"
            '    assert false, "coverage check";\n'
            "    out(66);\n"
            "    return 0;\n"
            "}\n",
        )
        result = self.cli("run", "--vm", self.program, "--coverage", self.report)
        self.assertEqual((result.returncode, result.stdout), (1, b"A"))
        self.assertIn(b"assertion failed: coverage check", result.stderr)
        lines = self.covered_lines()[self.program]
        self.assertEqual((lines[2], lines[3], lines[4], lines[5]), (1, 1, 0, 0))

    def test_source_location_export_reuses_cached_ir_with_each_sources_own_path(self):
        code = 'int main() {\n    int local=1;\n    assert false, "位置检查";\n    return local;\n}\n'
        paths = [self.write_program(code, name) for name in ("第一.y", "第二.y")]
        cache = self.directory / "cache"
        intermediate = self.directory / "program.ir"
        options = ("--target", "ir", "--source-locations", "--cache-dir", cache, "-o", intermediate)
        first = self.cli(paths[0], *options)
        self.assertEqual((first.returncode, first.stdout), (0, b""), first.stderr)
        [entry] = (cache / "ir").glob("*.bin")
        saved_mtime = entry.stat().st_mtime_ns

        for path in paths:
            with self.subTest(path=path):
                compiled = self.cli(path, *options)
                self.assertEqual(compiled.returncode, 0, compiled.stderr)
                ir = intermediate.read_text(encoding="utf-8")
                self.assertIn("// y-symbol main ", ir)
                self.assertIn("// y-location ", ir)
                self.assertNotIn("// y-variable ", ir)
                self.assertNotIn("// y-block ", ir)
                self.assertEqual(list((cache / "ir").glob("*.bin")), [entry])
                self.assertEqual(entry.stat().st_mtime_ns, saved_mtime)
                run = self.cli(intermediate, "--from-ir", "--coverage", self.report, "--backtrace-on-error")
                self.assertEqual((run.returncode, run.stdout), (1, b""))
                self.assertIn(path.name.encode("utf-8"), run.stderr)
                self.assertIn("assertion failed: 位置检查".encode("utf-8"), run.stderr)
                self.assertEqual(self.covered_lines(), {path: {2: 1, 3: 1, 4: 0}})

    def test_completed_worker_coverage_is_added_to_the_main_report(self):
        self.write_program(
            "#include <thread.y>\n"
            "int worker(int choose) {\n"
            "    if(choose==1) {\n"
            "        return 11;\n"
            "    }\n"
            "    return 22;\n"
            "}\n"
            "int main() {\n"
            "    int first=thread_start(&worker,1);\n"
            "    int second=thread_start(&worker,1);\n"
            "    int third=thread_start(&worker,0);\n"
            "    int answer[1];\n"
            "    thread_join(first,answer);\n"
            "    thread_join(second,answer);\n"
            "    thread_join(third,answer);\n"
            "    return 0;\n"
            "}\n",
        )
        result = self.cli("run", "--vm", self.program, "--coverage", self.report)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
        lines = self.covered_lines()[self.program]
        self.assertEqual((lines[4], lines[6]), (2, 1))

    def test_report_refuses_output_collisions_and_ir_without_source_locations(self):
        header = self.write_program("#define LETTER 65\n", "constants.y")
        self.write_program('#include "constants.y"\nout(LETTER);\n')
        for output in (self.program, header):
            with self.subTest(output=output):
                before = output.read_bytes()
                result = self.cli("run", "--vm", self.program, "--coverage", output)
                self.assertEqual((result.returncode, result.stdout, output.read_bytes()), (1, b"", before))
                self.assertIn(b"would overwrite the input", result.stderr)
        result = self.cli("run", "--vm", self.program, "--profile-source", self.report, "--coverage", self.report)
        self.assertEqual((result.returncode, self.report.exists()), (1, False))
        self.assertIn(b"would overwrite the input", result.stderr)

        raw = self.write_program("OUT 65\n", "no-locations.ir")
        result = self.cli(raw, "--from-ir", "--coverage", self.report)
        self.assertEqual((result.returncode, result.stdout, self.report.exists()), (1, b"", False))
        self.assertIn(b"export IR with --debug-symbols", result.stderr)
        for options in (("--check",), ("--target", "native"), ("--debug",)):
            result = self.cli(self.program, *options, "--coverage", self.report)
            self.assertEqual((result.returncode, self.report.exists()), (2, False))

    def test_compiler_and_profile_outputs_cannot_replace_an_included_file(self):
        header = self.write_program("#define VALUE 65\n", "source_macro.y")
        self.write_program('#include "source_macro.y"\nint main() { out(VALUE); return 0; }\n')
        original = header.read_bytes()
        native = self.directory / "native.exe"
        debug_ir = self.directory / "program.ir"
        compiled = self.cli(self.program, "--target", "ir", "--debug-symbols", "-o", debug_ir)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        for arguments in (
            *((self.program, "--target", target, "-o") for target in ("ir", "vm", "c", "cpp-adapter", "native")),
            ("run", "--vm", self.program, "--profile-source"),
            ("--from-ir", debug_ir, "--profile-source"),
            (self.program, "--target", "native", "--native-debug", "-o", native, "--native-debug-metadata"),
        ):
            with self.subTest(arguments=arguments):
                result = self.cli(*arguments, header)
                self.assertEqual((result.returncode, result.stdout, header.read_bytes()), (1, b"", original))
                self.assertIn(b"output path would overwrite the input", result.stderr)
        self.assertFalse(native.exists())

        legacy_ir = self.directory / "legacy debug.ir"
        lines = debug_ir.read_text(encoding="utf-8").splitlines()
        legacy_ir.write_text("\n".join(line for line in lines if not line.startswith("// y-source-file ")) + "\n",
                             encoding="utf-8")
        original_program = self.program.read_bytes()
        refused = self.cli("--from-ir", legacy_ir, "--profile-source", self.program)
        self.assertEqual((refused.returncode, refused.stdout, self.program.read_bytes()), (1, b"", original_program))
        self.assertIn(b"output path would overwrite the input", refused.stderr)

        profile = self.directory / "source-profile.json"
        output_ir = self.directory / "output.ir"
        generated = self.cli("run", "--vm", self.program, "-o", output_ir, "--profile-source", profile,
                             "--coverage", self.report)
        self.assertEqual((generated.returncode, generated.stdout, generated.stderr), (0, b"A", b""))
        self.assertTrue(all(path.is_file() for path in (output_ir, profile, self.report)))

    def test_project_merges_parallel_tests_including_failures_and_an_empty_program(self):
        header = self.write_program("#define LETTER_A 65\n", "only_header.y")
        self.write_program(
            '#include "only_header.y"\n'
            'int main() {\n'
            '    int code=in();\n'
            '    if(code==LETTER_A) {\n'
            '        out(65);\n'
            '    } elif(code==66) {\n'
            '        out(66);\n'
            '    } else {\n'
            '        assert false, "bad test input";\n'
            '    }\n'
            '    out(10);\n'
            '    return 0;\n'
            '}\n',
        )
        self.write_program("// an intentionally empty program\n", "empty.y")
        manifest = self.write_program(
            '[project]\nname="coverage-check"\nsource="程序.y"\n'
            f'[tests.first]\nsource="程序.y"\nstdin="A"\nstdout="A\\n"\ntimeout={_PROJECT_TIMEOUT}\n'
            f'[tests.second]\nsource="程序.y"\nstdin="B"\nstdout="B\\n"\ntimeout={_PROJECT_TIMEOUT}\n'
            f'[tests.third]\nsource="程序.y"\nstdin="A"\nstdout="A\\n"\ntimeout={_PROJECT_TIMEOUT}\n'
            f'[tests.failure]\nsource="程序.y"\nstdin="K"\nstatus=0\ntimeout={_PROJECT_TIMEOUT}\n'
            f'[tests.empty]\nsource="empty.y"\ntimeout={_PROJECT_TIMEOUT}\n',
            "yproject.toml",
        )
        junit = self.directory / "result.xml"
        options = ("--project", manifest, "--coverage", self.report)
        completed = self.cli("test", *options, "--jobs", "3", "--json", "--junit", junit)
        self.assertEqual((completed.returncode, completed.stderr), (1, b""))
        passed = {entry["name"]: entry["passed"] for entry in json.loads(completed.stdout)}
        self.assertEqual(passed, {"first": True, "second": True, "third": True, "failure": False, "empty": True})
        self.assertIn('failures="1"', junit.read_text(encoding="utf-8"))
        lines = self.covered_lines()[self.program]
        self.assertEqual((lines[5], lines[7], lines[9], lines[11], lines[12]), (2, 1, 1, 3, 3))

        serial = self.cli("test", *options, "--jobs", "1", "first", "second")
        self.assertEqual((serial.returncode, serial.stdout, serial.stderr), (0, b"PASS first\nPASS second\n", b""))
        lines = self.covered_lines()[self.program]
        self.assertEqual((lines[5], lines[7], lines[9]), (1, 1, 0))
        empty_report = self.cli("test", *options, "empty")
        self.assertEqual((empty_report.returncode, self.report.read_bytes()), (0, b""))

        for output in (manifest, self.program, header):
            with self.subTest(output=output):
                before = output.read_bytes()
                rejected = self.cli("test", "first", "--coverage", output)
                self.assertEqual((rejected.returncode, output.read_bytes()), (1, before))
                self.assertIn(b"would overwrite", rejected.stderr)
        same_path = self.cli("test", "first", "--junit", self.report, "--coverage", self.report)
        self.assertEqual(same_path.returncode, 1)
        self.assertIn(b"need different output paths", same_path.stderr)
        no_vm = self.cli("test", "first", "--target", "native", "--coverage", self.report)
        self.assertEqual(no_vm.returncode, 1)
        self.assertIn(b"requires at least one VM test", no_vm.stderr)

    def test_project_junit_cannot_replace_a_macro_only_include(self):
        header = self.write_program("#define LETTER_A 65\n", "source_arguments.y")
        self.write_program('#include "source_arguments.y"\nint main() { out(LETTER_A); return 0; }\n')
        self.write_program(f'[tests.first]\nsource="程序.y"\nstdout="A"\ntimeout={_PROJECT_TIMEOUT}\n',
                           "yproject.toml")
        original = header.read_bytes()
        refused = self.cli("test", "first", "--junit", header, "--coverage", self.report)
        self.assertEqual((refused.returncode, header.read_bytes()), (1, original))
        self.assertIn(b"JUnit report would overwrite an included source", refused.stderr)
        self.assertFalse(self.report.exists())

    def test_project_reports_protect_includes_even_when_the_source_does_not_compile(self):
        header = self.write_program("#define VALUE 3\n", "only_macros.y")
        self.write_program('#include "only_macros.y"\nint main() { return VALUE + ; }\n')
        self.write_program(f'[tests.broken]\nsource="程序.y"\ntimeout={_PROJECT_TIMEOUT}\n', "yproject.toml")
        original = header.read_bytes()
        for target, report, label in (("vm", "--coverage", b"coverage"), ("vm", "--junit", b"JUnit"),
                                      ("native", "--junit", b"JUnit")):
            with self.subTest(target=target, report=report):
                refused = self.cli("test", "--target", target, report, header)
                self.assertEqual((refused.returncode, header.read_bytes()), (1, original))
                self.assertIn(label + b" report would overwrite an included source", refused.stderr)

    def test_standalone_and_project_reports_protect_hard_and_symbolic_source_links(self):
        header = self.write_program("#define VALUE 65\n", "linked_macros.y")
        self.write_program('#include "linked_macros.y"\nout(VALUE);\n')
        self.write_program(f'[tests.run]\nsource="程序.y"\nstdout="A"\ntimeout={_PROJECT_TIMEOUT}\n', "yproject.toml")
        original = header.read_bytes()
        for link_type, make_link in (("hard", Path.hardlink_to), ("symbolic", Path.symlink_to)):
            with self.subTest(link_type=link_type):
                alias = self.directory / f"{link_type}.report"
                try:
                    make_link(alias, header)
                except OSError as error:
                    self.skipTest(f"cannot create a {link_type} link: {error}")
                for arguments in (("run", "--vm", self.program, "--coverage"), ("test", "--coverage"),
                                  ("test", "--junit")):
                    refused = self.cli(*arguments, alias)
                    self.assertEqual((refused.returncode, header.read_bytes(), alias.read_bytes()),
                                     (1, original, original))
                    self.assertIn(b"would overwrite", refused.stderr)
