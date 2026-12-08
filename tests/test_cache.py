"""Exercise the runtime cache independently of the installed C toolchain."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from errno import ENOSYS
from io import StringIO
import json
import os
from pathlib import Path, PurePosixPath
import shutil
from types import SimpleNamespace
from threading import Barrier
import unittest
from unittest.mock import patch
from warnings import catch_warnings, simplefilter

from src.artifacts import portable_path, work_directory
from src.cli import FRONTEND_GRAMMAR, compile_source, main as cli_main
from src.ir import read_native_headers
from src.frontend.parser import Compiler
from src.msvc import discover_msvc
from src.native import (
    LINUX, WINDOWS, NativeError, _publish_runtime_libraries, _runtime_libraries, build, cached_runtime, link_msvc,
    read_cached_object, runtime_cache_key, save_cached_object,
)
from src.frontend.preprocessor import SourceError
from src.vm.runner import Runner


class ArtifactWorkspaceTests(unittest.TestCase):
    def test_portable_names_still_work_without_deprecated_pathlib_methods(self):
        from src.project_environment import _name

        with catch_warnings():
            simplefilter("error", DeprecationWarning)
            self.assertEqual(portable_path("资料/reports/COM0.txt"), PurePosixPath("资料/reports/COM0.txt"))
            for path in ("nested/AUX/report.y", "NUL .log", "nested/lpt².txt", "name. ", "nested/file:stream"):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "invalid artifact path"):
                    portable_path(path)
            self.assertEqual(_name("env_311"), "env_311")
            with self.assertRaisesRegex(ValueError, "environment names"):
                _name("COM1")
            with work_directory("yc runtime name ") as workspace:
                runtime = workspace / "codec.DLL"
                runtime.write_bytes(b"library fixture")
                self.assertEqual(_runtime_libraries([runtime], WINDOWS), ((Path(runtime.name), runtime),))

    def test_cleanup_retries_a_windows_file_lock(self):
        for code in (5, 32, 33):
            with self.subTest(code=code):
                locked = PermissionError("temporarily locked")
                locked.winerror = code
                paths = []

                def cleanup(path, **options):
                    paths.append(path)
                    if len(paths) == 1:
                        raise locked
                    return shutil.rmtree(path, **options)

                with patch("src.artifacts.rmtree", side_effect=cleanup), patch("src.artifacts.time.sleep") as pause:
                    with work_directory("yc cleanup ") as workspace:
                        (workspace / "artifact").write_bytes(b"test")
                self.assertEqual(paths, [workspace, workspace])
                self.assertFalse(workspace.exists())
                pause.assert_called_once()

    def test_cleanup_reports_a_persistent_windows_access_denial(self):
        parent = self.enterContext(work_directory("yc cleanup parent "))
        denied = PermissionError("persistently denied")
        denied.winerror = 5
        with patch("src.artifacts.rmtree", side_effect=denied) as remove, patch("src.artifacts.time.sleep"):
            with self.assertRaisesRegex(PermissionError, "persistently denied"):
                with work_directory("child ", parent=parent) as workspace:
                    (workspace / "artifact").write_bytes(b"test")
        self.assertEqual(remove.call_count, 6)
        self.assertEqual((workspace / "artifact").read_bytes(), b"test")


class FrontendCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(work_directory("yc source cache "))
        self.cache = self.root / "cache"
        self.source = self.root / "主 文件.y"
        self.header = self.root / "nested.y"
        self.source.write_text('#include "nested.y"\n', encoding="utf-8")
        self.header.write_text("out(65);\n", encoding="utf-8")

    def test_compact_source_cache_is_separate_and_restores_rebased_symbols(self):
        self.source.write_text(
            "int never_called(){return 55;}\nint main(){println(42);return 0;}\n", encoding="utf-8"
        )
        expanded_symbols = {}
        full = compile_source(self.source, cache_dir=self.cache, symbols=expanded_symbols)
        locations = {}
        compact = compile_source(self.source, cache_dir=self.cache, compact_ir=True, locations=locations)
        self.assertLess(len(compact), len(full) // 4)
        self.assertIn("never_called", expanded_symbols)
        self.assertEqual(len(list((self.cache / "ir").glob("*.bin"))), 2)
        with patch.object(Compiler, "compile_statements", side_effect=AssertionError("expected a compact cache hit")):
            compact_symbols = {}
            cached_locations = {}
            self.assertEqual(
                compile_source(self.source, cache_dir=self.cache, compact_ir=True, symbols=compact_symbols,
                               locations=cached_locations),
                compact,
            )
        self.assertIn("main", compact_symbols)
        self.assertNotIn("never_called", compact_symbols)
        self.assertEqual(locations, cached_locations)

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

    def test_cli_run_check_and_ir_output_share_the_cache_with_symbols(self):
        self.header.write_text("int current(){return 12;}\n", encoding="utf-8")
        self.source.write_text('#include "nested.y"\nint main(){outnum(current());return 0;}\n', encoding="utf-8")
        artifact = self.root / "缓存结果.ir"
        options = [str(self.source), "--cache-dir", str(self.cache)]
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(cli_main(["run", "--vm", *options]), 0)
        self.assertEqual(stdout.getvalue(), "12")
        entry, = (self.cache / "ir").glob("*.bin")
        original = entry.read_bytes()
        symbols = {}
        with patch.object(Compiler, "Complie_file", side_effect=AssertionError("expected a cache hit")):
            with redirect_stdout(StringIO()) as stdout:
                self.assertEqual(cli_main(["run", "--vm", *options]), 0)
            self.assertEqual(stdout.getvalue(), "12")
            self.assertEqual(cli_main(["--check", *options]), 0)
            with redirect_stderr(StringIO()):
                self.assertEqual(cli_main(["--target", "ir", *options, "-o", str(artifact)]), 0)
            self.assertEqual(compile_source(self.source, symbols=symbols, cache_dir=self.cache),
                             artifact.read_text(encoding="utf-8"))
        self.assertIn("current", symbols)
        self.assertIn("main", symbols)
        self.assertEqual(entry.read_bytes(), original)
        self.assertEqual(len(list((self.cache / "ir").glob("*.bin"))), 1)

    def test_vm_cache_keeps_backtrace_names_and_rejects_invalid_symbol_ranges(self):
        self.header.write_text("int divide(int by){return 3/by;}\n", encoding="utf-8")
        self.source.write_text('#include "nested.y"\nint main(){return divide(0);}\n', encoding="utf-8")
        original = {}
        compile_source(self.source, cache_dir=self.cache, symbols=original)
        entry, = (self.cache / "ir").glob("*.bin")
        options = [str(self.source), "--cache-dir", str(self.cache), "--backtrace-on-error"]
        with (patch.object(Compiler, "Complie_file", side_effect=AssertionError("expected a cached stack trace")),
              redirect_stderr(StringIO()) as stderr):
            self.assertEqual(cli_main(options), 1)
        self.assertIn("division by zero", stderr.getvalue())
        self.assertIn("divide", stderr.getvalue())
        self.assertIn(f"{self.header}:1", stderr.getvalue())

        metadata, separator, ir = read_cached_object(entry).decode("utf-8").partition("\n")
        offsets, spans = json.loads(metadata)
        spans.append(["outside", 0, 10**9])
        save_cached_object(entry, (json.dumps((offsets, spans)) + separator + ir).encode("utf-8"))
        recovered = {}
        self.assertEqual(compile_source(self.source, cache_dir=self.cache, symbols=recovered), ir)
        self.assertEqual(recovered, original)

    def test_frontend_fingerprint_tracks_frontend_source_but_not_vm_only_edits(self):
        from src.cli import ROOT, _frontend_fingerprint

        copied = self.root / "compiler"
        source = copied / "src"
        shutil.copytree(ROOT / "src", source, ignore=shutil.ignore_patterns("__pycache__"))
        self.addCleanup(_frontend_fingerprint.cache_clear)
        with patch("src.cli.ROOT", copied):
            _frontend_fingerprint.cache_clear()
            original = _frontend_fingerprint()
            with (source / "vm" / "runner.py").open("a", encoding="utf-8") as vm:
                vm.write("\n# Independent VM instrumentation.\n")
            _frontend_fingerprint.cache_clear()
            self.assertEqual(_frontend_fingerprint(), original)
            with (copied / FRONTEND_GRAMMAR).open("a", encoding="utf-8") as grammar:
                grammar.write("\n")
            _frontend_fingerprint.cache_clear()
            self.assertNotEqual(_frontend_fingerprint(), original)

    def test_native_header_changes_refresh_cached_ir_metadata(self):
        self.source.write_text('#include c <math.h>\nout(65);\n', encoding="utf-8")
        first = compile_source(self.source, cache_dir=self.cache)
        self.source.write_text('#include cpp <cmath>\nout(65);\n', encoding="utf-8")
        second = compile_source(self.source, cache_dir=self.cache)
        self.assertEqual(read_native_headers(first), {"c": ["<math.h>"], "cpp": []})
        self.assertEqual(read_native_headers(second), {"c": [], "cpp": ["<cmath>"]})
        self.assertEqual(len(list((self.cache / "ir").glob("*.bin"))), 2)

    def test_module_cache_uses_current_source_positions_on_a_relocated_hit(self):
        manifest = '[modules]\nvalues="nested.y"\n'
        app = "import values as local;\noutnum(local::amount());\n"
        library = "export int amount(){return 13;}\n"
        (self.root / "yproject.toml").write_text(manifest, encoding="utf-8")
        self.source.write_text(app, encoding="utf-8")
        self.header.write_text(library, encoding="utf-8")
        expected = compile_source(self.source, cache_dir=self.cache)

        relocated = self.root / "relocated"
        relocated.mkdir()
        (relocated / "yproject.toml").write_text(manifest, encoding="utf-8")
        source = relocated / self.source.name
        source.write_text("\n" + app, encoding="utf-8")
        module = relocated / self.header.name
        module.write_text("\n\n" + library, encoding="utf-8")
        locations = {}
        with patch.object(Compiler, "compile_statements", side_effect=AssertionError("expected module cache hit")):
            self.assertEqual(compile_source(source, cache_dir=self.cache, locations=locations), expected)
        self.assertIn((str(module), 3), locations.values())
        self.assertIn((str(source), 3), locations.values())

        module.write_text("export int amount(){return 14;}\n", encoding="utf-8")
        self.assertNotEqual(compile_source(source, cache_dir=self.cache), expected)

    def test_cached_module_syntax_resolves_names_again_for_each_import_graph(self):
        from src.frontend.modules import _ModuleSyntaxCache

        (self.root / "yproject.toml").write_text(
            '[modules]\nshared="nested.y"\nvolume="volume.y"\nextra="extra.y"\n', encoding="utf-8",
        )
        shared = 'import volume as provider;\nexport int amount(){return provider::value();}\n'
        self.header.write_text(shared, encoding="utf-8")
        (self.root / "extra.y").write_text("export int marker=0;\n", encoding="utf-8")
        volume = self.root / "volume.y"
        source = 'import shared as api;\noutnum(api::amount());out("|provider::value");\n'
        cache = _ModuleSyntaxCache()
        with patch("src.frontend.modules._MODULE_SYNTAX", cache):
            volume.write_text("export int value(){return 13;}\n", encoding="utf-8")
            first = compile_source(self.source, source_text=source)
            volume.write_text("export int value(){return 29;}\n", encoding="utf-8")
            second = compile_source(self.source, source_text="import extra;\n" + source)

        for ir, expected in ((first, "13|provider::value"), (second, "29|provider::value")):
            with redirect_stdout(StringIO()) as stdout:
                Runner(verbose=False).Run_from_code(ir)
            self.assertEqual(stdout.getvalue(), expected)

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
        with patch("src.cli.Compiler.Complie_file", side_effect=AssertionError("expected a mapped cache hit")):
            self.assertEqual(compile_source(other, cache_dir=self.cache, locations=locations), "OUT 65\n")
        self.assertEqual(locations, {0: (str(other), 3)})

    def test_implicit_main_cache_tracks_ownership_without_tying_hits_to_formatting(self):
        program = "int main(){outnum(7);return 0;}"
        self.source.write_text(program, encoding="utf-8")
        self.header.write_text(program, encoding="utf-8")
        expected = compile_source(self.source, cache_dir=self.cache)
        reformatted = self.root / "reformatted.y"
        reformatted.write_text("\n// same entry\nint main() { outnum(7); return 0; }\n", encoding="utf-8")
        with patch.object(Compiler, "Complie_file", side_effect=AssertionError("expected entry cache hit")):
            self.assertEqual(compile_source(reformatted, cache_dir=self.cache), expected)

        included = self.root / "included.y"
        included.write_text('#include "nested.y"\n', encoding="utf-8")
        library_only = compile_source(included, cache_dir=self.cache)
        self.assertNotEqual(library_only, expected)
        for ir, output in ((expected, "7"), (library_only, "")):
            with redirect_stdout(StringIO()) as stdout:
                Runner(verbose=False).Run_from_code(ir)
            self.assertEqual(stdout.getvalue(), output)


class MsvcEnvironmentCacheTests(unittest.TestCase):
    def test_discovers_an_initialized_x64_developer_environment_without_vcvars(self):
        with work_directory("yc developer shell ") as directory:
            compiler = directory / "bin" / "Hostx64" / "x64" / "cl.exe"
            compiler.parent.mkdir(parents=True)
            compiler.touch()
            config = {"VSCMD_ARG_TGT_ARCH": "x64", "VCTOOLSINSTALLDIR": str(directory),
                      "INCLUDE": "existing-include", "LIB": "existing-library"}
            with (patch("src.msvc.sys.platform", "win32"), patch("src.msvc.subprocess.run") as run,
                  patch.dict(os.environ, config, clear=True)):
                path, environment = discover_msvc()
                self.assertEqual(path, str(compiler))
                self.assertEqual(environment["LIB"], "existing-library")
                run.assert_not_called()
                with patch.dict(os.environ, {"VSCMD_ARG_TGT_ARCH": "x86"}):
                    self.assertIsNone(discover_msvc())

    def test_falls_back_to_the_installed_x64_tools_when_vcvars_cannot_start(self):
        with work_directory("yc installed sdk ") as directory:
            install = directory / "Build Tools"
            setup = install / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            locator = directory / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
            sdk = directory / "Windows Kits" / "10"
            tools = install / "VC" / "Tools" / "MSVC" / "14.9"
            for path in (tools / "include", tools / "lib" / "x64", setup.parent, locator.parent):
                path.mkdir(parents=True)
            binaries = tools / "bin" / "Hostx64" / "x64"
            binaries.mkdir(parents=True)
            for file in (setup, locator, binaries / "cl.exe", binaries / "link.exe"):
                file.touch()
            (tools / "include" / "vcruntime.h").touch()
            (tools / "lib" / "x64" / "libcmt.lib").touch()
            setup.with_name("Microsoft.VCToolsVersion.default.txt").write_text("14.9\n", encoding="utf-8")
            for version in ("10.0.9.0", "10.0.10.0", "10.0.100.0"):
                for component in ("ucrt", "um", "shared"):
                    (sdk / "Include" / version / component).mkdir(parents=True)
                (sdk / "Include" / version / "ucrt" / "corecrt.h").touch()
                (sdk / "Include" / version / "um" / "Windows.h").touch()
                if version != "10.0.100.0":
                    for component in ("ucrt", "um"):
                        (sdk / "Lib" / version / component / "x64").mkdir(parents=True)
                    (sdk / "Lib" / version / "ucrt" / "x64" / "ucrt.lib").touch()
                    (sdk / "Lib" / version / "um" / "x64" / "kernel32.lib").touch()

            def run(command, **_options):
                if isinstance(command, list):
                    return SimpleNamespace(stdout=str(install).encode("utf-8"))
                raise FileNotFoundError("vcvars program unavailable")

            cache = directory / "cache"
            with (patch("src.msvc.sys.platform", "win32"), patch("src.msvc.subprocess.run", side_effect=run) as runner,
                  patch.dict(os.environ, {"ProgramFiles(x86)": str(directory), "COMSPEC": "cmd.exe"}, clear=True)):
                compiler, env = discover_msvc(cache)
                self.assertEqual(compiler, str(binaries / "cl.exe"))
                for component in ("ucrt", "um", "shared"):
                    self.assertIn(str(sdk / "Include" / "10.0.10.0" / component), env["INCLUDE"].split(os.pathsep))
                self.assertIn(str(sdk / "Lib" / "10.0.10.0" / "um" / "x64"), env["LIB"].split(os.pathsep))
                self.assertEqual(discover_msvc(cache), (compiler, env))
                self.assertEqual(runner.call_count, 3)

    def test_reuses_recent_environment_until_the_caller_or_installation_changes(self):
        with work_directory("yc cache ") as directory:
            root = Path(directory)
            locator = root / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
            install = root / "Build Tools"
            setup = install / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            tools = install / "VC" / "Tools" / "MSVC" / "14.0"
            compiler = tools / "bin" / "Hostx64" / "x64" / "cl.exe"
            for path in (locator, setup, compiler):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

            calls = []

            def run(command, **_options):
                if isinstance(command, list):
                    return SimpleNamespace(stdout=str(install).encode("utf-8"))
                calls.append(command)
                output = f"INCLUDE=sdk-include\r\nLIB=sdk-lib\r\nVCToolsInstallDir={tools}\r\n"
                return SimpleNamespace(stdout=output.encode("utf-16-le"))

            cache = root / "cache"
            with (patch("src.msvc.sys.platform", "win32"), patch("src.msvc.subprocess.run", side_effect=run),
                  patch.dict(os.environ, {"ProgramFiles(x86)": str(root), "COMSPEC": "cmd.exe"})):
                first = discover_msvc(cache)
                self.assertEqual(first[0], str(compiler))
                self.assertEqual(first[1]["INCLUDE"], "sdk-include")
                self.assertEqual(discover_msvc(cache), first)
                self.assertEqual(len(calls), 1)

                setup.write_text("SDK settings changed", encoding="utf-8")
                self.assertEqual(discover_msvc(cache), first)
                self.assertEqual(len(calls), 2)

                with patch.dict(os.environ, {"INCLUDE": "custom"}):
                    self.assertEqual(discover_msvc(cache), first)
                self.assertEqual(len(calls), 3)

                self.assertEqual(discover_msvc(cache), first)
                self.assertEqual(len(calls), 4)
                entry = cache / "msvc-environment.json"
                expired = entry.stat().st_mtime - 1000
                os.utime(entry, (expired, expired))
                self.assertEqual(discover_msvc(cache), first)
                self.assertEqual(len(calls), 5)


class RuntimePublishTests(unittest.TestCase):
    def test_runtime_library_publish_rolls_back_and_preserves_existing_files(self):
        with work_directory("yc cache ") as directory:
            root = Path(directory).resolve()
            output = root / "output"
            output.mkdir()
            staging = root / "staging"
            source = root / "dependency.dll"
            source.write_bytes(b"library contents")
            layout = _runtime_libraries((source,), WINDOWS)
            runtime = output / source.name
            with self.assertRaisesRegex(OSError, "could not publish program"):
                with _publish_runtime_libraries(layout, staging, output / "app.exe"):
                    self.assertEqual(runtime.read_bytes(), source.read_bytes())
                    raise OSError("could not publish program")
            self.assertFalse(runtime.exists())

            runtime.write_bytes(b"previous library")
            with self.assertRaisesRegex(NativeError, "differs from existing"):
                with _publish_runtime_libraries(layout, staging, output / "app.exe"):
                    self.fail("the program should not be published")
            self.assertEqual(runtime.read_bytes(), b"previous library")


class RuntimeCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(work_directory("yc cache tests "))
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
        environment = {**os.environ, "INCLUDE": "selected SDK headers"}
        self.assertNotEqual(runtime_cache_key(self.command, LINUX, self.source, environment=environment), baseline)
        self.compiler.write_bytes(b"changed compiler")
        self.assertNotEqual(runtime_cache_key(self.command, LINUX, self.source), baseline)

    def test_cache_key_and_toolchain_environment_ignore_internal_test_session(self):
        from src.native import _TEST_COMPILER_SESSION, run_compiler

        environment = {"Y_TEST_COMPILER_SESSION": "user configuration", "INCLUDE": "selected SDK headers"}
        baseline = runtime_cache_key(self.command, LINUX, self.source, environment=environment)
        result = SimpleNamespace(returncode=0, stdout=b"compiler output")
        for parent in ("1001", "1002"):
            explicit = environment | {_TEST_COMPILER_SESSION: parent}
            with self.subTest(parent=parent), patch.dict(os.environ, explicit, clear=True):
                self.assertEqual(runtime_cache_key(self.command, LINUX, self.source), baseline)
                self.assertEqual(runtime_cache_key(self.command, LINUX, self.source, environment=explicit), baseline)
                with patch("src.native._run_toolchain", return_value=result) as toolchain:
                    self.assertEqual(run_compiler(self.command), b"compiler output")
                    self.assertEqual(toolchain.call_args.kwargs["environment"], environment)
                    self.assertEqual(run_compiler(self.command, environment=explicit), b"compiler output")
                    self.assertEqual(toolchain.call_args.kwargs["environment"], environment)
                self.assertEqual(os.environ[_TEST_COMPILER_SESSION], parent)
                self.assertEqual(explicit[_TEST_COMPILER_SESSION], parent)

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

        def tool(args, *, timeout=None, environment=None):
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
              patch("src.native.compiler_command", side_effect=lambda *_, **_options: [str(self.compiler)]),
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

    def test_msvc_reuses_runtime_objects_until_preprocessed_input_changes(self):
        compiler = self.root / "cl.exe"
        compiler.touch()
        runtime = self.root / "runtime"
        runtime.mkdir()
        unit = runtime / "native_runtime.c"
        unit.write_bytes(b'#include "runtime.h"')
        header = runtime / "runtime.h"
        header.write_bytes(b"runtime A")
        program = self.root / "program.c"
        program.write_bytes(b"program")
        linked_objects = []

        def option(arguments, prefix):
            return Path(next(argument[len(prefix):] for argument in arguments if argument.startswith(prefix)))

        def execute(arguments):
            if "/P" in arguments:
                self.assertEqual(Path(arguments[-1]), unit)
                option(arguments, "/Fi").write_bytes(header.read_bytes())
            elif "/c" in arguments:
                source = Path(arguments[-1])
                self.compilations.append(source.suffix)
                option(arguments, "/Fo").write_bytes(source.read_bytes())
            else:
                linked_objects.append([Path(value).read_bytes() for value in arguments if value.endswith(".obj")])

        with patch("src.native.RUNTIME", runtime):
            for name in ("first", "second", "third"):
                if name == "third":
                    header.write_bytes(b"runtime B")
                staging = self.root / name
                staging.mkdir()
                link_msvc(str(compiler), [program, unit], [], staging / "program.exe", include_dirs=(),
                          opt_level="2", windows_gui=False, win32_widgets=False, pdb=None,
                          cache_dir=self.cache, execute=execute)
        self.assertEqual(self.compilations, [".c", ".i", ".c", ".c", ".i"])
        self.assertEqual(linked_objects, [[b"program", b"runtime A"], [b"program", b"runtime A"],
                                          [b"program", b"runtime B"]])

    def test_msvc_generated_units_reuse_cache_and_keep_user_line_markers(self):
        compiler = self.root / "cl.exe"
        compiler.touch()
        user_line = b'#line 10 "user.y"\r\n'
        compiled = []

        def execute(arguments):
            if "/P" in arguments:
                prepared = Path(next(argument[3:] for argument in arguments if argument.startswith("/Fi")))
                generated_line = f"#line 1 {json.dumps(arguments[-1])}\r\n".encode()
                prepared.write_bytes(generated_line + user_line + b"return 0;\r\n")
            elif "/c" in arguments:
                obj = Path(next(argument[3:] for argument in arguments if argument.startswith("/Fo")))
                compiled.append(Path(arguments[-1]).read_bytes())
                obj.write_bytes(b"object")

        for name in ("first", "second"):
            stage = self.root / name
            stage.mkdir()
            generated = stage / "foreign.cpp"
            generated.touch()
            link_msvc(str(compiler), [generated], [], stage / "program.exe", include_dirs=(),
                      opt_level="2", windows_gui=False, win32_widgets=False, pdb=None,
                      cache_dir=self.cache, execute=execute)
            self.assertEqual((stage / "unit-0.obj").read_bytes(), b"object")
        self.assertEqual(compiled, [b'#line 1 "foreign.cpp"\r\n' + user_line + b"return 0;\r\n"])

    def test_debug_program_cache_preserves_line_metadata_and_compilation_directory(self):
        compiled = []

        def tool(args, *, stdin=None, timeout=None, environment=None):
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
              patch("src.native.compiler_command", side_effect=lambda *_, **_options: [str(self.compiler)]),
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

    def test_cpp_adapter_cache_preserves_preprocessed_source_and_reuses_objects(self):
        staging = self.root / "cpp"
        staging.mkdir()
        sources = []
        compiled = []

        def compile_unit(args, *, stdin=None):
            if "-E" in args:
                self.assertEqual(args[-3:], ["-x", "c++", "-"])
                sources.append(stdin)
                return b'# 8 "application.hpp"\n' + stdin
            prepared = Path(args[args.index("-c") + 1])
            self.assertEqual(prepared.suffix, ".ii")
            compiled.append(prepared.read_bytes())
            Path(args[-1]).write_bytes(compiled[-1])

        for index, text in enumerate(("int value=1;", "int value=1;", "int value=2;")):
            obj = staging / f"adapter-{index}.o"
            self.assertEqual(cached_runtime(self.command, LINUX, "foreign.cpp", staging, self.cache,
                                           execute=compile_unit, source_text=text, object_path=obj), obj)
            self.assertTrue(obj.read_bytes().endswith(text.encode()))
        self.assertEqual(len(sources), 3)
        self.assertEqual(compiled, [b'# 8 "application.hpp"\nint value=1;', b'# 8 "application.hpp"\nint value=2;'])
