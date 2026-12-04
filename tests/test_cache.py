"""Exercise the runtime cache independently of the installed C toolchain."""

from concurrent.futures import ThreadPoolExecutor
from errno import ENOSYS
import os
from pathlib import Path
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from src.cli import compile_source
from src.Construct_tree import Compiler
from src.native import LINUX, WINDOWS, NativeError, build, cached_runtime, runtime_cache_key
from src.preprocesser import SourceError


class FrontendCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="yc source cache ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"
        self.source = self.root / "主 文件.y"
        self.header = self.root / "nested.y"
        self.source.write_text('#include "nested.y"\n', encoding="utf-8")
        self.header.write_text("out(65);\n", encoding="utf-8")

    def test_hits_use_preprocessed_content_and_recover_from_corruption(self):
        self.assertEqual(compile_source(self.source, cache_dir=self.cache), "OUT 65\n")
        entry, = (self.cache / "ir").glob("*.bin")
        parsed = []
        with patch("src.cli.Compiler.Complie_file", side_effect=AssertionError("expected a cache hit")):
            self.assertEqual(compile_source(self.source, cache_dir=self.cache, parsed=parsed), "OUT 65\n")
        self.assertEqual(parsed, [("OUT", (65,))])

        entry.write_bytes(b"damaged cache")
        self.assertEqual(compile_source(self.source, cache_dir=self.cache), "OUT 65\n")
        self.assertNotEqual(entry.read_bytes(), b"damaged cache")

        timestamp = self.header.stat()
        self.header.write_text("out(66);\n", encoding="utf-8")
        os.utime(self.header, ns=(timestamp.st_atime_ns, timestamp.st_mtime_ns))
        self.assertEqual(compile_source(self.source, cache_dir=self.cache), "OUT 66\n")
        self.assertEqual(len(list((self.cache / "ir").glob("*.bin"))), 2)
        self.header.unlink()
        with self.assertRaises(SourceError):
            compile_source(self.source, cache_dir=self.cache, strict_includes=True)

    def test_frontend_fingerprint_tracks_frontend_source_but_not_vm_only_edits(self):
        from src.cli import ROOT, _frontend_fingerprint

        copied = self.root / "compiler"
        source = copied / "src"
        source.mkdir(parents=True)
        for original in (ROOT / "src").iterdir():
            if original.suffix == ".py" or original.name == "Config.txt":
                (source / original.name).write_bytes(original.read_bytes())
        self.addCleanup(_frontend_fingerprint.cache_clear)
        with patch("src.cli.ROOT", copied):
            _frontend_fingerprint.cache_clear()
            original = _frontend_fingerprint()
            with (source / "runner.py").open("a", encoding="utf-8") as vm:
                vm.write("\n# Independent VM instrumentation.\n")
            _frontend_fingerprint.cache_clear()
            self.assertEqual(_frontend_fingerprint(), original)
            with (source / "Config.txt").open("a", encoding="utf-8") as grammar:
                grammar.write("\n")
            _frontend_fingerprint.cache_clear()
            self.assertNotEqual(_frontend_fingerprint(), original)

    def test_concurrent_cache_entries_are_atomic_and_debug_locations_use_current_source(self):
        compile_file = Compiler.Complie_file
        calls = []

        def observe(compiler, text):
            calls.append(text)
            return compile_file(compiler, text)

        with patch.object(Compiler, "Complie_file", observe), ThreadPoolExecutor(max_workers=4) as pool:
            pending = [pool.submit(compile_source, self.source, cache_dir=self.cache) for _ in range(8)]
            self.assertEqual([p.result() for p in pending], ["OUT 65\n"] * 8)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(list((self.cache / "ir").glob("*.bin"))), 1)
        other = self.root / "其它 文件.y"
        other.write_text("\n\nout(65);\n", encoding="utf-8")
        locations = {}
        self.assertEqual(compile_source(other, cache_dir=self.cache, locations=locations), "OUT 65\n")
        self.assertEqual(locations, {0: (str(other), 3)})


class RuntimeCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="yc cache tests ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"
        self.compiler = self.root / "cc"
        self.compiler.touch()
        self.command = [str(self.compiler), "-O2"]
        self.source = b"int runtime(void) { return 0; }"
        self.compilations = []

    def fake_compiler(self, args):
        if "-E" in args:
            return self.source
        self.assertIn("-c", args)
        self.compilations.append(args)
        Path(args[-1]).write_bytes(b"native-object:" + self.source)

    def build_runtime(self, name, command=None, target=LINUX):
        staging = self.root / name
        staging.mkdir()
        return cached_runtime(command or self.command, target, "runtime.c", staging, self.cache)

    def test_reuses_objects_and_rebuilds_corrupt_entries(self):
        with patch("src.native.run_compiler", self.fake_compiler):
            created = self.build_runtime("first").read_bytes()
            self.assertEqual(self.build_runtime("second").read_bytes(), created)
            self.assertEqual(len(self.compilations), 1)
            entry, = self.cache.glob("*.bin")
            entry.write_bytes(entry.read_bytes()[:34])
            self.assertEqual(self.build_runtime("third").read_bytes(), created)
            self.assertEqual(len(self.compilations), 2)
            self.assertEqual(self.build_runtime("fourth").read_bytes(), created)
            self.assertEqual(len(self.compilations), 2)

    def test_cache_key_tracks_toolchain_environment_and_compiler_input(self):
        baseline = runtime_cache_key(self.command, LINUX, self.source)
        for command, target, source in (
            ([str(self.compiler), "-O0"], LINUX, self.source),
            (self.command, WINDOWS, self.source),
            (self.command, LINUX, self.source + b"\n"),
        ):
            self.assertNotEqual(runtime_cache_key(command, target, source), baseline)
        with patch.dict(os.environ, {"Y_TEST_COMPILER_ENVIRONMENT": "changed"}):
            self.assertNotEqual(runtime_cache_key(self.command, LINUX, self.source), baseline)
        self.compiler.write_bytes(b"changed compiler")
        self.assertNotEqual(runtime_cache_key(self.command, LINUX, self.source), baseline)

    def test_cache_key_invalidates_same_size_and_mtime_toolchain_replacement(self):
        self.compiler.write_bytes(b"version A")
        previous = self.compiler.stat()
        before = runtime_cache_key(self.command, LINUX, self.source)
        replacement = self.root / "replacement"
        replacement.write_bytes(b"version B")
        os.utime(replacement, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        os.replace(replacement, self.compiler)
        self.assertEqual(self.compiler.stat().st_size, previous.st_size)
        self.assertEqual(self.compiler.stat().st_mtime_ns, previous.st_mtime_ns)
        self.assertNotEqual(runtime_cache_key(self.command, LINUX, self.source), before)

    def test_concurrent_misses_compile_and_publish_one_complete_object(self):
        both_preprocessed = Barrier(2)

        def preprocess_at_same_time(args):
            if "-E" in args:
                both_preprocessed.wait(timeout=10)
            return self.fake_compiler(args)

        with patch("src.native.run_compiler", preprocess_at_same_time), ThreadPoolExecutor() as pool:
            pending = [pool.submit(self.build_runtime, f"build-{i}") for i in range(2)]
            self.assertEqual([p.result().read_bytes() for p in pending],
                             [b"native-object:" + self.source] * 2)
            self.assertEqual(len(list(self.cache.glob("*.bin"))), 1)
            self.assertEqual(len(self.compilations), 1)

    def test_compile_failure_releases_the_cache_key(self):
        def fail_to_compile(args):
            if "-c" in args:
                raise NativeError("scripted toolchain failure")
            return self.fake_compiler(args)

        with patch("src.native.run_compiler", fail_to_compile):
            with self.assertRaisesRegex(NativeError, "scripted toolchain failure"):
                self.build_runtime("failed")
        with patch("src.native.run_compiler", self.fake_compiler):
            self.assertEqual(self.build_runtime("retried").read_bytes(), b"native-object:" + self.source)
        self.assertEqual(len(self.compilations), 1)

    def test_cache_builds_when_platform_lock_is_unavailable(self):
        error = OSError(ENOSYS, "no advisory lock support")
        with (patch("src.native._lock_file", side_effect=error),
              patch("src.native.run_compiler", self.fake_compiler)):
            first = self.build_runtime("first").read_bytes()
            second = self.build_runtime("second").read_bytes()
        self.assertEqual(first, b"native-object:" + self.source)
        self.assertEqual(second, first)
        self.assertEqual(len(self.compilations), 1)

    def test_identical_programs_reuse_objects_across_output_paths(self):
        compiled = []

        def tool(args):
            if "-E" in args:
                unit = Path(args[-1])
                if unit.name == "program.c":
                    self.assertIn("-P", args)
                    return unit.read_bytes()
                self.assertNotIn("-P", args)
                return b"runtime"
            if "-c" in args:
                prepared = Path(args[args.index("-c") + 1])
                compiled.append(prepared.stem)
                Path(args[-1]).write_bytes(prepared.read_bytes())
                return
            inputs = [Path(arg) for arg in args if arg.endswith(".o")]
            self.assertEqual(len(inputs), 2)
            Path(args[-1]).write_bytes(inputs[0].read_bytes())

        with (patch("src.native.run_compiler", side_effect=tool),
              patch("src.native.compiler_command", side_effect=lambda *_: [str(self.compiler)]),
              patch("src.native.shutil.which", return_value=str(self.compiler)),
              patch("src.native.check_executable")):
            a = build("OUT 65\n", LINUX, self.root / "one/first", cache_dir=self.cache)
            b = build("OUT 65\n", LINUX, self.root / "two/second", cache_dir=self.cache)
            c = build("OUT 66\n", LINUX, self.root / "three/third", cache_dir=self.cache)
            self.assertEqual(compiled, ["native_runtime", "program", "program"])
            self.assertEqual(a.read_bytes(), b.read_bytes())
            self.assertNotEqual(a.read_bytes(), c.read_bytes())
            build("OUT 66\n", LINUX, self.root / "fourth", opt_level="0", cache_dir=self.cache)
            self.assertEqual(compiled[-2:], ["native_runtime", "program"])
            self.assertEqual(len(compiled), 5)

    def test_debug_program_cache_preserves_line_metadata_and_compilation_directory(self):
        compiled = []

        def tool(args, *, stdin=None):
            if "-E" in args:
                if args[-1] == "-":
                    self.assertIn("-g", args)
                    self.assertNotIn("-P", args)
                    self.assertIn(b"#line 7 ", stdin)
                    return stdin
                return b"runtime"
            if "-c" in args:
                prepared = Path(args[args.index("-c") + 1])
                compiled.append(prepared.stem)
                Path(args[-1]).write_bytes(prepared.read_bytes())
                return
            program = next(Path(arg) for arg in args if arg.endswith("program.o"))
            Path(args[-1]).write_bytes(program.read_bytes())

        with (patch("src.native.run_compiler", side_effect=tool),
              patch("src.native.compiler_command", side_effect=lambda *_: [str(self.compiler)]),
              patch("src.native.shutil.which", return_value=str(self.compiler)),
              patch("src.native.check_executable")):
            outputs = []
            for index, name in enumerate(("one.y", "one.y", "two.y")):
                outputs.append(build("OUT 65\n", LINUX, self.root / str(index) / "output",
                                     cache_dir=self.cache, native_debug=True, locations={0: (name, 7)}))
            self.assertEqual(compiled, ["native_runtime", "program", "program"])
            self.assertEqual(outputs[0].read_bytes(), outputs[1].read_bytes())
            self.assertIn(b'"two.y"', outputs[2].read_bytes())
            with patch("src.native.os.getcwd", return_value=str(self.root / "different-cwd")):
                build("OUT 65\n", LINUX, self.root / "other", cache_dir=self.cache,
                      native_debug=True, locations={0: ("two.y", 7)})
            self.assertEqual(compiled[-2:], ["native_runtime", "program"])

    def test_unavailable_cache_does_not_block_compilation(self):
        self.cache.write_bytes(b"unavailable as directory")
        with patch("src.native.run_compiler", self.fake_compiler):
            self.assertEqual(self.build_runtime("first").read_bytes(), b"native-object:" + self.source)

    def test_multiple_runtime_units_have_independent_staging_files(self):
        staging = self.root / "staging"
        staging.mkdir()

        def compile_unit(args):
            if "-E" in args:
                return args[-1].encode()
            source = Path(args[args.index("-c") + 1])
            Path(args[-1]).write_bytes(source.read_bytes())

        with patch("src.native.run_compiler", side_effect=compile_unit):
            units = [cached_runtime(self.command, WINDOWS, name, staging, self.cache)
                     for name in ("native_runtime.c", "native_system.c", "native_network.c")]
        self.assertEqual(len(set(units)), 3)
        self.assertEqual([unit.read_bytes() for unit in units],
                         [b"native_runtime.c", b"native_system.c", b"native_network.c"])
        self.assertEqual(len(list(self.cache.glob("*.bin"))), 3)
