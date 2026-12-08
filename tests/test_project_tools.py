"""Test project profiles, local libraries and the dependency lock."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, suppress
from functools import partial
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
from shlex import quote
import signal
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from xml.etree import ElementTree

from src.artifacts import work_directory

ROOT = Path(__file__).resolve().parents[1]
_CLI_TIMEOUT_SCALE = int(os.environ.get("Y_PROJECT_TEST_TIMEOUT_SCALE", "1"))
if _CLI_TIMEOUT_SCALE < 1:
    raise ValueError("Y_PROJECT_TEST_TIMEOUT_SCALE must be a positive integer")


class ProjectToolsTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(work_directory("yc dependency project "))
        self.app = self.root / "app"
        self.app.mkdir()

    def cli(self, *args, timeout=30):
        return subprocess.run([sys.executable, str(ROOT / "main.py"), *map(str, args)],
                              cwd=self.app, capture_output=True, text=True, encoding="utf-8",
                              timeout=timeout * _CLI_TIMEOUT_SCALE)

    def library(self, name, text, dependencies=""):
        folder = self.root / name
        (folder / "lib").mkdir(parents=True)
        (folder / "lib" / f"{name}.y").write_text(text, encoding="utf-8")
        (folder / "yproject.toml").write_text(
            f'[library]\nname="{name}"\nversion="1.2.0"\n' + dependencies,
            encoding="utf-8",
        )
        return folder

    def test_check_command_uses_the_project_source_and_diagnostics_without_building(self):
        manifest = self.app / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="main.y"\ntarget="native"\noutput="build/app"\n'
            '[native]\ncompiler="unavailable-native-compiler"\n', encoding="utf-8",
        )
        source = self.app / "main.y"
        source.write_text('out("would run");', encoding="utf-8")
        result = self.cli("check")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertFalse((self.app / "build").exists())

        source.write_text("outnum(unknown_name);", encoding="utf-8")
        opts = ("--diagnostic-format", "json")
        checked = self.cli("check", source, *opts)
        legacy = self.cli(source, "--check", *opts)
        self.assertEqual(checked.returncode, 1)
        self.assertEqual(checked.stderr, legacy.stderr)
        self.assertIn("unknown_name", checked.stderr)

        manifest.unlink()
        self.assertEqual(self.cli("check").returncode, 2)
        ir = self.app / "raw.ir"
        ir.write_text("EXIT 0\n", encoding="utf-8")
        raw = self.cli("check", "--from-ir", ir)
        self.assertEqual((raw.returncode, raw.stdout, raw.stderr), (0, "", ""))

    def test_transitive_libraries_and_build_profiles_share_the_same_lock(self):
        core = self.library("core", "int scale(int value){return value*3;}")
        self.library("measure", '#include <core.y>\nint measure(int value){return scale(value)+2;}',
                     '\n[dependencies]\ncore={path="../core",version="1.2.0"}\n')
        self.library("report", '#include <core.y>\nint summary(int value){return scale(value)+1;}',
                     '\n[dependencies]\ncore={path="../core"}\n')
        (self.app / "main.y").write_text(
            '#include <measure.y>\n#include <report.y>\noutnum(measure(4)+summary(3));', encoding="utf-8"
        )
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\ntarget="vm"\nstrict_includes=true\n'
            '[profiles.export.project]\ntarget="ir"\noutput="build/debug.ir"\n'
            '[dependencies]\nmeasure={path="../measure",version="1.2.0"}\nreport={path="../report"}\n',
            encoding="utf-8",
        )
        listed = self.cli("lib", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual([entry["name"] for entry in json.loads(listed.stdout)], ["measure", "report", "core"])
        tree = self.cli("lib", "tree", "--json")
        self.assertEqual(tree.returncode, 0, tree.stderr)
        graph = json.loads(tree.stdout)
        self.assertEqual(graph["roots"], ["measure", "report"])
        self.assertEqual({item["name"]: item["dependencies"] for item in graph["libraries"]},
                         {"measure": ["core"], "report": ["core"], "core": []})
        outline = self.cli("lib", "tree")
        self.assertEqual(outline.stdout.splitlines(), [
            "measure 1.2.0", "  core 1.2.0", "report 1.2.0", "  core 1.2.0 (shared)",
        ])
        explained = self.cli("lib", "why", "core", "--json")
        self.assertEqual(explained.returncode, 0, explained.stderr)
        self.assertEqual(json.loads(explained.stdout), {"name": "core", "version": "1.2.0",
                                                       "paths": [["measure", "core"], ["report", "core"]]})
        self.assertEqual(self.cli("lib", "why", "report").stdout.strip(), "report 1.2.0")
        self.assertEqual(self.cli("lib", "why", "missing").returncode, 1)
        locked = self.cli("lib", "lock")
        self.assertEqual(locked.returncode, 0, locked.stderr)
        lock = self.app / "y.lock.json"
        canonical = lock.read_bytes()
        self.assertNotIn(b"\r", canonical)
        lock.write_bytes(canonical.replace(b"\n", b"\r\n"))
        health = self.cli("doctor", "--check-locks", "--json")
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(json.loads(health.stdout)["lockChecks"], {"libraries": "ok"})
        self.assertEqual(self.cli("lib", "lock").returncode, 0)
        self.assertEqual(lock.read_bytes(), canonical)
        exported = self.cli("--build-profile", "export", "--locked")
        self.assertEqual(exported.returncode, 0, exported.stderr)
        emitted = self.cli("--from-ir", "build/debug.ir")
        self.assertEqual((emitted.returncode, emitted.stdout), (0, "24"))

        (core / "lib" / "core.y").write_text("int scale(int value){return value*4;}", encoding="utf-8")
        rejected = self.cli("--locked", "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("does not match the local libraries", rejected.stderr)
        self.assertIn("core content changed", rejected.stderr)
        health = self.cli("doctor", "--check-locks", "--json")
        self.assertEqual(health.returncode, 1, health.stderr)
        self.assertIn("core content changed", json.loads(health.stdout)["lockChecks"]["libraries"])
        self.assertEqual(self.cli("lib", "lock").returncode, 0)
        verified = self.cli("--locked")
        self.assertEqual((verified.returncode, verified.stdout), (0, "31"))

    def test_library_cycles_and_version_mismatches_have_clear_errors(self):
        self.library("first", "", '\n[dependencies]\nsecond={path="../second"}\n')
        self.library("second", "", '\n[dependencies]\nfirst={path="../first"}\n')
        manifest = self.app / "yproject.toml"
        manifest.write_text('[dependencies]\nfirst={path="../first"}\n', encoding="utf-8")
        cycle = self.cli("lib", "list")
        self.assertEqual(cycle.returncode, 1)
        self.assertIn("cyclic library dependency", cycle.stderr)
        manifest.write_text('[dependencies]\nfirst={path="../first",version="2.0.0"}\n', encoding="utf-8")
        mismatch = self.cli("lib", "list")
        self.assertEqual(mismatch.returncode, 1)
        self.assertIn("requires version '2.0.0', found '1.2.0'", mismatch.stderr)

    def test_transitive_path_dependencies_check_semver_ranges_and_lock_exact_versions(self):
        self.library("core", "int value(){return 42;}")
        report = self.library("report", '#include <core.y>\nint read(){return value();}')
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\n[dependencies]\nreport={path="../report",version="~1.2.0"}\n',
            encoding="utf-8",
        )
        (self.app / "main.y").write_text('#include <report.y>\noutnum(read());', encoding="utf-8")
        manifest = report / "yproject.toml"
        header = manifest.read_text(encoding="utf-8") + '\n[dependencies]\n'
        manifest.write_text(header + 'core={path="../core",version="^1.1.0, <1.3.0"}\n', encoding="utf-8")
        locked = self.cli("lib", "lock")
        self.assertEqual(locked.returncode, 0, locked.stderr)
        lock = self.app / "y.lock.json"
        before = lock.read_bytes()
        selected = {item["name"]: item["version"] for item in json.loads(before)["libraries"]}
        self.assertEqual(selected, {"core": "1.2.0", "report": "1.2.0"})
        ran = self.cli("run", "--locked")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "42", ""))
        manifest.write_text(header + 'core={path="../core",version=">=1.3.0"}\n', encoding="utf-8")
        rejected = self.cli("lib", "lock")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("project -> report@1.2.0", rejected.stderr)
        self.assertIn("requires version '>=1.3.0', found '1.2.0'", rejected.stderr)
        self.assertEqual(lock.read_bytes(), before)

    def test_init_and_add_preserve_an_existing_manifest_and_support_inline_dependencies(self):
        created = self.cli("init")
        self.assertEqual(created.returncode, 0, created.stderr)
        app = self.cli("--project", ".")
        self.assertEqual((app.returncode, app.stdout), (0, "Hello, Y!\n"))
        app = self.cli("run")
        self.assertEqual((app.returncode, app.stdout), (0, "Hello, Y!\n"))
        smoke = self.cli("test", "--json")
        self.assertEqual(smoke.returncode, 0, smoke.stderr)
        self.assertEqual(json.loads(smoke.stdout), [{"name": "smoke", "passed": True, "failures": []}])
        duplicate = self.cli("init")
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn("project file already exists", duplicate.stderr)

        library = self.root / "sample"
        created = self.cli("init", library, "--library")
        self.assertEqual(created.returncode, 0, created.stderr)
        manifest = self.app / "yproject.toml"
        original = manifest.read_bytes()
        manifest.write_bytes(b"dependencies = {} # Keep this note.\r\n" + original)
        result = self.cli("lib", "add", "../sample")
        self.assertEqual((result.returncode, result.stdout), (0, "sample 0.1.0\n"))
        self.assertIn(b"# Keep this note.\r\n", manifest.read_bytes())
        self.assertTrue(manifest.read_bytes().endswith(original))
        self.assertEqual(self.cli("lib", "lock").returncode, 0)
        (self.app / "src" / "main.y").write_text(
            '#include <sample.y>\noutnum(library_sample::identity(7));', encoding="utf-8"
        )
        result = self.cli("--locked")
        self.assertEqual((result.returncode, result.stdout), (0, "7"))

    def test_application_publish_reuses_identical_artifacts_and_preserves_last_success(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from src.application_bundle import main

        manifest = self.app / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\n', encoding="utf-8")
        (self.app / "main.y").write_text("outnum(42);\n", encoding="utf-8")
        output = self.app / "dist"
        arguments = ["--project", str(manifest), "--target", "x86_64-windows", "-o", str(output)]

        def compile_program(args, **_options):
            program = Path(args[args.index("-o") + 1])
            program.write_bytes(b"program")
            program.with_name("runtime.dll").write_bytes(b"library")
            program.with_name(".yc-runtime.lock").touch()
            return 0

        published = []
        with patch("src.cli.main", side_effect=compile_program):
            for _ in range(2):
                with redirect_stdout(StringIO()) as stdout:
                    self.assertEqual(main(arguments), 0)
                published.append(Path(stdout.getvalue().strip()))
        self.assertEqual(published[0], published[1])
        artifact = published[0]
        self.assertEqual({path.name for path in artifact.iterdir()}, {"main.exe", "runtime.dll", "application.json"})
        inventory = json.loads((artifact / "application.json").read_text(encoding="utf-8"))
        self.assertEqual(inventory["files"]["runtime.dll"], sha256(b"library").hexdigest())
        latest = output / "main-x86_64-windows.json"
        previous = latest.read_bytes()
        with patch("src.cli.main", return_value=1):
            self.assertEqual(main(arguments), 1)
        self.assertEqual(latest.read_bytes(), previous)
        self.assertEqual((artifact / "main.exe").read_bytes(), b"program")

    def test_bundle_carries_native_inputs_for_each_target_and_selects_only_one_set(self):
        from zipfile import ZipFile

        from src.project import load_project

        library = self.library("portable", "export int value(){return 42;}\n", (
            '[modules]\nportable="lib/portable.y"\n'
            '[native.targets.x86_64-windows]\nlibraries=["vendor/portable.lib"]\n'
            'runtime_libraries=["vendor/portable.dll"]\n'
            '[native.targets.x86_64-linux]\npackages=["sqlite3"]\n'
        ))
        (library / "vendor").mkdir()
        (library / "vendor" / "portable.lib").write_bytes(b"import library")
        (library / "vendor" / "portable.dll").write_bytes(b"runtime library")
        archive = self.root / "portable.ylib"
        packed = self.cli("lib", "pack", "--project", library, "-o", archive)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        with ZipFile(archive) as bundle:
            self.assertIn("files/vendor/portable.dll", bundle.namelist())

        manifest = self.app / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\n', encoding="utf-8")
        installed = self.cli("lib", "add", archive)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        project = load_project(manifest)
        self.assertEqual(project.native_options_for("x86_64-linux"), {"native_package": ["sqlite3"]})
        windows = project.native_options_for("x86_64-windows")
        self.assertEqual([path.name for path in windows["native_runtime_library"]], ["portable.dll"])
        self.assertNotIn("native_package", windows)

    def test_app_name_and_assets_are_published_with_the_chosen_abi(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from src.application_bundle import main

        manifest = self.app / "yproject.toml"
        configuration = ('[project]\nname="notes"\nsource="main.y"\n'
                         '[native.targets.x86_64-windows-msvc]\nlibraries=["sqlite3.lib"]\n'
                         '[assets]\n"share/notes.db"="notes.db"\n')
        manifest.write_text(configuration, encoding="utf-8")
        (self.app / "main.y").write_text("outnum(42);\n", encoding="utf-8")
        (self.app / "notes.db").write_bytes(b"initial notes")
        output = self.app / "dist"
        arguments = ["--project", str(manifest), "--target", "x86_64-windows", "-o", str(output)]

        def compile_program(args, **_options):
            Path(args[args.index("-o") + 1]).write_bytes(b"program")
            return 0

        with patch("src.project.select_native_abi", return_value=("x86_64-windows-msvc", None)):
            with patch("src.cli.main", side_effect=compile_program), redirect_stdout(StringIO()) as stdout:
                self.assertEqual(main(arguments), 0)
                published = Path(stdout.getvalue().strip())
            state = json.loads((published / "application.json").read_text(encoding="utf-8"))
            self.assertEqual((state["program"], state["nativeVariant"]), ("notes.exe", "x86_64-windows-msvc"))
            self.assertEqual(state["files"]["share/notes.db"], sha256(b"initial notes").hexdigest())
            self.assertEqual((published / "share" / "notes.db").read_bytes(), b"initial notes")
            latest = output / "notes-x86_64-windows.json"
            previous = latest.read_bytes()

            manifest.write_text(configuration + '"NOTES.EXE"="notes.db"\n', encoding="utf-8")
            with patch("src.cli.main", side_effect=compile_program), redirect_stderr(StringIO()) as errors:
                self.assertEqual(main(arguments), 1)
                self.assertIn("application asset conflicts with another output", errors.getvalue())
            self.assertEqual(latest.read_bytes(), previous)

    def test_project_entry_runs_after_global_initialization_and_returns_status(self):
        manifest = self.app / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        source = self.app / "main.y"
        source.write_text('int start=35;int main(){outnum(start+7);return 7;}\n', encoding="utf-8")
        run = self.cli("run")
        self.assertEqual((run.returncode, run.stdout), (7, "42"), run.stderr)

        standalone = self.app / "other.y"
        standalone.write_text("outnum(21);\n", encoding="utf-8")
        run = self.cli("run", "other.y")
        self.assertEqual((run.returncode, run.stdout), (0, "21"), run.stderr)

        standalone.write_text('int base=35;int main(){outnum(base+7);return 9;}', encoding="utf-8")
        run = self.cli("run", "other.y")
        self.assertEqual((run.returncode, run.stdout), (9, "42"), run.stderr)

        standalone.write_text('int main(){outnum(1);return 0;}outnum(2);', encoding="utf-8")
        run = self.cli("run", "other.y")
        self.assertEqual((run.returncode, run.stdout), (0, "2"), run.stderr)

        standalone.write_text('int main(){return 0;}int start(){outnum(5);return 6;}', encoding="utf-8")
        run = self.cli("run", "--entry", "start", "other.y")
        self.assertEqual((run.returncode, run.stdout), (6, "5"), run.stderr)

        source.write_text('int main(int arg){return arg;}\n', encoding="utf-8")
        invalid = self.cli("run")
        self.assertEqual(invalid.returncode, 1)
        self.assertIn("entry function takes no parameters", invalid.stderr)

    def test_result_entry_propagates_a_module_error_and_runs_active_cleanup(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nworker="worker.y"\n',
            encoding="utf-8",
        )
        (self.app / "worker.y").write_text(
            '#include <result.y>\nexport Result<int> get(int value){'
            'outnum(1);if(value==0){return err<int>(7);}return ok(value+1);}\n',
            encoding="utf-8",
        )
        source = self.app / "main.y"
        program = (
            '#include <result.y>\nimport worker;\nvoid cleanup(){outnum(2);}\n'
            'Result<int> main(){defer cleanup();auto value=worker::get(INPUT)?;'
            'outnum((value==42)?4:9);return ok(3);}\n'
        )
        for input_value, status, output, error in (("41", 3, "142", ""), ("0", 1, "12", "Y error 7\n")):
            with self.subTest(input_value=input_value):
                source.write_text(program.replace("INPUT", input_value), encoding="utf-8")
                run = self.cli("run")
                self.assertEqual((run.returncode, run.stdout, run.stderr), (status, output, error))

    def test_managed_resources_close_on_loop_exits_and_result_propagation(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        source = self.app / "main.y"
        fixture = (
            '#include <result.y>\n'
            'class Handle{private int id;void init(int value){id=value;}void close(){outnum(id);}};'
            'Result<Handle> open(int id){if(id==0){return err<Handle>(7);}return ok(Handle(id));}'
        )
        source.write_text(
            fixture + 'Result<int> main(){using auto first=open(1)?;'
            'for(auto i=0;i<2;i++){using auto loop=open(3+i)?;if(i==0){continue;}break;}'
            'if(true){using auto second=open(2)?;using auto failed=open(0)?;}return ok(3);}',
            encoding="utf-8",
        )
        run = self.cli("run")
        self.assertEqual((run.returncode, run.stdout, run.stderr), (1, "3421", "Y error 7\n"))

        for operation, diagnostic in (
            ("auto copy=first;", "can only be used through its methods"),
            ("ref auto alias=first;", "can only be used through its methods"),
            ("int values[3];outnum(values[first]);", "can only be used through its methods"),
            ("first.close();", "cannot call 'close'"),
            ("using auto wrong=ok(1)?;", "requires a public 'void close()'"),
        ):
            with self.subTest(operation=operation):
                source.write_text(
                    fixture + 'Result<int> main(){using auto first=open(1)?;' + operation + 'return ok(0);}',
                    encoding="utf-8",
                )
                run = self.cli("run")
                self.assertEqual(run.returncode, 1)
                self.assertIn(diagnostic, run.stderr)

    def test_return_move_transfers_only_the_selected_using_resource(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        (self.app / "main.y").write_text(
            'import std.result as r;\n'
            'int closed=0;class Owner{int id;void init(int value){id=value;}'
            'int value() const{return id;}void close(){closed=closed*10+id;}};'
            'auto make(int id){using auto resource=Owner(id);return move(resource);}'
            'r::Result<Owner> wrap(int id,bool fail){using auto scratch=Owner(3);'
            'using auto resource=make(id);if(fail){r::failure(77)?;}return move(resource);}'
            'r::Status main(){auto failed=wrap(9,true);auto error=failed.error();outnum(error.code);'
            'out("|");outnum(closed);out("|");{using auto result=wrap(7,false)?;'
            'outnum(closed);out("|");outnum(result.value());out("|");}'
            'outnum(closed);return r::success();}',
            encoding="utf-8",
        )
        run = self.cli("run")
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "77|93|933|7|9337", ""))

    def test_standard_file_module_accepts_a_literal_and_infers_buffer_size(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        (self.app / "data.bin").write_bytes(b"\x00\xff\x02")
        (self.app / "main.y").write_text(
            '#include <result.y>\nimport std.fs as fs;\n'
            'Result<int> main(){using auto file=fs::open("data.bin")?;int buffer[4];'
            'auto count=file.read(buffer)?;outnum(count);outnum(buffer[1]);'
            'outnum(file.read(buffer)?);return ok(0);}',
            encoding="utf-8",
        )
        run = self.cli("run", timeout=90)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "32550", ""))

    def test_packed_file_reads_modify_only_the_selected_byte_span(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        (self.app / "数据🍎.bin").write_bytes(b"\x00\xff\x02")
        (self.app / "main.y").write_text(
            'import std.bytes as bytes;\nimport std.fs as fs;\nimport std.result as result;\n'
            'import std.text as strings;\n'
            'result::Status main(){bytes::Span output;{'
            'using auto path=strings::concat("数据","🍎.bin")?;'
            'using auto file=fs::open(path.view())?;using auto buffer=bytes::allocate(8)?;'
            'output=buffer.view();output.set(0,17)?;auto window=output.slice(1,4)?;'
            'outnum(file.read(window)?);out("|");outnum(output.get(0)?);out("|");'
            'outnum(window.get(1)?);out("|");outnum(window.get(3)?);out("|");'
            'outnum(file.read(window)?);out("|");'
            'auto excess=output.slice(8,1);outnum(excess.is_ok());out("|");}'
            'auto invalid=fs::open_text("数据🍎.bin\\0other");outnum(invalid.is_ok());return result::success();}',
            encoding="utf-8",
        )
        run = self.cli("run", timeout=90)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "3|17|255|0|0|0|0", ""))

    def test_file_writer_overloads_preserve_binary_and_utf8_output(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        (self.app / "main.y").write_text(
            'import std.bytes as bytes;\nimport std.fs as fs;\nimport std.result as r;\n'
            'r::Status main(){using auto file=fs::create("写入🍎.bin")?;using auto buffer=bytes::allocate(2)?;'
            'auto data=buffer.view();data.set(1,255)?;file.write("值\\0")?;file.write(data)?;'
            'file.flush()?;file.finish()?;return r::success();}',
            encoding="utf-8",
        )
        run = self.cli("run", timeout=90)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "", ""))
        target = self.app / "写入🍎.bin"
        output = "值".encode() + b"\x00\x00\xff"
        self.assertEqual(target.read_bytes(), output)
        collision = self.cli("run", timeout=90)
        self.assertEqual(collision.returncode, 1)
        self.assertEqual(target.read_bytes(), output)

    def test_text_literals_are_values_with_utf8_lengths_and_content_equality(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        source = self.app / "main.y"
        source.write_text(
            'text label(text value){return value;}\n'
            'auto title(){return u8"你好 🍎";}\n'
            'int main(){text expected="你好 🍎";auto actual=label(title());'
            'if(expected!=actual){return 2;}expected="结果";'
            'if(u8"结果"!=expected){return 3;}out(label(u8"文本 "));out(actual);'
            'out("|");outnum(len(actual));out("|");outnum(byte_len(actual));return 0;}',
            encoding="utf-8",
        )
        run = self.cli("run")
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "文本 你好 🍎|4|11", ""))
        source.write_text('int main(){text value="文字";int count=value;return count;}', encoding="utf-8")
        rejected = self.cli("run")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("a text value and a numeric value have different types", rejected.stderr)

    def test_multiline_text_keeps_source_directives_quotes_and_indentation_as_content(self):
        source = self.app / "note.y"
        source.write_bytes(
            ('#define KEY 8\r\n'
             '#define KEEP(value) value\r\n'
             'int main(){\r\n'
             'auto note=KEEP("""lines "🍎"\r\n'
             '#include <missing.y>\r\n'
             'enum Name { KEY }\r\n'
             '  KEY""");\r\n'
             'out(note);out("|");outnum(KEY);return 0;}\r\n').encode("utf-8")
        )
        formatted = self.cli("fmt", "note.y")
        self.assertEqual((formatted.returncode, formatted.stderr), (0, ""))
        self.assertIn("  KEY".encode("utf-8") + b'""");\r\n', source.read_bytes())
        result = self.cli("run", "--strict-includes", "note.y")
        expected = 'lines "🍎"\n#include <missing.y>\nenum Name { KEY }\n  KEY|8'
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))

    def test_owned_text_views_live_until_their_using_scope_ends(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        source = self.app / "main.y"
        program = (
            'import std.result as r;\nimport std.text as strings;\n'
            'r::Status main(){text view;if(true){using auto value=strings::decimal(42)?;'
            'using auto joined=strings::concat("值=", value.view())?;'
            'view=joined.view();out(view);}AFTER return r::success();}\n'
        )
        source.write_text(program.replace("AFTER", ""), encoding="utf-8")
        run = self.cli("run")
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "值=42", ""))
        source.write_text(program.replace("AFTER", "out(view);"), encoding="utf-8")
        expired = self.cli("run")
        self.assertEqual((expired.returncode, expired.stdout), (1, ""))
        self.assertIn("borrowed view from 'joined' has left its owner's scope", expired.stderr)
        source.write_text(program.replace("AFTER", 'view="static";out(view);'), encoding="utf-8")
        reset = self.cli("run")
        self.assertEqual((reset.returncode, reset.stdout, reset.stderr), (0, "值=42static", ""))

    def test_text_format_preserves_typed_values_and_checks_literal_templates(self):
        (self.app / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8",
        )
        source = self.app / "main.y"
        source.write_text(
            'import std.text as strings;\nimport std.result as r;\n'
            'int calls=0;int next(){calls+=1;return calls;}\n'
            'text invalid(){return u8"}";}\n'
            'r::Status main(){using auto value=strings::format(u8"{{{}:{}}} {} {} {}",'
            r'next(),next(),u8"猫\0🍎",true,-0.25)?;out(value.view());'
            'out("|");outnum(calls);out("|");outnum(strings::format(invalid()).error().code);'
            'return r::success();}', encoding="utf-8",
        )
        ran = self.cli("run")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "{1:2} 猫\0🍎 true -0.25|2|-2", ""))
        source.write_text('import std.text as strings;\nint main(){strings::format(u8"{}");return 0;}',
                          encoding="utf-8")
        failed = self.cli("run")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("format pattern expects 1 values, got 0", failed.stderr)

    def test_print_format_validates_before_writing_and_keeps_plain_printing(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "main.y").write_text(
            'import std.io as io;\nimport std.result as r;\n'
            'text invalid(){return u8"hidden {} }";}\n'
            'r::Status main(){io::println(u8"{}");io::print_format(u8"数值={}, 已完成={}",7,true)?;'
            'out("|");outnum(io::print_format(invalid(),9).error().code);return r::success();}\n',
            encoding="utf-8",
        )
        result = self.cli("run")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "{}\n数值=7, 已完成=true|-2", ""))
        generated = self.app / "main.c"
        result = self.cli("--target", "c", "-o", str(generated))
        self.assertEqual(result.returncode, 0, result.stderr)
        code = generated.read_text(encoding="utf-8")
        self.assertIn(" = y_print_text_format(", code)
        self.assertNotIn("y_owned_text_view", code)

    def test_named_format_fields_capture_written_values_once(self):
        (self.app / "format.y").write_text(
            'import std.io as io;\nimport std.text as strings;\nimport std.result as r;\n'
            'int calls; int show(){calls+=1;return calls;}\n'
            'r::Status main(){io::print_format("{{{name}}} {x} {} {x}",show(),x=show(),name=u8"猫🍎")?;'
            'using auto text_value=strings::format(pattern="{b}:{n}:{b}",n=3.25,b=true)?;'
            'out("|");out(text_value.view());out("|");outnum(calls);return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "format.y")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "{猫🍎} 2 1 2|true:3.25:true|2", ""))
        (self.app / "format.y").write_text(
            'import std.io as io;\nio::print_format("{name}",amount=3);', encoding="utf-8",
        )
        rejected = self.cli("--check", "format.y")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("format pattern needs a value named 'name'", rejected.stderr)
        self.assertEqual(rejected.stdout, "")

    def test_unicode_text_search_and_slice_use_codepoint_offsets(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "main.y").write_text(
            'import std.text as strings;\nimport std.result as r;\n'
            r'r::Status main(){using auto trimmed=strings::trim(u8"\u3000猫🍎\0e\u0301\u00a0")?;'
            r'outnum(strings::find(trimmed.view(),u8"\0e").value_or(-1));out("|");'
            'outnum(strings::contains(trimmed.view(),u8"é"));out("|");'
            'using auto tail=strings::slice(trimmed.view(),start=1,count=3)?;out(tail.view());out("|");'
            'outnum(strings::slice(trimmed.view(),start=4,count=8).error().code);return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "2|0|🍎\0e|-2", ""))

    def test_text_splitter_handles_unicode_and_preserves_empty_fields(self):
        (self.app / "split.y").write_text(
            'import std.text as strings;\nimport std.result as r;\n'
            'r::Status main(){using auto fields=strings::split("中🍎→→尾🍎→",separator="🍎→")?;'
            'while(fields.next()?){out("<");out(fields.value()?);out(">");}'
            'outnum(fields.next()?);outnum(strings::split("x","").error().code);'
            'return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "split.y")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "<中><→尾><>0-2", ""))

    def test_text_replace_uses_nonoverlapping_matches_and_unicode_boundaries(self):
        (self.app / "replace.y").write_text(
            'import std.text as strings;\nimport std.result as r;\n'
            'r::Status main(){'
            'using auto overlap=strings::replace("ababa","aba","猫")?;out(overlap.view());out("|");'
            'using auto limited=strings::replace("🍎e🍎e",old="🍎e",replacement="好",count=1)?;'
            'out(limited.view());out("|");'
            r'using auto between=strings::replace(u8"🍎e\u0301\0","",".",2)?;'
            'out(between.view());outnum(len(between.view()));out("|");'
            'using auto copy=strings::replace(limited.view(),"好","",0)?;out(copy.view());out("|");'
            'using auto empty=strings::replace("","","猫")?;out(empty.view());out("|");'
            'using auto deleted=strings::replace("aaa","a","",-2)?;outnum(len(deleted.view()));'
            'return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "replace.y")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "猫ba|好🍎e|.🍎.e\u0301\0" "6|好🍎e|猫|0", ""))

    def test_text_integer_parsing_distinguishes_invalid_input_overflow_and_base(self):
        (self.app / "parse.y").write_text(
            'import std.text as strings;\n'
            'int main(){outnum(strings::parse_int("　-9_223_372_036_854_775_808 ").value());out("|");'
            'outnum(strings::parse_int(base=0,source="0xFF").value());out("|");'
            'outnum(strings::parse_int("9223372036854775808").error().code);'
            'outnum(strings::parse_int("1__2").error().code);'
            'outnum(strings::parse_int("51",1).error().code);return 0;}',
            encoding="utf-8",
        )
        ran = self.cli("run", "parse.y")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "-9223372036854775808|255|-2-1-3", ""))

    def test_byte_literals_keep_explicit_lengths_and_can_be_copied_into_writable_spans(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "main.y").write_text(
            'import std.bytes as bytes;\nimport std.fs as fs;\nimport std.result as r;\n'
            r'auto payload(){return b"Y\0\xFF";}' '\n'
            'r::Status main(){auto literal=payload();using auto copy=bytes::copy(literal)?;'
            'auto span=copy.view();auto head=span.slice(0,2)?;auto tail=span.slice(1,2)?;'
            'head.copy_to(tail)?;outnum(literal.is_writable());outnum(span.is_writable());'
            'outnum(head.copy_to(literal).is_ok());'
            'using auto file=fs::create(u8"payload.bin")?;file.write(literal)?;file.write(span)?;'
            'return file.finish();}', encoding="utf-8",
        )
        run = self.cli("run", "--vm", timeout=75)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "010", ""))
        self.assertEqual((self.app / "payload.bin").read_bytes(), b"Y\0\xffYY\0")

    def test_standard_path_parts_preserve_roots_and_ignore_trailing_separators(self):
        (self.app / "paths.y").write_text(
            'import std.fs as fs;\nimport std.result as r;\n'
            'r::Status show(text path){auto parts=fs::path_parts(path)?;'
            'using auto parent=parts.parent()?;using auto name=parts.name()?;'
            'using auto stem=parts.stem()?;using auto suffix=parts.suffix()?;'
            'out(parent.view());out("|");out(name.view());out("|");'
            'out(stem.view());out("|");out(suffix.view());out(10);return r::success();}\n'
            'r::Status main(){show("/目录//新.数据/")?;show(".环境")?;show("///")?;'
            r'show(u8"C:文档.txt")?;outnum(fs::path_parts(u8"bad\0path").error().code);'
            'return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "paths.y", timeout=90)
        drive = "C:|文档.txt|文档|.txt" if os.name == "nt" else "|C:文档.txt|C:文档|.txt"
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr),
                         (0, f"/目录|新.数据|新|.数据\n|.环境|.环境|\n///|||\n{drive}\n-1", ""))

    def test_standard_path_info_checks_unicode_files_and_reports_missing_paths(self):
        path = self.app / "记录 🍎.bin"
        path.write_bytes(b"a\0\xff")
        timestamp = 1_700_000_000_123
        os.utime(path, ns=(timestamp * 1_000_000,) * 2)
        actual_millis = path.stat().st_mtime_ns // 1_000_000
        (self.app / "info.y").write_text(
            'import std.fs as fs;\nimport std.result as r;\n'
            'r::Status main(){auto info=fs::info(u8"记录 🍎.bin")?;'
            'outnum(info.exists());outnum(info.is_file());outnum(info.is_dir());out("|");'
            'outnum(info.size());out("|");outnum(info.modified_millis());out("|");'
            'outnum(fs::exists("missing.bin")?);outnum(fs::info("").error().code);return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "info.y", timeout=90)
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, f"110|3|{actual_millis}|0-1", ""))

    def test_text_files_have_a_read_limit_and_atomic_updates(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "原稿.txt").write_bytes("一\0猫".encode("utf-8"))
        output = self.app / "副本.txt"
        output.write_bytes(b"previous")
        (self.app / "main.y").write_text(
            'import std.fs as fs;\nimport std.bytes as bytes;\nimport std.result as r;\n'
            'r::Status main(){auto too_big=fs::read_text(u8"原稿.txt",6);outnum(too_big.is_ok());'
            'using auto notes=fs::read_text(u8"原稿.txt",7)?;'
            'auto owner=bytes::copy(b"x")?;auto stale=owner.view();owner.close();'
            'outnum(fs::write_bytes(u8"副本.txt",stale).is_ok());'
            'using auto previous=fs::read_text(u8"副本.txt")?;out(previous.view());'
            'return fs::write_text(u8"副本.txt",notes.view());}', encoding="utf-8",
        )
        run = self.cli("run", "--vm", timeout=90)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "00previous", ""))
        self.assertEqual(output.read_bytes(), "一\0猫".encode("utf-8"))
        self.assertFalse(list(self.app.glob(".yc-tmp-*")))

    def test_file_lines_distinguish_blank_lines_from_eof_and_restore_position_on_error(self):
        (self.app / "lines.txt").write_bytes("中文\r\n\r\nnext".encode("utf-8"))
        (self.app / "lines.y").write_text(
            'import std.fs as fs;\nimport std.result as r;\n'
            'r::Status main(){using auto reader=fs::open("lines.txt")?;'
            'outnum(reader.read_line(5).error().code);out("|");'
            'using auto first=reader.read_line(6)?;out(first.value()?);out("|");'
            'using auto blank=reader.read_line(0)?;outnum(blank.is_some());outnum(len(blank.value()?));out("|");'
            'using auto tail=reader.read_line()?;out(tail.value()?);out("|");'
            'using auto end=reader.read_line()?;outnum(end.is_some());return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "lines.y")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "-2|中文|10|next|0", ""))

    def test_range_loops_iterate_unicode_points_and_packed_bytes(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "main.y").write_text(
            'import std.bytes as bytes;\n'
            'auto first(){for(auto unit in title()){return unit;}return -1;}\n'
            r'auto title(){return u8"猫🍎\0";}' '\n'
            'int main(){outnum(first());out("|");for(auto i,auto point in title()){'
            'if(i==1){continue;}outnum(i);out("=");outnum(point);out("|");}'
            r'for(auto unit in b"\xFF\0Y"){outnum(unit);out("|");}return 0;}',
            encoding="utf-8",
        )
        run = self.cli("run", "--vm")
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "29483|0=29483|2=0|255|0|89|", ""))

    def test_standard_directory_reads_unicode_and_distinguishes_exhaustion(self):
        directory = self.app / "目录🍎"
        directory.mkdir()
        (directory / "零 字节.txt").write_text("内容", encoding="utf-8")
        (directory / "空目录").mkdir()
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "main.y").write_text(
            'import std.fs as fs;\nimport std.result as r;\n'
            'r::Status main(){using auto items=fs::open_dir(u8"目录🍎")?;'
            'while(items.next()?){out(items.name()?);out("|");outnum(items.is_file());'
            'outnum(items.is_dir());if(items.is_file()){'
            'using auto path=fs::child_path(u8"目录🍎",items.name()?)?;'
            'using auto file=fs::read_text(path.view())?;out(file.view());}out(10);}'
            'outnum(items.next()?);outnum(items.name().is_ok());'
            'outnum(fs::open_dir(u8"目录🍎/零 字节.txt").is_ok());return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "--vm")
        self.assertEqual((ran.returncode, ran.stderr), (0, ""))
        self.assertCountEqual(ran.stdout.splitlines(), ["零 字节.txt|10内容", "空目录|01", "000"])

    def test_integer_range_is_reusable_and_stops_at_signed_integer_limits(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        source = self.app / "main.y"
        source.write_text(
            'import std.iter as iter;\n'
            'auto values(){return iter::range(5,-1,-2);}\n'
            'int main(){auto sequence=values();for(auto i,auto number in sequence){'
            'if(i==1){continue;}outnum(i);outnum(number);}out("|");'
            'for(auto number in sequence){outnum(number);}'
            'out("|");for(auto number in iter::range(9223372036854775806,9223372036854775807,2)){outnum(number);}'
            'out("|");outnum(len(sequence));out("|");outnum(len(iter::range(3,1)));'
            'out("|");outnum(len(iter::range(9223372036854775807,-9223372036854775808,-9223372036854775808)));'
            'return 0;}\n', encoding="utf-8",
        )
        ran = self.cli("run")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "0521|531|9223372036854775806|3|0|2", ""))
        source.write_text('import std.iter as iter;\nint main(){'
                          'for(auto item in iter::range(1,8,0)){outnum(item);}return 0;}', encoding="utf-8")
        failed = self.cli("run")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("range step must not be zero", failed.stderr)
        source.write_text('import std.iter as iter;\nint main(){'
                          'outnum(len(iter::range(-1,9223372036854775807)));return 0;}', encoding="utf-8")
        failed = self.cli("run")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("range length exceeds Y int", failed.stderr)

    def test_standard_arguments_read_long_values_and_honor_the_option_terminator(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        (self.app / "main.y").write_text(
            'import std.args as args;\nimport std.result as r;\n'
            'r::Status main(){using auto reader=args::Reader();while(reader.next()?){'
            'out(reader.name()?);out("=");if(reader.is_option()){using auto value=reader.take_value()?;'
            'outnum(len(value.view()));}out("|");}outnum(args::count());return r::success();}',
            encoding="utf-8",
        )
        ran = self.cli("run", "--", "--empty=", "--long=" + "🍎" * 1500, "--", "--位置")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "empty=0|long=1500|--位置=|4", ""))

    def test_named_arguments_keep_evaluation_order_and_fill_sparse_defaults(self):
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\nentry="main"\n', encoding="utf-8")
        source = self.app / "main.y"
        source.write_text(
            'int sequence=0;int next(int n){sequence=sequence*10+n;return n;}\n'
            'int area(int width,int height=3,int copies=1){return width*height*copies;}\n'
            'T select<T>(T value,T fallback=value,int mode=0){return fallback;}\n'
            'int main(){outnum(area(copies=next(2),width=next(4)));out("|");outnum(sequence);'
            'out("|");outnum(select(mode=9,value=37));return 0;}\n', encoding="utf-8",
        )
        result = self.cli("run")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "24|24|37", ""))
        source.write_text('int area(int width,int height=3){return width*height;}\n'
                          'int main(){return area(2,width=4);}', encoding="utf-8")
        failed = self.cli("run")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("parameter 'width' was supplied twice", failed.stderr)

    def test_imports_isolate_library_modules_and_apply_declared_exports(self):
        first = self.library("first", 'int hidden(){return 2;}\nexport int score(int n){return n*hidden();}\n',
                             '\n[modules]\ntool="lib/first.y"\n')
        second = self.library("second", 'int hidden(){return 3;}\nexport int score(int n){return n*hidden();}\n',
                              '\n[modules]\ntool="lib/second.y"\n')
        archive = self.root / "first.ylib"
        packed = self.cli("lib", "pack", "--project", first, "-o", archive)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\n', encoding="utf-8")
        for dependency in (archive, second):
            added = self.cli("lib", "add", dependency)
            self.assertEqual(added.returncode, 0, added.stderr)
        lock = self.cli("lib", "lock")
        self.assertEqual(lock.returncode, 0, lock.stderr)

        app = self.app / "main.y"
        app.write_text('import "first"::tool as first;\nimport "second"::tool as second;\nimport std.io as io;\n'
                       'auto text="first::hidden";out(text[0]);io::println(first::score(4)+second::score(5));\n',
                       encoding="utf-8")
        run = self.cli("run", "--locked")
        self.assertEqual((run.returncode, run.stdout), (0, "f23\n"), run.stderr)

        app.write_text('import "first"::tool as first;\noutnum(first::hidden());\n', encoding="utf-8")
        private = self.cli("run", "--locked")
        self.assertEqual(private.returncode, 1)
        self.assertIn("does not export 'hidden'", private.stderr)
        app.write_text('import "first"::tool as first;\noutnum(first::score());\n', encoding="utf-8")
        wrong_arity = self.cli("run", "--locked")
        self.assertEqual(wrong_arity.returncode, 1)
        self.assertIn("'first::score' expects 1 arguments", wrong_arity.stderr)
        app.write_text('import tool;\n', encoding="utf-8")
        ambiguous = self.cli("run", "--locked")
        self.assertEqual(ambiguous.returncode, 1)
        self.assertIn("ambiguous between", ambiguous.stderr)

    def test_project_test_reports_compile_errors_separately_from_program_exit(self):
        (self.app / "invalid.y").write_text("missing();", encoding="utf-8")
        (self.app / "exits.y").write_text("#include <process.y>\nexit_process(7);", encoding="utf-8")
        (self.app / "yproject.toml").write_text(
            '[tests.runtime]\nsource="exits.y"\nstatus=7\n'
            '[tests.invalid]\nsource="invalid.y"\nstatus=1\n',
            encoding="utf-8",
        )
        runtime = self.cli("test", "runtime", "--json")
        self.assertEqual(runtime.returncode, 0, runtime.stderr)
        invalid = self.cli("test", "invalid", "--json")
        self.assertEqual(invalid.returncode, 1)
        self.assertIn("compilation failed", json.loads(invalid.stdout)[0]["failures"][0])
        listed = self.cli("test", "--list", "--json")
        self.assertEqual(json.loads(listed.stdout), ["runtime", "invalid"])
        described = self.cli("test", "--describe")
        self.assertEqual(described.returncode, 0, described.stderr)
        self.assertEqual(json.loads(described.stdout), [
            {"name": "runtime", "source": str((self.app / "exits.y").resolve()), "target": "vm"},
            {"name": "invalid", "source": str((self.app / "invalid.y").resolve()), "target": "vm"},
        ])
        parallel = self.cli("test", "--jobs", "2", "--json", "--junit", "reports/results.xml")
        self.assertEqual(parallel.returncode, 1)
        self.assertEqual([(item["name"], item["passed"]) for item in json.loads(parallel.stdout)],
                         [("runtime", True), ("invalid", False)])
        report = ElementTree.parse(self.app / "reports" / "results.xml").getroot()
        self.assertEqual((report.get("tests"), report.get("failures")), ("2", "1"))
        runtime_case, invalid_case = report.findall("testcase")
        self.assertEqual(runtime_case.get("name"), "runtime")
        self.assertIsNone(runtime_case.find("failure"))
        self.assertEqual(invalid_case.get("name"), "invalid")
        failure = invalid_case.find("failure")
        self.assertIn("compilation failed", failure.get("message"))
        self.assertIn("invalid.y", failure.text)
        with (self.app / "yproject.toml").open("a", encoding="utf-8") as manifest:
            manifest.write('\n[tests."case[1]"]\nsource="exits.y"\nstatus=7\n[tests.case1]\nsource="invalid.y"\n')
        literal = self.cli("test", "--exact", "--json", "--", "case[1]")
        self.assertEqual(literal.returncode, 0, literal.stderr)
        self.assertEqual(json.loads(literal.stdout), [{"name": "case[1]", "passed": True, "failures": []}])

    def test_project_tests_can_reuse_the_active_project_source(self):
        main = self.app / "default program.y"
        alternative = self.app / "alt program.y"
        other = self.app / "explicit.y"
        for path, output in ((main, "main"), (alternative, "alternate"), (other, "other")):
            path.write_text(f'out("{output}");\n', encoding="utf-8")
        manifest = self.app / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="default program.y"\n'
            '[profiles.alt.project]\nsource="alt program.y"\n'
            f'[tests.default]\nstdout="main"\ntimeout={60 * _CLI_TIMEOUT_SCALE}\n'
            f'[tests.explicit]\nsource="explicit.y"\nstdout="other"\ntimeout={60 * _CLI_TIMEOUT_SCALE}\n'
            '[tests.invalid]\nsource=""\n',
            encoding="utf-8",
        )

        result = self.cli("test", "default", "explicit", "--jobs", "2", "--json", timeout=90)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual([(case["name"], case["passed"]) for case in json.loads(result.stdout)],
                         [("default", True), ("explicit", True)])

        described = self.cli("test", "--build-profile", "alt", "--describe")
        self.assertEqual((described.returncode, described.stderr), (0, ""))
        self.assertEqual([case["source"] for case in json.loads(described.stdout)],
                         [str(alternative), str(other), None])
        changed = self.cli("test", "default", "--build-profile", "alt", "--json", timeout=90)
        self.assertEqual(changed.returncode, 1, changed.stderr)
        self.assertIn("got 'alternate'", json.loads(changed.stdout)[0]["failures"][0])
        invalid = self.cli("test", "invalid", "--json")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn("tests.invalid.source must be a source path", invalid.stdout)

        manifest.write_text('[tests.missing]\nstdout="main"\n', encoding="utf-8")
        missing = self.cli("test", "--json")
        self.assertEqual(missing.returncode, 1, missing.stderr)
        self.assertIn("tests.missing.source must be a source path", missing.stdout)

    def test_project_tests_compare_binary_fixtures_and_protect_report_inputs(self):
        source = self.app / "streams.y"
        source.write_text(
            '#include <stdio.y>\n'
            'int main(){out(read_char());out(13);out(read_char());'
            'int diagnostic[256];diagnostic[0]=90;diagnostic[1]=13;diagnostic[2]=0;'
            'write_text_stream(diagnostic,3,2);return 7;}',
            encoding="utf-8",
        )
        fixtures = self.app / "数据 samples"
        fixtures.mkdir()
        (fixtures / "input.raw").write_bytes("梨\0\n".encode("utf-8"))
        stdout = fixtures / "output.raw"
        correct = "梨\r\0".encode("utf-8")
        stdout.write_bytes(correct)
        (fixtures / "error.raw").write_bytes(b"Z\r")
        manifest = self.app / "yproject.toml"
        configuration = (
            '[tests.streams]\nsource="streams.y"\nstatus=7\n'
            'stdin_file="数据 samples/input.raw"\nstdout_file="数据 samples/output.raw"\n'
            'stderr_file="数据 samples/error.raw"\n'
            '[tests.text]\nsource="streams.y"\nstatus=7\nstdin="梨\\u0000\\n"\n'
            'stdout="梨\\n\\u0000"\nstderr="Z\\n"\n'
        )
        manifest.write_text(configuration, encoding="utf-8")
        success = self.cli("test", "--jobs", "2", "--json")
        self.assertEqual(success.returncode, 0, success.stderr or success.stdout)
        self.assertEqual([case["passed"] for case in json.loads(success.stdout)], [True, True])
        for forbidden in (manifest, source, stdout):
            original = forbidden.read_bytes()
            with self.subTest(forbidden=forbidden):
                refused = self.cli("test", "streams", "--junit", forbidden)
                self.assertEqual(refused.returncode, 1, refused.stderr)
                self.assertIn("JUnit report would overwrite a project input", refused.stderr)
                self.assertEqual(forbidden.read_bytes(), original)

        stdout.write_bytes(correct.replace(b"\r", b"\n"))
        wrong = self.cli("test", "streams", "--json", "--junit", "reports/binary.xml")
        self.assertEqual(wrong.returncode, 1, wrong.stderr)
        diagnostic = json.loads(wrong.stdout)[0]["failures"][0]
        self.assertIn("stdout differs at byte 3", diagnostic)
        self.assertIn(r"expected b'\n\x00'", diagnostic)
        self.assertIn(r"got b'\r\x00'", diagnostic)
        report = ElementTree.parse(self.app / "reports/binary.xml").getroot()
        self.assertIn(diagnostic, report.find("testcase/failure").text)

        stdout.write_bytes(correct[:-1])
        short = self.cli("test", "streams", "--json")
        self.assertIn("stdout differs at byte 4", json.loads(short.stdout)[0]["failures"][0])

    def test_project_tests_locate_text_differences_beyond_a_shared_prefix(self):
        (self.app / "long.y").write_text(
            'out("准备\\n"); for(int i=0;i<400;i+=1) { out("梨"); } out("乙");\n',
            encoding="utf-8",
        )
        prefix = "准备\n" + "梨" * 400
        expected = {"different": prefix + "甲", "extra": prefix, "shorter": prefix + "乙🍐"}
        (self.app / "yproject.toml").write_text("".join(
            f'[tests.{name}]\nsource="long.y"\nstdout={json.dumps(output, ensure_ascii=False)}\n'
            f'timeout={60 * _CLI_TIMEOUT_SCALE}\n'
            for name, output in expected.items()
        ), encoding="utf-8")

        result = self.cli("test", "--json", "--junit", "results.xml", timeout=90)
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        different, extra, shorter = [case["failures"][0] for case in json.loads(result.stdout)]
        self.assertIn("stdout differs at line 2, column 401", different)
        self.assertIn("甲'", different)
        self.assertIn("乙'", different)
        self.assertIn("stdout differs at line 2, column 401", extra)
        self.assertIn("乙'", extra)
        self.assertIn("stdout differs at line 2, column 402", shorter)
        self.assertIn("🍐'", shorter)
        self.assertLess(max(map(len, (different, extra, shorter))), 200)
        report = ElementTree.parse(self.app / "results.xml").getroot()
        self.assertEqual([failure.text for failure in report.findall("testcase/failure")],
                         [different, extra, shorter])

    def test_project_tests_validate_fixture_settings_before_compiling(self):
        manifest = self.app / "yproject.toml"
        cases = (
            ("conflict", 'stdin=""\nstdin_file="input.bin"', "both stdin and stdin_file"),
            ("parent", 'stdout_file="../expected.bin"', "invalid stdout_file"),
            ("missing", 'stderr_file="missing/expected.bin"', "could not read"),
            ("invalid", "stdout_file=18", "invalid stdout_file"),
        )
        manifest.write_text("".join(f'[tests.{name}]\nsource="absent.y"\n{settings}\n'
                                    for name, settings, _ in cases), encoding="utf-8")
        result = self.cli("test", "--jobs", "4", "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        reported = json.loads(result.stdout)
        for (name, _, message), actual in zip(cases, reported, strict=True):
            with self.subTest(name=name):
                self.assertEqual((actual["name"], actual["passed"]), (name, False))
                self.assertIn(message, actual["failures"][0])

    def test_project_tests_report_non_string_targets_as_case_errors(self):
        (self.app / "correct.y").write_text("out(65);\n", encoding="utf-8")
        (self.app / "yproject.toml").write_text(
            '[tests.array]\nsource="missing.y"\ntarget=[]\n'
            '[tests.table]\nsource="missing.y"\ntarget={vm=true}\n'
            '[tests.valid]\nsource="correct.y"\nstdout="A"\n', encoding="utf-8",
        )
        expected = [
            {"name": name, "passed": False, "failures": [f"tests.{name}.target must be vm, native, or both"]}
            for name in ("array", "table")
        ]
        expected.append({"name": "valid", "passed": True, "failures": []})
        for report in ((), ("--coverage", "coverage.info")):
            with self.subTest(report=report):
                result = self.cli("test", "--jobs", "3", "--json", *report)
                self.assertEqual((result.returncode, result.stderr), (1, ""))
                self.assertEqual(json.loads(result.stdout), expected)

    def _stage_blocking_test_process(self):
        script = self.app / "blocking process.py"
        script.write_text(
            'from pathlib import Path\n'
            'import fcntl, os, subprocess, sys, time\n'
            'label, *arguments = sys.argv[1:]\n'
            'child = arguments == ["--child"]\n'
            'role = "child" if child else "parent"\n'
            'with open(f"{label}-{role}.lock", "w") as lock:\n'
            '    fcntl.flock(lock, fcntl.LOCK_EX)\n'
            '    if child:\n'
            '        Path(f"{label}-ready").write_text(f"{os.getpid()} {os.getpgrp()}", encoding="ascii")\n'
            '    else:\n'
            '        subprocess.Popen([sys.executable, __file__, label, "--child"],\n'
            '                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
            '    time.sleep(45)\n',
            encoding="ascii",
        )
        return script

    def _write_blocking_compiler(self, fixture, label):
        compiler = self.app / "blocking-gcc"
        compiler.write_text(f'#!/bin/sh\nexec {quote(sys.executable)} {quote(str(fixture))} {label} "$@"\n',
                            encoding="utf-8")
        compiler.chmod(0o755)

    def _write_process_case(self, name, arguments, statement):
        argv = json.dumps(arguments, ensure_ascii=False)
        (self.app / f"{name}.y").write_text(
            'import std.process as process;\n'
            'result::Status main() {\n'
            f'    text argv[{len(arguments)}]={argv};\n'
            '    using auto task=process::run(argv,25000,32)?;\n'
            f'    {statement}\n'
            '    return result::success();\n'
            '}\n', encoding="utf-8",
        )

    def _assert_test_process_stopped(self, label):
        import fcntl

        self.assertTrue((self.app / f"{label}-ready").exists(), "the fixture child never started")
        for role in ("parent", "child"):
            with self.subTest(process=role), (self.app / f"{label}-{role}.lock").open("r+b") as lock:
                deadline = monotonic() + 2
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if monotonic() >= deadline:
                            self.fail(f"the {label} fixture {role} survived the test timeout")
                        sleep(0.02)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_project_compilation_timeouts_stop_native_toolchain_descendants(self):
        fixture = self._stage_blocking_test_process()
        (self.app / "main.y").write_text("out(65);\n", encoding="utf-8")
        for label, native_timeout in (("default", ""), ("case", "timeout=30\n"), ("compiler", "timeout=2\n")):
            with self.subTest(limit=label):
                self._write_blocking_compiler(fixture, label)
                (self.app / "yproject.toml").write_text(
                    '[native]\ncompiler="./blocking-gcc"\n' + native_timeout
                    + '[tests.build]\nsource="main.y"\ntarget="native"\ntimeout=8\n'
                    '[tests.side]\nsource="main.y"\nstdout="A"\n', encoding="utf-8",
                )
                completed = self.cli("test", "--jobs", "2", "--json")
                self.assertEqual((completed.returncode, completed.stderr), (1, ""))
                result, side = json.loads(completed.stdout)
                self.assertEqual(side, {"name": "side", "passed": True, "failures": []})
                self.assertFalse(result["passed"])
                if label == "compiler":
                    self.assertIn("C toolchain timed out after 2 seconds", "\n".join(result["failures"]))
                else:
                    self.assertEqual(result["failures"], ["compilation timed out after 8 seconds"])
                self._assert_test_process_stopped(label)

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires a Linux native ABI probe")
    def test_project_timeout_stops_the_native_abi_probe(self):
        from src.native import host_target

        self._write_blocking_compiler(self._stage_blocking_test_process(), "probe")
        (self.app / "main.y").write_text("out(65);\n", encoding="utf-8")
        (self.app / "yproject.toml").write_text(
            '[native]\ncompiler="./blocking-gcc"\n'
            f'[native.targets.{host_target()}-musl]\noptimization="0"\n'
            '[tests.build]\nsource="main.y"\ntarget="native"\ntimeout=4\n', encoding="utf-8",
        )
        completed = self.cli("test", "--json")
        self.assertEqual((completed.returncode, completed.stderr), (1, ""))
        self.assertEqual(json.loads(completed.stdout), [
            {"name": "build", "passed": False, "failures": ["compilation timed out after 4 seconds"]},
        ])
        self._assert_test_process_stopped("probe")

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_project_execution_timeout_stops_descendants_and_preserves_parallel_results(self):
        fixture = self._stage_blocking_test_process()
        case_timeout = 24
        self._write_process_case("blocked", [sys.executable, str(fixture), "runtime"], "out(65);")
        payload = b"a0123456789\n" * 12000
        (self.app / "payload.txt").write_bytes(payload)
        self._write_process_case("healthy", [sys.executable, "-c", f"import time; time.sleep({case_timeout + 1})"],
                                 f"for(int i=0;i<{len(payload)};i++) {{ out(in()); }}")
        (self.app / "ignores.y").write_text("out(66);\n", encoding="utf-8")
        (self.app / "yproject.toml").write_text(
            f'[tests.blocked]\nsource="blocked.y"\ntimeout={case_timeout}\n'
            '[tests.healthy]\nsource="healthy.y"\nstdin_file="payload.txt"\nstdout_file="payload.txt"\n'
            '[tests.ignores]\nsource="ignores.y"\nstdin_file="payload.txt"\nstdout="B"\n',
            encoding="utf-8",
        )
        completed = self.cli("test", "--jobs", "2", "--json", "--junit", "cases.xml", "--coverage", "cases.info",
                             timeout=85)
        self.assertEqual((completed.returncode, completed.stderr), (1, ""))
        self.assertEqual(json.loads(completed.stdout), [
            {"name": "blocked", "passed": False, "failures": [f"timed out after {case_timeout} seconds"]},
            {"name": "healthy", "passed": True, "failures": []},
            {"name": "ignores", "passed": True, "failures": []},
        ])
        report = ElementTree.parse(self.app / "cases.xml").getroot()
        self.assertEqual((report.get("tests"), report.get("failures")), ("3", "1"))
        self.assertIn("healthy.y", (self.app / "cases.info").read_text(encoding="utf-8"))
        self._assert_test_process_stopped("runtime")

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_project_interrupt_stops_running_workers_and_cancels_queued_tests(self):
        fixture = self._stage_blocking_test_process()
        (self.app / "pending-stdin.bin").write_bytes(b"p" * 262144)
        names = ("first", "second", "queued")
        self._write_blocking_compiler(fixture, "first")
        (self.app / "first.y").write_text("out(65);\n", encoding="utf-8")
        for name in names[1:]:
            self._write_process_case(name, [sys.executable, str(fixture), name], "out(65);")
        (self.app / "yproject.toml").write_text(
            '[native]\ncompiler="./blocking-gcc"\ntimeout=30\n'
            '[tests.first]\nsource="first.y"\ntarget="native"\n'
            + "".join(f'[tests.{name}]\nsource="{name}.y"\nstdin_file="pending-stdin.bin"\n' for name in names[1:]),
            encoding="utf-8",
        )
        command = [sys.executable, str(ROOT / "main.py"), "test", "--jobs", "2", "--json"]
        worker_groups = {}
        with subprocess.Popen(command, cwd=self.app, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=True) as test:
            try:
                deadline = monotonic() + 35
                while len(worker_groups) < 2 and monotonic() < deadline:
                    for name in names[:2]:
                        with suppress(OSError, ValueError):
                            pid, group = map(int, (self.app / f"{name}-ready").read_text(encoding="ascii").split())
                            worker_groups[pid] = group
                    if len(worker_groups) < 2:
                        sleep(0.02)
                self.assertEqual(len(worker_groups), 2, "the running cases did not reach their child processes")
                os.killpg(test.pid, signal.SIGINT)
                stdout, stderr = test.communicate(timeout=5)
                self.assertEqual((test.returncode, stdout, stderr), (130, b"", b""))
                self.assertFalse((self.app / "queued-ready").exists())
                for name in names[:2]:
                    self._assert_test_process_stopped(name)
            finally:
                for pid, group in worker_groups.items():
                    if group > 0 and group != os.getpgrp():
                        with suppress(ProcessLookupError):
                            if os.getpgid(pid) == group:
                                os.killpg(group, signal.SIGKILL)
                if test.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(test.pid, signal.SIGKILL)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_doctest_compiler_timeout_stops_descendants(self):
        self._write_blocking_compiler(self._stage_blocking_test_process(), "doctest")
        (self.app / "guide.tex").write_text("% yc-doctest: chapter.y => expected.txt\n", encoding="utf-8")
        (self.app / "chapter.y").write_text("out(65);\n", encoding="utf-8")
        (self.app / "expected.txt").write_text("A", encoding="utf-8")
        result = self.cli("doctest", ".", "--target", "native", "--cc", self.app / "blocking-gcc", "--timeout", "8")
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        self.assertIn("compilation timed out after 8 seconds", result.stdout)
        self._assert_test_process_stopped("doctest")

    @unittest.skipUnless(os.name == "posix", "requires POSIX pipe selection")
    def test_cancellable_test_process_preserves_multiplexed_binary_streams(self):
        from src.native import _run_toolchain

        prefix = bytes(range(256)) * 512
        original = prefix[::-1]
        program = (
            'import sys\n'
            'prefix = bytes(range(256)) * 512\n'
            'sys.stdout.buffer.write(prefix)\n'
            'sys.stdout.buffer.flush()\n'
            'sys.stderr.buffer.write(prefix[::-1])\n'
            'sys.stderr.buffer.flush()\n'
            'sys.stdout.buffer.write(sys.stdin.buffer.read())\n'
            'sys.exit(7)\n'
        )
        result = _run_toolchain([sys.executable, "-c", program], cwd=self.app, stdin=original,
                                timeout=15, cancelled=Event())
        self.assertEqual((result.returncode, result.stdout, result.stderr), (7, prefix + original, original))

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux waitid semantics")
    def test_serial_interrupt_keeps_the_process_group_leader_owned_until_cleanup(self):
        fixture = self.app / "exits before its child.py"
        fixture.write_text('''
from pathlib import Path
import os, time

leader = os.getpid()
if os.fork():
    os._exit(0)
deadline = time.monotonic() + 10
while os.getppid() == leader:
    assert time.monotonic() < deadline
    time.sleep(0.02)
Path('leader-exited').write_text(f'{os.getpid()} {os.getpgrp()}', encoding='ascii')
time.sleep(30)
''', encoding="ascii")
        supervisor = '''
from pathlib import Path
import os, subprocess, sys
from src import native

stop_group = native._stop_process_group
def observe_then_stop(pid):
    try:
        observed = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        Path('cleanup').write_text('still owned' if observed else 'still running', encoding='ascii')
    except ChildProcessError:
        Path('cleanup').write_text('already reaped', encoding='ascii')
    finally:
        stop_group(pid)

native._stop_process_group = observe_then_stop
try:
    completed = native._run_toolchain([sys.executable, sys.argv[1]], stdin=subprocess.DEVNULL, timeout=30)
except KeyboardInterrupt:
    raise SystemExit(130)
sys.stderr.buffer.write(completed.stderr)
raise SystemExit(completed.returncode)
'''
        command = [sys.executable, "-c", supervisor, str(fixture)]
        exited = self.app / "leader-exited"
        environment = os.environ | {"PYTHONPATH": str(ROOT)}
        group = None
        with subprocess.Popen(command, cwd=self.app, env=environment, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=True) as process:
            try:
                deadline = monotonic() + 15
                while group is None and process.poll() is None and monotonic() < deadline:
                    with suppress(OSError, ValueError):
                        child, group = map(int, exited.read_text(encoding="ascii").split())
                    if group is None:
                        sleep(0.02)
                if group is None:
                    if process.poll() is None:
                        process.kill()
                    _, stderr = process.communicate(timeout=5)
                    self.fail(f"the fixture leader did not exit: {stderr.decode(errors='replace')}")
                process.send_signal(signal.SIGINT)
                self.assertEqual(process.communicate(timeout=5), (b"", b""))
                self.assertEqual(process.returncode, 130)
                self.assertEqual((self.app / "cleanup").read_text(encoding="ascii"), "still owned")
            finally:
                if group is not None and group != os.getpgrp():
                    with suppress(ProcessLookupError):
                        if os.getpgid(child) == group:
                            os.killpg(group, signal.SIGKILL)
                if process.poll() is None:
                    process.kill()

    def test_doctest_honors_its_compile_and_run_budget(self):
        (self.app / "guide.tex").write_text("% yc-doctest: chapter.y => expected.txt\n", encoding="utf-8")
        (self.app / "chapter.y").write_text("println(42);\n", encoding="utf-8")
        (self.app / "expected.txt").write_text("42\n", encoding="utf-8")
        timed_out = self.cli("doctest", ".", "--timeout", "0.000001")
        self.assertEqual(timed_out.returncode, 1, timed_out.stderr)
        self.assertIn("compilation timed out", timed_out.stdout)
        self.assertIn("0/1 examples passed", timed_out.stdout)
        for invalid in ("0", "-1", "nan", "inf"):
            with self.subTest(timeout=invalid):
                result = self.cli("doctest", ".", "--timeout", invalid)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--timeout must be positive and finite", result.stderr)
        enough_time = self.cli("doctest", ".", "--timeout", "60", timeout=75)
        self.assertEqual(enough_time.returncode, 0, enough_time.stderr)
        self.assertIn("1/1 examples passed", enough_time.stdout)

    def test_doctest_lists_and_filters_examples_by_relative_path(self):
        guide = self.app / "guide.tex"
        guide.write_text(
            "% yc-doctest: examples/json 值.y => json.txt\n"
            "% yc-doctest: examples/csv.y => csv.txt\n"
            "% yc-doctest: examples/draft.y => draft.txt\n", encoding="utf-8",
        )
        listed = self.cli("doctest", ".", "--list", "--match", "examples/*.y")
        self.assertEqual((listed.returncode, listed.stderr), (0, ""))
        self.assertEqual(listed.stdout.splitlines(), ["examples/json 值.y", "examples/csv.y", "examples/draft.y"])
        self.assertFalse((self.app / "output").exists())

        sources = self.app / "examples"
        sources.mkdir()
        for name, expected in (("json 值", "17"), ("csv", "42")):
            (sources / f"{name}.y").write_text(f"println({expected});\n", encoding="utf-8")
            (self.app / f"{name.split()[0]}.txt").write_text(expected + "\n", encoding="utf-8")
        result = self.cli("doctest", ".", "--match", "examples/json*.y", "--match", "examples/csv.y",
                          "--timeout", str(60 * _CLI_TIMEOUT_SCALE), timeout=120)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout.splitlines(), ["PASS examples/json 值.y", "PASS examples/csv.y", "2/2 examples passed"])

        unmatched = self.cli("doctest", ".", "--match", "missing*.y", "--list")
        self.assertEqual((unmatched.returncode, unmatched.stdout), (1, ""))
        self.assertIn("no marked examples match 'missing*.y'", unmatched.stderr)

    def test_doctest_keeps_the_runtime_cause_when_error_output_has_a_long_prefix(self):
        (self.app / "guide.tex").write_text("% yc-doctest: chapter.y => expected.txt\n", encoding="utf-8")
        (self.app / "expected.txt").write_text("", encoding="utf-8")
        message = "备注 " * 180 + "原因在末尾"
        (self.app / "chapter.y").write_text(f'assert false, "{message}";\n', encoding="utf-8")
        result = self.cli("doctest", ".", "--target", "vm")
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        self.assertIn("expected exit status 0, got 1", result.stdout)
        self.assertIn("原因在末尾", result.stdout)
        self.assertIn("0/1 examples passed", result.stdout)

    def test_doctest_runs_multiple_examples_in_parallel_and_prints_in_document_order(self):
        from unittest.mock import patch

        from src.test_runner import doctest_main

        (self.app / "guide.tex").write_text(
            "% yc-doctest: slow.y => slow.txt\n% yc-doctest: quick.y => quick.txt\n", encoding="utf-8",
        )
        for name, text in (("slow", "slow\n"), ("quick", "quick\n")):
            (self.app / f"{name}.txt").write_text(text, encoding="utf-8")

        quick_finished = Event()

        def execute(_manifest, name, case, _profile, _locked, output, *, cwd, cc, cancelled):
            self.assertTrue(output.is_dir())
            self.assertEqual(cwd, self.app)
            self.assertIsNone(cc)
            self.assertIsNotNone(cancelled)
            self.assertEqual(case["stdout"], name.removesuffix(".y") + "\n")
            if name == "quick.y":
                quick_finished.set()
                return []
            self.assertTrue(quick_finished.wait(4), "the quick example never ran while the first was active")
            return ["wrong output"]

        captured = StringIO()
        with redirect_stdout(captured), patch("src.test_runner._execute", execute):
            status = doctest_main([str(self.app), "--jobs", "2", "--work-dir", str(self.app / "work")])
        self.assertEqual(status, 1)
        self.assertEqual(captured.getvalue().splitlines(),
                         ["FAIL slow.y", "  wrong output", "PASS quick.y", "1/2 examples passed"])
        self.assertEqual(list((self.app / "work").iterdir()), [])

        invalid = self.cli("doctest", ".", "--jobs", "0")
        self.assertEqual((invalid.returncode, invalid.stdout), (2, ""))
        self.assertIn("--jobs requires a positive number", invalid.stderr)

    def test_test_listing_writes_utf8_with_an_ascii_process_locale(self):
        source = self.app / "源码 😀.y"
        source.write_text("outnum(42);\n", encoding="utf-8")
        (self.app / "yproject.toml").write_text(f'[tests.sample]\nsource="{source.name}"\n', encoding="utf-8")
        result = subprocess.run([sys.executable, str(ROOT / "main.py"), "test", "--describe", "--json"],
                                cwd=self.app, capture_output=True, encoding="utf-8", timeout=30,
                                env=os.environ | {"PYTHONIOENCODING": "ascii"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)[0]["source"], str(source.resolve()))

    def test_watch_reruns_selected_tests_when_a_dependency_changes(self):
        library = self.library("shared", "int current(){return 7;}")
        source = library / "lib" / "shared.y"
        (self.app / "main.y").write_text('#include <shared.y>\noutnum(current());', encoding="utf-8")
        manifest = self.app / "yproject.toml"
        configuration = (
            '[dependencies]\nshared={path="../shared"}\n'
            '[tests.smoke]\nsource="main.y"\nstdout="7"\n'
        )
        manifest.write_text(configuration, encoding="utf-8")
        report = self.app / "results.y"
        process = subprocess.Popen([sys.executable, str(ROOT / "main.py"), "test", "smoke", "--watch", "--json",
                                    "--junit", str(report)],
                                   cwd=self.app, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8")
        updates = Queue()

        def receive():
            for line in process.stdout:
                updates.put(json.loads(line)[0])

        reader = Thread(target=receive, daemon=True)
        reader.start()
        try:
            self.assertEqual(updates.get(timeout=10), {"name": "smoke", "passed": True, "failures": []})
            with self.assertRaises(Empty):
                updates.get(timeout=3)
            source.write_text("int current(){return 9;}", encoding="utf-8")
            failure = updates.get(timeout=10)
            self.assertFalse(failure["passed"])
            self.assertIn("got '9'", failure["failures"][0])
            self.assertEqual(ElementTree.parse(report).getroot().get("failures"), "1")
            manifest.write_text(configuration.replace('stdout="7"', 'stdout="9"'), encoding="utf-8")
            self.assertTrue(updates.get(timeout=10)["passed"])
            self.assertEqual(ElementTree.parse(report).getroot().get("failures"), "0")
            manifest.write_text(configuration.replace('stdout="7"', 'stdout_file="stdout.capture"'), encoding="utf-8")
            self.assertIn("could not read", updates.get(timeout=10)["failures"][0])
            expected = self.app / "stdout.capture"
            expected.write_bytes(b"9")
            self.assertTrue(updates.get(timeout=10)["passed"])
            expected.write_bytes(b"8")
            self.assertIn("differs at byte 0", updates.get(timeout=10)["failures"][0])
        finally:
            process.terminate()
            process.wait(timeout=5)
            reader.join(timeout=5)
            process.stdout.close()
            process.stderr.close()

    def test_watch_tracks_included_files_outside_the_project_and_recovers_after_removal(self):
        helper = self.root / "external" / ".fixtures"
        helper.mkdir(parents=True)
        (helper / "bridge.inc").write_text('#include "value.data"\n', encoding="utf-8")
        value = helper / "value.data"
        initial = "#define SCORE 7\n"
        value.write_text(initial, encoding="utf-8")
        (self.app / "main.y").write_text(
            '#include "../external/.fixtures/bridge.inc"\noutnum(SCORE);\n', encoding="utf-8"
        )
        (self.app / "yproject.toml").write_text(
            '[project]\nstrict_includes=true\n[tests.score]\nsource="main.y"\nstdout="7"\n'
            f'timeout={60 * _CLI_TIMEOUT_SCALE}\n',
            encoding="utf-8",
        )
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "main.py"), "test", "--watch", "--json"],
            cwd=self.app, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        updates = Queue()

        def receive():
            for line in process.stdout:
                updates.put(json.loads(line)[0])

        reader = Thread(target=receive, daemon=True)
        reader.start()
        try:
            budget = 20 * _CLI_TIMEOUT_SCALE
            self.assertTrue(updates.get(timeout=budget)["passed"])
            value.write_text("#define SCORE 9\n", encoding="utf-8")
            changed = updates.get(timeout=budget)
            self.assertFalse(changed["passed"])
            self.assertIn("got '9'", changed["failures"][0])
            value.unlink()
            missing = updates.get(timeout=budget)
            self.assertFalse(missing["passed"])
            self.assertIn("value.data", "\n".join(missing["failures"]))
            value.write_text(initial, encoding="utf-8")
            self.assertTrue(updates.get(timeout=budget)["passed"])
            (self.app / "main.y").write_text("outnum(7);\n", encoding="utf-8")
            self.assertTrue(updates.get(timeout=budget)["passed"])
            value.write_text("#define SCORE 31\n", encoding="utf-8")
            with self.assertRaises(Empty):
                updates.get(timeout=6 * _CLI_TIMEOUT_SCALE)
        finally:
            process.terminate()
            process.wait(timeout=5)
            reader.join(timeout=5)
            process.stdout.close()
            process.stderr.close()

    def test_watch_ignores_the_declared_project_output_written_by_a_case(self):
        output = self.app / "generated.c"
        if os.name == "posix":
            output.symlink_to(self.app / "published.c")
        manifest = self.app / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="../program.y"\ntarget="c"\noutput="generated.c"\n'
            '[tests.generation]\nsource="generation.y"\nstdout="A"\n', encoding="utf-8",
        )
        program = self.root / "program.y"
        source = "int main() { return 0; }\n"
        program.write_text(source, encoding="utf-8")
        driver = [sys.executable, str(ROOT / "main.py")]
        build = [*driver, "--project", str(manifest)]
        check = 'if(task.status()!=0) { return result::failure_with(1,"generation failed"); } '
        self._write_process_case("generation", build, check + "out(65);")
        process = subprocess.Popen([*driver, "test", "--watch", "--json"], cwd=self.app,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        updates = Queue()

        def receive():
            for line in process.stdout:
                updates.put(json.loads(line)[0])

        reader = Thread(target=receive, daemon=True)
        reader.start()
        try:
            self.assertTrue(updates.get(timeout=45)["passed"])
            self.assertTrue(output.is_file())
            with self.assertRaises(Empty):
                updates.get(timeout=4)
            program.write_text("int main( {\n", encoding="utf-8")
            changed = updates.get(timeout=45)
            self.assertFalse(changed["passed"])
            self.assertIn("generation failed", "\n".join(changed["failures"]))
            program.write_text(source, encoding="utf-8")
            self.assertTrue(updates.get(timeout=45)["passed"])
            with self.assertRaises(Empty):
                updates.get(timeout=4)
        finally:
            process.terminate()
            process.wait(timeout=5)
            reader.join(timeout=5)
            process.stdout.close()
            process.stderr.close()

    def test_bundle_is_reproducible_and_installs_local_and_transitive_sources(self):
        core = self.library("core", "int raw(int value){return value*4;}")
        measure = self.library("measure", '#include <core.y>\nint score(int value){return raw(value)+1;}',
                               '\n[dependencies]\ncore={path="../core",version="1.2.0"}\n')
        bundle = self.app / "measure.ylib"
        for output in (bundle, self.app / "repacked.ylib"):
            packed = self.cli("lib", "pack", "--project", measure, "-o", output)
            self.assertEqual(packed.returncode, 0, packed.stderr)
        self.assertEqual(bundle.read_bytes(), (self.app / "repacked.ylib").read_bytes())
        report = self.library("report", '#include <core.y>\nint report(int value){return raw(value)-1;}',
                              '\n[dependencies]\ncore={path="../core",version="1.2.0"}\n')
        report_bundle = self.app / "report.ylib"
        self.assertEqual(self.cli("lib", "pack", "--project", report, "-o", report_bundle).returncode, 0)

        manifest = self.app / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\nstrict_includes=true\n', encoding="utf-8")
        (self.app / "main.y").write_text('#include <measure.y>\n#include <report.y>\noutnum(score(5)+report(2));',
                                         encoding="utf-8")
        for _ in range(2):
            installed = self.cli("lib", "add", bundle)
            self.assertEqual((installed.returncode, installed.stdout), (0, "measure 1.2.0\n"), installed.stderr)
        installed = self.cli("lib", "add", report_bundle)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        listed = self.cli("lib", "list", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        libraries = json.loads(listed.stdout)
        self.assertEqual([library["name"] for library in libraries], ["measure", "report", "core"])
        self.assertTrue(all(Path(library["manifest"]).is_relative_to(self.app / ".y") for library in libraries))
        self.assertEqual(self.cli("lib", "lock").returncode, 0)
        (core / "lib" / "core.y").write_text("int raw(int value){return value*5;}", encoding="utf-8")
        result = self.cli("--locked")
        self.assertEqual((result.returncode, result.stdout), (0, "28"), result.stderr)

        restored = self.root / "restored project"
        restored.mkdir()
        originals = {name: (self.app / name).read_bytes() for name in ("main.y", "yproject.toml", "y.lock.json")}
        for name, contents in originals.items():
            (restored / name).write_bytes(contents)
        missing = self.cli("lib", "sync", "--project", restored, "--bundle", bundle)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("provide the locked bundles", missing.stderr)
        self.assertIn("report", missing.stderr)
        wrong = self.app / "unlocked.ylib"
        self.assertEqual(self.cli("lib", "pack", "--project", measure, "-o", wrong).returncode, 0)
        rejected = self.cli("lib", "sync", "--project", restored, "--bundle", bundle, "--bundle", wrong)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("does not match any bundle", rejected.stderr)
        self.assertFalse((restored / ".y" / "libraries").exists())
        synced = self.cli("lib", "sync", "--project", restored, "--bundle", report_bundle, "--bundle", bundle)
        self.assertEqual(synced.returncode, 0, synced.stderr)
        self.assertEqual(self.cli("lib", "sync", "--project", restored).returncode, 0)
        rebuilt = self.cli("--project", restored, "--locked")
        self.assertEqual((rebuilt.returncode, rebuilt.stdout), (0, "28"), rebuilt.stderr)
        self.assertEqual({name: (restored / name).read_bytes() for name in originals}, originals)

        installed_core = Path(libraries[2]["manifest"]).parent / "lib" / "core.y"
        installed_core.write_text("int raw(int value){return value*9;}", encoding="utf-8")
        failed = self.cli("lib", "add", report_bundle)
        self.assertEqual(failed.returncode, 1)
        self.assertIn("checksum mismatch", failed.stderr)
        self.assertEqual(self.cli("lib", "check").returncode, 1)

    def test_update_and_remove_preserve_manifest_forms_and_recheck_the_lock(self):
        self.library("panel", "int revision(){return 12;}")
        latest = self.library("panel-next", "int revision(){return 20;}")
        (latest / "lib" / "panel-next.y").rename(latest / "lib" / "panel.y")
        (latest / "yproject.toml").write_text('[library]\nname="panel"\nversion="2.0.0"\n', encoding="utf-8")
        self.library("style", "int bonus(){return 1;}")
        manifest = self.app / "yproject.toml"
        (self.app / "app.y").write_text('#include <panel.y>\n#include <style.y>\noutnum(revision()+bonus());',
                                        encoding="utf-8")
        panel = '{path="../panel",version="1.2.0"}'
        style = '{path="../style",version="1.2.0"}'
        original_manifests = (
            f'dependencies = {{panel={panel}, style={style}}} # dependencies retained\r\n'
            '[project]\r\nsource="app.y"\r\n',
            '[project]\r\nsource="app.y"\r\n[dependencies]\r\n'
            f'panel={panel} # current panel\r\nstyle={style} # dependencies retained\r\n',
            '[dependencies."panel"]\r\npath="../panel"\r\nversion="1.2.0"\r\n'
            '# dependencies retained\r\n[dependencies.style]\r\npath="../style"\r\n'
            '[project]\r\nsource="app.y"\r\n',
            '"dependencies" . "panel" . path = "../panel" # current path\r\n'
            'dependencies.panel.version = "1.2.0"\r\n'
            f"dependencies.'style' = {style} # dependencies retained\r\n"
            '[project]\r\nsource="app.y"\r\n',
            '[project]\r\nsource="app.y"\r\n[dependencies]\r\n'
            "'panel'.path='../panel'\r\n"
            f'panel.version="1.2.0" # old version\r\nstyle={style} # dependencies retained\r\n',
        )
        for original in original_manifests:
            with self.subTest(manifest=original):
                manifest.write_bytes(("\ufeff" + original).encode("utf-8"))
                self.assertEqual(self.cli("lib", "lock").returncode, 0)
                denied = self.cli("lib", "add", latest)
                self.assertEqual(denied.returncode, 1)
                self.assertIn("--update", denied.stderr)
                self.assertEqual(manifest.read_bytes(), ("\ufeff" + original).encode("utf-8"))
                updated = self.cli("lib", "add", latest, "--update")
                self.assertEqual((updated.returncode, updated.stdout), (0, "panel 2.0.0\n"), updated.stderr)
                self.assertEqual(self.cli("lib", "check").returncode, 1)
                self.assertEqual(self.cli("lib", "lock").returncode, 0)
                program = self.cli("--locked")
                self.assertEqual((program.returncode, program.stdout), (0, "21"), program.stderr)
                removed = self.cli("lib", "remove", "panel")
                self.assertEqual(removed.returncode, 0, removed.stderr)
                listed = self.cli("lib", "list", "--json")
                self.assertEqual([item["name"] for item in json.loads(listed.stdout)], ["style"])
                self.assertIn(b"# dependencies retained\r\n", manifest.read_bytes())
                self.assertTrue(manifest.read_bytes().startswith(b"\xef\xbb\xbf"))
                manifest.write_bytes(("\ufeff" + original).encode("utf-8"))
                removed = self.cli("lib", "remove", "panel")
                self.assertEqual(removed.returncode, 0, removed.stderr)
                self.assertIn(b"# dependencies retained\r\n", manifest.read_bytes())

    def test_repair_requires_the_locked_bundle_and_preserves_modified_library(self):
        from src.library_bundle import bundle_digest, pack_library

        example = self.library("report", "int total(){return 42;}")
        package = pack_library(example / "yproject.toml", self.root / "report.ylib")
        digest = bundle_digest(package)
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\n', encoding="utf-8")
        (self.app / "main.y").write_text('#include <report.y>\nprintln(total());\n', encoding="utf-8")
        self.assertEqual(self.cli("lib", "add", package).returncode, 0)
        self.assertEqual(self.cli("lib", "lock").returncode, 0)
        locks = [(self.app / name).read_bytes() for name in ("yproject.toml", "y.lock.json")]
        installed = self.app / ".y" / "libraries" / digest
        program = installed / "lib" / "report.y"
        original = program.read_bytes()
        altered = b"int total(){return 99;}"
        program.write_bytes(altered)

        refused = self.cli("lib", "sync", "--bundle", package)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("checksum mismatch", refused.stderr)
        self.assertEqual(program.read_bytes(), altered)

        fake = self.root / "other.ylib"
        fake.write_bytes(package.read_bytes() + b"modified archive")
        rejected = self.cli("lib", "sync", "--repair", "--bundle", fake)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("does not match any bundle", rejected.stderr)
        self.assertEqual(program.read_bytes(), altered)
        (installed / "notes.txt").write_text("keep my notes", encoding="utf-8")

        repaired = self.cli("sync", "--repair", "--from-directory", self.root)
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertIn("Saved modified library to", repaired.stdout)
        self.assertEqual(program.read_bytes(), original)
        self.assertFalse((installed / "notes.txt").exists())
        backups = self.app / ".y" / "library-backups"
        [saved] = list(backups.glob("*/contents"))
        self.assertEqual((saved / "lib" / "report.y").read_bytes(), altered)
        self.assertEqual((saved / "notes.txt").read_text(encoding="utf-8"), "keep my notes")
        self.assertEqual([(self.app / name).read_bytes() for name in ("yproject.toml", "y.lock.json")], locks)
        self.assertEqual(bundle_digest(package), digest)
        ran = self.cli("run", "--locked")
        self.assertEqual((ran.returncode, ran.stdout), (0, "42\n"), ran.stderr)

        repeated = self.cli("lib", "sync", "--repair", "--bundle", package)
        self.assertEqual((repeated.returncode, repeated.stdout), (0, ""), repeated.stderr)
        self.assertEqual(list(backups.glob("*/contents")), [saved])

        program.unlink()
        mirror = self.root / "repair mirror"
        mirror.mkdir()
        (mirror / f"{digest}.ylib").write_bytes(package.read_bytes())
        requests = []

        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                super().do_GET()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=mirror)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                index = f"http://127.0.0.1:{server.server_port}"
                online = self.cli("lib", "sync", "--repair", "--index", index)
                self.assertEqual(online.returncode, 0, online.stderr)
                self.assertIn("Saved modified library to", online.stdout)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(requests, [f"/{digest}.ylib"])
        self.assertEqual(program.read_bytes(), original)
        self.assertEqual(len(list(backups.glob("*/contents"))), 2)
        self.assertEqual((self.app / "y.lock.json").read_bytes(), locks[1])

    def test_repair_restores_previous_library_if_publication_fails(self):
        from unittest.mock import patch

        from src.library_bundle import bundle_digest, install_bundle, pack_library

        library = self.library("report", "int report(){return 42;}")
        archive = pack_library(library / "yproject.toml", self.root / "report.ylib")
        project = self.app / "yproject.toml"
        manifest = install_bundle(project, archive)
        changed = manifest.parent / "lib" / "report.y"
        changed.write_text("int report(){return 99;}", encoding="utf-8")
        original_rename = Path.rename

        def fail_publication(path, destination):
            if path.name == "files" and destination == manifest.parent:
                raise PermissionError("simulated locked installed path")
            return original_rename(path, destination)

        repairs = []
        with patch.object(Path, "rename", fail_publication):
            with self.assertRaisesRegex(PermissionError, "simulated locked installed path"):
                install_bundle(project, archive, expected_digest=bundle_digest(archive), repairs=repairs)
        self.assertEqual(changed.read_text(encoding="utf-8"), "int report(){return 99;}")
        self.assertEqual(repairs, [])
        self.assertEqual(list((self.app / ".y" / "library-backups").iterdir()), [])

    def test_repair_preserves_installed_files_if_its_lock_cannot_be_opened(self):
        from src.library_bundle import bundle_digest, install_bundle, pack_library

        report = self.library("report", "int report(){return 42;}")
        archive = pack_library(report / "yproject.toml", self.root / "report.ylib")
        project = self.app / "yproject.toml"
        manifest = install_bundle(project, archive)
        installed = manifest.parent
        source = installed / "lib" / "report.y"
        altered = b"int report(){return 99;}"
        source.write_bytes(altered)
        lock = installed.with_suffix(".lock")
        lock.unlink()
        lock.mkdir()

        repairs = []
        with self.assertRaises(OSError):
            install_bundle(project, archive, expected_digest=bundle_digest(archive), repairs=repairs)
        self.assertEqual(source.read_bytes(), altered)
        self.assertEqual(repairs, [])
        self.assertFalse((self.app / ".y" / "library-backups").exists())

    def test_concurrent_library_repairs_preserve_one_backup_and_the_existing_lock(self):
        from src.library_bundle import bundle_digest, pack_library

        report = self.library("report", "int report(){return 42;}")
        archive = pack_library(report / "yproject.toml", self.root / "report.ylib")
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\n', encoding="utf-8")
        (self.app / "main.y").write_text('#include <report.y>\nprintln(report());\n', encoding="utf-8")
        added = self.cli("lib", "add", archive)
        self.assertEqual(added.returncode, 0, added.stderr)
        locked = self.cli("lib", "lock")
        self.assertEqual(locked.returncode, 0, locked.stderr)
        lock = self.app / "y.lock.json"
        previous_lock = lock.read_bytes()
        source = self.app / ".y" / "libraries" / bundle_digest(archive) / "lib" / "report.y"
        original = source.read_bytes()
        altered = b"int report(){return 99;}"
        source.write_bytes(altered)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.cli, "lib", "sync", "--repair", "--bundle", archive) for _ in range(2)]
            results = [job.result() for job in jobs]
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sum("Saved modified library to" in result.stdout for result in results), 1)
        self.assertEqual(source.read_bytes(), original)
        [backup] = (self.app / ".y" / "library-backups").glob("*/contents/lib/report.y")
        self.assertEqual(backup.read_bytes(), altered)
        self.assertEqual(lock.read_bytes(), previous_lock)

    def test_catalog_add_and_upgrade_check_build_compatibility_before_ambiguity(self):
        from src.library_bundle import pack_library
        from src.library_index import export_index

        def package(folder, name, version, source, dependency=""):
            library = self.root / folder
            (library / "lib").mkdir(parents=True)
            (library / "lib" / f"{name}.y").write_text(source, encoding="utf-8")
            manifest = library / "yproject.toml"
            manifest.write_text(f'[library]\nname="{name}"\nversion="{version}"\n' + dependency,
                                encoding="utf-8")
            return manifest

        package("runtime-one", "runtime", "1.0.0", "int runtime(){return 41;}")
        package("runtime-two", "runtime", "2.0.0", "int runtime(){return 80;}")
        versions = (
            ("1.3.0+a-compatible", "one", "1.0.0", 1),
            ("1.3.0+b-compatible", "one", "1.0.0", 2),
            ("1.3.0+z-incompatible", "two", "2.0.0", 3),
            ("1.4.0+a-incompatible", "two", "2.0.0", 4),
            ("1.4.0+b-incompatible", "two", "2.0.0", 5),
        )
        bundles = []
        for version, runtime, requirement, delta in versions:
            dependency = f'[dependencies]\nruntime={{path="../runtime-{runtime}",version="{requirement}"}}\n'
            source = f'#include <runtime.y>\nint transport(){{return runtime()+{delta};}}'
            manifest = package(f"transport-{version}", "transport", version, source, dependency)
            bundles.append(pack_library(manifest, self.root / f"transport-{version}.ylib"))

        mirror = self.root / "build variants"
        export_index(mirror, (bundles[0], *bundles[2:]))
        project = self.app / "yproject.toml"
        project.write_text('[project]\nsource="main.y"\n[dependencies]\n'
                           'runtime={path="../runtime-one",version="1.0.0"}\n', encoding="utf-8")
        (self.app / "main.y").write_text('#include <transport.y>\nprintln(transport());\n', encoding="utf-8")
        lock = self.app / "y.lock.json"

        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=mirror)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                index = f"http://127.0.0.1:{server.server_port}"
                added = self.cli("lib", "add", "transport@^1.0.0", "--index", index)
                self.assertEqual((added.returncode, added.stdout), (0, "transport 1.3.0+a-compatible\n"), added.stderr)
                self.assertEqual(self.cli("lib", "lock").returncode, 0)
                runs = self.cli("run", "--locked")
                self.assertEqual((runs.returncode, runs.stdout), (0, "42\n"), runs.stderr)
                store = self.app / ".y" / "libraries"
                installed = {entry for entry in store.iterdir() if entry.is_dir()}
                self.assertEqual(len(installed), 1)
                previous = project.read_bytes(), lock.read_bytes()

                export_index(mirror, (bundles[1],))
                ambiguous = self.cli("lib", "upgrade", "transport@^1.0.0", "--index", index)
                self.assertEqual(ambiguous.returncode, 1, ambiguous.stderr)
                self.assertIn("multiple builds match transport@1.3.0", ambiguous.stderr)
                self.assertEqual((project.read_bytes(), lock.read_bytes()), previous)
                self.assertEqual({entry for entry in store.iterdir() if entry.is_dir()}, installed)
                exact = self.cli("lib", "upgrade", "transport@1.3.0+b-compatible", "--index", index)
                self.assertEqual((exact.returncode, exact.stdout), (0, "transport 1.3.0+b-compatible\n"), exact.stderr)
                self.assertEqual(self.cli("lib", "lock").returncode, 0)
                runs = self.cli("run", "--locked")
                self.assertEqual((runs.returncode, runs.stdout), (0, "43\n"), runs.stderr)
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_registry_resolves_shared_transitive_ranges_and_restores_the_locked_versions(self):
        mirror = self.root / "mirror"

        def checked(*args):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        def publish(name, version, source, dependencies=""):
            library = self.root / f"{name}-{version}"
            (library / "lib").mkdir(parents=True)
            (library / "lib" / f"{name}.y").write_text(source, encoding="utf-8")
            (library / "yproject.toml").write_text(
                f'[library]\nname="{name}"\nversion="{version}"\n' + dependencies, encoding="utf-8",
            )
            bundle = self.root / f"{library.name}.ylib"
            checked("lib", "pack", "--project", library, "-o", bundle)
            checked("lib", "index", mirror, "--bundle", bundle)
            return bundle

        publish("core", "1.1.0", "int coreValue(){return 41;}")
        publish("core", "1.2.0", "int coreValue(){return 71;}")
        publish("core", "2.0.0", "int coreValue(){return 90;}")
        publish("core", "1.1.9-preview", "int coreValue(){return 99;}")
        bridge_source = '#include <core.y>\nint bridgeValue(){return coreValue()+1;}'
        publish("bridge", "1.1.0", bridge_source, '[dependencies]\ncore={version="^1.0.0"}\n')
        publish("bridge", "1.2.0", bridge_source, '[dependencies]\ncore={version="2.0.0"}\n')
        publish("bridge", "1.3.0", bridge_source, '[dependencies]\nbridge={version="1.3.0"}\n')
        wrapper = publish("wrapper", "1.2.0", '#include <bridge.y>\nint result(){return bridgeValue();}',
                          '[dependencies]\nbridge={version="^1.0.0"}\n')
        publish("report", "1.2.0", "int report(){return 0;}", '[dependencies]\ncore={version=">=1.1.0, <1.2.0"}\n')
        publish("conflict", "1.2.0", "int conflict(){return 0;}", '[dependencies]\ncore={version="2.0.0"}\n')
        manifest = self.app / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="main.y"\nstrict_includes=true\n[dependencies]\nreport={version="1.2.0"}\n',
            encoding="utf-8",
        )
        source = '#include <wrapper.y>\noutnum(result());'
        (self.app / "main.y").write_text(source, encoding="utf-8")
        lock = self.app / "y.lock.json"

        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=mirror)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                index = f"http://127.0.0.1:{server.server_port}"
                checked("lib", "lock", "--index", index)
                report_manifest = manifest.read_bytes()
                report_lock = lock.read_bytes()
                checked("lib", "add", wrapper, "--index", index)
                original = lock.read_bytes()
                locked = json.loads(original)
                self.assertEqual({entry["name"]: entry["version"] for entry in locked["libraries"]},
                                 {"report": "1.2.0", "wrapper": "1.2.0", "bridge": "1.1.0", "core": "1.1.0"})
                self.assertEqual(set(locked["registry"]), {"report", "bridge", "core"})
                self.assertEqual(checked("--project", self.app, "--locked").strip(), "42")
                self.assertIn("wrapper 1.2.0 -> bridge 1.1.0 -> core 1.1.0", checked("lib", "why", "core"))

                before = manifest.read_bytes()
                store = self.app / ".y" / "libraries"
                installed = {entry.name for entry in store.iterdir() if entry.is_dir()}
                self.assertEqual(installed, {bundle["sha256"] for bundle in locked["bundles"]})
                failed = self.cli("lib", "add", "conflict@1.2.0", "--index", index)
                self.assertEqual(failed.returncode, 1)
                self.assertIn("report@1.2.0 requires core@>=1.1.0, <1.2.0", failed.stderr)
                self.assertIn("conflict@1.2.0 requires core@2.0.0", failed.stderr)
                self.assertEqual(manifest.read_bytes(), before)
                self.assertEqual(lock.read_bytes(), original)
                self.assertEqual({entry.name for entry in store.iterdir() if entry.is_dir()}, installed)

                publish("core", "1.1.1", "int coreValue(){return 42;}")
                recovered = self.root / "missing-store"
                recovered.mkdir()
                (recovered / manifest.name).write_bytes(report_manifest)
                (recovered / lock.name).write_bytes(report_lock)
                checked("lib", "lock", "--project", recovered, "--index", index)
                self.assertEqual((recovered / lock.name).read_bytes(), report_lock)
                checked("lib", "lock", "--index", index)
                self.assertEqual(lock.read_bytes(), original)
                checked("lib", "lock", "--update", "--index", index)
                self.assertEqual(checked("--project", self.app, "--locked").strip(), "43")
                self.assertNotEqual(lock.read_bytes(), original)
                publish("wrapper", "2.0.0", '#include <bridge.y>\nint result(){return bridgeValue()+1;}',
                        '[dependencies]\nbridge={version="^1.0.0"}\n')
                self.assertEqual(checked("lib", "upgrade", "wrapper@>=2.0.0, <3.0.0", "--index", index).strip(),
                                 "wrapper 2.0.0")
                self.assertEqual(checked("--project", self.app, "--locked").strip(), "44")
                offline = self.root / "offline"
                checked("lib", "fetch", "-o", offline, "--index", index)
            finally:
                server.shutdown()
                thread.join()

        restored = self.root / "restored-range-project"
        restored.mkdir()
        (restored / manifest.name).write_bytes(manifest.read_bytes())
        (restored / lock.name).write_bytes(lock.read_bytes())
        (restored / "main.y").write_text(source, encoding="utf-8")
        checked("lib", "sync", "--project", restored, "--bundle-dir", offline)
        self.assertEqual(checked("--project", restored, "--locked").strip(), "44")

    def test_registry_selects_and_backtracks_among_explicit_prereleases(self):
        from src.library_versions import matches_version, release_precedence

        sequence = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta",
                    "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
        self.assertEqual(sorted(reversed(sequence), key=release_precedence), sequence)
        self.assertEqual(release_precedence("1.2.0-rc.10+linux"), release_precedence("1.2.0-rc.10+windows"))
        self.assertFalse(matches_version("1.2.0-rc.10", "^1.2.0"))
        self.assertFalse(matches_version("1.2.1-rc.1", "^1.2.0-rc.2"))
        with self.assertRaisesRegex(ValueError, "cannot start with zero"):
            matches_version("1.2.0-1", ">=1.2.0-01")

        mirror = self.root / "preview-mirror"

        def checked(*args):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        def publish(name, version, source, dependencies=""):
            folder = self.root / f"{name}-{version}"
            (folder / "lib").mkdir(parents=True)
            (folder / "lib" / f"{name}.y").write_text(source, encoding="utf-8")
            (folder / "yproject.toml").write_text(
                f'[library]\nname="{name}"\nversion="{version}"\n' + dependencies, encoding="utf-8",
            )
            bundle = self.root / f"{folder.name}.ylib"
            checked("lib", "pack", "--project", folder, "-o", bundle)
            return bundle

        bundles = [
            publish("core", version, f"int choice(){{return {number};}}")
            for version, number in (("1.1.9", 119), ("1.2.0-rc.2", 2), ("1.2.0-rc.10", 10), ("1.2.1-rc.1", 121))
        ]
        bundles.append(publish("bridge", "1.0.0", '#include <core.y>\nint preview(){return choice();}',
                               '[dependencies]\ncore={version=">=1.2.0-rc.2, <1.2.0"}\n'))
        bundles.append(publish("report", "1.0.0", "int report(){return 0;}",
                               '[dependencies]\ncore={version=">=1.2.0-rc.2, <1.2.0-rc.10"}\n'))
        checked("lib", "index", mirror, *(option for bundle in bundles for option in ("--bundle", bundle)))
        manifest = self.app / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\nstrict_includes=true\n'
                            '[dependencies]\nbridge={version="1.0.0"}\n', encoding="utf-8")
        (self.app / "main.y").write_text('#include <bridge.y>\noutnum(preview());', encoding="utf-8")

        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=mirror)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                index = f"http://127.0.0.1:{server.server_port}"
                checked("lib", "lock", "--index", index)
                self.assertEqual(checked("run", "--locked").strip(), "10")
                checked("lib", "add", "report", "--index", index)
                checked("lib", "lock", "--index", index)
                self.assertEqual(checked("run", "--locked").strip(), "2")
                versions = {entry["name"]: entry["version"] for entry in json.loads(
                    (self.app / "y.lock.json").read_text(encoding="utf-8"))["libraries"]}
                self.assertEqual(versions, {"bridge": "1.0.0", "report": "1.0.0", "core": "1.2.0-rc.2"})
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_registry_backtracks_on_same_version_packages_with_different_contents(self):
        self.library("core", "int core_value(){return 5;}")
        self.library("frontend", "", '[dependencies]\ncore={path="../core"}\n')
        copy = self.root / "vendored-core"
        (copy / "lib").mkdir(parents=True)
        (copy / "lib" / "core.y").write_text("int core_value(){return 99;}", encoding="utf-8")
        (copy / "yproject.toml").write_text('[library]\nname="core"\nversion="1.2.0"\n', encoding="utf-8")
        mirror = self.root / "mirror"
        for version, dependencies in (("1.0.0", ""), ("1.1.0", '[dependencies]\ncore={path="../vendored-core"}\n')):
            library = self.root / f"addon-{version}"
            (library / "lib").mkdir(parents=True)
            (library / "lib" / "addon.y").write_text("int addon_value(){return 7;}", encoding="utf-8")
            (library / "yproject.toml").write_text(
                f'[library]\nname="addon"\nversion="{version}"\n' + dependencies, encoding="utf-8",
            )
            bundle = self.root / f"{library.name}.ylib"
            packed = self.cli("lib", "pack", "--project", library, "-o", bundle)
            self.assertEqual(packed.returncode, 0, packed.stderr)
            indexed = self.cli("lib", "index", mirror, "--bundle", bundle)
            self.assertEqual(indexed.returncode, 0, indexed.stderr)

        manifest = self.app / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\n[dependencies]\nfrontend={path="../frontend"}\n',
                            encoding="utf-8")
        before = manifest.read_bytes()
        locked = self.cli("lib", "lock")
        self.assertEqual(locked.returncode, 0, locked.stderr)
        lock = self.app / "y.lock.json"
        lock_before = lock.read_bytes()
        (self.app / "main.y").write_text('#include <core.y>\n#include <addon.y>\noutnum(core_value()+addon_value());',
                                        encoding="utf-8")

        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=mirror)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                index = f"http://127.0.0.1:{server.server_port}"
                conflict = self.cli("lib", "add", "addon@1.1.0", "--index", index)
                self.assertEqual(conflict.returncode, 1)
                self.assertIn("project -> frontend@1.2.0 selects core@1.2.0", conflict.stderr)
                self.assertIn("project -> addon@1.1.0 selects core@1.2.0", conflict.stderr)
                self.assertIn("version 1.2.0 with different contents", conflict.stderr)
                self.assertEqual(manifest.read_bytes(), before)
                self.assertEqual(lock.read_bytes(), lock_before)
                compatible = self.cli("lib", "add", "addon@^1.0.0", "--index", index)
                self.assertEqual((compatible.returncode, compatible.stdout), (0, "addon 1.0.0\n"), compatible.stderr)
                locked = self.cli("lib", "lock", "--index", index)
                self.assertEqual(locked.returncode, 0, locked.stderr)
            finally:
                server.shutdown()
                thread.join()
        ran = self.cli("run", "--locked")
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "12", ""))

    def test_sync_downloads_only_locked_bundles_from_a_package_index(self):
        shared = self.library("shared", "int current(){return 19;}")
        package = self.root / "shared.ylib"
        packed = self.cli("lib", "pack", "--project", shared, "-o", package)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        (self.app / "main.y").write_text('#include <shared.y>\noutnum(current());', encoding="utf-8")
        (self.app / "yproject.toml").write_text('[project]\nsource="main.y"\n', encoding="utf-8")
        self.assertEqual(self.cli("lib", "add", package).returncode, 0)
        self.assertEqual(self.cli("lib", "lock").returncode, 0)
        restored = self.root / "restored from index"
        restored.mkdir()
        for name in ("yproject.toml", "y.lock.json", "main.y"):
            (restored / name).write_bytes((self.app / name).read_bytes())
        bundle = package.read_bytes()
        index = self.root / "packages"
        exported = self.cli("lib", "index", index, "--bundle", package)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        published = index / (sha256(bundle).hexdigest() + ".ylib")
        self.assertEqual(published.read_bytes(), bundle)
        newer = self.library("shared-next", "int current(){return 21;}")
        (newer / "lib" / "shared-next.y").rename(newer / "lib" / "shared.y")
        (newer / "yproject.toml").write_text('[library]\nname="shared"\nversion="2.0.0"\n', encoding="utf-8")
        next_bundle = self.root / "shared-next.ylib"
        self.assertEqual(self.cli("lib", "pack", "--project", newer, "-o", next_bundle).returncode, 0)
        self.assertEqual(self.cli("lib", "index", index, "--bundle", next_bundle).returncode, 0)
        for tag, report_version, dependency, version in (
            ("old", "1.0.0", "shared", "1.2.0"), ("new", "1.1.0", "shared-next", "2.0.0"),
        ):
            report = self.library(
                "report-" + tag, "#include <shared.y>\nint report(){return current();}",
            )
            (report / "lib" / f"report-{tag}.y").rename(report / "lib" / "report.y")
            (report / "yproject.toml").write_text(
                f'[library]\nname="report"\nversion="{report_version}"\n'
                f'[dependencies]\nshared={{path="../{dependency}",version="{version}"}}\n',
                encoding="utf-8",
            )
            report_bundle = self.root / f"report-{tag}.ylib"
            packed = self.cli("lib", "pack", "--project", report, "-o", report_bundle)
            self.assertEqual(packed.returncode, 0, packed.stderr)
            self.assertEqual(self.cli("lib", "index", index, "--bundle", report_bundle).returncode, 0)
        preview = self.root / "shared-preview.ylib"
        (newer / "yproject.toml").write_text('[library]\nname="shared"\nversion="11.0.0-rc.1"\n', encoding="utf-8")
        self.assertEqual(self.cli("lib", "pack", "--project", newer, "-o", preview).returncode, 0)
        self.assertEqual(self.cli("lib", "index", index, "--bundle", preview).returncode, 0)
        catalog = index / "index.json"
        original_catalog = catalog.read_bytes()
        (shared / "lib" / "shared.y").write_text("int current(){return 55;}", encoding="utf-8")
        changed = self.root / "conflicting.ylib"
        self.assertEqual(self.cli("lib", "pack", "--project", shared, "-o", changed).returncode, 0)
        rejected = self.cli("lib", "index", index, "--bundle", changed)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("different contents for shared@1.2.0", rejected.stderr)
        self.assertEqual(catalog.read_bytes(), original_catalog)
        published.write_bytes(b"invalid contents")
        requests = []

        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                super().do_GET()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=index)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                address = f"http://127.0.0.1:{server.server_port}"
                rejected = self.cli("lib", "sync", "--project", restored, "--index", address)
                self.assertEqual(rejected.returncode, 1)
                self.assertIn("downloaded bundle SHA-256 does not match", rejected.stderr)
                self.assertFalse((restored / ".y" / "libraries").exists())
                published.write_bytes(bundle)
                project_file = restored / "yproject.toml"
                project_file.write_text(project_file.read_text(encoding="utf-8") +
                                        f'\n[registry]\nindex="{address}"\n', encoding="utf-8")
                synced = self.cli("sync", "--project", restored)
                self.assertEqual(synced.returncode, 0, synced.stderr)
                self.assertIn("Libraries verified against y.lock.json", synced.stdout)
                listed = self.cli("lib", "search", "SHAR", "--project", restored)
                self.assertEqual((listed.returncode, listed.stdout), (0, "shared@1.2.0\nshared@11.0.0-rc.1\nshared@2.0.0\n"))
                before = {name: (restored / name).read_bytes() for name in ("yproject.toml", "y.lock.json")}
                requested = len(requests)
                outdated = self.cli("lib", "outdated", "--project", restored, "--json")
                self.assertEqual(outdated.returncode, 0, outdated.stderr)
                self.assertEqual(json.loads(outdated.stdout), [
                    {"name": "shared", "installed": "1.2.0", "available": ["2.0.0"]},
                ])
                self.assertEqual(requests[requested:], ["/index.json"])
                self.assertEqual({name: (restored / name).read_bytes() for name in before}, before)

                installed = self.root / "installed from index"
                installed.mkdir()
                original = f'[project]\nsource="main.y"\n\n[registry]\nindex="{address}"\n'.encode()
                (installed / "yproject.toml").write_bytes(original)
                (installed / "main.y").write_bytes((self.app / "main.y").read_bytes())
                tampered = json.loads(original_catalog)
                tampered_entry = next(entry for entry in tampered["libraries"]
                                      if (entry["name"], entry["version"]) == ("shared", "1.2.0"))
                tampered_entry["name"] = "different"
                catalog.write_text(json.dumps(tampered), encoding="utf-8")
                rejected = self.cli("lib", "add", "different@1.2.0", "--project", installed, "--index", address)
                self.assertEqual(rejected.returncode, 1)
                self.assertIn("bundle contains shared@1.2.0, expected different@1.2.0", rejected.stderr)
                self.assertEqual((installed / "yproject.toml").read_bytes(), original)
                self.assertFalse((installed / ".y" / "libraries" / published.stem).exists())
                catalog.write_bytes(original_catalog)
                added = self.cli("lib", "add", "--project", installed, "--index", address, "shared@1.2.0")
                self.assertEqual((added.returncode, added.stdout), (0, "shared 1.2.0\n"), added.stderr)
                manifest = installed / "yproject.toml"
                unchanged = manifest.read_bytes()
                rejected = self.cli("lib", "add", "report@1.1.0", "--project", installed, "--index", address)
                self.assertEqual(rejected.returncode, 1, rejected.stderr)
                self.assertIn("1.2.0", rejected.stderr)
                self.assertIn("2.0.0", rejected.stderr)
                missing = self.cli("lib", "add", "shared@^9.0.0", "--update", "--project", installed, "--index", address)
                self.assertIn("no stable version matches", missing.stderr)
                self.assertEqual(manifest.read_bytes(), unchanged)
                matched = self.cli("lib", "add", "shared@~1.2.0", "--project", installed, "--index", address)
                self.assertEqual((matched.returncode, matched.stdout), (0, "shared 1.2.0\n"), matched.stderr)
                matched = self.cli("lib", "add", "report@^1.0.0", "--project", installed)
                self.assertEqual((matched.returncode, matched.stdout), (0, "report 1.0.0\n"), matched.stderr)
                self.assertIn('version = "1.0.0"', manifest.read_text(encoding="utf-8"))
                self.assertEqual(self.cli("lib", "lock", "--project", installed).returncode, 0)
                run = self.cli("run", "--project", installed, "--locked")
                self.assertEqual((run.returncode, run.stdout), (0, "19"), run.stderr)

                coordinated = self.root / "coordinated dependency upgrade"
                coordinated.mkdir()
                for name in ("yproject.toml", "y.lock.json", "main.y"):
                    (coordinated / name).write_bytes((installed / name).read_bytes())
                manifest_before = (coordinated / "yproject.toml").read_bytes()
                lock_before = (coordinated / "y.lock.json").read_bytes()
                current_lock = json.loads(lock_before)
                self.assertEqual(current_lock["format"], 2)
                self.assertEqual(len(current_lock["bundles"]), 2)
                ready = self.cli("sync", "--project", coordinated)
                self.assertEqual(ready.returncode, 0, ready.stderr)
                legacy = self.root / "legacy lock"
                legacy.mkdir()
                for name in ("yproject.toml", "main.y"):
                    (legacy / name).write_bytes((coordinated / name).read_bytes())
                legacy_lock = json.dumps({"format": 1, "libraries": current_lock["libraries"]})
                (legacy / "y.lock.json").write_text(legacy_lock, encoding="utf-8")
                restored_old = self.cli("sync", "--project", legacy)
                self.assertEqual(restored_old.returncode, 0, restored_old.stderr)
                self.assertEqual((legacy / "y.lock.json").read_text(encoding="utf-8"), legacy_lock)
                download_dir = self.root / "offline bundles"
                requested = len(requests)
                fetched = self.cli("lib", "fetch", "--project", coordinated, "-o", download_dir)
                self.assertEqual(fetched.returncode, 0, fetched.stderr)
                filenames = {entry["sha256"] + ".ylib" for entry in current_lock["bundles"]}
                self.assertEqual({"/" + name for name in filenames}, set(requests[requested:]))
                self.assertEqual({file.name for file in download_dir.glob("*.ylib")}, filenames)
                repeated = self.cli("lib", "fetch", "--project", coordinated, "-o", download_dir)
                self.assertEqual(repeated.returncode, 0, repeated.stderr)
                self.assertEqual(len(requests), requested + 2)
                offline = self.root / "offline app"
                offline.mkdir()
                for name in ("yproject.toml", "main.y", "y.lock.json"):
                    (offline / name).write_bytes((coordinated / name).read_bytes())
                missing_dir = offline / "empty"
                missing_dir.mkdir()
                missing = self.cli("sync", "--project", offline, "--from-directory", missing_dir)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("provide the locked bundles", missing.stderr)
                self.assertEqual(len(requests), requested + 2)
                restored_offline = self.cli("sync", "--project", offline, "--from-directory", download_dir)
                self.assertEqual(restored_offline.returncode, 0, restored_offline.stderr)
                restored_local = self.cli("sync", "--project", offline, "--bundle-dir", download_dir)
                self.assertEqual(restored_local.returncode, 0, restored_local.stderr)
                self.assertEqual(len(requests), requested + 2)
                run = self.cli("run", "--project", offline, "--locked")
                self.assertEqual((run.returncode, run.stdout), (0, "19"), run.stderr)
                rejected = self.cli("lib", "upgrade", "report@1.0.0", "shared@2.0.0", "--project", coordinated)
                self.assertEqual(rejected.returncode, 1, rejected.stderr)
                self.assertIn("incompatible dependency contents or versions for library 'shared'", rejected.stderr)
                self.assertEqual((coordinated / "yproject.toml").read_bytes(), manifest_before)
                self.assertEqual((coordinated / "y.lock.json").read_bytes(), lock_before)
                upgraded = self.cli("lib", "upgrade", "--project", coordinated, "report@1.1.0", "shared@2.0.0")
                self.assertEqual((upgraded.returncode, upgraded.stdout), (0, "report 1.1.0\nshared 2.0.0\n"), upgraded.stderr)
                self.assertEqual((coordinated / "y.lock.json").read_bytes(), lock_before)
                self.assertEqual(self.cli("lib", "lock", "--project", coordinated).returncode, 0)
                run = self.cli("run", "--project", coordinated, "--locked")
                self.assertEqual((run.returncode, run.stdout), (0, "21"), run.stderr)
                selected = self.cli("lib", "upgrade", "report@^1.0.0", "shared@^1.2.0", "--project", coordinated)
                self.assertEqual((selected.returncode, selected.stdout), (0, "report 1.0.0\nshared 1.2.0\n"), selected.stderr)
                selected = self.cli("lib", "upgrade", "report", "shared", "--project", coordinated)
                self.assertEqual((selected.returncode, selected.stdout), (0, "report 1.1.0\nshared 2.0.0\n"), selected.stderr)
                downgraded = self.cli("lib", "upgrade", self.root / "report-old.ylib", "shared@1.2.0",
                                      "--project", coordinated)
                self.assertEqual(downgraded.returncode, 0, downgraded.stderr)
                self.assertEqual(self.cli("lib", "lock", "--project", coordinated).returncode, 0)
                run = self.cli("run", "--project", coordinated, "--locked")
                self.assertEqual((run.returncode, run.stdout), (0, "19"), run.stderr)

                self.assertEqual(self.cli("lib", "remove", "report", "--project", installed).returncode, 0)
                updated = self.cli("lib", "add", "shared", "--update", "--project", installed, "--index", address)
                self.assertEqual((updated.returncode, updated.stdout), (0, "shared 2.0.0\n"), updated.stderr)
                outdated = self.cli("lib", "outdated", "--project", installed, "--index", address)
                self.assertEqual((outdated.returncode, outdated.stdout), (0, "No newer stable versions found.\n"))
                self.assertEqual(self.cli("lib", "lock", "--project", installed).returncode, 0)
                run = self.cli("run", "--project", installed, "--locked")
                self.assertEqual((run.returncode, run.stdout), (0, "21"), run.stderr)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        program = self.cli("run", "--project", restored, "--locked")
        self.assertEqual((program.returncode, program.stdout), (0, "19"), program.stderr)

    def test_formatter_preserves_directives_comments_crlf_and_literals(self):
        source = self.app / "format.y"
        original = (
            '\ufeffnamespace demo {\r\n'
            '#define ADJUST(x) \\\r\n'
            '  ((x)+1)\r\n'
            'int f(int n){\r\n'
            '#if 1\r\n'
            'if(n>0){\r\n'
            '#else\r\n'
            'if(n<0){\r\n'
            '#endif\r\n'
            '/* keep original comment\r\n'
            '  braces { ) and text */\r\n'
            'return ADJUST(\'}\');\r\n'
            '}\r\n'
            'return 0;\r\n'
            '}\r\n'
            '}\r\n'
            'outnum(demo::f(2));\r\n'
        )
        source.write_bytes(original.encode("utf-8"))
        baseline = self.cli(source)
        self.assertEqual((baseline.returncode, baseline.stdout), (0, "126"), baseline.stderr)
        checked = self.cli("fmt", "--check", source.name)
        self.assertEqual((checked.returncode, checked.stdout), (1, "format.y\n"), checked.stderr)
        self.assertEqual(source.read_bytes(), original.encode("utf-8"))
        nested = self.app / "nested" / "module.y"
        generated = self.app / "output" / "snapshot.y"
        hidden = self.app / ".y" / "library.y"
        for copy in (nested, generated, hidden):
            copy.parent.mkdir()
            copy.write_bytes(source.read_bytes())
        checked = self.cli("fmt", "--check", ".", source.name)
        self.assertEqual((checked.returncode, checked.stdout.splitlines()),
                         (1, [source.name, str(nested.relative_to(self.app))]), checked.stderr)
        formatted = self.cli("fmt", "--write", ".")
        self.assertEqual(formatted.returncode, 0, formatted.stderr)
        updated = source.read_bytes().decode("utf-8")
        self.assertIn('    int f(int n){\r\n', updated)
        self.assertIn("            return ADJUST('}');\r\n", updated)
        self.assertIn('#define ADJUST(x) \\\r\n  ((x)+1)\r\n', updated)
        self.assertIn('/* keep original comment\r\n  braces { ) and text */\r\n', updated)
        self.assertTrue(updated.startswith("\ufeff"))
        self.assertEqual(self.cli("fmt", "--check", ".").returncode, 0)
        self.assertEqual(nested.read_bytes(), source.read_bytes())
        self.assertEqual(generated.read_bytes(), original.encode("utf-8"))
        self.assertEqual(hidden.read_bytes(), original.encode("utf-8"))
        actual = self.cli(source)
        self.assertEqual((actual.returncode, actual.stdout), (0, "126"), actual.stderr)

    def test_formatter_keeps_source_corpus_tokens_and_is_idempotent(self):
        from src.source_format import format_source
        from tests.test_e2e import TEST_CASES

        cases = ROOT / "tests" / "cases"
        for filename, _, skipped in TEST_CASES:
            if skipped:
                continue
            source = (cases / filename).read_bytes().decode("utf-8")
            unindented = [line.lstrip(" \t") for line in source.splitlines(keepends=True)]
            for indent in ("    ", "\t"):
                with self.subTest(filename=filename, indent=indent):
                    formatted = format_source(source, indent)
                    self.assertEqual([line.lstrip(" \t") for line in formatted.splitlines(keepends=True)], unindented)
                    self.assertEqual(format_source(formatted, indent), formatted)


if __name__ == "__main__":
    unittest.main()
