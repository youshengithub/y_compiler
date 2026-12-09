"""Build and execute Y programs on Windows and Linux x86-64."""

import base64
from bisect import bisect_left, bisect_right
import csv
import errno
from heapq import heappop, heappush
import json
from math import isfinite
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
from random import Random
from struct import pack, pack_into, unpack
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote, unquote
from zipfile import ZipFile
from zlib import adler32, compress, crc32

from src.artifacts import work_directory
from src.ir import MEMORY_SIZE, parse_ir, read_debug_blocks, read_debug_locations, read_debug_symbols
from src.msvc import discover_msvc
from src.native import (
    LINUX, LINUX_ARM64, LINUX_TARGETS, WINDOWS, NativeError, _run_toolchain, build, check_executable, compiler_command,
    compiler_setup, cplusplus_command, emit_c, host_target, run_compiler,
)
from src.vm.system import SystemServices
from tests.test_e2e import TEST_CASES


ROOT = Path(__file__).resolve().parents[1]


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(work_directory("yc tests "))
        self.target = host_target()
        self.command_timeout = float(os.environ.get("YC_TEST_COMMAND_TIMEOUT", "180"))
        if not isfinite(self.command_timeout) or self.command_timeout <= 0:
            raise ValueError("YC_TEST_COMMAND_TIMEOUT must be positive and finite")
        self.program = self.directory / ("program.exe" if self.target == WINDOWS else "program")
        if (self.target == WINDOWS and os.environ.get("YC_TEST_GUI") == "1"
                and self._testMethodName.startswith("test_gui_")
                and not self._testMethodName.startswith("test_gui_win32_")):
            self.stage_tk()

    def stage_tk(self):
        try:
            import _tkinter
            import tkinter
        except ImportError:
            self.skipTest("requires a Python installation with Tcl/Tk")
        locations = (Path(_tkinter.__file__).parent, Path(sys.base_prefix) / "Library" / "bin")
        names = ("tcl86t.dll", "tk86t.dll")
        dlls = next((directory for directory in locations
                     if all((directory / name).is_file() for name in names)), None)
        tcl_scripts = Path(tkinter.Tcl().eval("info library"))
        tk_scripts = tcl_scripts.with_name("tk8.6")
        if dlls is None or not (tk_scripts / "tk.tcl").is_file():
            self.skipTest("requires the bundled Tk 8.6 DLLs and script libraries")
        for name in names:
            shutil.copy2(dlls / name, self.directory / name)
        for dependency in (dlls / "zlib1.dll", Path(sys.base_prefix) / "vcruntime140.dll"):
            if dependency.is_file():
                shutil.copy2(dependency, self.directory / dependency.name)
        for directory in (tcl_scripts, tk_scripts):
            shutil.copytree(directory, self.directory / "lib" / directory.name)

    def cli(self, *args, stdin=b""):
        return _run_toolchain(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), *map(str, args)],
            cwd=self.directory, stdin=stdin, timeout=self.command_timeout,
        )

    def compile(self, source, *options):
        result = self.cli(source, "--target", "native", "-o", self.program, *options)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(result.stdout, b"")
        check_executable(self.program, self.target)
        if self.target in LINUX_TARGETS:
            self.assertTrue(self.program.stat().st_mode & 0o111)

    def run_native(self, stdin=b""):
        return subprocess.run([str(self.program)], cwd=self.directory, input=stdin,
                              capture_output=True, timeout=5)

    def assert_run(self, result, output, status=0):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (status, output, b""))

    def stage_vendor_library(self, name, version_macro, header_name=None):
        vendor = os.environ.get("YC_TEST_VENDOR_DIR")
        if self.target != WINDOWS or not vendor:
            self.skipTest("requires a Windows C library prefix in YC_TEST_VENDOR_DIR")
        from src.header_bindings import load_clang

        load_clang()
        base = Path(vendor).resolve(strict=True)
        include_dir = base / "include"
        header = include_dir / (header_name or f"{name}.h")
        library = base / "lib" / f"{name}.lib"
        runtime = base / "bin" / f"{name}.dll"
        for path in (header, library, runtime):
            self.assertTrue(path.is_file(), f"missing vendor input: {path}")
        shutil.copy2(runtime, self.directory / runtime.name)
        version = next(
            fields[2].strip('"') for line in header.read_text(encoding="utf-8").splitlines()
            if (fields := line.split())[:2] == ["#define", version_macro]
        )
        return header, library, version

    def test_upstream_fmt_binding_borrows_complete_text_and_copies_results(self):
        version_header, library, version = self.stage_vendor_library("fmt", "FMT_VERSION", "fmt/core.h")
        include_dir = version_header.parents[1]
        header = self.directory / "format-wrapper.hpp"
        header.write_text('''
            #pragma once
            #include <fmt/format.h>
            #include <string>
            #include <string_view>
            namespace fmt_vendor {
                inline constexpr int version = FMT_VERSION;
                inline std::string count(std::string_view title,int value) {
                    return fmt::format("{} / {:04d}",title,value);
                }
                inline std::string cost(std::string_view title,double value) {
                    return fmt::format("{} / {:.2f}",title,value);
                }
            }
            ''', encoding="utf-8")
        bindings = self.directory / "upstream.y"
        generated = self.cli(
            "bind-header", header, "--language", "cpp", "--cpp-standard", "17", "-I", include_dir,
            "--target", "x86_64-pc-windows-msvc", "--constant", "fmt_vendor::version",
            "--export", "fmt_vendor::count=count", "--export", "fmt_vendor::cost=cost",
            "--owned-text-result", "fmt_vendor::count", "--owned-text-result", "fmt_vendor::cost", "-o", bindings,
        )
        self.assertEqual(generated.returncode, 0, generated.stderr)
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nupstream="upstream.y"\n',
            encoding="utf-8",
        )
        source = self.directory / "main.y"
        source.write_text(r'''
            import upstream;
            result::Status main() {
                using auto first=upstream::count("甲\0乙",-3)?;
                using auto second=upstream::cost("€",12.375)?;
                using auto third=upstream::count("",7)?;
                println(first.view());
                println(second.view());
                println(third.view());
                return result::success();
            }
            ''', encoding="utf-8")
        self.assertIn(version, bindings.read_text(encoding="utf-8"))
        ir = self.directory / "fmt-upstream.ir"
        compiled = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        self.compile(ir, "--from-ir", "--cc", "cl", "--native-include-dir", include_dir, "--native-lib", library)
        self.assert_run(self.run_native(), "甲\0乙 / -003\n€ / 12.38\n / 0007\n".encode())

    def test_upstream_zlib_binding_matches_reference_for_raw_and_partial_spans(self):
        header, library, version = self.stage_vendor_library("zlib", "ZLIB_VERSION")
        bindings = self.directory / "upstream.y"
        generated = self.cli(
            "bind-header", header, "--include-as", "<zlib.h>", "--language", "c",
            "-I", header.parent, "--target", "x86_64-pc-windows-msvc",
            "--symbol", "crc32", "--symbol", "adler32", "--symbol", "zlibVersion",
            "--packed-arg", "crc32:2", "--packed-arg", "adler32:2",
            "--export", "crc32=crc", "--export", "adler32=adler",
            "--export", "zlibVersion=version", "--owned-text-result", "zlibVersion", "-o", bindings,
        )
        self.assertEqual(generated.returncode, 0, generated.stderr)
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nupstream="upstream.y"\n',
            encoding="utf-8",
        )
        source = self.directory / "main.y"
        source.write_text(r'''
            import upstream;
            result::Status main() {
                auto data=b"\x80\0\xff\n";
                auto left=data.slice(0,2)?;
                auto right=data.slice(2,2)?;
                auto empty=data.slice(4,0)?;
                println(upstream::crc(0,data));
                println(upstream::crc(upstream::crc(0,left),right));
                println(upstream::crc(47,empty));
                println(upstream::adler(1,data));
                println(upstream::adler(upstream::adler(1,left),right));
                println(upstream::adler(43,empty));
                using auto loaded=upstream::version()?;
                println(loaded.view());
                return result::success();
            }
            ''', encoding="utf-8")
        self.compile(source, "--cc", "cl", "--native-include-dir", header.parent, "--native-lib", library)
        data = b"\x80\0\xff\n"
        values = [crc32(data), crc32(data[2:], crc32(data[:2])), crc32(b"", 47),
                  adler32(data), adler32(data[2:], adler32(data[:2])), adler32(b"", 43), version]
        self.assert_run(self.run_native(), ("\n".join(map(str, values)) + "\n").encode())

    def test_upstream_sqlite_binding_holds_connections_and_propagates_failed_prepares(self):
        header, library, version = self.stage_vendor_library("sqlite3", "SQLITE_VERSION")
        (self.directory / "yproject.toml").write_text(
            '''[project]
source = "main.y"
entry = "main"
[modules]
upstream = "upstream.y"
[bindings.upstream]
header = ''' + json.dumps(header.as_posix()) + '''
include_as = "<sqlite3.h>"
language = "c"
output = "upstream.y"
exports = {sqlite3_open="open", sqlite3_libversion="version"}
c_strings = ["sqlite3_open:1", "sqlite3_prepare_v2:2"]
owned_text_results = ["sqlite3_libversion"]
argument_values = ["sqlite3_prepare_v2:3=-1"]
discard_outputs = ["sqlite3_prepare_v2:5"]

[bindings.upstream.resources.Connection]
acquire = "sqlite3_open"
output = 2
release = "sqlite3_close_v2"
release_status = true
release_on_error = true

[bindings.upstream.resources.Statement]
receiver = "Connection"
method = "prepare"
acquire = "sqlite3_prepare_v2"
output = 4
release = "sqlite3_finalize"
release_status = true
methods = {sqlite3_step="step", sqlite3_column_int="column_int"}
''', encoding="utf-8",
        )
        generated = self.cli("bind-header", "--project", self.directory, "--binding", "upstream")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        source = self.directory / "main.y"
        source.write_text('''
            import upstream;
            result::Status main() {
                using auto version=upstream::version()?;
                println(version.view());
                auto db=upstream::open(":memory:")?;
                defer db.close();
                println(db.prepare("garbage sql").error().code);
                println(db.prepare("").is_ok());
                auto query=db.prepare("select 7 union all select -23")?;
                defer query.close();
                auto alias=query;
                db.close();
                println(db.prepare("select 1").error().code);
                println(query.step()?);
                println(alias.column_int(0)?);
                println(alias.step()?);
                println(query.column_int(0)?);
                println(query.step()?);
                alias.close();
                println(query.step().error().code);
                return result::success();
            }
            ''', encoding="utf-8")
        self.compile(source, "--cc", "cl", "--native-include-dir", header.parent, "--native-lib", library)
        self.assert_run(self.run_native(), f"{version}\n1\nfalse\n-1\n100\n7\n100\n-23\n101\n-1\n".encode())

    def test_grouped_unicode_literals_and_dynamic_strides_match_vm(self):
        source = self.directory / "grouped-text.y"
        source.write_text(r'''
            namespace indices { int selected=1; }
            void show(text value,int start,int stop,int stride) {
                println(value[start:stop:stride]);
                println(value[:stop:stride]);
                println(value[start::stride]);
                println(value[::stride]);
            }
            int main() {
                println((("甲\0🧪"))[::]);
                println(("🌺e\u0301🍐")[::-1]);
                println(len((("猫🐈"))));
                auto cells=[10,20,30];
                cells[indices::selected]+=7;
                println(cells[indices::selected]);
                show("甲\0🦊乙",-9223372036854775808,9223372036854775807,9223372036854775807);
                show("甲\0🦊乙",9223372036854775807,-9223372036854775808,-9223372036854775808);
                show("甲\0🦊乙",1,4,2);
                return 0;
            }
            ''', encoding="utf-8")
        value = "甲\0🦊乙"
        expected = ["甲\0🧪", "🍐\u0301e🌺", "2", "27"]
        minimum, maximum = -(1 << 63), (1 << 63) - 1
        for start, stop, step in ((minimum, maximum, maximum), (maximum, minimum, minimum), (1, 4, 2)):
            expected.extend((value[start:stop:step], value[:stop:step], value[start::step], value[::step]))
        output = ("\n".join(expected) + "\n").encode("utf-8")
        self.assert_run(self.cli("run", "--vm", source), output)
        self.compile(source)
        self.assert_run(self.run_native(), output)

    def test_concurrent_append_keeps_every_process_record_in_vm_and_native(self):
        source = self.directory / "append-workers.y"
        source.write_text(r'''
            #include <system.y>
            import std.fs as fs;

            result::Status main() {
                using auto name=args::get(0)?;
                using auto ready=text::concat(name.view(),".ready")?;
                using auto line=text::concat(name.view(),"|梨🍐\n")?;
                using auto output=fs::open_append("records.txt")?;
                fs::write_text(ready.view(),"")?;
                while(!fs::exists("start")?) { sleep_millis(2); }
                for(int index=0;index<260;index++) {
                    output.write_text(line.view())?;
                    output.flush()?;
                }
                return output.finish();
            }
            ''', encoding="utf-8")
        ir = self.directory / "append-workers.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(ir, "--from-ir")
        names = [f"writer-{index:02d}" for index in range(8)]
        expected = [f"{name}|梨🍐".encode() for name in names for _ in range(260)]
        for target in ("vm", "native"):
            with self.subTest(target=target):
                cwd = self.directory / target
                cwd.mkdir()
                program = ([sys.executable, "-X", "utf8", str(ROOT / "main.py"), "--from-ir", str(ir),
                            "--target", "vm", "--arg"] if target == "vm" else [str(self.program)])
                workers = []
                try:
                    for name in names:
                        workers.append(subprocess.Popen([*program, name], cwd=cwd, stdin=subprocess.DEVNULL,
                                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                    deadline = time.monotonic() + 75
                    while not all((cwd / f"{name}.ready").is_file() for name in names):
                        self.assertLess(time.monotonic(), deadline, "append workers never reached their start gate")
                        for worker in workers:
                            if worker.poll() is not None:
                                self.fail(f"append worker exited before the start gate: {worker.communicate()!r}")
                        time.sleep(0.01)
                    (cwd / "start").touch()
                    for worker in workers:
                        stdout, stderr = worker.communicate(timeout=45)
                        self.assertEqual((worker.returncode, stdout, stderr), (0, b"", b""))
                    self.assertCountEqual((cwd / "records.txt").read_bytes().splitlines(), expected)
                finally:
                    for worker in workers:
                        if worker.poll() is None:
                            worker.kill()
                    for worker in workers:
                        worker.communicate()

    def test_checked_math_results_and_error_propagation_match_vm(self):
        source = self.directory / "checked-math-results.y"
        source.write_text('''
            result::Result<int> combinations() {
                auto n=math::checked_factorial(10)?;
                auto d=math::checked_factorial(7)?*math::checked_factorial(3)?;
                return math::checked_divide(n,d);
            }
            result::Result<int> stop_on_overflow() {
                auto out_of_range=math::checked_power(2,63)?;
                println(out_of_range);
                return result::ok(0);
            }
            result::Status main() {
                println(combinations()?);
                println(math::checked_power(-2,63)?);
                println(math::checked_modulo(-9223372036854775808,-1)?);
                println(math::checked_modulo(20,-3)?);
                println(math::checked_modulo(-20,3)?);
                println(math::checked_modulo(1,0).error().code);
                println(math::checked_gcd(-9223372036854775808,8)?);
                println(math::checked_gcd(-9223372036854775808,0).error().code);
                println(math::checked_lcm(-25,35)?);
                println(math::checked_lcm(-9223372036854775808,0)?);
                println(math::checked_lcm(9223372036854775807,2).error().code);
                println(math::checked_power(7,-1).error().code);
                println(math::checked_factorial(-1).error().code);
                println(math::checked_factorial(21).error().code);
                println(stop_on_overflow().error().code);
                return result::success();
            }
            ''', encoding="utf-8")
        expected = b"120\n-9223372036854775808\n0\n-1\n1\n-2\n8\n-1\n175\n0\n-1\n-3\n-3\n-1\n-1\n"
        self.assert_run(self.cli("run", "--vm", source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_indexed_list_edits_preserve_numeric_bits_and_text_ownership(self):
        source = self.directory / "indexed-list-edits.y"
        source.write_text('''
            result::Status main() {
                using auto readings=list([1.5,-0.0,4.25])?;
                real sample=real_from_bits(0x7ff8000000000007);
                readings.insert(-1,sample)?;
                bool signed_zero=real_bits(readings.pop(1)?)==0x8000000000000000;
                bool payload=real_bits(readings.pop(-2)?)==0x7ff8000000000007;
                println(signed_zero);
                println(payload);
                for(auto value in readings) { println(value); }
                using auto words=list(["start","end"])?;
                {
                    using auto item=text::concat("临","时🍐")?;
                    words.insert(1,item.view())?;
                }
                words.insert(99,"尾")?;
                words.insert(-9223372036854775808,"头")?;
                using auto picked=words.pop(-3)?;
                using auto remainder=words.join("|")?;
                println(remainder.view());
                words.clear();
                println(picked.view());
                println(len(words));
                println(words.pop(0).is_ok());
                return result::success();
            }
            ''', encoding="utf-8")
        expected = "true\ntrue\n1.5\n4.25\n头|start|end|尾\n临时🍐\n0\nfalse\n".encode("utf-8")
        self.assert_run(self.cli("run", "--vm", source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_standard_input_drains_failed_lines_and_keeps_empty_lines_distinct_from_eof(self):
        source = self.directory / "stdio-recovery.y"
        source.write_text('''
            result::Status read(int maximum) {
                auto line=io::read_line(maximum);
                if(!line.is_ok()) {
                    println(f"error:{line.error().code}");
                    return result::success();
                }
                using auto row=line.value();
                if(row.is_some()) {
                    auto value=row.value()?;
                    println(f"{len(value)}:{byte_len(value)}:{value}");
                } else { println("EOF"); }
                return result::success();
            }
            result::Status main() {
                read(-1)?;
                read(0)?;
                read(3)?;
                read(4)?;
                read(16)?;
                read(7)?;
                read(0)?;
                return result::success();
            }
            ''', encoding="utf-8")
        supplied = b"\nabcde\r\nok\0x\r\n\x80bad\r" + "尾🍐".encode("utf-8")
        expected = "error:-1\n0:0:\nerror:-2\n4:4:ok\0x\nerror:-3\n2:7:尾🍐\nEOF\n".encode("utf-8")
        self.assert_run(self.cli("run", "--vm", source, stdin=supplied), expected)
        self.compile(source)
        self.assert_run(self.run_native(supplied), expected)

    def test_append_and_file_position_match_between_vm_and_native(self):
        source = self.directory / "append-and-seek.y"
        source.write_text(r'''
            result::Status main() {
                using auto name=args::get(0)?;
                using auto path=fs::path(name.view())?;
                path.append_text("梨\n")?;
                fs::append_bytes(path.view(),b"\0\xff")?;
                using auto output=fs::open_append(path.view())?;
                output.write_text("Z")?;
                output.finish()?;
                using auto input=path.open()?;
                println(input.position()?);
                using auto line=input.read_line()?;
                println(line.value()?);
                println(input.position()?);
                int cell[1];
                println(input.read(cell)?);
                println(cell[0]);
                println(input.position()?);
                println(input.seek(-1,origin=2)?);
                println(input.read(cell)?);
                println(cell[0]);
                println(input.seek(-1).is_ok());
                println(input.seek(0,origin=3).is_ok());
                println(input.position()?);
                println(input.seek(-3,origin=1)?);
                println(input.read(cell)?);
                println(cell[0]);
                println(input.seek(12)?);
                println(input.read(cell)?);
                println(input.position()?);
                println(input.seek(0)?);
                println(input.read_line(2).is_ok());
                println(input.position()?);
                println(fs::open_append(".").is_ok());
                return result::success();
            }
            ''', encoding="utf-8")
        vm_file = "写入-vm🍐.bin"
        native_file = "写入-native🍐.bin"
        expected = "0\n梨\n4\n1\n0\n5\n6\n1\n90\nfalse\nfalse\n7\n4\n1\n0\n12\n0\n12\n0\nfalse\n0\nfalse\n".encode()
        self.assert_run(self.cli("run", "--vm", source, "--", vm_file), expected)
        self.compile(source)
        ran = subprocess.run([self.program, native_file], cwd=self.directory, capture_output=True, timeout=15)
        self.assert_run(ran, expected)
        for name in (vm_file, native_file):
            self.assertEqual((self.directory / name).read_bytes(), "梨\n".encode() + b"\0\xffZ")

    def test_process_accepts_long_ascii_and_unicode_arguments(self):
        source = self.directory / "long-process-arguments.y"
        arguments = [
            ('a' * 19997) + chr(92) + '"' + chr(92),
            ("山🧪" * 6000) + ' "tail" ' + chr(92) * 2,
        ]
        python = "import sys; print(len(sys.argv[1]), sum(map(ord, sys.argv[1])))"
        lines = [
            "import std.process as process;",
            "import std.text as strings;",
            "result::Status check(const text argv[]) {",
            "    using auto child=process::run(argv,15000,64)?;",
            "    using auto text_value=strings::from_utf8(child.stdout()?)?;",
            "    using auto captured=strings::trim(text_value.view())?;",
            "    println(captured.view());",
            "    return result::success();",
            "}",
            "result::Status main() {",
        ]
        for index, argument in enumerate(arguments):
            argv = json.dumps([sys.executable, "-c", python, argument], ensure_ascii=False)
            lines += [f"text args{index}[4]={argv};", f"check(args{index})?;"]
        good = json.dumps([sys.executable, "-c", "print('retained')"], ensure_ascii=False)
        missing = json.dumps([str(self.directory / "missing-process.exe")], ensure_ascii=False)
        lines += [
            f"text good[3]={good};",
            f"text missing[1]={missing};",
            "using auto saved=process::Completed();",
            "saved.capture(good,15000,32)?;",
            "println(saved.capture(missing,15000,32).is_ok());",
            "using auto output=strings::from_utf8(saved.stdout()?)?;",
            "using auto last=strings::trim(output.view())?;",
            "println(last.view());",
            "return result::success();",
            "}",
        ]
        source.write_text("\n".join(lines), encoding="utf-8")
        expected = "".join(f"{len(arg)} {sum(map(ord, arg))}\n" for arg in arguments).encode()
        expected += b"false\nretained\n"
        self.assert_run(self.cli("run", "--vm", source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_decimal_and_bigint_boundaries_have_native_vm_parity(self):
        source = self.directory / "wide-decimal.y"
        source.write_text('''
            import std.decimal as decimal;
            import std.bigint as big;
            #include <array.y>
            result::Status main() {
                auto minimum=decimal::from_units(-9223372036854775808,0)?;
                auto maximum=decimal::from_units(9223372036854775807,0)?;
                auto quotient=minimum.divide(minimum,0)?;
                auto ratio=maximum.divide(maximum,18)?;
                println(quotient.units());
                println(ratio.units());

                auto tiny=decimal::from_units(-9223372036854775808,1)?;
                auto large=decimal::from_units(922337203685477581,0)?;
                auto balanced=large.add(tiny)?;
                println(balanced.units());
                auto unit=decimal::from_units(1000000000000000000,18)?;
                auto product=unit.multiply(unit,18)?;
                println(product.units());
                println(maximum.multiply(maximum,0).is_ok());

                using auto integer=big::from_int(-1234567890)?;
                auto view=integer.view();
                integer.set_from_int(5)?;
                println(view.to_int()?);
                integer.set_from_decimal("-98765432123456789")?;
                println(view.to_int()?);

                auto cells=[1,2,3,4,5];
                array_copy(&cells[1],cells,4);
                for(auto cell in cells) { println(cell); }
                return result::success();
            }
            ''', encoding="utf-8")
        expected = (b"1\n1000000000000000000\n2\n1000000000000000000\nfalse\n"
                    b"5\n-98765432123456789\n1\n1\n2\n3\n4\n")
        self.assert_run(self.cli("run", "--vm", source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_http_posts_exact_bytes_and_exposes_redirect_headers_without_following(self):
        from http.server import BaseHTTPRequestHandler
        from queue import Queue
        from tests.harness import loopback_server

        received = Queue()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                count = int(self.headers["Content-Length"])
                body = self.rfile.read(count)
                received.put((self.command, self.path, self.headers.get("X-Example", "").strip(" \t"), body))
                self.send_response(307)
                self.send_header("Location", "/unused")
                self.send_header("X-Empty", "")
                self.send_header("X-Reply", "text")
                self.send_header("Connection", "close")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                received.put((self.command, self.path, None, b""))
                self.send_error(404)

            def log_message(self, *args):
                pass

        source = self.directory / "post-roundtrip.y"
        with loopback_server(Handler) as address:
            source.write_text(r'''
                import std.http as http;
                result::Status main() {
                    auto data=b"\0Y\xff\x80\x0a";
                    println(http::get(URL,headers="Bad Field: value").is_ok());
                    println(http::get(URL,timeout_ms=0).is_ok());
                    using auto answer=http::post(URL,data,headers="X-Example:\t data  ")?;
                    println(answer.status());
                    using auto location=answer.header("location")?;
                    println(location.value()?);
                    using auto empty=answer.header("X-EMPTY")?;
                    println(empty.is_some());
                    println(len(empty.value()?));
                    using auto absent=answer.header("X-Missing")?;
                    println(absent.is_some());
                    using auto reply=answer.header("x-reply")?;
                    println(reply.value()?);
                    using auto buffer=bytes::allocate(2)?;
                    println(answer.read(b"ro").is_ok());
                    println(answer.read(buffer.view().slice(0,0)?).is_ok());
                    int count=answer.read(buffer.view())?;
                    while(count>0) {
                        for(int index=0;index<count;index++) { println(buffer.view().get(index)?); }
                        count=answer.read(buffer.view())?;
                    }
                    println(answer.read(buffer.view())?);
                    return result::success();
                }
                '''.replace("URL", json.dumps(address + "/roundtrip?q=1")), encoding="utf-8")
            expected = b"false\nfalse\n307\n/unused\ntrue\n0\nfalse\ntext\nfalse\nfalse\n0\n89\n255\n128\n10\n0\n"
            self.assert_run(self.cli("run", "--vm", source), expected)
            self.compile(source)
            self.assert_run(self.run_native(), expected)
            expected_request = ("POST", "/roundtrip?q=1", "data", b"\0Y\xff\x80\n")
            self.assertEqual(received.get(timeout=2), expected_request)
            self.assertEqual(received.get(timeout=2), expected_request)
            self.assertTrue(received.empty())

    @unittest.skipUnless(os.name == "nt", "exercises the WinHTTP transport")
    def test_http_distinguishes_a_short_body_from_a_bodyless_response(self):
        from http.server import BaseHTTPRequestHandler
        from tests.harness import loopback_server

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                status = 304 if self.path == "/unchanged" else 200
                chunked = self.path.startswith("/chunked")
                self.send_response(status)
                self.send_header("Connection", "close")
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                else:
                    self.send_header("Content-Length", "12")
                self.end_headers()
                if chunked:
                    self.wfile.write(b"3\r\nabc\r\n")
                    if self.path == "/chunked-complete":
                        self.wfile.write(b"0\r\n\r\n")
                elif status == 200:
                    self.wfile.write(b"abc")

            def log_message(self, *args):
                pass

        source = self.directory / "short-http-body.y"
        with loopback_server(Handler) as address:
            source.write_text(f'''
                import std.http as http;
                import std.bytes as bytes;
                result::Status read(text url) {{
                    using auto response=http::get(url)?;
                    using auto buffer=bytes::allocate(2)?;
                    println(response.status());
                    try {{
                        while(response.read(buffer.view())?>0) {{}}
                        println("EOF");
                    }} catch(result::Error problem) {{ println("error"); }}
                    return result::success();
                }}
                result::Status main() {{
                    read("{address}/short")?;
                    read("{address}/unchanged")?;
                    read("{address}/chunked-short")?;
                    read("{address}/chunked-complete")?;
                    return result::success();
                }}
                ''', encoding="utf-8")
            expected = b"200\nerror\n304\nEOF\n200\nerror\n200\nEOF\n"
            self.assert_run(self.cli("run", "--vm", source), expected)
            self.compile(source)
            self.assert_run(self.run_native(), expected)

    def test_native_source_trimming_retargets_calls_and_preserves_register_observation(self):
        source = self.directory / "compact source.y"
        emitted = self.directory / "compact source.c"
        program = (
            "import std.io as io;\n"
            "int product(int n){if(n<=1){return 1;}return n*product(n-1);}\n"
            "int main(){io::println(product(6));return 0;}\n"
        )
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"720\n")
        generated = self.cli(source, "--target", "c", "-o", emitted)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertNotIn("y_stdin_read_line_text", emitted.read_text(encoding="utf-8"))

        source.write_text(program.replace("product(6)", "EIP"), encoding="utf-8")
        vm = self.cli("run", "--vm", source)
        self.assertEqual((vm.returncode, vm.stderr), (0, b""))
        self.assertTrue(vm.stdout.strip().isdigit())
        self.compile(source)
        self.assert_run(self.run_native(), vm.stdout)

    def test_compacted_ir_uses_the_same_program_in_vm_and_native_with_debug_metadata(self):
        source = self.directory / "紧凑代码.y"
        source.write_text(
            "int never_called(){return 91;}\n"
            "int product(int n){if(n<=1){return 1;}return n*product(n-1);}\n"
            "int main(){int answer=product(6);println(answer);return 0;}\n",
            encoding="utf-8",
        )
        expanded = self.directory / "expanded.ir"
        compact = self.directory / "compact.ir"
        for artifact, config in ((expanded, ()), (compact, ("--compact-ir",))):
            compiled = self.cli(source, "--target", "ir", "--debug-symbols", *config, "-o", artifact)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)

        ir = compact.read_text(encoding="utf-8")
        count = len(parse_ir(ir))
        self.assertLess(compact.stat().st_size, expanded.stat().st_size // 3)
        self.assertNotIn("never_called", read_debug_symbols(ir, count))
        self.assertIn("product", read_debug_symbols(ir, count))
        self.assertIn((str(source), 3), read_debug_locations(ir, count).values())
        self.assertTrue(all(0 <= block.start < block.end <= count for block in read_debug_blocks(ir, count)))
        self.assert_run(self.cli("--from-ir", compact, "--target", "vm"), b"720\n")
        self.assert_run(self.cli("run", "--vm", "--compact-ir", source), b"720\n")

        native = self.cli("--from-ir", compact, "--target", "native", "-o", self.program)
        self.assertEqual(native.returncode, 0, native.stderr)
        self.assert_run(self.run_native(), b"720\n")

    def test_build_accepts_a_single_source_and_its_native_inputs(self):
        source = self.directory / "single file.y"
        source.write_text(
            '#include cpp "scale.hpp"\nextern cpp i32 twice(i32 value) as demo::twice;\n'
            'int start(){out(u8"结果 ");outnum(twice(21));return 7;}',
            encoding="utf-8",
        )
        (self.directory / "scale.hpp").write_text("namespace demo { int twice(int); }", encoding="utf-8")
        implementation = self.directory / "scale.cpp"
        implementation.write_text("namespace demo { int twice(int value) { return value * 2; } }", encoding="utf-8")
        arguments = ("build", "--entry", "start", "--native-source", implementation, source, "-o", self.program)
        built = self.cli(*arguments)
        self.assertEqual((built.returncode, built.stdout), (0, b""), built.stderr)
        self.assert_run(self.run_native(), "结果 42".encode(), 7)
        first = self.program.read_bytes()

        source.write_text("int start(){return unavailable();}", encoding="utf-8")
        rejected = self.cli(*arguments)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.program.read_bytes(), first)

    def test_doctor_verifies_c_and_cpp_probe_execution(self):
        result = self.cli("doctor", "--check-native", "--json")
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        self.assertEqual(report["nativeCheckMode"], "compile-link-run")
        self.assertEqual(report["checks"], {"c": "ok", "cpp": "ok"})

    def test_qualified_cpp_overloads_take_y_arguments_by_name_and_type(self):
        (self.directory / "math.hpp").write_text(
            "namespace vendor::math {\n"
            "inline int combine(int left, int right) { return left * 10 + right; }\n"
            "inline double combine(double left, double right) { return left / right; }\n"
            "}\n", encoding="utf-8",
        )
        source = self.directory / "qualified.y"
        source.write_text(
            '#include cpp "math.hpp"\n'
            'extern cpp i32 vendor::math::combine(i32 left,i32 right);\n'
            'extern cpp real vendor::math::combine(real left,real right);\n'
            'int counter; int next(){counter+=1;return counter;}\n'
            'int main(){outnum(vendor::math::combine(right=next(),left=next()));out("|");'
            'outnum(vendor::math::combine(5.0,2.0));out("|");outnum(counter);return 0;}',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"21|2.5|2")
        source.write_text(
            'extern cpp i32 vendor::math::combine(i32 left,i32 right);\n'
            'extern cpp i64 vendor::math::combine(i64 left,i64 right);\n',
            encoding="utf-8",
        )
        duplicate = self.cli("--check", source)
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn(b"same Y parameter types", duplicate.stderr)

    def test_doctor_skips_execution_for_cross_targets_and_reports_wrong_host_output(self):
        from src.doctor import _check_native

        target = LINUX if self.target == WINDOWS else WINDOWS
        report = {"host": self.target, "target": target, "nativePackages": [], "linuxLibc": None,
                  "c": "cc", "cpp": "c++", "checks": {}}
        with patch("src.doctor.build") as compile_probe, patch("src.doctor.run") as run_probe:
            _check_native(report, None, {}, None)
            self.assertEqual(report["nativeCheckMode"], "compile-link")
            self.assertEqual(report["checks"], {"c": "ok", "cpp": "ok"})
            self.assertEqual([call.args[2] for call in compile_probe.call_args_list], [None, None])
            run_probe.assert_not_called()

            report["target"] = report["host"]
            run_probe.return_value = SimpleNamespace(returncode=0, stdout=b"41", stderr=b"")
            _check_native(report, None, {}, None)
            self.assertEqual(report["nativeCheckMode"], "compile-link-run")
            self.assertTrue(all(value.startswith("execution: expected output 42") for value in report["checks"].values()))

    def test_compact_native_uses_checked_c_locals_for_fixed_arrays_and_reals(self):
        from src.cli import compile_source
        from src.compact_native import emit_compact
        from src.ir import parse_ir

        source = self.directory / "local array.y"
        template = ('real read_at(int index){real values[3]=[1.5,2.5,3.5];'
                    'values[index]+=0.5;return values[index];}\noutnum(read_at(INDEX));')
        for index in (1, -1):
            with self.subTest(index=index):
                source.write_text(template.replace("INDEX", str(index)), encoding="utf-8")
                generated = emit_compact(parse_ir(compile_source(source)))
                self.assertIsNotNone(generated)
                self.assertIn("y_check_index", generated)
                self.assertIn('native_float64.h', generated)
                self.compile(source)
                actual = self.run_native()
                vm = self.cli(source)
                self.assertEqual((actual.returncode, actual.stdout), (vm.returncode, vm.stdout))
                if index < 0:
                    self.assertIn(b"array index out of bounds", actual.stderr)

    def test_compact_native_accepts_scalar_c_and_cpp_with_source_diagnostics(self):
        from src.cli import compile_source
        from src.compact_native import emit_compact
        from src.ir import parse_ir

        c_header = self.directory / "scalar.h"
        c_header.write_text("#include <stdint.h>\nstatic inline int64_t run(int8_t a){return a*2;}\n", encoding="utf-8")
        (self.directory / "scalar.hpp").write_text(
            "inline double half(double value){return value/2;}\n", encoding="utf-8",
        )
        source = self.directory / "main.y"
        template = ('#include c "scalar.h"\n#include cpp "scalar.hpp"\n'
                    'extern c i64 run(i8 value);\nextern cpp real half(real value);\n'
                    'outnum(run(INPUT));out("|");outnum(half(3.5));')
        for item in (3, 128):
            with self.subTest(item=item):
                source.write_text(template.replace("INPUT", str(item)), encoding="utf-8")
                cpp_imports = {}
                generated = emit_compact(parse_ir(compile_source(source)),
                                         c_headers=(f'#include "{c_header.as_posix()}"',), cpp_imports=cpp_imports)
                self.assertIsNotNone(generated)
                self.assertNotIn("y_mem", generated)
                self.assertIn("y_fail_foreign_at", generated)
                self.assertEqual(len(cpp_imports), 1)
                self.compile(source)
                actual = self.run_native()
                if item == 3:
                    self.assert_run(actual, b"6|1.75")
                else:
                    self.assertEqual((actual.returncode, actual.stdout), (1, b""))
                    self.assertIn(b"foreign argument 1 out of range for i8", actual.stderr)

    def test_source_corpus(self):
        fixture = Path("manual book/examples/workbook/fixtures/python_lines.txt")
        staged_fixture = self.directory / fixture
        staged_fixture.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / fixture, staged_fixture)
        for filename, expected, skip in TEST_CASES:
            if skip:
                continue
            with self.subTest(filename=filename):
                self.compile(ROOT / "tests" / "cases" / filename)
                self.assert_run(self.run_native(), expected.encode())

    def test_integer_and_text_sets_match_python_from_saved_ir(self):
        from tests.test_collection_contracts import set_model_program

        code, expected = set_model_program()
        source = self.directory / "set mutations.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "set mutations.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_loop_destructuring_matches_vm_through_saved_ir(self):
        name = "t203_loop_destructuring.y"
        source = ROOT / "tests" / "cases" / name
        expected = next(text.encode() for filename, text, _ in TEST_CASES if filename == name)
        ir = self.directory / "loop destructuring.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_run(self.cli("--from-ir", ir), expected)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_empty_slice_context_and_dictionary_rows_round_trip(self):
        from tests.test_collection_contracts import EMPTY_SLICE_PROGRAM, EMPTY_SLICE_OUTPUT

        source = self.directory / "empty slices.y"
        source.write_text(EMPTY_SLICE_PROGRAM, encoding="utf-8")
        expected = EMPTY_SLICE_OUTPUT.encode()
        ir = self.directory / "empty slices.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_run(self.cli("--from-ir", ir), expected)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_empty_slice_keeps_runtime_element_bounds(self):
        source = self.directory / "empty slice index.y"
        source.write_text(
            "int first(int values[]){return values[0];} int main(){return first([]);}", encoding="utf-8",
        )
        self.compile(source)
        for result in (self.cli(source), self.run_native()):
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"array index out of bounds (index 0, size 0)", result.stderr)

    def test_comprehension_unpacking_matches_vm_from_saved_ir(self):
        from tests.test_collection_contracts import UNPACKED_COMPREHENSION_OUTPUT, UNPACKED_COMPREHENSION_PROGRAM

        source = self.directory / "unpacked comprehension.y"
        source.write_text(UNPACKED_COMPREHENSION_PROGRAM, encoding="utf-8")
        expected = UNPACKED_COMPREHENSION_OUTPUT.encode()
        ir = self.directory / "unpacked comprehension.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_run(self.cli("--from-ir", ir), expected)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_option_bindings_use_the_actual_presence_flag_in_both_backends(self):
        from tests.test_usability import OPTION_BINDINGS_OUTPUT, OPTION_BINDINGS_PROGRAM

        source = self.directory / "optional bindings.y"
        source.write_text(OPTION_BINDINGS_PROGRAM, encoding="utf-8")
        expected = OPTION_BINDINGS_OUTPUT.encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_free_function_overload_fallback_matches_vm_from_saved_ir(self):
        from tests.test_value_semantics import FREE_FUNCTION_FALLBACK_OUTPUT, FREE_FUNCTION_FALLBACK_PROGRAM

        source = self.directory / "free function fallback.y"
        source.write_text(FREE_FUNCTION_FALLBACK_PROGRAM, encoding="utf-8")
        expected = FREE_FUNCTION_FALLBACK_OUTPUT.encode()
        ir = self.directory / "free function fallback.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_run(self.cli("--from-ir", ir), expected)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_let_text_array_literals_compile_and_run_in_both_backends(self):
        from tests.test_usability import LET_TEXT_ARRAYS_OUTPUT, LET_TEXT_ARRAYS_PROGRAM

        source = self.directory / "let text arrays.y"
        source.write_text(LET_TEXT_ARRAYS_PROGRAM, encoding="utf-8")
        expected = LET_TEXT_ARRAYS_OUTPUT.encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_chained_array_slice_checks_its_own_runtime_bound(self):
        source = self.directory / "chained slice bound.y"
        source.write_text("int main(){auto values=[4,5,6];return values[2:][1];}", encoding="utf-8")
        self.compile(source)
        for result in (self.cli(source), self.run_native()):
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"array index out of bounds (index 1, size 1)", result.stderr)

    def test_default_println_overloads_coexist_with_legacy_stdio_on_native(self):
        source = self.directory / "standard and legacy output.y"
        source.write_text(
            '#include <stdio.y>\n'
            'int main(){println();println_int(7);println(false);println(3.25);println("梨🍐");'
            'io::println();return 0;}',
            encoding="utf-8",
        )
        expected = "\n7\nfalse\n3.25\n梨🍐\n\n".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_typed_arithmetic_context_fills_missing_generic_results(self):
        source = self.directory / "contextual arithmetic.y"
        source.write_text(
            'T initial<T>(){T value=5;return value;}\n'
            'real fromReturn(){return initial()+0.25;}\n'
            'real consume(real parameter){return parameter;}\n'
            'real quotient=initial()/2;real assigned;assigned=-(initial()*1.5);\n'
            'int parity=initial()%2;real explicitInt=initial<int>()/2;real unchanged=5/2;\n'
            'real array[2]=[initial()/2,initial()+0.5];\n'
            'outnum(quotient);out(32);outnum(assigned);out(32);outnum(fromReturn());out(32);'
            'outnum(consume(initial()/2));out(32);outnum(parity);out(32);outnum(explicitInt);out(32);'
            'outnum(unchanged);out(32);outnum(array[0]);out(32);outnum(array[1]);',
            encoding="utf-8",
        )
        expected = b"2.5 -7.5 5.25 2.5 1 2 2 2.5 5.5"
        intermediate = self.directory / "contextual arithmetic.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.assert_run(self.cli(path, *options), expected)
            self.compile(path, *options)
            self.assert_run(self.run_native(), expected)

    def test_result_propagation_infers_generic_payload_from_destination(self):
        source = self.directory / "contextual result.y"
        source.write_text(
            "import std.result as r;\n"
            "r::Result<T> number<T>(int seed=8){ T item=seed; return r::ok(item); }\n"
            "using Reply<T> = r::Result<T>;\n"
            "Reply<T> greeting<T>(){ T item=u8\"早上好 🍎\"; return r::ok(item); }\n"
            "r::Result<T> echo<T>(T value){ return r::ok(value); }\n"
            "class Reader{ r::Result<T> read<T>() const { T item=5; return r::ok(item); } };\n"
            "Reader reader(){return Reader();}\n"
            "real half(real value){return value/2;}\n"
            "r::Result<T> fail<T>(){return r::err<T>(43);}\n"
            "r::Result<int> propagate(){int value=fail()?;return r::ok(value);}\n"
            "r::Status main(){\n"
            "    int count=number()?;\n"
            "    real quotient;\n"
            "    quotient=number(seed=7)?/2;\n"
            "    text message=greeting()?;\n"
            "    Reader handle;\n"
            "    real input=half(value=handle.read()?);\n"
            "    int chained=reader().read()?;\n"
            "    real fromArgument=echo(3)?/2;\n"
            "    outnum(count);out(\"|\");outnum(quotient);out(\"|\");out(message);out(\"|\");\n"
            "    outnum(input);out(\"|\");outnum(chained);out(\"|\");outnum(fromArgument);out(\"|\");\n"
            "    outnum(propagate().error().code);\n"
            "    return r::success();\n"
            "}\n",
            encoding="utf-8",
        )
        expected = "8|3.5|早上好 🍎|2.5|5|1|43".encode()
        self.assert_run(self.cli(source, "--target", "vm"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        missing = self.directory / "unknown result.y"
        missing.write_text(
            source.read_text(encoding="utf-8").replace("int count=number()?", "auto count=number()?"),
            encoding="utf-8",
        )
        rejected = self.cli(missing, "--target", "vm")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b"cannot infer type arguments T for 'number'", rejected.stderr)

    def test_try_catch_cleans_scopes_before_running_the_nearest_handler(self):
        source = self.directory / "recover.y"
        source.write_text(
            'import std.result as r;\n'
            'int trace;\n'
            'void mark(int code){trace=trace*10+code;}\n'
            'class Resource{int id;void init(int value){id=value;}void close(){mark(id);}};\n'
            'Resource acquire(int id){return Resource(id);}\n'
            'r::Result<int> read<T>(T value){if(value==0){return r::err_with<int>(7,"缺少配置");}'
            'return r::ok(12);}\n'
            'auto pick(int value){try{return read(value)?;}'
            'catch(r::Error error){return error.code;}}\n'
            'int main(){using auto outer=acquire(9);\n'
            'try{try{using auto inner=acquire(2);defer mark(3);read(0)?;mark(8);}'
            'catch(r::Error error){out(error.message);out("|");outnum(trace);defer mark(4);'
            'r::failure(6)?;}}catch(r::Error error){out("|");outnum(error.code);out("|");outnum(trace);}'
            'out("|");outnum(pick(1));out("|");outnum(pick(0));return 0;}\n',
            encoding="utf-8",
        )
        expected = "缺少配置|32|6|324|12|7".encode()
        self.assert_run(self.cli("run", "--vm", source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_try_catch_discards_partly_evaluated_call_frames(self):
        source = self.directory / "recover argument.y"
        source.write_text(
            'import std.result as r;\n'
            'r::Result<int> missing(){return r::err<int>(2);} \n'
            'int add(int first,int second){return first+second;}\n'
            'int main(){int total=0;for(int i=0;i<20000;i++){'
            'try{total+=add(1,missing()?);}catch(r::Error error){total+=error.code;}}'
            'outnum(total);return 0;}\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli("run", "--vm", source), b"40000")
        self.compile(source)
        self.assert_run(self.run_native(), b"40000")

    def test_typed_callable_results_use_storage_for_objects_arrays_and_lazy_defaults(self):
        source = self.directory / "typed callable results.y"
        source.write_text(
            'import std.option as options;\n'
            'class Reading{int value;void init(int n){value=n;}};'
            'int calls;Reading create(int n=2){calls+=1;return Reading(n);}'
            'auto factory(){return &create;}'
            'Reading fallback(){return create(n=19);}'
            'int[3] cells(int n=0){return [n,n+1,n+2];}'
            'int main(){auto create_value=&create;auto value=create_value(42);'
            'auto nested=factory()(11);auto array_value=&cells;auto values=array_value(8);'
            'auto first=options::some(Reading(0)).value_or_else(&fallback);'
            'auto last=options::none<Reading>().value_or_else(&fallback);'
            'outnum(value.value);out("|");outnum(nested.value);out("|");'
            'outnum(values[0]);outnum(values[1]);outnum(values[2]);out("|");'
            'outnum(first.value);out("|");outnum(last.value);out("|");outnum(calls);return 0;}',
            encoding="utf-8",
        )
        output = b"42|11|8910|0|19|3"
        self.assert_run(self.cli(source, "--target", "vm"), output)
        self.compile(source)
        self.assert_run(self.run_native(), output)

    def test_named_generics_keep_function_value_signatures_in_source_and_ir(self):
        source = self.directory / "named callable.y"
        source.write_text(
            "int twice(int n){return n*2;} int increment(int n){return n+1;}\n"
            "real scale(real n){return n+0.5;}\n"
            "auto apply<F,V>(F fn,V value){return fn(value);}\n"
            "F identity<F>(F fn){F copy=fn;return copy;}\n"
            "F select<F>(int pick,F a,F b){return (pick != 0) ? a : b;}\n"
            "auto optional<F>(F fn=&twice){return fn(5);}\n"
            "void replace<F>(ref F slot,F next){slot=next;}\n"
            "void restore(ref auto slot){ref auto alias=slot;alias=&twice;}\n"
            "int inspect(const ref auto slot){return slot(9);}\n"
            "class Runner{auto run<F>(F fn){return fn(3);} F bind<F>(F fn){return fn;}};\n"
            "Runner runner;outnum(apply(&twice,21));out(32);"
            "outnum(identity(&increment)(4));out(32);outnum(select(0,&twice,&increment)(8));out(32);"
            "outnum(apply(&scale,1.0));out(32);outnum(optional());out(32);"
            "outnum(runner.run(&increment));out(32);outnum(runner.bind(&twice)(6));out(32);"
            "auto fn=&twice;replace(&fn,&increment);outnum(inspect(fn));out(32);"
            "restore(&fn);outnum(fn(5));\n",
            encoding="utf-8",
        )
        expected = b"42 5 9 1.5 10 4 12 10 10"
        self.assert_run(self.cli(source, "--target", "vm"), expected)
        intermediate = self.directory / "named callable.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("ref callable const", intermediate.read_text(encoding="utf-8"))
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)
        self.compile(intermediate, "--from-ir", "-O3")
        self.assert_run(self.run_native(), expected)

    def test_cpp_adapter_exports_typed_wrappers_from_source_and_ir(self):
        header = self.directory / "native adapter.hpp"
        header.write_text(
            "#include <cstdint>\n"
            "namespace demo { inline int32_t scale(int32_t n) { return n * 2; } }\n",
            encoding="utf-8",
        )
        source = self.directory / "adapter.y"
        source.write_text(
            '#include cpp "native adapter.hpp"\n'
            'extern cpp i32 scale(i32 value) as demo::scale;\n'
            'outnum(scale(6));\n',
            encoding="utf-8",
        )
        adapter = self.directory / "exported.cpp"
        result = self.cli(source, "--target", "cpp-adapter", "-o", adapter)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = adapter.read_text(encoding="utf-8")
        self.assertIn(f'#include "{header.as_posix()}"', generated)
        self.assertIn("static_cast<int32_t (*)(int32_t)>(&::demo::scale)", generated)
        self.assertIn("#line 2", generated)
        self.assertIn('extern "C" int y_ffi_', generated)

        intermediate = self.directory / "adapter.ir"
        result = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli("--from-ir", intermediate, "--target", "cpp-adapter", "-o", adapter)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(adapter.read_text(encoding="utf-8"), generated)

        result = self.cli(source, "--target", "cpp-adapter", "-o", header)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"output would overwrite header", result.stderr)

    def test_header_binding_generation_round_trips_cpp_overloads_and_pointers(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "native api.hpp"
        header.write_text(
            "namespace api {\n"
            "struct Counter { int value; };\n"
            "inline Counter *counter() { static Counter data{4}; return &data; }\n"
            "inline int increase(Counter &counter) { return ++counter.value; }\n"
            "inline int scale(int);\n"
            "inline int scale(int n) { return 3 * n; }\n"
            "inline double scale(double n) { return n / 2; }\n"
            "inline int unsized(int, ...) { return 0; }\n"
            "}\n",
            encoding="utf-8",
        )
        generated = self.directory / "import" / "api.y"
        result = self.cli("bind-header", header, "--symbol", "api::counter", "--symbol", "api::increase",
                          "--symbol", "api::scale", "--prefix", "native", "-o", generated)
        self.assertEqual(result.returncode, 0, result.stderr)
        previous = generated.read_text(encoding="utf-8")
        self.assertIn('#include cpp "../native api.hpp"', previous)
        self.assertIn("as api::Counter;", previous)
        self.assertIn("object_ref_native_pointer_", previous)
        self.assertEqual(previous.count("as api::scale;"), 2)
        source = self.directory / "caller.y"
        source.write_text(
            '#include "import/api.y"\n'
            'outnum(native_api_increase(native_api_counter()));out(32);'
            'outnum(native_api_scale_1(4));out(32);outnum(native_api_scale_2(3.5));',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"5 12 1.75")

        result = self.cli("bind-header", header, "--symbol", "api::unsized", "-o", generated)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"variadic functions", result.stderr)
        self.assertEqual(generated.read_text(encoding="utf-8"), previous)

        result = self.cli("bind-header", header, "--symbol", "api::missing")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"was not declared in the header", result.stderr)

    def test_header_binding_generation_accepts_c_system_headers(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        generated = self.directory / "math.y"
        result = self.cli("bind-header", "<math.h>", "--symbol", "fabs", "-o", generated)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("#include c <math.h>", generated.read_text(encoding="utf-8"))
        source = self.directory / "absolute.y"
        source.write_text('#include "math.y"\noutnum(ffi_fabs(-6.25));', encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"6.25")

    def test_header_binding_uses_the_requested_clang_target(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "platform.h"
        header.write_text(
            "#if defined(__aarch64__)\n"
            "static inline long abi_value(void) { return 8; }\n"
            "#else\n"
            "static inline int abi_value(void) { return 4; }\n"
            "#endif\n", encoding="utf-8",
        )
        for triple, scalar in (("aarch64-linux-gnu", "long"), ("x86_64-linux-gnu", "c_int")):
            with self.subTest(triple=triple):
                result = self.cli("bind-header", header, "--target", triple, "--symbol", "abi_value")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"extern c {scalar} ffi_abi_value()".encode(), result.stdout)
        result = self.cli("bind-header", header, "--symbol", "abi_value", "--sysroot", header)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"sysroot is not a directory", result.stderr)

    def test_header_binding_imports_named_enum_constants_and_exact_64_bit_patterns(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "mask.h"
        c_header.write_text("typedef enum { Negative=-3, Positive=17 } Mask;\n", encoding="utf-8")
        c_bindings = self.directory / "mask-bindings.y"
        result = self.cli("bind-header", c_header, "--enum", "Mask", "-o", c_bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("const int ffi_Mask_Negative = -3;", c_bindings.read_text(encoding="utf-8"))
        cpp_header = self.directory / "mode.hpp"
        cpp_header.write_text(
            "namespace api {\n"
            "enum class Mode:unsigned long long { Normal=7, Max=~0ull, Flag=1ull<<63 };\n"
            "inline unsigned long long bits(Mode m) { return static_cast<unsigned long long>(m); }\n"
            "}\n", encoding="utf-8",
        )
        cpp_bindings = self.directory / "mode-bindings.y"
        result = self.cli("bind-header", cpp_header, "--symbol", "api::bits", "--enum", "api::Mode", "-o", cpp_bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("const int ffi_api_Mode_Flag = -9223372036854775808;", cpp_bindings.read_text(encoding="utf-8"))
        source = self.directory / "mode.y"
        source.write_text(
            '#include "mask-bindings.y"\n#include "mode-bindings.y"\n'
            'outnum(ffi_Mask_Negative);out(32);outnum(ffi_Mask_Positive);out(32);'
            'outnum(ffi_api_bits(ffi_api_Mode_Normal));out(32);outnum(ffi_api_bits(ffi_api_Mode_Max));out(32);'
            'outnum(ffi_api_bits(ffi_api_Mode_Flag));', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"-3 17 7 -1 -9223372036854775808")

    def test_header_binding_imports_integer_macros_and_scoped_constants(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "limits.hpp"
        header.write_text(
            "#define MASK (~0ull)\n#define LONG_BYTES sizeof(long)\n"
            "namespace config { struct Flags { static constexpr bool enabled = true; }; }\n",
            encoding="utf-8",
        )
        bindings = self.directory / "limits.y"
        result = self.cli("bind-header", header, "--target", "x86_64-pc-windows-msvc",
                          "--constant", "MASK", "--constant", "LONG_BYTES",
                          "--constant", "config::Flags::enabled", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        source = self.directory / "app.y"
        source.write_text(
            '#include "limits.y"\nint cells[ffi_LONG_BYTES];'
            'outnum(ffi_MASK);out("|");outnum(len(cells));out("|");outnum(ffi_config_Flags_enabled);',
            encoding="utf-8",
        )
        vm = self.cli("run", "--vm", source)
        self.assertEqual((vm.returncode, vm.stdout, vm.stderr), (0, b"-1|4|1", b""))
        header.write_text(header.read_text(encoding="utf-8").replace("~0ull", "9ull"), encoding="utf-8")
        mismatch = self.cli(source, "--target", "native", "-o", self.program)
        self.assertEqual(mismatch.returncode, 1)
        self.assertIn(b"Native header constant MASK changed", mismatch.stderr)
        self.assertFalse(self.program.exists())

    def test_header_binding_copies_utf8_string_constants_and_detects_drift(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "words.h"
        c_header.write_text(r'#define NOTICE "\u732b" "\0" "a"' "\n", encoding="utf-8")
        cpp_header = self.directory / "words.hpp"
        cpp_header.write_text(r'namespace label { constexpr char title[] = "\u679c" "\0" "b"; }' "\n",
                              encoding="utf-8")
        for header, name, output in ((c_header, "NOTICE", "c-words.y"), (cpp_header, "label::title", "cpp-words.y")):
            result = self.cli("bind-header", header, "--constant", name, "-o", output)
            self.assertEqual(result.returncode, 0, result.stderr)
        source = self.directory / "app.y"
        source.write_text('#include "c-words.y"\n#include "cpp-words.y"\nout(ffi_NOTICE);out(ffi_label_title);',
                          encoding="utf-8")
        output = "猫\0a果\0b".encode()
        self.assert_run(self.cli(source, "--target", "vm"), output)
        self.compile(source)
        self.assert_run(self.run_native(), output)

        cpp_header.write_text(r'namespace label { constexpr char title[] = "\u84dd" "\0" "b"; }' "\n",
                              encoding="utf-8")
        failure = self.cli(source, "--target", "native", "-o", self.program)
        self.assertEqual(failure.returncode, 1)
        self.assertIn(b"Native header constant label::title changed", failure.stderr)
        self.assert_run(self.run_native(), output)
        cpp_header.write_text(r'namespace label { constexpr char title[] = "\u679c" "\0" "b"; }' "\n",
                              encoding="utf-8")

        c_header.write_text(r'#define NOTICE "\u72d7" "\0" "a"' "\n", encoding="utf-8")
        self.compile(source)
        failure = self.run_native()
        self.assertEqual((failure.returncode, failure.stdout), (1, b""))
        self.assertIn(b"before main: Native header constant NOTICE changed", failure.stderr)

    def test_header_binding_uses_native_build_profile_and_command_line_overrides(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        include = self.directory / "native headers"
        include.mkdir()
        (include / "configuration.hpp").write_text("template<class T> concept Enabled = true;\n", encoding="utf-8")
        header = self.directory / "mode.hpp"
        header.write_text(
            '#include <configuration.hpp>\n#if MODE == 2\ninline double mode(){return 3.5;}\n'
            '#else\ninline long mode(){return 7;}\n#endif\n', encoding="utf-8",
        )
        manifest = self.directory / "yproject.toml"
        manifest.write_text(
            '[native]\ndefines=["MODE=1"]\n[profiles.debug.native]\n'
            'include_dirs=["native headers"]\ndefines=["MODE=2"]\ncpp_standard="20"\n',
            encoding="utf-8",
        )
        bindings = self.directory / "mode-bindings.y"
        options = ("--project", manifest, "--build-profile", "debug", "--symbol", "mode")
        result = self.cli("bind-header", header, *options, "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("extern cpp real ffi_mode()", bindings.read_text(encoding="utf-8"))
        override = self.cli("bind-header", header, *options, "-D", "MODE=3")
        self.assertEqual(override.returncode, 0, override.stderr)
        self.assertIn(b"extern cpp long ffi_mode()", override.stdout)
        source = self.directory / "mode.y"
        source.write_text('#include "mode-bindings.y"\noutnum(ffi_mode());', encoding="utf-8")
        self.compile(source, "--project", manifest, "--build-profile", "debug")
        self.assert_run(self.run_native(), b"3.5")

    def test_header_binding_recipe_generates_and_packages_project_relative_files(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        manifest = self.directory / "yproject.toml"
        contents = (
            '[library]\nname="counter"\nversion="1.0.0"\n'
            '[project]\ninclude_dirs=["lib"]\n'
            '[bindings.counter]\nheader="vendor/counter.h"\nsymbols=["counter"]\n'
            'prefix="native"\noutput="lib/internal/counter.y"\n'
        )
        manifest.write_text(contents, encoding="utf-8")
        header = self.directory / "vendor" / "counter.h"
        header.parent.mkdir()
        header.write_text("static int counter(void) { return 42; }\n", encoding="utf-8")
        generated = self.cli("bind-header", "--binding", "counter")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        default = self.directory / "lib" / "internal" / "counter.y"
        source = default.read_text(encoding="utf-8")
        self.assertIn('#include c "../../vendor/counter.h"', source)
        self.assertIn("native_counter() as counter;", source)

        explicit = self.directory / "alternate.y"
        override = self.cli("bind-header", "--binding", "counter", "--prefix", "alt", "-o", explicit)
        self.assertEqual(override.returncode, 0, override.stderr)
        self.assertIn("alt_counter() as counter;", explicit.read_text(encoding="utf-8"))
        self.assertEqual(default.read_text(encoding="utf-8"), source)
        rejected = self.cli("bind-header", "--binding", "counter", "-o", manifest)
        self.assertEqual(rejected.returncode, 1)
        self.assertEqual(manifest.read_text(encoding="utf-8"), contents)

        bundle = self.directory / "counter.ylib"
        packed = self.cli("lib", "pack", "--project", manifest, "-o", bundle)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        with ZipFile(bundle) as archive:
            self.assertEqual(archive.read("files/vendor/counter.h"), header.read_bytes())
            self.assertEqual(archive.read("files/lib/internal/counter.y"), default.read_bytes())

    def test_header_binding_imports_explicit_cpp_template_instances(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "templates.hpp"
        header.write_text(
            "namespace api {\n"
            "template<class T, int Bias> T adjust(T value) { return value + Bias; }\n"
            "struct Meter { int bias;\n"
            "    template<class T> T read(T value) const & { return value + bias; }\n"
            "};\n"
            "inline const Meter* sensor() { static const Meter meter{4}; return &meter; }\n"
            "template<class T> struct Box {\n"
            "    template<class U> static U scale(U value) { return value * sizeof(T); }\n"
            "};\n"
            "}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "templates-bindings.y"
        result = self.cli("bind-header", header, "--symbol", "api::adjust<double, 2>",
                          "--symbol", "api::Meter::read<double>", "--symbol", "api::sensor",
                          "--symbol", "api::Box<char>::scale<int>", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = bindings.read_text(encoding="utf-8")
        self.assertIn("as api::adjust<double,2>;", text)
        self.assertIn("as const_method api::Meter::read<double> &;", text)
        self.assertIn("as api::Box<char>::scale<int>;", text)
        source = self.directory / "use-templates.y"
        source.write_text(
            '#include "templates-bindings.y"\n'
            'outnum(ffi_api_adjust_double_2(1.25));out(32);'
            'outnum(ffi_api_Meter_read_double(ffi_api_sensor(),2.5));out(32);'
            'outnum(ffi_api_Box_char_scale_int(9));',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"3.25 6.5 9")
        failed = self.cli("bind-header", header, "--symbol", "api::adjust<double>", "-o", bindings)
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(bindings.read_text(encoding="utf-8"), text)

    def test_header_binding_selects_exact_cpp_overloads_by_signature(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "overloads.hpp"
        header.write_text(
            "namespace api {\n"
            "inline int choose(int n) { return n + 2; }\n"
            "inline double choose(double n) { return n + .25; }\n"
            "template<class T> T combine(T value) { return value + 3; }\n"
            "template<class T> T combine(T first,T second) { return first * second; }\n"
            "struct Meter {\n"
            "    double read(double n) const & { return n + .75; }\n"
            "    int read(int n) const & { return n + 100; }\n"
            "};\n"
            "inline const Meter* sensor() { static const Meter m{}; return &m; }\n"
            "}\n", encoding="utf-8")
        output = self.directory / "selected-bindings.y"
        result = self.cli("bind-header", header, "--symbol", "api::sensor",
                          "--overload", "api::choose=double(double)", "--overload", "api::choose=int(int)",
                          "--overload", "api::combine<int>=int(int,int)",
                          "--overload", "api::Meter::read=double(api::Meter::*)(double) const &", "-o", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = output.read_text(encoding="utf-8")
        self.assertIn("real ffi_api_choose_1(real)", generated)
        self.assertIn("c_int ffi_api_choose_2(c_int)", generated)
        self.assertIn("c_int ffi_api_combine_int(c_int, c_int)", generated)
        self.assertIn("as const_method api::Meter::read &;", generated)
        source = self.directory / "selected.y"
        source.write_text(
            '#include "selected-bindings.y"\n'
            'outnum(ffi_api_choose_1(1.25));out(32);outnum(ffi_api_choose_2(9));out(32);'
            'outnum(ffi_api_combine_int(5,3));out(32);outnum(ffi_api_Meter_read(ffi_api_sensor(),2.5));',
            encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"1.5 11 15 3.25")
        bad = self.cli("bind-header", header, "--overload", "api::choose=void(double)", "-o", output)
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(output.read_text(encoding="utf-8"), generated)

    def test_header_binding_explicit_c_text_parameters_and_results(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "native-text.h"
        header.write_text(
            "#include <stddef.h>\n#include <wchar.h>\n"
            "static size_t bytes(const char* text) { size_t n=0; while(text[n]) ++n; return n; }\n"
            "static const char* echo(const char* text) { return text; }\n"
            "static const wchar_t* wide(const wchar_t* text) { return text; }\n",
            encoding="utf-8",
        )
        bindings = self.directory / "text-bindings.y"
        result = self.cli("bind-header", header, "--symbol", "bytes", "--symbol", "echo", "--symbol", "wide",
                          "--c-string", "bytes:1", "--c-string", "echo:1", "--c-string", "echo:return",
                          "--c-string", "wide:1", "--c-string", "wide:return", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        contents = bindings.read_text(encoding="utf-8")
        self.assertIn("size_t ffi_bytes(auto_cstr)", contents)
        self.assertIn("cstr ffi_echo(auto_cstr)", contents)
        self.assertIn("wcstr ffi_wide(auto_wcstr)", contents)
        source = self.directory / "use-text.y"
        source.write_text(
            '#include "text-bindings.y"\n'
            'int decoded[3];outnum(ffi_bytes("雪😀"));out(32);'
            'outnum(ffi_echo("雪😀",&decoded[0],3));out(32);out(decoded[0]);out(decoded[1]);out(32);'
            'outnum(ffi_wide("😀雪",&decoded[0],3));out(32);out(decoded[0]);out(decoded[1]);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), "7 2 雪😀 2 😀雪".encode())
        failed = self.cli("bind-header", header, "--symbol", "bytes", "--c-string", "bytes:return", "-o", bindings)
        self.assertEqual(failed.returncode, 1)
        self.assertIn(b"C string result requires", failed.stderr)
        self.assertEqual(bindings.read_text(encoding="utf-8"), contents)

    def test_header_binding_copies_text_into_an_array_with_inferred_capacity(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "message.h"
        header.write_text("static const char* echo(const char* value) { return value; }\n", encoding="utf-8")
        bindings = self.directory / "message.y"
        result = self.cli("bind-header", header, "--symbol", "echo", "--c-string", "echo:1",
                          "--text-output", "echo", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("auto_cstr ffi_echo(auto_cstr)", bindings.read_text(encoding="utf-8"))
        source = self.directory / "text-caller.y"
        source.write_text(
            '#include "message.y"\n'
            'int points[4]=[65,66,67,68];'
            'outnum(ffi_echo("雪😀",slice(points,1,2)));out(32);'
            'out(points[0]);out(points[1]);out(points[2]);out(points[3]);out(32);'
            'outnum(ffi_echo("too long",points));out(32);out(points[1]);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), "2 A雪😀D -2 雪".encode())

        source.write_text('#include "message.y"\nvoid reject(const int points[]) { ffi_echo("A",points); }',
                          encoding="utf-8")
        rejected = self.cli(source, "--target", "ir")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b"read-only view", rejected.stderr)

    def test_header_binding_imports_dynamic_and_fixed_cpp_spans(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "views.hpp"
        header.write_text(
            "#include <span>\n"
            "namespace api {\n"
            "inline int total(std::span<const int, 3> values) { return values[0]+values[1]+values[2]; }\n"
            "inline void bump(std::span<double> values) { for (auto& value : values) value += 0.5; }\n"
            "struct Item { double amount; };\n"
            "inline const std::span<const Item, 2>& sample() {\n"
            "    static constexpr Item values[]{{1.25}, {3.5}};\n"
            "    static const std::span<const Item, 2> view(values); return view;\n"
            "}\n"
            "inline std::span<const int> tail(std::span<const int> values) { return values.subspan(1); }\n"
            "using ReadView = std::span<const int>;\n"
            "inline const ReadView& identity(const ReadView& values) { return values; }\n"
            "inline void change(const std::span<double, 2>& values) { values[1] += 2.5; }\n"
            "}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "spans.y"
        result = self.cli("bind-header", header, "--cpp-standard", "20", "--symbol", "api::total",
                          "--symbol", "api::bump", "--symbol", "api::sample", "--symbol", "api::tail",
                          "--symbol", "api::identity", "--symbol", "api::change", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = bindings.read_text(encoding="utf-8")
        self.assertIn("std_span_in_c_int_3", text)
        self.assertIn("std_span_inout_real", text)
        self.assertIn("std_span_ref_in_ffi_record_api_total_1_2", text)
        self.assertIn("std_span_ref_in_c_int ffi_api_identity(std_span_ref_in_c_int)", text)
        self.assertIn("std_span_ref_inout_real_2", text)
        source = self.directory / "use-spans.y"
        source.write_text(
            '#include "spans.y"\n'
            'auto values=[1,2,3];outnum(ffi_api_total(values));out(32);'
            'auto realValues=[1.25,5.25];ffi_api_bump(realValues);outnum(realValues[1]);out(32);'
            'auto items=ffi_api_sample();outnum(items[1].amount);out(32);'
            'int output[2];outnum(ffi_api_tail(values,output));out(32);outnum(output[1]);out(32);'
            'int whole[3];outnum(ffi_api_identity(values,whole));out(32);outnum(whole[2]);out(32);'
            'ffi_api_change(realValues);outnum(realValues[1]);',
            encoding="utf-8",
        )
        intermediate = self.directory / "span-references.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(source)
        self.assert_run(self.run_native(), b"6 5.75 3.5 2 3 3 3 8.25")
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"6 5.75 3.5 2 3 3 3 8.25")

    def test_header_binding_reuses_c_cpp_compilation_database_settings(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        build_dir = self.directory / "native build"
        include = build_dir / "generated headers"
        include.mkdir(parents=True)
        (include / "feature.hpp").write_text("#define VALUE 3\n", encoding="utf-8")
        header = self.directory / "api.h"
        header.write_text(
            '#include <feature.hpp>\n'
            '#if !defined(ENABLE_API) || (__cplusplus < 202002L && (!defined(_MSVC_LANG) || _MSVC_LANG < 202002L))\n'
            '#error wrong compile settings\n#endif\n'
            'namespace api { inline double read(double value){return value + VALUE + ENABLE_API;} }\n', encoding="utf-8",
        )
        cpp = self.directory / "source file.cpp"
        cpp.write_text('#include "api.h"\n', encoding="utf-8")
        other = self.directory / "other.c"
        other.write_text("int other(void){return 0;}\n", encoding="utf-8")
        database = build_dir / "compile_commands.json"
        entry = {"directory": str(build_dir), "file": str(cpp), "arguments": [
            "unused-c++", "-I", include.name, "-DENABLE_API=2", "-std=c++20", "-c", str(cpp), "-o", "native.o",
        ]}
        entries = [entry, {"directory": str(build_dir), "file": str(other), "arguments": ["unused-cc", str(other)]}]
        database.write_text(json.dumps(entries), encoding="utf-8")
        output = self.directory / "build-settings.y"
        options = ("--symbol", "api::read", "-o", output)
        ambiguous = self.cli("bind-header", header, "--compile-db", build_dir, *options)
        self.assertEqual(ambiguous.returncode, 1)
        self.assertIn(b"choose a source with --compile-unit", ambiguous.stderr)
        generated = self.cli("bind-header", header, "--compile-db", database, "--compile-unit", cpp, *options)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertIn("extern cpp real ffi_api_read(real) as api::read;", output.read_text(encoding="utf-8"))
        database.write_text(json.dumps([entry]), encoding="utf-8")
        single = self.cli("bind-header", header, "--compile-db", build_dir, "--symbol", "api::read")
        self.assertEqual(single.returncode, 0, single.stderr)
        self.assertFalse((build_dir / "native.o").exists())
        caller = self.directory / "example.y"
        caller.write_text('#include "build-settings.y"\noutnum(ffi_api_read(2.25));', encoding="utf-8")
        self.compile(caller, "--native-include-dir", include, "--native-define", "ENABLE_API=2", "--cpp-standard", "20")
        self.assert_run(self.run_native(), b"7.25")

    def test_header_binding_infers_c_and_cpp_callback_signatures(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "callback.h"
        c_header.write_text(
            "typedef double (*TransformC)(const void *, double);\n"
            "static inline double apply_c(TransformC fn, double x) { return fn(0, x); }\n"
            "typedef double (*Bad)(double, ...);\n"
            "static inline double unsupported(Bad fn, double x) { return fn(x); }\n",
            encoding="utf-8",
        )
        cpp_header = self.directory / "callback.hpp"
        cpp_header.write_text(
            "#include <functional>\nnamespace api {\n"
            "using Transform = std::function<double(double)>;\n"
            "inline double apply(const Transform &fn, double x) { return fn(x) + 0.5; }\n"
            "inline const int &modify(int &value) { value += 4; return value; }\n"
            "inline const double &measure(const double &value) { return value; }\n}\n",
            encoding="utf-8",
        )
        c_bindings = self.directory / "callback-c.y"
        cpp_bindings = self.directory / "callback-cpp.y"
        c_result = self.cli("bind-header", c_header, "--all", "--skip-unsupported", "-o", c_bindings)
        self.assertEqual(c_result.returncode, 0, c_result.stderr)
        self.assertIn(b"skipped unsupported: callback requires a non-variadic prototype", c_result.stderr)
        self.assertIn("extern callback", c_bindings.read_text(encoding="utf-8"))
        cpp_result = self.cli("bind-header", cpp_header, "--symbol", "api::apply",
                              "--symbol", "api::modify", "--symbol", "api::measure", "-o", cpp_bindings)
        self.assertEqual(cpp_result.returncode, 0, cpp_result.stderr)
        bindings = cpp_bindings.read_text(encoding="utf-8")
        self.assertIn("std_function_ref_ffi_callback_", bindings)
        self.assertIn("constref_c_int ffi_api_modify(ref_c_int)", bindings)
        self.assertIn("constref_real ffi_api_measure(constref_real)", bindings)
        source = self.directory / "callback.y"
        source.write_text(
            '#include "callback-c.y"\n#include "callback-cpp.y"\n'
            'real pass(int pointer,real x){return x+pointer;}real twice(real x){return x*2;}'
            'auto c_callback(){return &pass;} auto cpp_callback(){return &twice;}'
            'auto fn=cpp_callback();outnum(ffi_apply_c(c_callback(),2.25));out(32);outnum(ffi_api_apply(fn,3));out(32);'
            'int integer=3;real number=1.25;outnum(ffi_api_modify(&integer));out(32);outnum(integer);out(32);'
            'outnum(ffi_api_measure(number));',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"2.25 6.5 7 7 1.25")

    def test_header_binding_converts_cpp_strings_and_views(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "text.hpp"
        header.write_text(
            "#include <string>\n#include <string_view>\nnamespace api {\n"
            'inline std::string greet(std::string name) { return "hi " + name; }\n'
            "inline std::size_t bytes(std::string_view input) { return input.size(); }\n"
            "inline std::size_t wide(const std::wstring &input) { return input.size(); }\n"
            "inline const std::string_view& echo(const std::string_view& input) { return input; }\n"
            "inline const std::wstring_view& wide_echo(const std::wstring_view& input) { return input; }\n"
            "inline const std::u16string_view& utf16_echo(const std::u16string_view& input) { return input; }\n"
            'inline std::string_view fixed() { return "OK"; }\n}\n',
            encoding="utf-8",
        )
        bindings = self.directory / "text-bindings.y"
        result = self.cli("bind-header", header, "--all", "--namespace", "api", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        self.assertIn("std_string ffi_api_greet(auto_std_string)", generated)
        self.assertIn("ffi_api_bytes(auto_std_string_view)", generated)
        self.assertIn("ffi_api_wide(auto_std_wstring_ref)", generated)
        self.assertIn("std_string_view_ref ffi_api_echo(auto_std_string_view_ref)", generated)
        self.assertIn("std_wstring_view_ref ffi_api_wide_echo(auto_std_wstring_view_ref)", generated)
        self.assertIn("std_u16string_view_ref ffi_api_utf16_echo(auto_std_u16string_view_ref)", generated)
        source = self.directory / "text.y"
        source.write_text(
            '#include "text-bindings.y"\nint output[16];'
            'int length=ffi_api_greet("雪",output,16);for(int i=0;i<length;i++){out(output[i]);}'
            'out(32);outnum(ffi_api_bytes("雪"));out(32);outnum(ffi_api_wide("A雪"));out(32);'
            'length=ffi_api_fixed(output,16);for(int i=0;i<length;i++){out(output[i]);}'
            'out(32);length=ffi_api_echo("雪😀",output,16);for(int i=0;i<length;i++){out(output[i]);}'
            'out(32);length=ffi_api_wide_echo("😀雪",output,16);for(int i=0;i<length;i++){out(output[i]);}'
            'out(32);length=ffi_api_utf16_echo("A😀",output,16);for(int i=0;i<length;i++){out(output[i]);}',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), "hi 雪 3 2 OK 雪😀 😀雪 A😀".encode("utf-8"))

    def test_header_binding_infers_nested_cpp_value_containers(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "values.hpp"
        header.write_text(
            "#include <optional>\n#include <tuple>\n#include <utility>\n#include <variant>\nnamespace api {\n"
            "using Result = std::optional<std::pair<int,double>>;\n"
            "inline Result make(int n) { return std::pair<int,double>(n,n+0.25); }\n"
            "inline void adjust(Result &entry) { entry->first+=2; entry->second+=1; }\n"
            "inline std::tuple<int,std::optional<double>> tuple_value() { return {6,4.5}; }\n"
            "inline std::variant<int,double> choice() { return 1.75; }\n}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "value-bindings.y"
        result = self.cli("bind-header", header, "--all", "--namespace", "api", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        for declaration in ("extern optional", "extern record value", "extern tuple", "extern variant"):
            self.assertIn(declaration, generated)
        source = self.directory / "values.y"
        source.write_text(
            '#include "value-bindings.y"\n'
            'auto item=ffi_api_make(5);outnum(item.present);out(32);ffi_api_adjust(&item);'
            'outnum(item.value.first);out(32);outnum(item.value.second);out(32);'
            'auto tuple=ffi_api_tuple_value();outnum(tuple.item0);out(32);outnum(tuple.item1.value);out(32);'
            'auto selected=ffi_api_choice();outnum(selected.index);out(32);outnum(selected.item1);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"1 7 6.25 6 4.5 1 1.75")

    def test_c_complex_values_round_trip_float_formats_and_nested_arrays(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        if Path(compiler_command(self.target, None)[0]).stem.lower() == "cl":
            self.skipTest("requires a native C compiler with C99 complex types")
        header = self.directory / "waves.h"
        header.write_text(r"""
            typedef double _Complex Wave;
            typedef float _Complex Ripple;
            typedef long double _Complex DeepWave;
            static inline Wave wave(double re, double im) {
                Wave result; __real__ result=re; __imag__ result=im; return result;
            }
            static inline Ripple ripple(float re, float im) {
                Ripple result; __real__ result=re; __imag__ result=im; return result;
            }
            static inline DeepWave deep(long double re, long double im) {
                DeepWave result; __real__ result=re; __imag__ result=im; return result;
            }
            static inline Wave rotate(Wave value) { return wave(-__imag__ value,__real__ value); }
            static inline Ripple twin(Ripple value) { return value; }
            struct Tray { Wave points[2]; Ripple small; int marker; };
            static inline struct Tray tray(void) {
                struct Tray value={{wave(1,2),wave(3,4)},ripple(0.125f,-0.0f),9};
                return value;
            }
            static inline struct Tray echo(struct Tray value) { return value; }
            """, encoding="utf-8")
        bound = self.directory / "binding.y"
        symbols = ("wave", "ripple", "deep", "rotate", "twin", "tray", "echo")
        arguments = [part for symbol in symbols for part in ("--symbol", symbol)]
        result = self.cli("bind-header", header, *arguments, "-o", bound)
        self.assertEqual(result.returncode, 0, result.stderr)
        declarations = bound.read_text(encoding="utf-8")
        self.assertIn("(real32 re, real32 im) as float _Complex;", declarations)
        self.assertIn("(real re, real im) as double _Complex;", declarations)
        self.assertIn("(long_double re, long_double im) as long double _Complex;", declarations)
        self.assertEqual(declarations.count(") as double _Complex;"), 1)

        source = self.directory / "waves.y"
        source.write_text(r"""
            #include "binding.y"
            int main() {
                auto original=ffi_wave(1.25,-0.0);
                auto rotated=ffi_rotate(original);
                println(original.re);
                println(real_bits(original.im));
                println(real_bits(rotated.re));
                println(rotated.im);
                auto tiny=ffi_ripple(0.1,-0.0);
                auto copied=ffi_twin(tiny);
                println(real_bits(copied.re));
                println(real_bits(copied.im));
                auto storage=ffi_tray();
                storage.points[0].re=12.5;
                storage.points[1].im=-6.25;
                auto mirrored=ffi_echo(storage);
                println(mirrored.points[0].re);
                println(mirrored.points[1].im);
                println(mirrored.small.re);
                println(real_bits(mirrored.small.im));
                println(mirrored.marker);
                auto long_value=ffi_deep(102.25,-17.5);
                println(long_value.re);
                println(long_value.im);
                return 0;
            }
            """, encoding="utf-8")
        intermediate = self.directory / "complex data.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("double%20_Complex", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        float32 = unpack("<f", pack("<f", 0.1))[0]
        expected_bits, = unpack("<q", pack("<d", float32))
        minus_zero = -(1 << 63)
        expected = (f"1.25\n{minus_zero}\n0\n1.25\n{expected_bits}\n{minus_zero}\n"
                    f"12.5\n-6.25\n0.125\n{minus_zero}\n9\n102.25\n-17.5\n")
        self.assert_run(self.run_native(), expected.encode())

    def test_header_binding_generates_cpp_complex_clock_and_bitset_records(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "numeric.hpp"
        header.write_text(
            "#include <bitset>\n#include <chrono>\n#include <complex>\n#include <optional>\nnamespace numeric {\n"
            "using Segment = std::chrono::duration<double, std::ratio<1,100>>;\n"
            "using Stamp = std::chrono::time_point<std::chrono::steady_clock, Segment>;\n"
            "inline std::optional<std::complex<float>> wave() { return std::complex<float>(4,-2.5f); }\n"
            "inline void conjugate(std::complex<float>& value) { value = std::conj(value); }\n"
            "inline Stamp stamp() { return Stamp(Segment(22.5)); }\n"
            "inline double ticks(const Stamp& stamp) { return stamp.time_since_epoch().count(); }\n"
            "inline std::bitset<70> mask() { return std::bitset<70>().set(66); }\n"
            "inline bool marked(const std::bitset<70>& mask) { return mask.test(66) && mask.test(0); }\n}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "numeric-bindings.y"
        result = self.cli("bind-header", header, "--all", "--namespace", "numeric", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        for declaration in ("std::complex<float>", "real32 re, real32 im", "std::chrono::duration<",
                            "std::chrono::time_point<", "bool bits[70]", "std::bitset<70>"):
            self.assertIn(declaration, generated)
        source = self.directory / "numeric.y"
        source.write_text(
            '#include "numeric-bindings.y"\n'
            'auto got=ffi_numeric_wave();outnum(got.present);out(32);'
            'auto wave=got.value;ffi_numeric_conjugate(&wave);'
            'outnum(wave.re);out(32);outnum(wave.im);out(32);'
            'auto stamp=ffi_numeric_stamp();outnum(stamp.sinceEpoch.ticks);out(32);'
            'stamp.sinceEpoch.ticks=7.25;outnum(ffi_numeric_ticks(stamp));out(32);'
            'auto bits=ffi_numeric_mask();outnum(bits.bits[66]);out(32);'
            'bits.bits[0]=true;outnum(ffi_numeric_marked(bits));',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"1 4 2.5 22.5 7.25 1 1")

    def test_header_binding_imports_typed_float_and_boolean_references(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "typed-references.hpp"
        header.write_text(
            "namespace scalars {\n"
            "inline const float &modify(float &value,const float &initial) {\n"
            "    value += &value==&initial ? 0.5f : 10.0f;\n    return value;\n}\n"
            "inline const bool &flip(bool &value,const bool &initial) {\n"
            "    value = &value==&initial ? !initial : true;\n    return value;\n}\n}\n",
            encoding="utf-8",
        )
        c_source = self.directory / "multiply.c"
        c_source.write_text("void times_two(float *value) { *value *= 2; }\n", encoding="utf-8")
        bindings = self.directory / "typed-references.y"
        result = self.cli("bind-header", header, "--all", "--namespace", "scalars", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        self.assertIn("constref_real32 ffi_scalars_modify(ref_real32, constref_real32)", generated)
        self.assertIn("constref_boolean ffi_scalars_flip(ref_boolean, constref_boolean)", generated)
        source = self.directory / "use-references.y"
        source.write_text(
            '#include "typed-references.y"\n'
            'extern c void times_two(inout_real32 value);\n'
            'extern cpp constref_f32 legacy_float(ref_f32 value,constref_f32 initial) as scalars::modify;\n'
            'extern cpp constref_bool legacy_bool(ref_bool value,constref_bool initial) as scalars::flip;\n'
            'real value=2.25;auto result=ffi_scalars_modify(&value,value);outnum(result);out(32);'
            'times_two(&value);outnum(value);out(32);'
            'bool enabled=true;auto flipped=ffi_scalars_flip(&enabled,enabled);outnum(flipped);out(32);'
            'outnum(enabled);out(32);int bits=0x40100000;outnum(legacy_float(&bits,&bits));out(32);'
            'int flag=0;outnum(legacy_bool(&flag,&flag));',
            encoding="utf-8",
        )
        intermediate = self.directory / "typed-references.ir"
        result = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("constref_real32", intermediate.read_text(encoding="utf-8"))
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options, "--native-source", c_source)
            self.assert_run(self.run_native(), b"2.75 5.5 0 0 1076887552 1")

    def test_header_binding_imports_native_pointer_output_parameters(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "c-handles.h"
        c_header.write_text(
            "typedef struct Counter {int value;} Counter;\n"
            "static Counter c_value={37};\n"
            "static inline void fill_handle(Counter **slot) { *slot=&c_value; }\n"
            "static inline int read_handle(Counter *const *slot) { return (*slot)->value; }\n",
            encoding="utf-8",
        )
        cpp_header = self.directory / "cpp-handles.hpp"
        cpp_header.write_text(
            "namespace cpp {\nstruct Cell {int value;};\n"
            "inline const Cell stored{51};\n"
            "inline void fill(const Cell *&slot) { slot=&stored; }\n"
            "inline const Cell *const &view(const Cell *const &slot) { return slot; }\n"
            "inline int read(const Cell *slot) { return slot->value; }\n}\n",
            encoding="utf-8",
        )
        for header, binding, prefix in ((c_header, "bind-c.y", "capi"), (cpp_header, "bind-cpp.y", "cppapi")):
            output = self.directory / binding
            result = self.cli("bind-header", header, "--all", "--prefix", prefix, "-o", output)
            self.assertEqual(result.returncode, 0, result.stderr)
        c_bindings = (self.directory / "bind-c.y").read_text(encoding="utf-8")
        self.assertIn("fill_handle(inout_capi_pointer_", c_bindings)
        self.assertIn("read_handle(in_capi_pointer_", c_bindings)
        cpp_bindings = (self.directory / "bind-cpp.y").read_text(encoding="utf-8")
        self.assertIn("cppapi_cpp_fill(ref_cppapi_pointer_", cpp_bindings)
        self.assertIn("cppapi_cpp_view(constref_cppapi_pointer_", cpp_bindings)
        source = self.directory / "handles.y"
        source.write_text(
            '#include "bind-c.y"\n#include "bind-cpp.y"\n'
            'int cHandle=0;capi_fill_handle(&cHandle);outnum(capi_read_handle(cHandle));out(32);'
            'int cppHandle=0;cppapi_cpp_fill(&cppHandle);'
            'auto observed=cppapi_cpp_view(cppHandle);outnum(cppapi_cpp_read(observed));',
            encoding="utf-8",
        )
        intermediate = self.directory / "handles.ir"
        result = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options)
            self.assert_run(self.run_native(), b"37 51")

    def test_header_binding_copies_back_mutable_cpp_strings_and_preserves_aliases(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "text editing.hpp"
        header.write_text(
            "#include <string>\nnamespace text {\n"
            "inline std::string &append(std::string &a,std::string &b) {"
            'a+=u8"汉";b+=u8"😀";return a;}\n'
            'inline void wide(std::wstring &a) {a+=L"😀";}\n'
            'inline void utf16(std::u16string &a) {a+=u"汉";}\n'
            'inline void utf32(std::u32string &a) {a+=U"😀";}\n'
            "inline void empty(std::string &a) {a.clear();}\n"
            "inline void grow(std::string &a) {a.append(70,'x');}\n"
            "inline void invalid(std::string &a) {a.assign(1,static_cast<char>(0xFF));}\n"
            "inline void nul(std::string &a) {a.assign(1, '\\0');}\n}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "text-bindings.y"
        result = self.cli("bind-header", header, "--all", "--namespace", "text", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        self.assertIn("std_string_mut ffi_text_append(auto_std_string_mut, auto_std_string_mut)", generated)
        self.assertIn("ffi_text_wide(auto_std_wstring_mut)", generated)
        source = self.directory / "text.y"
        source.write_text(
            '#include <system.y>\n#include "text-bindings.y"\n'
            'int value[8]="A";int other[8];'
            'if(args_count()==1){ffi_text_grow(value);}'
            'if(args_count()==2){ffi_text_invalid(value);}'
            'if(args_count()==3){ffi_text_nul(value);}'
            'if(args_count()==4){ffi_text_append(slice(value,0,4),slice(value,1,4),&other[0],len(other));}'
            'outnum(ffi_text_append(value,value,&other[0],len(other)));out(32);'
            'outnum(value[1]);out(32);outnum(value[2]);out(32);outnum(value[3]);out(32);outnum(other[2]);out(32);'
            'int wide[4]="B";ffi_text_wide(wide);outnum(wide[1]);out(32);'
            'int shortText[4]="C";ffi_text_utf16(shortText);outnum(shortText[1]);out(32);'
            'int longText[4]="D";ffi_text_utf32(longText);outnum(longText[1]);out(32);'
            'ffi_text_empty(value);outnum(value[0]);',
            encoding="utf-8",
        )
        intermediate = self.directory / "mutable text.ir"
        result = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options)
            self.assert_run(self.run_native(), b"3 27721 128512 0 128512 128512 27721 128512 0")
        for count, message in (
            (1, b"updated foreign text does not fit the Y buffer"),
            (2, b"invalid Unicode or embedded NUL in updated foreign text"),
            (3, b"invalid Unicode or embedded NUL in updated foreign text"),
            (4, b"overlapping foreign buffers must share type, address and length"),
        ):
            with self.subTest(count=count):
                failed = subprocess.run([str(self.program), *(["test"] * count)], capture_output=True, timeout=5)
                self.assertEqual((failed.returncode, failed.stdout), (1, b""))
                self.assertIn(message, failed.stderr)

    def test_header_binding_adapts_annotated_scalar_pointer_arguments(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        bindings = self.directory / "math pointers.y"
        command = ("bind-header", "<math.h>", "--symbol", "frexp", "--symbol", "modf", "-o", bindings)
        generated = self.cli(*command, "--pointer-arg", "frexp:2=out", "--pointer-arg", "modf:2=out")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        declarations = bindings.read_text(encoding="utf-8")
        self.assertIn("ffi_frexp(real, out_c_int)", declarations)
        self.assertIn("ffi_modf(real, out_real)", declarations)
        source = self.directory / "scalars.y"
        source.write_text(
            '#include "math pointers.y"\n'
            'int exponent=0;real integer=0;outnum(ffi_frexp(12.0,&exponent));out(32);outnum(exponent);out(32);'
            'outnum(ffi_modf(-3.75,&integer));out(32);outnum(integer);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"0.75 4 -0.75 -3")
        for flag, expected in (
            ("frexp:1=out", b"requires a pointer parameter"),
            ("modf:2=in", b"requires a const pointee"),
            ("frexp:3=out", b"exceeds the function's 2 arguments"),
        ):
            with self.subTest(flag=flag):
                rejected = self.cli(*command, "--pointer-arg", flag)
                self.assertEqual(rejected.returncode, 1, rejected.stdout)
                self.assertIn(expected, rejected.stderr)
        self.assertEqual(bindings.read_text(encoding="utf-8"), declarations)

    def test_public_c_status_bindings_lift_scalar_output_and_preserve_codes(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "sensor.h"
        header.write_text(
            'typedef enum { OK=1, MISSING=-9 } SensorStatus;\n'
            'static inline SensorStatus probe(int channel, double *value) {\n'
            '    *value = channel + 0.25; return channel < 0 ? MISSING : OK;\n}\n'
            'static inline int check(int channel) { return channel == 42 ? 0 : -17; }\n', encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nsensor="sensor.y"\n'
            '[bindings.sensor]\nheader="sensor.h"\noutput="sensor.y"\n'
            'exports={probe="read",check="check"}\npointer_args=["probe:2=out"]\n'
            'status_results=["probe=1","check"]\n', encoding="utf-8",
        )
        generated = self.cli("bind-header", "--project", self.directory, "--binding", "sensor")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        source = self.directory / "main.y"
        source.write_text(
            'import sensor;\nimport std.result as r;\n'
            'r::Status main(){auto value=sensor::read(channel=23)?;outnum(value);out("|");'
            'outnum(sensor::read(-1).error().code);out("|");sensor::check(42)?;'
            'outnum(sensor::check(1).error().code);return r::success();}\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"23.25|-9|-17")
        rejected = self.cli("bind-header", header, "--symbol", "probe", "--status-result", "probe=1")
        self.assertEqual(rejected.returncode, 1, rejected.stdout)
        self.assertIn(b"requires a public --export", rejected.stderr)

    def test_c_resource_recipe_releases_failed_acquisitions_and_shared_handles_once(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        (self.directory / "item.h").write_text(
            '#include <stdlib.h>\ntypedef struct {int value;} Item;\nstatic int releases;\n'
            'static inline int acquire(int value, Item **out) {\n'
            '    *out=malloc(sizeof(Item)); if (!*out) return -2;\n'
            '    (*out)->value=value; return value<0 ? -21 : 0;\n}\n'
            'static inline void release(Item *item){++releases;free(item);}\n'
            'static inline int read_item(const Item *item){return item->value;}\n'
            'static inline int released(void){return releases;}\n', encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nitem="item.y"\n'
            '[bindings.item]\nheader="item.h"\noutput="item.y"\nexports={acquire="open",released="released"}\n'
            '[bindings.item.resources.Item]\nacquire="acquire"\noutput=2\nrelease="release"\n'
            'release_on_error=true\nmethods={read_item="read"}\n', encoding="utf-8",
        )
        generated = self.cli("bind-header", "--project", self.directory, "--binding", "item")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        source = self.directory / "main.y"
        source.write_text(
            'import item;\nimport std.result as r;\n'
            'r::Status main(){outnum(item::open(-1).error().code);outnum(item::released());'
            '{using auto local=item::open(2)?;outnum(local.read()?);}outnum(item::released());'
            'auto first=item::open(9)?;auto second=first;second.close();first.close();'
            'outnum(first.read().error().code);outnum(item::released());return r::success();}\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"-21122-13")

    def test_c_resource_recipe_keeps_a_parent_alive_for_its_children(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        (self.directory / "owners.h").write_text(
            '#include <stdlib.h>\n'
            'typedef struct {int value;} Parent;\n'
            'typedef struct {const Parent *parent;} Child;\n'
            'static int parents,children;\n'
            'static inline Parent *open_parent(int val){Parent *p=malloc(sizeof(Parent));'
            'if(p) p->value=val;return p;}\n'
            'static inline void close_parent(Parent *p){++parents;free(p);}\n'
            'static inline int open_child(const Parent *p, int id, Child **out, const Parent **info){'
            'if(id!=1)return -9;*out=malloc(sizeof(Child));if(!*out)return -2;'
            '(*out)->parent=p;*info=p;return 0;}\n'
            'static inline int read_child(const Child *c){return c->parent->value;}\n'
            'static inline void close_child(Child *c){++children;free(c);}\n'
            'static inline int releases(void){return 10*parents+children;}\n', encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nowners="owners.y"\n'
            '[bindings.owners]\nheader="owners.h"\noutput="owners.y"\n'
            'exports={open_parent="open",releases="releases"}\n'
            'argument_values=["open_child:2=1"]\ndiscard_outputs=["open_child:4"]\n'
            '[bindings.owners.resources.Parent]\nacquire="open_parent"\nrelease="close_parent"\n'
            '[bindings.owners.resources.Child]\nreceiver="Parent"\nmethod="child"\n'
            'acquire="open_child"\noutput=3\nrelease="close_child"\nmethods={read_child="read"}\n',
            encoding="utf-8",
        )
        generated = self.cli("bind-header", "--project", self.directory, "--binding", "owners")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        source = self.directory / "main.y"
        source.write_text(
            'import owners;\nimport std.result as r;\n'
            'r::Status main(){auto p=owners::open(23)?;auto a=p.child()?;auto b=p.child()?;p.close();'
            'outnum(p.child().error().code);out("|");outnum(owners::releases());out("|");'
            'outnum(a.read()?);out("|");a.close();outnum(owners::releases());out("|");'
            'outnum(b.read()?);out("|");b.close();outnum(owners::releases());return r::success();}\n',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"-1|0|23|1|23|12")

    def test_header_binding_adapts_c_buffers_with_the_declared_integer_length(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "byte buffers.h"
        header.write_text(
            "typedef unsigned char small_count;\n"
            "static inline void fill(unsigned char *bytes, unsigned int count, unsigned char base) {\n"
            "    for (unsigned int i = 0; i < count; ++i) bytes[i] = base + i;\n}\n"
            "static inline int sum(const unsigned char *bytes, small_count count) {\n"
            "    int sum = 0; for (small_count i = 0; i < count; ++i) sum += bytes[i]; return sum;\n}\n"
            "int bad_length(const unsigned char *bytes, double count);\n",
            encoding="utf-8",
        )
        bindings = self.directory / "bytes.y"
        result = self.cli("bind-header", header, "--symbol", "fill", "--symbol", "sum", "--buffer-arg", "fill:1=out",
                          "--buffer-arg", "sum:1=in", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        self.assertIn("ffi_fill(array_out_u8_count_c_uint, u8)", generated)
        self.assertIn("ffi_sum(array_in_u8_count_u8)", generated)
        source = self.directory / "main.y"
        source.write_text(
            '#include <system.y>\n#include "bytes.y"\n'
            'if(args_count()){int tooMany[256];outnum(ffi_sum(tooMany));}'
            'int data[6];ffi_fill(slice(data,1,4),7);outnum(data[0]);out(32);outnum(data[4]);out(32);'
            'outnum(ffi_sum(slice(data,1,4)));out(32);outnum(data[5]);',
            encoding="utf-8",
        )
        intermediate = self.directory / "main.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options)
            self.assert_run(self.run_native(), b"0 10 34 0")
            oversized = subprocess.run([str(self.program), "large"], capture_output=True, timeout=5)
            self.assertEqual((oversized.returncode, oversized.stdout), (1, b""))
            self.assertIn(b"buffer length at slot 1", oversized.stderr)
        for symbol, annotation, extra, expected in (
            ("bad_length", "bad_length:1=in", (), b"requires an integer length parameter"),
            ("sum", "sum:2=in", (), b"requires an immediately following length argument"),
            ("sum", "sum:1=in", ("--pointer-arg", "sum:2=out"), b"overlapping annotations"),
        ):
            with self.subTest(annotation=annotation, extra=extra):
                result = self.cli("bind-header", header, "--symbol", symbol, "--buffer-arg", annotation, *extra)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(expected, result.stderr)

    def test_header_binding_applies_c_promotions_to_annotated_variadic_types(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "variadic import.h"
        header.write_text(
            "#include <stdarg.h>\n#include <string.h>\n"
            "static inline int adjust(int base, ...) {\n"
            "    va_list args; va_start(args, base);\n"
            "    int offset=va_arg(args,int);double scale=va_arg(args,double);\n"
            "    const char *word=va_arg(args,const char *);va_end(args);\n"
            "    return base+offset+(int)(scale*10)+(int)strlen(word);\n}\n"
            "static inline int passthrough(int value, ...) {return value;}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "variadic bindings.y"
        command = ("bind-header", header, "--all", "-o", bindings)
        result = self.cli(*command, "--variadic", "adjust=i8,real32,auto_cstr", "--variadic", "passthrough=")
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        self.assertIn("ffi_adjust(c_int, ..., i8, real32, auto_cstr)", generated)
        source = self.directory / "use variadic.y"
        source.write_text('#include "variadic bindings.y"\noutnum(ffi_adjust(8,-2,1.25,"雪"));out(32);'
                          'outnum(ffi_passthrough(8));', encoding="utf-8")
        intermediate = self.directory / "variadic.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options)
            self.assert_run(self.run_native(), b"21 8")
        invalid = self.cli(*command, "--variadic", "adjust=i8,void")
        self.assertEqual(invalid.returncode, 1)
        self.assertIn(b"unsupported variadic argument type", invalid.stderr)

    def test_header_binding_imports_pointer_values_inside_cpp_results(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "pointer results.hpp"
        header.write_text(
            "#include <optional>\n#include <tuple>\n#include <utility>\n#include <variant>\n"
            "namespace handles {\n"
            "struct Entry {int score;}; inline Entry entry{37};\n"
            "inline std::optional<const Entry*> select(int mode) {\n"
            "    if (mode == 0) return std::nullopt;\n"
            "    if (mode == 1) return static_cast<const Entry*>(nullptr);\n"
            "    return &entry;\n}\n"
            "inline int inspect(const std::optional<const Entry*> &value) {"
            "return value ? (*value ? (*value)->score : -1) : -2;}\n"
            "inline int read(const Entry* value) {return value ? value->score : -1;}\n"
            "inline std::pair<Entry*, int> paired() {return {&entry, 16};}\n"
            "inline std::tuple<const Entry*, bool> tupled() {return {&entry, true};}\n"
            "inline std::variant<const Entry*, int> varied(int mode) {"
            "if (mode == 0) return &entry; return 85;}\n}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "pointer result bindings.y"
        generated = self.cli("bind-header", header, "--all", "--namespace", "handles", "-o", bindings)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        declarations = bindings.read_text(encoding="utf-8")
        self.assertIn("extern optional", declarations)
        self.assertIn("std::pair<", declarations)
        source = self.directory / "test pointer results.y"
        source.write_text(
            '#include "pointer result bindings.y"\n'
            'auto absent=ffi_handles_select(0);auto empty=ffi_handles_select(1);auto selected=ffi_handles_select(2);'
            'outnum(absent.present);out(32);outnum(empty.present);out(32);outnum(empty.value);out(32);'
            'outnum(ffi_handles_inspect(absent));out(32);outnum(ffi_handles_inspect(empty));out(32);'
            'outnum(ffi_handles_inspect(selected));out(32);'
            'auto pair=ffi_handles_paired();outnum(ffi_handles_read(pair.first));out(32);outnum(pair.second);out(32);'
            'auto tuple=ffi_handles_tupled();outnum(ffi_handles_read(tuple.item0));out(32);outnum(tuple.item1);out(32);'
            'auto variant=ffi_handles_varied(0);outnum(ffi_handles_read(variant.item0));out(32);'
            'outnum(ffi_handles_varied(1).item1);',
            encoding="utf-8",
        )
        intermediate = self.directory / "pointer results.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options)
            self.assert_run(self.run_native(), b"0 1 0 -2 -1 37 37 16 37 1 37 85")

    def test_header_binding_preserves_stateful_unique_pointer_deleters(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "custom-owners.hpp"
        header.write_text(
            "#include <memory>\nnamespace storage {\n"
            "inline int released=0; struct Entry {int score;};\n"
            "struct Closer {int weight; explicit Closer(int value):weight(value){}\n"
            "    void operator()(Entry* value) const {released+=weight;delete value;}\n};\n"
            "using Owner=std::unique_ptr<Entry,Closer>;\n"
            "inline Owner make(int score,int weight) {return Owner(score ? new Entry{score} : nullptr,Closer(weight));}\n"
            "inline int inspect(const Owner &handle) {return handle ? handle->score : -1;}\n"
            "inline int read(const Entry *handle) {return handle ? handle->score : -1;}\n"
            "inline void replace(Owner &handle,int score) {handle.reset(new Entry{score});}\n"
            "inline int consume(Owner handle) {return handle ? handle->score : -1;}\n"
            "inline int consume_two(Owner left,Owner right) {return inspect(left)+inspect(right);}\n"
            "inline int total() {return released;}\n}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "custom owner bindings.y"
        generated = self.cli("bind-header", header, "--all", "--namespace", "storage", "-o", bindings)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        declarations = bindings.read_text(encoding="utf-8")
        self.assertIn("ffi_storage_consume(take_unique_ptr_owner_", declarations)
        self.assertIn("ffi_storage_inspect(object_constref_", declarations)
        source = self.directory / "custom owners.y"
        source.write_text(
            '#include <system.y>\n#include "custom owner bindings.y"\n'
            'int owner=ffi_storage_make(15,4);int missing=0;'
            'if(args_count()==1){ffi_storage_consume_two(&owner,&owner);}'
            'if(args_count()==2){ffi_storage_consume(&missing);}'
            'outnum(ffi_storage_inspect(owner));out(32);'
            'outnum(ffi_storage_read(ffi_borrow_custom_owners_1(owner)));out(32);'
            'ffi_storage_replace(owner,20);outnum(ffi_storage_total());out(32);'
            'outnum(ffi_storage_consume(&owner));out(32);outnum(owner);out(32);outnum(ffi_storage_total());out(32);'
            'int empty=ffi_storage_make(0,5);outnum(ffi_storage_inspect(empty));out(32);'
            'ffi_release_custom_owners_1(empty);'
            'int final=ffi_storage_make(9,7);ffi_release_custom_owners_1(final);outnum(ffi_storage_total());',
            encoding="utf-8",
        )
        intermediate = self.directory / "custom owners.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        for path, options in ((source, ()), (intermediate, ("--from-ir",))):
            self.compile(path, *options)
            self.assert_run(self.run_native(), b"15 15 4 20 0 8 -1 15")
        for arguments, expected in (
            (["duplicate"], b"cannot transfer the same native pointer twice"),
            (["missing", "owner"], b"has no native owner"),
        ):
            failed = subprocess.run([str(self.program), *arguments], capture_output=True, timeout=5)
            self.assertEqual((failed.returncode, failed.stdout), (1, b""))
            self.assertIn(expected, failed.stderr)

    def test_header_binding_generates_cpp_smart_pointer_ownership_helpers(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "ownership.hpp"
        header.write_text(
            "#include <memory>\nnamespace api {\n"
            "inline int live=0; struct Item{int value; explicit Item(int n):value(n){++live;}~Item(){--live;}};\n"
            "inline std::unique_ptr<Item> make_unique(int n){return std::make_unique<Item>(n);}\n"
            "inline int take(std::unique_ptr<Item> item){return item->value;}\n"
            "inline std::shared_ptr<Item> make_shared(int n){return std::make_shared<Item>(n);}\n"
            "inline std::shared_ptr<Item> copy(std::shared_ptr<Item> item){return item;}\n"
            "inline long count(const std::shared_ptr<Item>& item){return item.use_count();}\n"
            "inline int read(const Item *item){return item->value;}\n"
            "inline int living(){return live;}\n}\n",
            encoding="utf-8",
        )
        bindings = self.directory / "ownership-bindings.y"
        result = self.cli("bind-header", header, "--all", "--namespace", "api", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = bindings.read_text(encoding="utf-8")
        for declaration in ("take_unique_ptr_", "shared_ptr_ref_", "ffi_release_ownership_1", "ffi_borrow_ownership_2"):
            self.assertIn(declaration, generated)
        source = self.directory / "ownership.y"
        source.write_text(
            '#include "ownership-bindings.y"\n'
            'auto one=ffi_api_make_unique(12);outnum(ffi_api_take(&one));out(32);'
            'outnum(one);out(32);outnum(ffi_api_living());out(32);'
            'auto two=ffi_api_make_unique(13);ffi_release_ownership_1(two);outnum(ffi_api_living());out(32);'
            'auto first=ffi_api_make_shared(7);auto second=ffi_api_copy(first);outnum(ffi_api_count(first));out(32);'
            'outnum(ffi_api_read(ffi_borrow_ownership_2(second)));out(32);ffi_release_ownership_2(first);'
            'outnum(ffi_api_count(second));out(32);ffi_release_ownership_2(second);outnum(ffi_api_living());',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"12 0 0 0 2 7 1 0")

    def test_header_binding_imports_cpp_public_members_and_qualifiers(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "counter.hpp"
        header.write_text(
            "namespace api {\n"
            "class Counter {\n"
            "    int value;\n"
            "    int hidden() const { return value; }\n"
            "public:\n"
            "    explicit Counter(int n) : value(n) {}\n"
            "    explicit Counter(double n) : value(static_cast<int>(n * 2)) {}\n"
            "    ~Counter() = default;\n"
            "    int next(int n) & { return value += n; }\n"
            "    double next(double n) & { return value + n; }\n"
            "    int read() const & { return value; }\n"
            "    int take() && { return value * 2; }\n"
            "    static int limit() { return 80; }\n"
            "};\n}\n",
            encoding="utf-8",
        )
        symbols = ("Counter", "next", "read", "take", "limit", "~Counter")
        options = [option for symbol in symbols for option in ("--symbol", f"api::Counter::{symbol}")]
        binding = self.directory / "counter.y"
        result = self.cli("bind-header", header, *options, "-o", binding)
        self.assertEqual(result.returncode, 0, result.stderr)
        declarations = binding.read_text(encoding="utf-8")
        self.assertIn("as new api::Counter;", declarations)
        self.assertIn("as method api::Counter::next &;", declarations)
        self.assertIn("as const_method api::Counter::read &;", declarations)
        self.assertIn("as method api::Counter::take &&;", declarations)
        self.assertIn("as delete api::Counter;", declarations)
        source = self.directory / "counter-caller.y"
        source.write_text(
            '#include "counter.y"\n'
            'auto first=ffi_api_Counter_Counter_1(5);auto second=ffi_api_Counter_Counter_2(1.5);'
            'outnum(ffi_api_Counter_next_1(first,3));out(32);outnum(ffi_api_Counter_next_2(first,2.25));out(32);'
            'outnum(ffi_api_Counter_read(second));out(32);outnum(ffi_api_Counter_take(first));out(32);'
            'outnum(ffi_api_Counter_limit());ffi_api_Counter_destroy_Counter(first);'
            'ffi_api_Counter_destroy_Counter(second);', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"8 10.25 3 16 80")
        private = self.cli("bind-header", header, "--symbol", "api::Counter::hidden")
        self.assertEqual(private.returncode, 1)
        self.assertIn(b"only public C++ members", private.stderr)

    def test_bulk_header_binding_limits_to_local_functions_and_reports_unsupported_types(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        indirect = self.directory / "indirect.hpp"
        indirect.write_text("namespace api { inline int score(double) { return 80; } }\n", encoding="utf-8")
        header = self.directory / "bulk.hpp"
        header.write_text(
            '#include "indirect.hpp"\n'
            'namespace api { inline int score(int n) { return n * 2; } inline int skip(int, ...) { return 0; } }\n'
            'namespace another { inline int ignore() { return 99; } }\n', encoding="utf-8",
        )
        binding = self.directory / "bulk.y"
        strict = self.cli("bind-header", header, "--all", "--namespace", "api", "-o", binding)
        self.assertEqual(strict.returncode, 1)
        self.assertFalse(binding.exists())
        result = self.cli("bind-header", header, "--all", "--namespace", "api", "--skip-unsupported", "-o", binding)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"skipped api::skip", result.stderr)
        declarations = binding.read_text(encoding="utf-8")
        self.assertEqual(declarations.count("extern cpp "), 1)
        self.assertIn("ffi_api_score(c_int)", declarations)
        source = self.directory / "bulk-caller.y"
        source.write_text('#include "bulk.y"\noutnum(ffi_api_score(7));', encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"14")

    def test_header_binding_generation_preserves_cpp_sequence_types(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "sequences.hpp"
        header.write_text(
            "#include <array>\n#include <deque>\n#include <memory_resource>\n#include <vector>\n"
            "namespace api {\n"
            "using Queue = std::deque<int>;\n"
            "inline std::array<int,2> check(const Queue& items,std::vector<int>& result) {\n"
            "    result[0]=items.front()+items.back();return {items.back(),items.front()};\n}\n"
            "inline std::deque<double> copy(const std::array<double,2>& input) { return {input[1],input[0]}; }\n"
            "inline int custom(const std::pmr::deque<int>& input) { return input.front(); }\n"
            "}\n",
            encoding="utf-8",
        )
        binding = self.directory / "sequences.y"
        result = self.cli("bind-header", header, "--symbol", "api::check", "--symbol", "api::copy", "-o", binding)
        if result.returncode and b"provide matching Clang builtin headers" in result.stderr:
            self.skipTest("requires Clang builtin headers")
        self.assertEqual(result.returncode, 0, result.stderr)
        declarations = binding.read_text(encoding="utf-8")
        self.assertIn("std_deque_ref_c_int", declarations)
        self.assertIn("std_vector_mut_c_int", declarations)
        self.assertIn("std_array_c_int_2", declarations)
        self.assertIn("std_array_ref_real_2", declarations)
        source = self.directory / "sequences-caller.y"
        source.write_text(
            '#include "sequences.y"\nint input[3]=[7,8,9];int result[1];auto endpoints=ffi_api_check(input,result);'
            'outnum(result[0]);out(32);outnum(endpoints[0]);out(32);outnum(endpoints[1]);out(32);'
            'real values[2]=[2.5,4.75];real output[2];outnum(ffi_api_copy(values,output));out(32);'
            'outnum(output[0]);out(32);outnum(output[1]);', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"16 9 7 2 4.75 2.5")
        rejected = self.cli("bind-header", header, "--symbol", "api::custom")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"custom allocator", rejected.stderr)

    def test_header_binding_generation_preserves_nested_c_records_and_fixed_arrays(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "records.h"
        header.write_text(
            "struct Point { int code; double reading; };\n"
            "typedef struct { struct Point items[2]; unsigned short count; } Report;\n"
            "static inline Report inspect(int start) {\n"
            "    Report value = {{{start, 1.25}, {start + 1, 2.75}}, 2};\n"
            "    return value;\n"
            "}\n"
            "union Flags { unsigned int mask; int value; };\n"
            "static inline int flags(union Flags input) { return input.value; }\n",
            encoding="utf-8",
        )
        bindings = self.directory / "records.y"
        result = self.cli("bind-header", header, "--symbol", "inspect", "-o", bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        previous = bindings.read_text(encoding="utf-8")
        self.assertIn("as struct Point;", previous)
        self.assertIn("items[2]", previous)
        self.assertIn("as Report;", previous)
        source = self.directory / "records-caller.y"
        source.write_text(
            '#include "records.y"\nauto r=ffi_inspect(8);'
            'outnum(r.count);out(32);outnum(r.items[1].code);out(32);outnum(r.items[1].reading);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"2 9 2.75")

        rejected = self.cli("bind-header", header, "--symbol", "flags", "-o", bindings)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"union", rejected.stderr)
        self.assertEqual(bindings.read_text(encoding="utf-8"), previous)

    def test_header_binding_value_records_preserve_c_and_cpp_bit_field_ranges(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "bits.h"
        c_header.write_text(
            'struct Flags { unsigned int bit : 1; signed int phase : 4; unsigned int : 0; unsigned int count : 7; };\n'
            'static inline struct Flags start(void){ struct Flags item = {1, -5, 127}; return item; }\n'
            'static inline struct Flags transform(struct Flags item){ item.phase -= 1; return item; }\n', encoding="utf-8",
        )
        cpp_header = self.directory / "mode.hpp"
        cpp_header.write_text(
            'namespace bits { struct Mode { bool enabled : 1; signed char delta : 5; unsigned int mask : 12; };\n'
            'inline Mode start(){return {true,-13,4095};}\n'
            'inline Mode next(Mode mode){ mode.delta += 1; mode.enabled = !mode.enabled; return mode; } }\n', encoding="utf-8",
        )
        c_binding = self.directory / "flags.y"
        cpp_binding = self.directory / "mode.y"
        imported = self.cli("bind-header", c_header, "--symbol", "start", "--symbol", "transform", "-o", c_binding)
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertIn("bit_c_uint_1 bit, bit_c_int_4 phase, bit_c_uint_7 count", c_binding.read_text(encoding="utf-8"))
        imported = self.cli("bind-header", cpp_header, "--symbol", "bits::start", "--symbol", "bits::next", "-o", cpp_binding)
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertIn("bit_bool_1 enabled, bit_i8_5 delta, bit_c_uint_12 mask", cpp_binding.read_text(encoding="utf-8"))
        source = self.directory / "main.y"
        source.write_text(
            '#include <system.y>\n#include "flags.y"\n#include "mode.y"\n'
            'auto flags=ffi_start(); if(args_count()){ flags.phase=-9; ffi_transform(flags); }\n'
            'auto updated=ffi_transform(flags); outnum(updated.bit);out(32);outnum(updated.phase);out(32);outnum(updated.count);\n'
            'auto mode=ffi_bits_start(); if(mode.enabled){out(32);outnum(mode.mask);} '
            'auto change=ffi_bits_next(mode); if(!change.enabled){out(32);outnum(change.delta);}', encoding="utf-8",
        )
        intermediate = self.directory / "bitfields.ir"
        encoded = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(encoded.returncode, 0, encoded.stderr)
        self.assertIn("bits[c_int/4]:phase", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 -6 127 4095 -12")
        failure = subprocess.run([str(self.program), "bad"], cwd=self.directory, capture_output=True, timeout=5)
        self.assertEqual((failure.returncode, failure.stdout), (1, b""))
        self.assertIn(b"field phase out of range for 4-bit field", failure.stderr)

    def test_auto_binding_respects_plain_char_abi_and_cpp_bitfield_padding(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "character_bits.h"
        c_header.write_text(
            'typedef char Phase;\n'
            'struct Frame { Phase phase:5; signed char shade:3; unsigned int mark:7; };\n'
            'static inline int char_is_signed(void){ return (char)-1 < 0; }\n'
            'static inline struct Frame plain(void){ struct Frame f={char_is_signed() ? -16 : 0,-4,127}; return f; }\n'
            'static inline struct Frame reflect(struct Frame f){ return f; }\n',
            encoding="utf-8",
        )
        cpp_header = self.directory / "padding_bits.hpp"
        tag_width, delta_width = (8, 8) if self.target == WINDOWS else (12, 13)
        cpp_header.write_text(
            'namespace bit { struct Mode { '
            f'unsigned char tag:{tag_width}; bool shown:4; signed char delta:{delta_width}; char phase:5; }};\n'
            'inline Mode padded(){ return {255,true,-128,static_cast<char>(-1) < 0 ? 15 : 31}; }\n'
            'inline Mode reflect(Mode value){ return value; } }\n',
            encoding="utf-8",
        )
        for header, symbols, name, signature in (
            (c_header, ("char_is_signed", "plain", "reflect"), "character.y", "bit_char_5 phase"),
            (cpp_header, ("bit::padded", "bit::reflect"), "padding.y",
             "bit_u8_8 tag, bit_bool_1 shown, bit_i8_8 delta, bit_char_5 phase"),
        ):
            binding = self.directory / name
            arguments = [part for symbol in symbols for part in ("--symbol", symbol)]
            result = self.cli("bind-header", header, *arguments, "-o", binding)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(signature, binding.read_text(encoding="utf-8"))

        source = self.directory / "character fields.y"
        source.write_text(r"""
            #include <stdio.y>
            #include <system.y>
            #include "character.y"
            #include "padding.y"
            int main() {
                auto c=ffi_plain();
                auto cpp=ffi_bit_padded();
                if (args_count()) {
                    c.phase=read_int();
                    cpp.tag=read_int();
                }
                auto reflected=ffi_reflect(c);
                auto padded=ffi_bit_reflect(cpp);
                outnum(ffi_char_is_signed());out(32);outnum(reflected.phase);out(32);
                outnum(reflected.shade);out(32);outnum(reflected.mark);out(32);
                outnum(padded.tag);out(32);outnum(padded.shown);out(32);
                outnum(padded.delta);out(32);outnum(padded.phase);out(10);
                return 0;
            }
            """, encoding="utf-8")
        intermediate = self.directory / "character fields.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("bits[char/5]:phase", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        preferred = self.run_native()
        allowed = (b"1 -16 -4 127 255 1 -128 15\n", b"0 0 -4 127 255 1 -128 31\n")
        self.assertIn(preferred.stdout, allowed)
        self.assert_run(preferred, preferred.stdout)
        signed = preferred.stdout.startswith(b"1")
        limits = (-16, 15) if signed else (0, 31)
        for value, tag, message in ((limits[0] - 1, 0, b"phase"), (limits[1] + 1, 0, b"phase"),
                                    (limits[1], 256, b"tag")):
            with self.subTest(value=value, tag=tag):
                failed = subprocess.run([str(self.program), "test"], cwd=self.directory, capture_output=True,
                                        input=f"{value} {tag}\n".encode(), timeout=5)
                self.assertEqual((failed.returncode, failed.stdout), (1, b""))
                self.assertIn(b"field " + message + b" out of range", failed.stderr)

    def test_header_binding_generation_preserves_c_and_scoped_cpp_enums(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        c_header = self.directory / "states.h"
        c_header.write_text(
            "enum State { Broken = -3, Ready = 4 };\n"
            "typedef enum { Off = -2, On = 5 } Switch;\n"
            "static inline Switch flip(enum State state) { return state == Ready ? Off : On; }\n",
            encoding="utf-8",
        )
        cpp_header = self.directory / "status.hpp"
        cpp_header.write_text(
            "namespace api {\n"
            "enum class Status : unsigned char { initial = 2, complete = 240 };\n"
            "struct Job { Status status; };\n"
            "inline Job finish(Status input) { return {input == Status::initial ? Status::complete : input}; }\n"
            "enum Legacy { stale = 4 };\n"
            "inline int legacy(Legacy input) { return input; }\n"
            "}\n",
            encoding="utf-8",
        )
        c_bindings = self.directory / "states.y"
        cpp_bindings = self.directory / "status.y"
        result = self.cli("bind-header", c_header, "--symbol", "flip", "-o", c_bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        declarations = c_bindings.read_text(encoding="utf-8")
        self.assertIn("(i32) as enum State;", declarations)
        self.assertIn("(i32) as Switch;", declarations)
        result = self.cli("bind-header", cpp_header, "--symbol", "api::finish", "-o", cpp_bindings)
        self.assertEqual(result.returncode, 0, result.stderr)
        declarations = cpp_bindings.read_text(encoding="utf-8")
        self.assertEqual(declarations.count("(u8) as api::Status;"), 1)
        self.assertLess(declarations.index("extern scalar"), declarations.index("extern record"))
        source = self.directory / "enums.y"
        source.write_text(
            '#include "states.y"\n#include "status.y"\n'
            'auto job=ffi_api_finish(2);outnum(job.status);out(32);outnum(ffi_flip(4));',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"240 -2")
        result = self.cli("bind-header", cpp_header, "--symbol", "api::legacy")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"unscoped C++ enums", result.stderr)

    def test_native_excludes_dead_launch_and_keeps_reachable_worker_and_indirect_dispatch(self):
        programs = (
            ("dead", "JMP 3\nSYS 64\nOUT 88\nOUTNUM EIP\n", b"3", False, False),
            ("zero-frame", "MOV $1 65\nJMP 2\nSYS 64\nOUT $1\n", b"A", False, False),
            ("indirect", "MOV EAX 4\nMOV EIP EAX\nSYS 64\nOUT 88\nOUTNUM EIP\n", b"4", True, True),
            ("live", "MOV %0 999\nSYS 64\nOUTNUM EAX\n", b"-1", True, True),
        )
        for name, code, expected, has_dispatch, has_threads in programs:
            with self.subTest(name=name):
                program = self.directory / f"{name}.ir"
                program.write_text(code, encoding="utf-8")
                generated = emit_c(code)
                self.assertEqual("switch (y_next)" in generated, has_dispatch)
                self.assertEqual("y_thread_call" in generated, has_threads)
                self.assert_run(self.cli(program, "--from-ir"), expected)
                self.compile(program, "--from-ir")
                self.assert_run(self.run_native(), expected)

    def test_indirect_ir_calls_use_absolute_entrances_and_check_target_bounds(self):
        source = self.directory / "indirect-call.ir"
        ir = "ALLOC 1\nMOV %0 {entry}\nFRAME\nPUSH 5\nCALLI %0\nOUTNUM EAX\nJMP 4\nMOV EAX $0\nMUL EAX 2\nRET\n"
        source.write_text(ir.format(entry=7), encoding="utf-8")
        self.assert_run(self.cli(source, "--from-ir"), b"10")
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(), b"10")
        source.write_text(ir.format(entry=40), encoding="utf-8")
        self.compile(source, "--from-ir")
        for result in (self.cli(source, "--from-ir"), self.run_native()):
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"indirect call target is outside the program", result.stderr)

    def test_unreachable_indirect_jump_does_not_force_dynamic_dispatch(self):
        dead = "JMP 4\nMOV EIP EAX\nOUT 88\nSYS 32\nOUTNUM EIP\n"
        live = "MOV EAX 3\nMOV EIP EAX\nOUT 88\nOUTNUM EIP\n"
        for label, ir, expected, uses_dispatch in (
            ("dead", dead, b"4", False), ("live", live, b"3", True),
        ):
            with self.subTest(label=label):
                source = self.directory / f"{label}.ir"
                source.write_text(ir, encoding="utf-8")
                generated = emit_c(ir)
                self.assertEqual("switch (y_next)" in generated, uses_dispatch)
                if not uses_dispatch:
                    self.assertNotIn("y_network_call", generated)
                self.assert_run(self.cli(source, "--from-ir"), expected)
                self.compile(source, "--from-ir")
                self.assert_run(self.run_native(), expected)

    def test_large_native_dispatch_crosses_local_absolute_and_relative_boundaries(self):
        source = self.directory / "long.ir"
        instructions = ["NOP"] * 4609
        for pc, instruction in {
            0: "JMP 510", 510: "OUT 65", 512: "JMP 512",
            1024: "MOV EAX 2048", 1025: "MOV EIP EAX",
            2048: "OUT 66", 2049: "EQUAL 0 1", 2050: "MOV EBX 2047", 2051: "JPIF EBX",
            4098: "OUT 67", 4099: "EXIT 7", 4608: "OUT 88",
        }.items():
            instructions[pc] = instruction
        ir = "\n".join(instructions) + "\n"
        source.write_text(ir, encoding="utf-8")
        generated = emit_c(ir)
        self.assertIn("static int64_t y_segment_512", generated)
        self.assertIn("entry = segments[entry / 512]", generated)
        self.assert_run(self.cli(source, "--from-ir"), b"ABC", status=7)
        self.compile(source, "--from-ir", "--native-debug", "-O2")
        self.assert_run(self.run_native(), b"ABC", status=7)
        readelf = shutil.which("readelf") if self.target in LINUX_TARGETS else None
        if readelf:
            line_table = subprocess.run([readelf, "--debug-dump=decodedline", str(self.program)],
                                        check=True, capture_output=True, timeout=10).stdout
            self.assertRegex(line_table, rb"long\.ir +4099\b")

        instructions[1024] = "MOV EAX -1"
        source.write_text("\n".join(instructions) + "\n", encoding="utf-8")
        interpreted = self.cli(source, "--from-ir")
        self.compile(source, "--from-ir", "-O0")
        for result in (interpreted, self.run_native()):
            self.assertEqual((result.returncode, result.stdout), (1, b"A"), result.stderr)
            self.assertIn(b"1025", result.stderr)
            self.assertIn(b"negative jump target", result.stderr)

    def test_large_native_dispatch_returns_worker_exit_status_across_segments(self):
        source = self.directory / "large-worker.ir"
        instructions = ["NOP"] * 4609
        instructions[:10] = ["MOV %0 4097", "MOV %1 42", "ALLOC 3", "SYS 64",
                             "MOV %0 EAX", "MOV %1 10", "SYS 65", "OUTNUM EAX",
                             "OUTNUM %10", "EXIT 0"]
        instructions[255] = "EXIT $0"
        instructions[4097:4099] = ["MOV EAX 255", "MOV EIP EAX"]
        instructions[-1] = "OUT 88"
        source.write_text("\n".join(instructions) + "\n", encoding="utf-8")
        self.assert_run(self.cli(source, "--from-ir"), b"042")
        self.compile(source, "--from-ir", "-O0")
        self.assert_run(self.run_native(), b"042")

    def test_native_debug_retains_source_and_ir_line_tables(self):
        source = self.directory / "主程序.y"
        included = self.directory / "算术.y"
        exported = self.directory / "debug.ir"
        raw_ir = self.directory / "raw report.ir"
        source.write_text('#include "算术.y"\noutnum(divide(2));\n', encoding="utf-8")
        included.write_text("int divide(int n){\n    return 4/n;\n}\n", encoding="utf-8")
        raw_ir.write_text("// Handwritten IR\n\n OUT 65\n", encoding="utf-8")
        result = self.cli(source, "--target", "ir", "--debug-symbols", "-o", exported)
        self.assertEqual(result.returncode, 0, result.stderr)

        readelf = shutil.which("readelf") if self.target in LINUX_TARGETS else None
        cache = self.directory / "cache"
        metadata = self.directory / "locals.json"
        for input_file, options, output in ((source, (), b"2"),
                                             (exported, ("--from-ir",), b"2"),
                                             (raw_ir, ("--from-ir",), b"A")):
            with self.subTest(input=str(input_file)):
                editor_options = ("--native-debug-metadata", metadata) if input_file == source else ()
                self.compile(input_file, *options, *editor_options, "--native-debug", "--cache-dir", cache)
                self.assert_run(self.run_native(), output)
                if editor_options:
                    editor = json.loads(metadata.read_text(encoding="utf-8"))
                    self.assertEqual(editor["memorySize"], MEMORY_SIZE)
                    self.assertIn((included, 2), [(Path(file), line) for _, file, line in editor["locations"]])
                    self.assertTrue(any(dict(function["variables"]).get("n", {}).get("kind") == "int"
                                        for function in editor["functions"]))
                if readelf is None:
                    continue
                result = subprocess.run(
                    [readelf, "--debug-dump=decodedline", str(self.program)], capture_output=True,
                    text=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                if input_file == raw_ir:
                    self.assertRegex(result.stdout, r"raw report\.ir\s+3\s+0x")
                else:
                    self.assertRegex(result.stdout, r"主程序\.y\s+2\s+0x")
                    self.assertRegex(result.stdout, r"算术\.y\s+2\s+0x")
        generated = self.directory / "debug.c"
        result = self.cli(source, "--target", "c", "--native-debug", "-o", generated)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"yc-generated.c"', generated.read_text(encoding="utf-8"))

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires a Linux GDB or LLDB")
    def test_native_debugger_checks_y_conditions_and_forwards_exit_status(self):
        backends = [name for name in ("gdb", "lldb") if os.environ.get(f"Y_{name.upper()}")]
        if not backends:
            self.skipTest("set Y_GDB or Y_LLDB to a debugger with Python 3.11 or newer")
        included = self.directory / "计数 器.y"
        included.write_text("int twice(int n){\n    int product=n*2;\n    return product;\n}\n", encoding="utf-8")
        source = self.directory / "main.y"
        source.write_text('#include "计数 器.y"\n#include <process.y>\noutnum(twice(10));outnum(twice(21));exit_process(7);\n',
                          encoding="utf-8")
        for backend in backends:
            with self.subTest(backend=backend):
                command = ("debug-native", source, "--backend", backend, "--batch")
                stopped = self.cli(*command, "--breakpoint", f"{included}:3 if n == 21 && product >= 42")
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                self.assertIn(f"{included}:3".encode(), stopped.stdout)
                self.assertIn(b"[twice]", stopped.stdout)
                self.assertIn(b" = 42", stopped.stdout)
                result = self.cli(*command)
                self.assertEqual(result.returncode, 7, result.stdout + result.stderr)

    @unittest.skipUnless(sys.platform == "win32", "requires the Windows Console Debugger")
    def test_windows_native_debugger_breaks_in_an_included_source_using_pdb(self):
        from src.native_debugger import _cdb_path

        debugger = _cdb_path()
        compiler = discover_msvc()
        if debugger is None or compiler is None:
            self.skipTest("requires CDB and MSVC")
        included = self.directory / "计数 器.y"
        included.write_text("int twice(int n){\n    int product=n*2;\n    return product;\n}\n", encoding="utf-8")
        source = self.directory / "main.y"
        source.write_text('#include "计数 器.y"\n#include <process.y>\noutnum(twice(21));exit_process(7);\n',
                          encoding="utf-8")
        command = ("debug-native", source, "--backend", "cdb", "--debugger", debugger, "--cc", compiler[0], "--batch")
        stopped = self.cli(*command, "--breakpoint", f"{included}:3")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertIn(b"Y_SOURCE_BREAKPOINT 1", stopped.stdout)
        self.assertIn(f"Stopped at {included}:3".encode(), stopped.stdout)
        self.assertIn(b"Call Site", stopped.stdout)
        missing = self.cli(*command, "--breakpoint", f"{included}:99")
        self.assertEqual(missing.returncode, 1, missing.stdout)
        self.assertIn(b"the PDB has no instruction", missing.stderr)
        result = self.cli(*command)
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)

    def test_native_size_mode_strips_symbols_and_keeps_requested_line_tables(self):
        source = self.directory / "size.y"
        source.write_text("\n\nout(65);\n", encoding="utf-8")
        self.compile(source, "-Os", "--native-debug")
        self.assert_run(self.run_native(), b"A")
        debug_size = self.program.stat().st_size
        readelf = shutil.which("readelf") if self.target in LINUX_TARGETS else None
        if readelf:
            sections = subprocess.run([readelf, "--sections", self.program],
                                      capture_output=True, text=True, timeout=15, check=True)
            self.assertIn(".debug_line", sections.stdout)
            self.assertIn(".symtab", sections.stdout)
        self.compile(source, "-Os")
        self.assert_run(self.run_native(), b"A")
        self.assertLess(self.program.stat().st_size, debug_size)
        if readelf:
            sections = subprocess.run([readelf, "--sections", self.program],
                                      capture_output=True, text=True, timeout=15, check=True)
            self.assertNotIn(".debug_line", sections.stdout)
            self.assertNotIn(".symtab", sections.stdout)

    def test_zig_release_build_is_independent_of_the_staging_directory(self):
        configured = os.environ.get("Y_CC", "")
        zig = configured if Path(configured).stem.lower() == "zig" else shutil.which("zig")
        if zig is None:
            self.skipTest("requires Zig for Linux cross-linking")
        source = self.directory / "repeatable.y"
        source.write_text("outnum(42);\n", encoding="utf-8")
        executables = [self.directory / name / "program" for name in ("one", "two")]
        for output in executables:
            result = self.cli(source, "--target", LINUX_ARM64, "--cc", zig, "--linux-libc", "musl", "-o", output)
            self.assertEqual(result.returncode, 0, result.stderr)
            check_executable(output, LINUX_ARM64)
        self.assertEqual(executables[0].read_bytes(), executables[1].read_bytes())

    def test_windows_zig_debug_preserves_source_lines_in_published_pe(self):
        configured = os.environ.get("Y_CC", "")
        zig = configured if Path(configured).stem.lower() == "zig" else shutil.which("zig")
        if zig is None:
            self.skipTest("requires Zig for Windows cross-linking")
        source = self.directory / "line witness.y"
        source.write_text("\n\nout(65);\n", encoding="utf-8")
        exported = self.directory / "symbols.ir"
        result = self.cli(source, "--target", "ir", "--debug-symbols", "-o", exported)
        self.assertEqual(result.returncode, 0, result.stderr)
        program = self.directory / "debug build.exe"
        result = self.cli(exported, "--from-ir", "--target", WINDOWS,
                          "--native-debug", "--cc", zig, "-o", program)
        self.assertEqual(result.returncode, 0, result.stderr)
        check_executable(program, WINDOWS)
        binary = program.read_bytes()
        self.assertTrue(b".debug_line\0" in binary, "the PE is missing its embedded line table")
        self.assertTrue(source.name.encode() in binary, "the PE is missing its original source filename")
        if objdump := shutil.which("objdump"):
            lines = subprocess.run([objdump, "--dwarf=decodedline", str(program)],
                                   capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(lines.returncode, 0, lines.stderr)
            self.assertRegex(lines.stdout, r"line witness\.y\s+3\s+0x")

    def test_windows_gui_subsystem_is_selected_only_on_request(self):
        if self.target == WINDOWS:
            options = ()
        else:
            configured = os.environ.get("Y_CC", "")
            driver = Path(configured).stem.lower()
            cross = (configured if driver == "zig" or driver.startswith("x86_64-w64-mingw32-") else
                     shutil.which("x86_64-w64-mingw32-gcc") or shutil.which("zig"))
            if cross is None:
                self.skipTest("requires a Windows cross compiler")
            options = ("--cc", cross)
        source = self.directory / "exit.y"
        source.write_text("out(65);\n", encoding="utf-8")
        program = self.directory / "desktop.exe"
        result = self.cli(source, "--target", WINDOWS, "-o", program, *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        check_executable(program, WINDOWS)
        result = self.cli(source, "--target", WINDOWS, "--windows-gui", "-o", program, *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        check_executable(program, WINDOWS, windows_gui=True)
        with self.assertRaises(NativeError):
            check_executable(program, WINDOWS)

    @unittest.skipUnless(sys.platform == "win32" and os.environ.get("YC_TEST_GUI") == "1",
                         "requires the Windows desktop")
    def test_desktop_presents_packed_pixels_only_after_complete_frame(self):
        source = self.directory / "packed pixels.y"
        source.write_text(
            '#include <desktop.y>\n#include <byte_buffer.y>\n#include <process.y>\n'
            'int image[3];image[0]=2;image[1]=2;image[2]=16;'
            'if(desktop_call(DESKTOP_OPEN,DESKTOP_VIEWER,image,0)!=0 ||'
            'desktop_call(DESKTOP_BEGIN_IMAGE,0,image,3)!=0){exit_process(2);}'
            'ByteBuffer data;data.init();if(data.open(16)!=0 || data.resize(16)!=0){exit_process(3);}'
            'if(desktop_buffer_call(DESKTOP_APPEND_CAPTURE,0,data.handle,16)!=(-1) ||'
            'desktop_buffer_call(DESKTOP_WRITE_BUFFER,0,0,16)!=(-1) ||'
            'desktop_buffer_call(DESKTOP_WRITE_BUFFER,1,data.handle,15)!=(-1) ||'
            'desktop_buffer_call(DESKTOP_WRITE_BUFFER,0,data.handle,17)!=(-1) ||'
            'desktop_call(DESKTOP_PRESENT,0,image,0)!=(-1)){exit_process(4);}'
            'if(desktop_buffer_call(DESKTOP_WRITE_BUFFER,0,data.handle,16)!=16 ||'
            'desktop_call(DESKTOP_PRESENT,0,image,0)!=0 || data.size()!=16){exit_process(5);}'
            'desktop_call(DESKTOP_CLOSE,0,image,0);data.close();outnum(16);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"16")

    def test_ir_input_and_computed_control_flow(self):
        ir = self.directory / "input with spaces.ir"
        ir.write_text(
            "// Addressing and computed jumps\n"
            " MOV EAX 2\n"
            " JMP EAX\n"
            " EXIT 99\n"
            " OUT 65\n"
            " MOV %0 66\n"
            " MOV $1 0\n"
            " LEA EBX $1\n"
            " OUT EBX\n"
            " MOV EIP 11\n"
            " EXIT 98\n"
            " EXIT 97\n"
            " OUT 67\n"
            " JMP 10\n",
            encoding="utf-8",
        )
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), b"ABC")

    def test_frame_preserves_call_layout_and_rejects_stack_overflow(self):
        ir = self.directory / "frame.ir"
        ir.write_text(
            "MOV ESP 20\nMOV EBP 3\nMOV EAX 4\nMOV EBX 5\nMOV EFG 6\nMOV ETP 7\nFRAME\n"
            "OUTNUM %20\nOUTNUM %21\nOUTNUM %22\nOUTNUM %23\nOUTNUM %24\nOUTNUM %25\n"
            "OUT 32\nOUTNUM ESP\nOUT 32\nOUTNUM ETP\n",
            encoding="utf-8",
        )
        expected = b"2034567 27 27"
        self.assert_run(self.cli(ir, "--from-ir"), expected)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)
        ir.write_text("MOV ESP 99994\nFRAME\n", encoding="utf-8")
        self.compile(ir, "--from-ir")
        for result in (self.cli(ir, "--from-ir"), self.run_native()):
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"stack address out of range", result.stderr)

    def test_native_debug_runtime_reports_included_source_location(self):
        helper = self.directory / "辅助检查.y"
        helper.write_text("int check(){\n    int data[2];int i=4;\n    return data[i];\n}\n",
                          encoding="utf-8")
        source = self.directory / "native debug source.y"
        source.write_text(f'#include "{helper.name}"\noutnum(check());\n', encoding="utf-8")
        self.compile(source, "--native-debug")
        result = self.run_native()
        self.assertEqual((result.returncode, result.stdout), (1, b""))
        self.assertIn(b"array index out of bounds (index 4, size 2)", result.stderr)
        self.assertIn(f"{helper}:3".encode("utf-8"), result.stderr)

    def test_native_ffi_failure_reports_binding_and_caller_locations(self):
        binding = self.directory / "binding.y"
        binding.write_text('#include c <stdlib.h>\nextern c i32 checked_abs(i32 value) as abs;\n',
                           encoding="utf-8")
        source = self.directory / "应用.y"
        source.write_text('#include "binding.y"\nint large=2147483648;\noutnum(checked_abs(large));\n',
                          encoding="utf-8")
        result = self.cli(source, "--run-native")
        self.assertEqual((result.returncode, result.stdout), (1, b""), result.stderr)
        self.assertIn(b"foreign argument 1 out of range for i32", result.stderr)
        self.assertIn(f"{binding}:2".encode("utf-8"), result.stderr)
        self.assertIn(f"called from {source}:3".encode("utf-8"), result.stderr)

    def test_run_native_reports_current_source_and_raw_ir_locations(self):
        helper = self.directory / "除零.y"
        helper.write_text("int quotient(int n){\n    return 3/n;\n}\n", encoding="utf-8")
        entry = self.directory / "source.y"
        entry.write_text(f'#include "{helper.name}"\noutnum(quotient(0));\n', encoding="utf-8")
        cache = self.directory / "cache"
        first = self.cli(entry, "--run-native", "--cache-dir", cache)
        self.assertEqual((first.returncode, first.stdout), (1, b""))
        self.assertIn(b"division by zero", first.stderr)
        self.assertIn(f"{helper}:2".encode("utf-8"), first.stderr)

        helper.write_text("\n" + helper.read_text(encoding="utf-8"), encoding="utf-8")
        cached = self.cli(entry, "--run-native", "--cache-dir", cache)
        self.assertEqual((cached.returncode, cached.stdout), (1, b""))
        self.assertIn(f"{helper}:3".encode("utf-8"), cached.stderr)
        self.assertEqual(len(list((cache / "ir").glob("*.bin"))), 1)

        ir = self.directory / "raw.ir"
        ir.write_text("// first comment\nMOV EAX 1\n\nDIV EAX 0\n", encoding="utf-8")
        direct = self.cli(ir, "--from-ir", "--run-native")
        self.assertEqual((direct.returncode, direct.stdout), (1, b""))
        self.assertIn(b"division by zero", direct.stderr)
        self.assertIn(f"{ir}:4".encode("utf-8"), direct.stderr)

    def test_assertion_from_saved_ir_evaluates_once_and_reports_text_and_location(self):
        helper = self.directory / "断言条件.y"
        helper.write_text(
            r'''int count;
bool next() { count++; return count == 1; }
text message() { println(count); return "第 2 次\0🍐"; }
void verify() {
    assert next(), message();
    assert len("梨" + "桃") == 2;
    assert next(), message();
    println("unreachable");
}
''', encoding="utf-8",
        )
        source = self.directory / "assertions.y"
        source.write_text(f'#include "{helper.name}"\nint main() {{ verify(); return 0; }}\n', encoding="utf-8")
        ir = self.directory / "assertions.ir"
        generated = self.cli(source, "--target", "ir", "--debug-symbols", "-o", ir)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertIn("TASSERT", ir.read_text(encoding="utf-8"))
        self.compile(ir, "--from-ir", "--native-debug")
        executions = {"source VM": self.cli(source), "saved IR VM": self.cli(ir, "--from-ir"),
                      "standalone native debug": self.run_native()}
        for mode, execution in executions.items():
            with self.subTest(mode=mode):
                self.assertEqual((execution.returncode, execution.stdout), (1, b"2\n"), execution.stderr)
                self.assertIn("assertion failed: 第 2 次\0🍐".encode("utf-8"), execution.stderr)
                self.assertIn(f"{helper}:7".encode("utf-8"), execution.stderr)

    def test_text_literal_defaults_work_in_native_and_saved_ir(self):
        from tests.test_value_semantics import TEXT_DEFAULTS_OUTPUT, TEXT_DEFAULTS_PROGRAM

        source = self.directory / "text defaults.y"
        source.write_text(TEXT_DEFAULTS_PROGRAM, encoding="utf-8")
        ir = self.directory / "text defaults.ir"
        generated = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), TEXT_DEFAULTS_OUTPUT.encode("utf-8"))

    def test_computed_defaults_preserve_text_through_defer_and_early_errors(self):
        from tests.test_value_semantics import COMPUTED_DEFAULTS_OUTPUT, COMPUTED_DEFAULTS_PROGRAM

        source = self.directory / "computed defaults.y"
        source.write_text(COMPUTED_DEFAULTS_PROGRAM, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), COMPUTED_DEFAULTS_OUTPUT.encode("utf-8"))

    def test_project_runner_compares_non_utf8_native_streams(self):
        (self.directory / "raw.h").write_text("int copy_raw(void);\n", encoding="utf-8")
        (self.directory / "raw.c").write_text(
            """#include "raw.h"
#include <stdio.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
int copy_raw(void) {
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) == -1 ||
        _setmode(_fileno(stdout), _O_BINARY) == -1 ||
        _setmode(_fileno(stderr), _O_BINARY) == -1) return 4;
#endif
    int byte;
    while ((byte = getchar()) != EOF)
        if (putchar(byte) == EOF) return 5;
    return ferror(stdin) || fputc(255, stderr) == EOF;
}
""", encoding="utf-8",
        )
        source = self.directory / "raw.y"
        source.write_text('#include c "raw.h"\nextern c i32 copy_raw();\nint main(){return copy_raw();}',
                          encoding="utf-8")
        (self.directory / "yproject.toml").write_text(
            '[native]\nsources=["raw.c"]\n[tests.bytes]\nsource="raw.y"\ntarget="native"\ntimeout=120\n'
            'stdin_file="input.dat"\nstdout_file="output.dat"\nstderr_file="error.dat"\n',
            encoding="utf-8",
        )
        data = bytes(range(256)) * 2
        (self.directory / "input.dat").write_bytes(data)
        output = self.directory / "output.dat"
        output.write_bytes(data)
        (self.directory / "error.dat").write_bytes(b"\xff")
        passed = self.cli("test", "--json")
        self.assertEqual(passed.returncode, 0, (passed.stdout, passed.stderr))
        output.write_bytes(data[:255] + b"\xfe" + data[256:])
        failed = self.cli("test", "--json")
        self.assertEqual(failed.returncode, 1, (failed.stdout, failed.stderr))
        detail, = json.loads(failed.stdout)[0]["failures"]
        self.assertIn("stdout differs at byte 255", detail)
        self.assertIn(r"expected b'\xfe", detail)
        self.assertIn(r"got b'\xff", detail)

        with (self.directory / "yproject.toml").open("a", encoding="utf-8") as manifest:
            manifest.write(
                '\n[tests.text]\nsource="raw.y"\ntarget="native"\ntimeout=120\n'
                'stdin_file="text.dat"\nstdout="前�"\nstderr="�"\n'
            )
        text_input = self.directory / "text.dat"
        text_input.write_bytes("前".encode() + b"\xff")
        invalid = self.cli("test", "text", "--json")
        self.assertEqual(invalid.returncode, 1, (invalid.stdout, invalid.stderr))
        self.assertEqual(json.loads(invalid.stdout)[0]["failures"], [
            "stdout is not valid UTF-8 at byte 3; use stdout_file for binary output",
            "stderr is not valid UTF-8 at byte 0; use stderr_file for binary output",
        ])
        text_input.write_bytes("前�".encode())
        valid = self.cli("test", "text", "--json")
        self.assertEqual(valid.returncode, 1, (valid.stdout, valid.stderr))
        self.assertEqual(json.loads(valid.stdout)[0]["failures"], [
            "stderr is not valid UTF-8 at byte 0; use stderr_file for binary output",
        ])

    def test_binary_repeats_and_padding_match_python_from_saved_ir(self):
        from tests.test_library_contracts import repeated_binary_fields_program

        code, expected = repeated_binary_fields_program()
        source = self.directory / "binary layout.y"
        source.write_text(code, encoding="utf-8")
        ir = self.directory / "binary layout.ir"
        saved = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected.encode("utf-8"))

    def test_ir_call_and_return_restore_the_caller_and_result(self):
        ir = self.directory / "call frame.ir"
        ir.write_text("FRAME\nPUSH 70\nCALL 3\nOUTNUM EAX\nEXIT 0\nMOV EAX $0\nADD EAX 3\nRET\n",
                      encoding="utf-8")
        self.assert_run(self.cli(ir, "--from-ir"), b"73")
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), b"73")
        ir.write_text("RET\n", encoding="utf-8")
        self.compile(ir, "--from-ir")
        for result in (self.cli(ir, "--from-ir"), self.run_native()):
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"invalid return frame", result.stderr)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_widgets_dispatch_events_and_release_handles(self):
        source = self.directory / "widgets.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();Label label;label.init();Button button;button.init();'
            'int title[20]="名称 [1]; $literal";int text[8]="确定";'
            'if(w.open(title,16,320,160)!=0){exit_process(2);}'
            'if(label.attach(w.id(),text,2)!=0){exit_process(3);}'
            'outnum(button.attach(w.id(),text,2,0));out(32);'
            'if(button.attach(w.id(),text,2,73)!=0){exit_process(4);}'
            'outnum(w.poll());out(32);outnum(button.invoke());out(32);outnum(w.wait());out(32);'
            'outnum(label.set_text(text,2));out(32);outnum(w.close());out(32);outnum(button.invoke());',
            encoding="utf-8",
        )
        expected = b"-1 0 0 73 0 0 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "widgets.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_text_field_round_trips_unicode_and_keeps_small_buffer(self):
        source = self.directory / "text-entry.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();TextField field;field.init();'
            'int title[8]="输入";int initial[8]="中🙂";int value[8]="新";'
            'if(w.open(title,2,320,160)!=0){exit_process(2);}'
            'if(field.attach(w.id(),initial,2,8)!=0){exit_process(3);}'
            'int buffer[4];buffer[0]=88;outnum(field.read(buffer,2));out(buffer[0]);out(32);'
            'outnum(field.read(buffer,4));out(buffer[0]);out(buffer[1]);outnum(buffer[2]);out(32);'
            'outnum(field.set_text(value,1));outnum(field.read(buffer,4));out(buffer[0]);outnum(buffer[1]);'
            'outnum(field.set_text(value,0));outnum(field.read(buffer,4));outnum(buffer[0]);'
            'outnum(field.close());outnum(field.read(buffer,4));w.close();',
            encoding="utf-8",
        )
        expected = "-2X 2中🙂0 01新00000-1".encode()
        self.assert_run(self.cli(source, "-o", self.directory / "text-entry.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_file_picker_validates_arguments_and_image_view_releases_resources(self):
        def chunk(kind, data):
            return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

        png = self.directory / "图像 1.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">2I5B", 1, 1, 8, 2, 0, 0, 0)) +
                        chunk(b"IDAT", compress(b"\x00\x12\x34\x56")) + chunk(b"IEND", b""))
        gif = self.directory / "图像 2.gif"
        gif.write_bytes(base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"))
        bad = self.directory / "invalid.png"
        bad.write_bytes(b"not an image")
        source = self.directory / "image controls.y"
        source.write_text(
            '#include <gui.y>\n#include <system.y>\n'
            'Window w;w.init();ImageView preview;preview.init();int title[16]="Preview";'
            'int empty[1];int result[1];result[0]=17;'
            'outnum(w.open(title,7,320,160));out(32);outnum(preview.attach(w.id()));out(32);'
            'outnum(w.pick_file(7,empty,0,result,1));out(32);'
            'outnum(w.pick_file(GUI_OPEN_FILE,empty,0,result,0));out(32);outnum(result[0]);out(32);'
            'int path[1024];int i;int length;'
            'for(i=0;i<3;i++){length=read_arg(i,path,1024);outnum(preview.load(path,length));out(32);}'
            'outnum(preview.clear());out(32);outnum(w.close());out(32);outnum(preview.load(path,length));',
            encoding="utf-8",
        )
        expected = b"0 0 -1 -2 17 0 -1 0 0 0 -1"
        paths = (png, bad, gif)
        vm = self.cli(source, *(f"--arg={path}" for path in paths))
        self.assert_run(vm, expected)

        if self.target == WINDOWS and (bundle := os.environ.get("YC_TEST_TK_BUNDLE")):
            bundle = Path(bundle)
            for name in ("tcl86t.dll", "tk86t.dll", "zlib.dll"):
                shutil.copyfile(bundle / name, self.directory / name)
            shutil.copytree(bundle / "lib", self.directory / "lib")
        self.compile(source)
        native = subprocess.run([self.program, *paths], cwd=self.directory, capture_output=True, timeout=8)
        self.assert_run(native, expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_checkbox_state_and_events_are_independent(self):
        source = self.directory / "checkbox.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();CheckBox one;one.init();CheckBox two;two.init();'
            'int title[8]="选择";'
            'if(w.open(title,2,250,120)!=0){exit_process(2);}'
            'if(one.attach(w.id(),title,2,31)!=0 || two.attach(w.id(),title,2,0)!=0){exit_process(3);}'
            'outnum(one.checked());outnum(two.checked());out(32);'
            'outnum(one.toggle());outnum(w.wait());out(32);'
            'outnum(one.checked());outnum(two.checked());out(32);'
            'outnum(two.set_checked(2));outnum(two.set_checked(1));outnum(two.checked());'
            'outnum(w.poll());out(32);w.close();outnum(two.checked());',
            encoding="utf-8",
        )
        expected = b"00 031 10 -1010 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "checkbox.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_list_tracks_unicode_rows_selection_and_lifetime(self):
        source = self.directory / "listbox.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();ListBox rows;rows.init();ListBox second;second.init();'
            'int title[16]="文件";int item[16]="路径🙂";int more[8]="二";int outbuf[8];'
            'if(w.open(title,2,320,240)!=0 || rows.attach(w.id(),7)!=0 || '
            'second.attach(w.id(),0)!=0){exit_process(3);}'
            'if(rows.on_activate(-1)!=(-1) || rows.on_activate(31)!=0 || '
            'rows.on_activate(0)!=0){exit_process(4);}'
            'outnum(rows.selected());out(32);'
            'outnum(rows.append(item,3));outnum(rows.append(more,1));out(32);'
            'outnum(second.append(more,1));outnum(rows.select(0));outnum(rows.selected());'
            'outnum(second.selected());out(32);'
            'outbuf[0]=91;outbuf[1]=92;outnum(rows.read(0,outbuf,3));'
            'outnum(outbuf[0]);outnum(outbuf[1]);out(32);'
            'int length;length=rows.read(0,outbuf,8);outnum(length);'
            'int i;for(i=0;i<length;i++){out(outbuf[i]);}outnum(outbuf[length]);out(32);'
            'outnum(rows.select(2));outnum(rows.selected());outnum(rows.clear());'
            'outnum(rows.selected());outnum(rows.read(0,outbuf,8));out(32);'
            'outnum(rows.close());outnum(rows.append(item,3));'
            'outnum(w.close());outnum(second.selected());',
            encoding="utf-8",
        )
        expected = "-2 01 000-2 -29192 3路径🙂0 -100-2-1 0-10-1".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_list_activates_only_a_selected_or_clicked_row(self):
        from src.vm.gui import GuiServices

        services = GuiServices()
        self.addCleanup(services.close)
        memory = [65]
        window = services.invoke(48, memory, [0, 1, 320, 240])
        self.assertGreater(window, 0)
        rows = services.invoke(49, memory, [window, 5, 0, 0, 0])
        self.assertGreater(rows, 0)
        self.assertEqual(services.invoke(123, memory, [rows, 31]), 0)
        for value in (65, 66):
            memory[0] = value
            self.assertGreaterEqual(services.invoke(59, memory, [rows, 0, 1]), 0)
        tk = services.root.tk
        path = str(tk.call("set", f"::yc::widgets({rows})")) + ".rows"
        services.root.update()
        tk.call("focus", "-force", path)
        tk.call("event", "generate", path, "<Return>")
        self.assertEqual(services.invoke(50, memory, [window]), 0)
        self.assertEqual(services.invoke(62, memory, [rows, 1]), 0)
        tk.call("event", "generate", path, "<Return>")
        self.assertEqual(services.invoke(50, memory, [window]), 31)
        tk.call("yc::activate_row", path, window, 31, tk.call("winfo", "height", path) - 1)
        self.assertEqual(services.invoke(50, memory, [window]), 0)
        top = tk.call(path, "bbox", 0)[1]
        tk.call("yc::activate_row", path, window, 31, top)
        self.assertEqual(services.invoke(50, memory, [window]), 31)
        self.assertEqual(services.invoke(61, memory, [rows]), 0)
        self.assertEqual(services.invoke(123, memory, [rows, 0]), 0)
        tk.call("event", "generate", path, "<Return>")
        self.assertEqual(services.invoke(50, memory, [window]), 0)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("YC_TEST_GUI") == "1",
                         "requires an enabled Windows desktop")
    def test_gui_win32_list_activation_checks_selected_row_and_click_position(self):
        source = self.directory / "win32-list.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'extern int activate_test_list(int action);'
            'Window w;w.init();ListBox rows;rows.init();int title[32]="Y list activation test";'
            'if(w.open(title,22,360,240)!=0 || rows.attach(w.id(),0)!=0 || rows.on_activate(31)!=0)'
            '{exit_process(2);}'
            'int label[4]="条目";if(rows.append(label,2)!=0){exit_process(3);}'
            'outnum(activate_test_list(0));out(32);outnum(w.poll());out(32);'
            'rows.select(0);outnum(activate_test_list(0));out(32);outnum(w.poll());out(32);'
            'outnum(activate_test_list(1));out(32);outnum(w.poll());out(32);'
            'outnum(activate_test_list(2));out(32);outnum(w.poll());out(32);'
            'rows.on_activate(0);activate_test_list(0);outnum(w.poll());w.close();',
            encoding="utf-8",
        )
        bridge = self.directory / "own_window_fixture.c"
        bridge.write_text(
            '#define WIN32_LEAN_AND_MEAN\n#include <windows.h>\n#include <stdint.h>\n'
            'int64_t y_ext_activate_test_list(const int64_t *args,int64_t count) {\n'
            '    HWND window = FindWindowW(L"YNativeWidgetWindow", L"Y list activation test");\n'
            '    DWORD pid = 0;\n'
            '    if (count != 1 || !GetWindowThreadProcessId(window, &pid) || pid != GetCurrentProcessId()) return -1;\n'
            '    HWND list = FindWindowExW(window, NULL, L"LISTBOX", NULL);\n'
            '    if (!list) return -1;\n'
            '    if (args[0] == 0) { SendMessageW(list, WM_KEYDOWN, VK_RETURN, 0); return 0; }\n'
            '    RECT bounds;\n'
            '    if (args[0] == 1) {\n'
            '        if (!GetClientRect(list, &bounds)) return -1;\n'
            '        SendMessageW(list, WM_LBUTTONDBLCLK, MK_LBUTTON, MAKELPARAM(5, bounds.bottom - 2));\n'
            '    } else {\n'
            '        if (SendMessageW(list, LB_GETITEMRECT, 0, (LPARAM)&bounds) == LB_ERR) return -1;\n'
            '        SendMessageW(list, WM_LBUTTONDBLCLK, MK_LBUTTON, MAKELPARAM(5, bounds.top + 2));\n'
            '        SendMessageW(list, WM_LBUTTONUP, 0, MAKELPARAM(5, bounds.top + 2));\n'
            '    }\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8",
        )
        self.compile(source, "--gui-backend", "win32", "--native-source", bridge)
        self.assert_run(self.run_native(), b"0 0 0 31 0 0 0 31 0")

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_event_loop_reads_results_from_a_background_worker(self):
        source = self.directory / "gui-worker.y"
        source.write_text(
            '#include <gui.y>\n#include <thread.y>\n#include <system.y>\n#include <process.y>\n'
            'IntChannel channel;channel.init(1);'
            'int square(int input){sleep_millis(10);return channel.send(input*input);}'
            'Window w;w.init();Button run;run.init();Label label;label.init();'
            'int title[8]="计算";int output[8]="完成";'
            'if(w.open(title,2,250,140)!=0){exit_process(2);}'
            'if(run.attach(w.id(),title,2,41)!=0 || label.attach(w.id(),title,2)!=0){exit_process(3);}'
            'Thread worker;worker.init();if(worker.start(&square,7)!=0){exit_process(4);}'
            'outnum(run.invoke());outnum(w.wait());out(32);'
            'int result[1];int status[1];outnum(channel.receive(result));outnum(result[0]);out(32);'
            'outnum(worker.join(status));outnum(status[0]);outnum(label.set_text(output,2));'
            'w.close();channel.seal();channel.close();',
            encoding="utf-8",
        )
        expected = b"041 149 010"
        self.assert_run(self.cli(source, "-o", self.directory / "gui-worker.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_progress_bar_updates_without_consuming_event_or_worker_state(self):
        source = self.directory / "gui-progress.y"
        source.write_text(
            '#include <gui.y>\n#include <thread.y>\n#include <process.y>\n'
            'Window window;window.init();ProgressBar first;ProgressBar second;Button button;'
            'first.init();second.init();button.init();int title[8]="进度";'
            'if(first.attach(0,10)!=(-1) || window.open(title,2,360,180)!=0){exit_process(2);}'
            'if(first.attach(window.id(),120)!=0 || second.attach(window.id(),100)!=0 ||'
            'button.attach(window.id(),title,2,36)!=0){exit_process(3);}'
            'outnum(first.advance(30));out(32);outnum(first.value());out(32);outnum(first.maximum());out(32);'
            'outnum(first.advance(91));out(32);outnum(first.set_range(3,2));out(32);'
            'outnum(first.set_range(500,1000));out(32);outnum(first.value());out(32);'
            'outnum(second.value());out(32);outnum(gui_set_progress(button.handle,1,2));out(32);'
            'int worker_update(int id){return gui_set_progress(id,75,100);}'
            'Thread worker;worker.init();int result[1];'
            'if(worker.start(&worker_update,second.handle)!=0 || worker.join(result)!=0){exit_process(4);}'
            'outnum(result[0]);out(32);outnum(second.set(25));out(32);outnum(second.value());out(32);'
            'button.invoke();outnum(window.poll());out(32);outnum(window.poll());out(32);'
            'outnum(first.close());out(32);outnum(window.close());out(32);'
            'outnum(second.set(50));out(32);outnum(second.value());out(32);outnum(second.close());\n',
            encoding="utf-8",
        )
        expected = b"0 30 120 -1 -1 0 500 0 -1 -1 0 25 36 0 0 0 -1 25 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "progress.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_nested_panels_propagate_events_and_release_descendant_controls(self):
        source = self.directory / "gui-panels.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();Panel outer;outer.init();Panel row;row.init();'
            'CheckBox enabled;enabled.init();Button button;button.init();Label outside;outside.init();'
            'int caption[8]="测试🙂";'
            'if(w.open(caption,3,360,200)!=0 || outer.attach(w.id(),GUI_VERTICAL)!=0 ||'
            'row.attach(outer.id(),GUI_HORIZONTAL)!=0 ||'
            'enabled.attach(row.id(),caption,3,41)!=0 || button.attach(row.id(),caption,3,43)!=0 ||'
            'outside.attach(w.id(),caption,3)!=0){exit_process(2);}'
            'if(enabled.toggle()!=0 || button.invoke()!=0){exit_process(4);}'
            'outnum(w.poll());out(32);outnum(w.poll());out(32);outnum(enabled.checked());out(32);'
            'outnum(outer.close());out(32);outnum(enabled.checked());out(32);outnum(button.invoke());out(32);'
            'outnum(row.close());out(32);outnum(button.close());out(32);'
            'outnum(outside.set_text(caption,3));out(32);outnum(outer.attach(w.id(),GUI_VERTICAL));out(32);'
            'outnum(row.attach(outer.id(),GUI_HORIZONTAL));out(32);outnum(button.attach(row.id(),caption,3,43));out(32);'
            'outnum(button.invoke());out(32);outnum(w.wait());out(32);'
            'outnum(w.close());out(32);outnum(button.invoke());out(32);outnum(row.close());\n',
            encoding="utf-8",
        )
        expected = b"41 43 1 0 -1 -1 -1 -1 0 0 0 0 0 43 0 -1 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "panels.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_window_wait_for_times_out_and_delivers_queued_events_immediately(self):
        source = self.directory / "gui-wait-for.y"
        source.write_text(
            '#include <gui.y>\n#include <system.y>\n#include <process.y>\n'
            'Window window;Window other;window.init();other.init();int title[8]="wait";'
            'Button button;button.init();Button separate;separate.init();'
            'if(window.open(title,4,300,150)!=0 || other.open(title,4,200,110)!=0 ||'
            'button.attach(window.id(),title,4,79)!=0 || separate.attach(other.id(),title,4,11)!=0){exit_process(2);}'
            'if(window.wait_for(-1)!=GUI_ERROR || window.wait_for(2147483648)!=GUI_ERROR ||'
            'window.wait_for(0)!=GUI_NONE || separate.invoke()!=0){exit_process(3);}'
            'int start;start=monotonic_millis();'
            'if(window.wait_for(50)!=GUI_NONE || monotonic_millis()-start<33){exit_process(4);}'
            'if(other.wait_for(40)!=11 || button.invoke()!=0 || window.wait_for(5000)!=79){exit_process(5);}'
            'if(button.invoke()!=0 || window.wait_for(0)!=79 || window.wait_for(0)!=GUI_NONE){exit_process(6);}'
            'int id;id=window.id();if(window.close()!=0 || gui_wait_for(id,50)!=GUI_CLOSED){exit_process(7);}'
            'other.close();outnum(79);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "gui-wait.ir"), b"79")
        self.compile(source)
        self.assert_run(self.run_native(), b"79")

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_focus_validates_text_field_lifetime_and_enabled_state(self):
        source = self.directory / "gui-focus.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();TextField field;field.init();int title[16]="focus";'
            'if(field.focus()!=GUI_ERROR || w.open(title,5,300,160)!=0 ||'
            'field.attach(w.id(),title,5,1)!=0){exit_process(1);}'
            'if(field.focus()!=0 || field.set_enabled(0)!=0 || field.focus()!=GUI_ERROR ||'
            'field.set_enabled(1)!=0 || field.focus()!=0){exit_process(2);}'
            'if(w.close()!=0 || field.focus()!=GUI_ERROR){exit_process(3);}'
            'outnum(1);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "focus.ir"), b"1")
        self.compile(source)
        self.assert_run(self.run_native(), b"1")

    @unittest.skipUnless(os.environ.get("YC_TEST_GUI") == "1", "requires an enabled Tk display")
    def test_gui_disabled_controls_suppress_events_and_still_accept_programmatic_text(self):
        source = self.directory / "gui-disabled.y"
        source.write_text(
            '#include <gui.y>\n#include <process.y>\n'
            'Window w;w.init();Button button;button.init();CheckBox check;check.init();'
            'TextField field;field.init();Label label;label.init();'
            'int name[8]="测试";int update[12]="禁用🙂";int text[12];'
            'if(w.open(name,2,290,180)!=0 || button.attach(w.id(),name,2,1)!=0 ||'
            'check.attach(w.id(),name,2,2)!=0 || field.attach(w.id(),name,2,3)!=0 ||'
            'label.attach(w.id(),name,2)!=0){exit_process(2);}'
            'if(button.set_enabled(0)!=0 || check.set_enabled(0)!=0 || field.set_enabled(0)!=0 ||'
            'button.set_enabled(2)!=GUI_ERROR || gui_set_enabled(label.handle,0)!=GUI_ERROR){exit_process(3);}'
            'if(button.invoke()!=0 || check.toggle()!=0 || check.checked()!=0 || w.poll()!=0){exit_process(4);}'
            'if(field.set_text(update,3)!=0 || field.read(text,12)!=3 || text[2]!=128578){exit_process(5);}'
            'if(button.set_enabled(1)!=0 || check.set_enabled(1)!=0 || field.set_enabled(1)!=0 ||'
            'button.invoke()!=0 || check.toggle()!=0 || w.poll()!=1 || w.poll()!=2 || check.checked()!=1){exit_process(6);}'
            'if(w.close()!=0 || field.set_enabled(1)!=GUI_ERROR){exit_process(7);}'
            'outnum(1);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "gui-disabled.ir"), b"1")
        self.compile(source)
        self.assert_run(self.run_native(), b"1")

    @unittest.skipUnless(sys.platform == "linux", "requires Linux display configuration")
    def test_gui_unavailable_display_reports_a_failure(self):
        source = self.directory / "no-display.y"
        source.write_text(
            '#include <gui.y>\nWindow w;w.init();int title[8]="test";outnum(w.open(title,4,200,100));',
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.assert_run(self.cli(source, "-o", self.directory / "headless.ir"), b"-1")
            self.compile(source)
            self.assert_run(self.run_native(), b"-1")

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires a Linux display environment")
    def test_gui_file_search_reports_startup_failure_on_stderr(self):
        source = ROOT / "examples" / "gui_find_files.y"
        self.compile(source)
        expected = b"Cannot open file search window. Check Tcl/Tk and the display, or run yc examples/find_files.y.\n"
        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            results = (self.cli(source, "-o", self.directory / "headless-search.ir"), self.run_native())
        for result in results:
            self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b"", expected))

    def test_native_sync_without_any_workers_uses_straight_line_lowering(self):
        ir = ("MOV %0 0\nSYS 71\nMOV %0 EAX\nMOV %1 5\nMOV %2 10\n"
              "SYS 74\nSYS 74\nOUTNUM %10\n")
        source = self.directory / "sync-only.ir"
        source.write_text(ir, encoding="utf-8")
        generated = emit_c(ir)
        self.assertNotIn("switch (y_next)", generated)
        self.assertNotIn("y_execute", generated)
        self.assertIn("y_threads_init(0, 8)", generated)
        self.assert_run(self.cli(source, "--from-ir"), b"10")
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(), b"10")

    def test_static_jump_out_of_worker_ir_returns_the_worker_value(self):
        source = self.directory / "thread-jump.ir"
        source.write_text(
            "MOV %0 9\nMOV %1 3\nALLOC 3\nSYS 64\n"
            "MOV %0 EAX\nMOV %1 3\nSYS 65\nOUTNUM %3\nEXIT 0\n"
            "MOV EAX 97\nJMP 999\nNOP\n", encoding="utf-8",
        )
        self.assert_run(self.cli(source, "--from-ir"), b"97")
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(), b"97")

    def test_thread_workers_overlap_and_share_sync_objects(self):
        source = ROOT / "examples" / "thread_sum.y"
        expected = b"00 00 6 16 11 90\n"
        ir = self.directory / "workers.ir"
        self.assert_run(self.cli(source, "-o", ir), expected)
        self.compile(ir, "--from-ir", "--cache-dir", self.directory / "cache")
        self.assert_run(self.run_native(), expected)

    def test_worker_fault_leaves_join_result_and_releases_owned_mutex(self):
        source = self.directory / "worker-fault.y"
        source.write_text(
            '#include <thread.y>\n'
            'Mutex gate;gate.init();'
            'int failure(int n){gate.lock();return 100/n;}'
            'Thread worker;worker.init();int result[1];result[0]=77;'
            'outnum(worker.start(&failure,0));out(32);outnum(worker.join(result));'
            'out(result[0]);out(32);outnum(gate.try_lock());outnum(gate.try_lock());'
            'outnum(gate.close());outnum(gate.unlock());outnum(gate.close());',
            encoding="utf-8",
        )
        vm = self.cli(source, "-o", self.directory / "worker-fault.ir")
        self.compile(source)
        for result in (vm, self.run_native()):
            self.assertEqual((result.returncode, result.stdout), (0, b"0 -2M 1-1-100"))
            self.assertIn(b"division by zero", result.stderr)
            self.assertEqual(result.stderr.count(b"division by zero"), 1)

    def test_join_cycle_is_rejected_without_stranding_workers(self):
        source = self.directory / "join-cycle.y"
        program = (
            '#include <thread.y>\n#include <process.y>\n'
            'Semaphore begin;begin.init(0);Semaphore done;done.init(0);'
            'AtomicInt first_id;first_id.init(0);AtomicInt second_id;second_id.init(0);'
            'AtomicInt status;status.init(0);'
            'int wait_for_peer(int second){begin.acquire();int handle[1];int scratch[1];'
            'if(second==1){first_id.load(handle);}else{second_id.load(handle);}'
            'int result;result=WAIT_PEER;'
            'status.add(result,scratch);done.release();return 7;}'
            'Thread a;a.init();Thread b;b.init();int result[1];'
            'if(a.start(&wait_for_peer,0)!=0 || b.start(&wait_for_peer,1)!=0){exit_process(2);}'
            'first_id.store(a.id());second_id.store(b.id());begin.release();begin.release();'
            'done.acquire();done.acquire();status.load(result);outnum(result[0]);'
            'int joined;joined=a.join(result)+b.join(result);outnum(joined);'
        )
        for wait in ("thread_join(handle[0],scratch)", "thread_join_for(handle[0],scratch,2000)"):
            with self.subTest(wait=wait):
                source.write_text(program.replace("WAIT_PEER", wait), encoding="utf-8")
                self.assert_run(self.cli(source, "-o", self.directory / "join-cycle.ir"), b"-1-1")
                self.compile(source)
                self.assert_run(self.run_native(), b"-1-1")

    def test_atomic_overflow_and_semaphore_boundaries_preserve_state(self):
        source = self.directory / "sync-bounds.y"
        source.write_text(
            '#include <thread.y>\n'
            'AtomicInt counter;counter.init(9223372036854775807);'
            'int result[1];result[0]=65;outnum(counter.add(1,result));out(result[0]);out(32);'
            'outnum(counter.add(-1,result));out(32);outnum(result[0]);out(32);'
            'Semaphore semaphore;outnum(semaphore.init(-1));outnum(semaphore.init(1));'
            'outnum(semaphore.try_acquire());outnum(semaphore.try_acquire());outnum(semaphore.release());'
            'outnum(semaphore.acquire());outnum(semaphore.close());outnum(counter.close());',
            encoding="utf-8",
        )
        expected = b"-1A 0 9223372036854775806 -10100100"
        self.assert_run(self.cli(source, "-o", self.directory / "sync-bounds.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_timed_lock_and_semaphore_return_on_deadline_or_signal(self):
        source = self.directory / "sync-deadline.y"
        source.write_text(
            '#include <thread.y>\n#include <system.y>\n#include <process.y>\n'
            'Mutex gate;gate.init();Semaphore semaphore;semaphore.init(0);'
            'int locked(int delay){return gate.lock_for(delay);}'
            'int signal(int delay){sleep_millis(delay);return semaphore.release();}'
            'Thread worker;worker.init();int result[1];'
            'outnum(gate.lock_for(0));outnum(gate.lock_for(0));out(32);'
            'if(worker.start(&locked,25)!=0){exit_process(2);}'
            'outnum(worker.join(result));outnum(result[0]);outnum(gate.unlock());out(32);'
            'outnum(semaphore.acquire_for(15));outnum(semaphore.acquire_for(-1));out(32);'
            'if(worker.start(&signal,10)!=0){exit_process(3);}'
            'outnum(semaphore.acquire_for(1000));outnum(worker.join(result));outnum(result[0]);'
            'outnum(semaphore.close());outnum(gate.close());',
            encoding="utf-8",
        )
        expected = b"1-1 000 0-1 10000"
        self.assert_run(self.cli(source, "-o", self.directory / "typed-deadline.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_integer_channel_transfers_fifo_and_wakes_at_close(self):
        source = self.directory / "channel.y"
        source.write_text(
            '#include <thread.y>\n#include <process.y>\n'
            'IntChannel channel;channel.init(2);int result[1];result[0]=90;'
            'outnum(channel.try_receive(result));out(result[0]);out(32);'
            'outnum(channel.try_send(10));outnum(channel.try_send(20));'
            'outnum(channel.try_send(99));outnum(channel.close());out(32);'
            'int producer(int n){channel.send(n);channel.send(n+10);channel.send(n+20);'
            'channel.seal();return 3;}'
            'Thread worker;worker.init();if(worker.start(&producer,30)!=0){exit_process(2);}'
            'while(channel.receive(result)==1){outnum(result[0]);out(32);}'
            'outnum(channel.try_receive(result));outnum(result[0]);out(32);'
            'outnum(channel.try_send(99));out(32);'
            'outnum(worker.join(result));outnum(result[0]);outnum(channel.close());',
            encoding="utf-8",
        )
        expected = b"-2Z 110-1 10 20 30 40 50 050 -1 030"
        self.assert_run(self.cli(source, "-o", self.directory / "fifo.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_console_program_and_eof(self):
        source = ROOT / "examples" / "terminal.y"
        ir = self.directory / "terminal.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(ir, "--from-ir")
        text = "张三🙂"
        payload = (text + "\r\n").encode()
        expected = f"Enter your name: Hello, {text}\n".encode()
        self.assert_run(self.run_native(payload), expected)
        self.assert_run(self.cli(ir, "--from-ir", stdin=payload), expected)
        self.assert_run(self.run_native(), b"Enter your name: ", 1)
        self.assert_run(self.cli(ir, "--from-ir"), b"Enter your name: ", 1)

    def test_standard_input_lines_keep_empty_values_and_recover_after_a_rejected_line(self):
        source = self.directory / "read input.y"
        source.write_text(
            '#include <stdio.y>\nimport std.io as io;\nimport std.result as r;\n'
            'r::Status main(){'
            'using auto first=io::read_line(7)?;out(first.value()?);out("|");'
            'using auto blank=io::read_line(0)?;outnum(blank.is_some());outnum(len(blank.value()?));out("|");'
            'outnum(io::read_line(2).error().code);outnum(io::read_line().error().code);out("|");'
            'outnum(read_char());out("|");'
            'using auto last=io::read_line()?;out(last.value()?);out("|");'
            'using auto eof=io::read_line()?;outnum(eof.is_some());outnum(eof.value().error().code);'
            'return r::success();}',
            encoding="utf-8",
        )
        payload = "甲🍎\r\n\r\nabc\n".encode() + b"bad\xe2\n\r\nend\0"
        expected = "甲🍎|10|-2-3|10|end\0|0-1".encode()
        self.assert_run(self.cli(source, "--target", "vm", stdin=payload), expected)
        self.compile(source)
        self.assert_run(self.run_native(payload), expected)

    def test_buffered_stdout_flushes_before_input_and_stderr(self):
        ir = self.directory / "buffered.ir"
        ir.write_text(
            "OUT 65\nIN EAX\nOUT EAX\nOUTNUM 12\nERR 67\n"
            "OUT 68\nERRNUM 34\nOUT 128578\nEXIT 7\n", encoding="utf-8",
        )
        self.compile(ir, "--from-ir")
        output = self.directory / "buffered-output"
        env = dict(os.environ, Y_BUFFER_STDOUT="1")
        with output.open("wb") as stream, subprocess.Popen(
            [str(self.program)], env=env, stdin=subprocess.PIPE,
            stdout=stream, stderr=subprocess.STDOUT,
        ) as process:
            try:
                deadline = time.monotonic() + 5
                while output.stat().st_size == 0 and process.poll() is None:
                    if time.monotonic() >= deadline:
                        self.fail("buffered stdout was not flushed before reading stdin")
                    time.sleep(0.01)
                self.assertEqual(output.read_bytes(), b"A")
                process.communicate(b"B", timeout=5)
                self.assertEqual(process.returncode, 7)
            finally:
                if process.poll() is None:
                    process.kill()
        self.assertEqual(output.read_bytes(), "AB12CD34🙂".encode())

    def test_buffered_stdout_flushes_on_fallthrough_and_failure(self):
        ir = self.directory / "buffered-end.ir"
        env = dict(os.environ, Y_BUFFER_STDOUT="1")
        for tail, status in (("", 0), ("JMP -5\n", 1)):
            with self.subTest(tail=tail):
                ir.write_text("OUT 65\n" + tail, encoding="utf-8")
                self.compile(ir, "--from-ir")
                result = subprocess.run([str(self.program)], env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5)
                self.assertEqual(result.returncode, status)
                if status:
                    self.assertTrue(result.stdout.startswith(b"Ay runtime: IR instruction 1:"))
                else:
                    self.assertEqual(result.stdout, b"A")

    def test_explicit_stdout_flush_while_program_runs(self):
        source = self.directory / "manual-flush.y"
        source.write_text(
            '#include <stdio.y>\nprint_char(65);flush_stdout();print_char(66);\n'
            'asm("JMP 0\\n");\n',
            encoding="utf-8",
        )
        self.compile(source, "-O0")
        output = self.directory / "manual-output"
        with output.open("wb") as stream, subprocess.Popen(
            [str(self.program)], env=dict(os.environ, Y_BUFFER_STDOUT="1"), stdout=stream,
        ) as process:
            try:
                deadline = time.monotonic() + 5
                while output.stat().st_size == 0 and process.poll() is None:
                    if time.monotonic() >= deadline:
                        self.fail("stdout was not flushed during execution")
                    time.sleep(0.01)
                self.assertIsNone(process.poll())
                self.assertEqual(output.read_bytes(), b"A")
            finally:
                if process.poll() is None:
                    process.kill()

        ir = self.directory / "manual-flush.ir"
        ir.write_text("OUT 65\nFLUSH\nOUT 66\nEXIT 7\n", encoding="utf-8")
        self.assert_run(self.cli(ir, "--from-ir"), b"AB", 7)

    @unittest.skipUnless(Path("/dev/full").exists(), "requires /dev/full")
    def test_buffered_stdout_reports_deferred_write_failure(self):
        ir = self.directory / "buffered-error.ir"
        ir.write_text("OUT 65\nEXIT 0\n", encoding="utf-8")
        self.compile(ir, "--from-ir")
        with open("/dev/full", "wb") as stream:
            result = subprocess.run([str(self.program)], env=dict(os.environ, Y_BUFFER_STDOUT="1"),
                                    stdout=stream, stderr=subprocess.PIPE, timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"IR instruction 0: could not write stdout", result.stderr)

    def test_terminal_library_boundaries(self):
        source = self.directory / "io.y"
        source.write_text(
            "#include <stdlib.y>\n"
            "int buf[4];\n"
            "int n;\n"
            "n=read_line(buf,4);\n"
            "println_int(n);\n"
            "print_str(buf,4);\n"
            "println();\n"
            "n=read_int();\n"
            "println_int(n);\n"
            "n=read_int();\n"
            "println_int(n);\n"
            "n=read_char();\n"
            "println_int(n);\n"
            "exit_process(17);\n",
            encoding="utf-8",
        )
        self.compile(source)
        expected = b"3\nabc\n-9223372036854775808\n42\n-1\n"
        payload = b"abcdef\r\n \t-9223372036854775808 +42\r\n"
        self.assert_run(self.run_native(payload), expected, 17)
        self.assert_run(self.cli(source, "-o", self.directory / "io.ir", stdin=payload), expected, 17)

    def test_checked_integer_input_shares_line_cursor_and_keeps_invalid_result(self):
        source = self.directory / "mixed-input.y"
        source.write_text(
            '#include <stdio.y>\nint result[1];outnum(try_read_int(result));outnum(result[0]);'
            'outnum(try_read_int(result));outnum(result[0]);out(32);'
            'int line[16];int count[1];outnum(try_read_line(line,16,count));outnum(count[0]);'
            'int i;for(i=0;i<count[0];i++){out(line[i]);}'
            'out(32);outnum(try_read_int(result));outnum(result[0]);',
            encoding="utf-8",
        )
        data = b"1\t-\r\n2 \0bad 3"
        expected = b"1101 182 \0bad 3 -11"
        self.assert_run(self.cli(source, "-o", self.directory / "mixed-input.ir", stdin=data), expected)
        self.compile(source)
        self.assert_run(self.run_native(data), expected)

    def test_checked_integer_input_and_stderr(self):
        source = self.directory / "numbers.y"
        source.write_text(
            '#include <stdio.y>\n'
            'int value[1];\n'
            'int status;\n'
            'int i;\n'
            'int message[8]="\u9519\U0001f642";\n'
            'for(i=0;i<9;i++){\n'
            '    status=try_read_int(value);\n'
            '    println_int(status);\n'
            '    println_int(value[0]);\n'
            '}\n'
            'print_error(message,8);\n'
            'print_error_char(32);\n'
            'print_error_int(0-19);\n'
            'print_error_char(10);\n',
            encoding="utf-8",
        )
        self.compile(source, "-O0")
        payload = (b"\t+42\v0\f-9223372036854775808\r\n9223372036854775807 "
                   b"9223372036854775808 -9223372036854775809 12x +")
        max_value = b"9223372036854775807\n"
        expected = (0, b"1\n42\n1\n0\n1\n-9223372036854775808\n1\n" + max_value
                    + (b"0\n" + max_value) * 4 + b"-1\n" + max_value,
                    "\u9519\U0001f642 -19\n".encode())
        for result in (self.run_native(payload),
                       self.cli(source, "-o", self.directory / "numbers.ir", stdin=payload)):
            self.assertEqual((result.returncode, result.stdout, result.stderr), expected)

    def test_floor_arithmetic_and_diagnostics(self):
        ir = self.directory / "math.ir"
        ir.write_text(
            "MOV EAX -7\nDIV EAX 3\nOUTNUM EAX\nOUT 32\n"
            "MOV EAX 7\nMOD EAX -3\nOUTNUM EAX\nDIV EAX 0\n",
            encoding="utf-8",
        )
        self.compile(ir, "--from-ir")
        result = self.run_native()
        self.assertEqual((result.returncode, result.stdout), (1, b"-3 -2"))
        self.assertIn(b"division by zero", result.stderr)

        for text, message in [
            ("MOV EAX 9223372036854775807\nADD EAX 1\n", b"integer overflow"),
            ("NOP\nJMP 9223372036854775807\n", b"integer overflow"),
            ("MOV EAX 9223372036854775807\nJMP EAX\n", b"integer overflow"),
            ("MOV %100000 0\n", b"memory address out of range"),
            ("JMP -1\n", b"negative jump target"),
            ("MOV EAX -1\nMOV EIP EAX\n", b"negative jump target"),
            ("NOP\nMOV %-5 -1\n", b"negative jump target"),
            ("POP EAX\n", b"stack address out of range"),
            ("OUT 55296\n", b"invalid Unicode character"),
        ]:
            with self.subTest(ir=text):
                ir.write_text(text, encoding="utf-8")
                self.compile(ir, "--from-ir")
                result = self.run_native()
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                vm = self.cli(ir, "--from-ir")
                self.assertEqual((vm.returncode, vm.stdout, vm.stderr),
                                 (result.returncode, result.stdout, result.stderr))

    def test_utf8_error_after_valid_character(self):
        ir = self.directory / "utf8.ir"
        ir.write_text("IN EAX\nOUT EAX\nIN EAX\n", encoding="utf-8")
        self.compile(ir, "--from-ir")
        for malformed in (b"\xff", b"\xe2\x82", b"\xe0\x80\x80",
                          b"\xed\xa0\x80", b"\xf4\x90\x80\x80"):
            with self.subTest(malformed=malformed):
                payload = b"A" + malformed
                for result in (self.run_native(payload), self.cli(ir, "--from-ir", stdin=payload)):
                    self.assertEqual((result.returncode, result.stdout), (1, b"A"))
                    self.assertIn(b"IR instruction 2: invalid UTF-8 on stdin", result.stderr)

    def test_closed_stdout_pipe_reports_one_write_error(self):
        ir = self.directory / "closed-stdout.ir"
        ir.write_text("IN EAX\nOUT 65\n", encoding="utf-8")
        self.compile(ir, "--from-ir")
        commands = ([sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(ir), "--from-ir"],
                    [str(self.program)])
        for command in commands:
            with self.subTest(command=command), subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as process:
                try:
                    process.stdout.close()
                    process.stdin.write(b"A")
                    process.stdin.close()
                    self.assertEqual(process.wait(timeout=5), 1)
                    self.assertEqual(process.stderr.read(),
                                     b"y runtime: IR instruction 1: could not write stdout\n")
                finally:
                    if process.poll() is None:
                        process.kill()

    def test_binary_file_class_and_system_calls(self):
        source = self.directory / "host-services.y"
        filename = "\u6570\u636e\U0001f642.bin"
        source.write_text(
            '#include <file.y>\n#include <system.y>\n'
            'File file;file.init();\n'
            f'int name[20]="{filename}";\n'
            'int data[3];data[0]=0;data[1]=65;data[2]=255;int buf[4];\n'
            'outnum(file.open(name,7,FILE_WRITE));out(10);\n'
            'outnum(file.read(buf,0));out(10);\n'
            'outnum(file.write(data,3));out(10);outnum(file.flush());out(10);\n'
            'outnum(file.close());out(10);\n'
            'outnum(file.open(name,7,FILE_READ));out(10);\n'
            'outnum(file.write(buf,0));out(10);\n'
            'outnum(file.seek(1,SEEK_START));out(10);\n'
            'outnum(file.size());out(10);outnum(file.tell());out(10);\n'
            'outnum(file.read(buf,4));out(10);outnum(buf[0]);out(10);outnum(buf[1]);out(10);\n'
            'outnum(file.read(buf,4));out(10);outnum(file.close());out(10);\n'
            'outnum(file.read(buf,1));out(10);\n'
            'if(process_id()>0){out(80);}if(unix_millis()>0){out(84);}'
            'if(monotonic_millis()>=0){out(77);}\n',
            encoding="utf-8",
        )
        expected = b"0\n-1\n3\n0\n0\n0\n-1\n1\n3\n1\n2\n65\n255\n0\n0\n-1\nPTM"
        self.assert_run(self.cli(source, "-o", self.directory / "system.ir"), expected)
        self.assertEqual((self.directory / filename).read_bytes(), b"\x00A\xff")
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        self.assertEqual((self.directory / filename).read_bytes(), b"\x00A\xff")

    def test_environment_and_host_platform_system_services(self):
        source = self.directory / "environment.y"
        source.write_text(
            '#include <system.y>\n#include <stdio.y>\n'
            'int key[32]="YC_TEST_UNICODE";int absent[32]="YC_TEST_MISSING";'
            'int empty[32]="YC_TEST_EMPTY";int buf[9]="keep";\n'
            'outnum(get_environment(key,15,buf,2));out(32);print_str(buf,9);out(10);\n'
            'outnum(get_environment(key,15,buf,9));out(32);print_str(buf,9);out(10);\n'
            'outnum(get_environment(absent,15,buf,9));out(32);print_str(buf,9);out(10);\n'
            'outnum(get_environment(empty,13,buf,9));out(32);outnum(buf[0]);out(10);\n'
            'outnum(host_platform());out(32);outnum(sleep_millis(-1));out(32);'
            'outnum(sleep_millis(1));out(10);\n',
            encoding="utf-8",
        )
        env = dict(os.environ, YC_TEST_UNICODE="\u4e2d\U0001f642", YC_TEST_EMPTY="")
        env.pop("YC_TEST_MISSING", None)
        platform = 1 if self.target == WINDOWS else 2
        expected = f"-2 keep\n2 \u4e2d\U0001f642\n-1 \u4e2d\U0001f642\n0 0\n{platform} -1 0\n".encode()
        vm = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(source), "-o",
              str(self.directory / "test.ir")]
        self.compile(source)
        for command in (vm, [str(self.program)]):
            result = subprocess.run(command, cwd=self.directory, env=env, capture_output=True, timeout=15)
            self.assert_run(result, expected)

    def test_utf8_file_methods_distinguish_nul_eof_and_invalid_input(self):
        source = self.directory / "text-file.y"
        source.write_text(
            '#include <file.y>\n#include <stdio.y>\n'
            'File f;f.init();int name[16]="text.dat";int data[4]="\u4e2d\U0001f642";\n'
            'f.open(name,8,FILE_WRITE);outnum(f.read_char());out(32);'
            'outnum(f.write_text(data,3));out(32);\n'
            'data[0]=55296;outnum(f.write_text(data,1));out(32);'
            'data[0]=255;f.write(data,1);f.close();\n'
            'f.open(name,8,FILE_READ);int i;'
            'for(i=0;i<5;i++){outnum(f.read_char());out(32);}'
            'f.close();outnum(f.read_char());\n',
            encoding="utf-8",
        )
        expected = b"-3 8 -1 20013 128578 0 -2 -1 -3"
        self.assert_run(self.cli(source, "-o", self.directory / "text-file.ir"), expected)
        self.assertEqual((self.directory / "text.dat").read_bytes(), "\u4e2d\U0001f642".encode() + b"\x00\xff")
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        self.assertEqual((self.directory / "text.dat").read_bytes(), "\u4e2d\U0001f642".encode() + b"\x00\xff")

    def test_program_arguments_are_unicode_and_capacity_checked(self):
        source = self.directory / "arguments.y"
        source.write_text(
            '#include <system.y>\n#include <stdio.y>\n'
            'int value[32]="keep";outnum(args_count());out(10);\n'
            'outnum(read_arg(0,value,2));out(32);print_str(value,32);out(10);\n'
            'outnum(read_arg(0,value,32));out(32);print_str(value,32);out(10);\n'
            'outnum(read_arg(1,value,32));out(32);outnum(value[0]);out(10);\n'
            'outnum(read_arg(2,value,32));out(32);print_str(value,32);out(10);\n'
            'outnum(read_arg(3,value,32));out(32);print_str(value,32);out(10);\n',
            encoding="utf-8",
        )
        argument = "x \u4e2d\U0001f642"
        command_line = (argument, "", "-flag")
        expected = f"3\n-2 keep\n4 {argument}\n0 0\n5 -flag\n-1 -flag\n".encode()
        self.assert_run(self.cli(source, "-o", self.directory / "arguments.ir",
                                 *(f"--arg={value}" for value in command_line)), expected)
        self.compile(source)
        result = subprocess.run([str(self.program), *command_line], cwd=self.directory,
                                capture_output=True, timeout=15)
        self.assert_run(result, expected)

    def test_sort_handles_ordered_extremes_and_a_late_inversion(self):
        source = self.directory / "sort-ordered.y"
        source.write_text(
            '#include <algorithm.y>\n'
            'int data[6];data[0]=-9223372036854775808;data[1]=0;data[2]=0;'
            'data[3]=7;data[4]=25;data[5]=9223372036854775807;'
            'sort_ints(data,6);outnum(data[0]);out(32);outnum(data[5]);out(32);'
            'data[5]=-1;sort_ints(data,6);'
            'int i;for(i=1;i<6;i++){outnum(data[i]);out(32);}',
            encoding="utf-8",
        )
        expected = b"-9223372036854775808 9223372036854775807 -1 0 0 7 25 "
        self.assert_run(self.cli(source, "-o", self.directory / "sort-ordered.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_array_move_preserves_overlapping_and_invalid_spans(self):
        source = self.directory / "array-move.y"
        source.write_text(
            '#include <array.y>\n#include <process.y>\n'
            'int data[8];int i;for(i=0;i<8;i++){data[i]=i+1;}'
            'if(array_move(&data[1],data,5)!=5 || data[0]!=1 || data[1]!=1 || data[5]!=5){exit_process(1);}'
            'if(array_move(data,&data[2],5)!=5 || data[0]!=2 || data[4]!=7 || data[5]!=5){exit_process(2);}'
            'if(array_move(&data[6],data,100000)!=(-1) || array_move(data,&data[6],100000)!=(-1) ||'
            'array_move(data,data,-1)!=(-1) || array_move(data,data,0)!=0){exit_process(3);}'
            'for(i=0;i<8;i++){outnum(data[i]);}\n',
            encoding="utf-8",
        )
        expected = b"23457578"
        self.assert_run(self.cli(source, "-o", self.directory / "array-move.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_algorithm_vector_passes_its_field_array_by_reference(self):
        source = self.directory / "algorithm.y"
        source.write_text(
            '#include <algorithm.y>\n'
            'IntVector vec;vec.init();vec.push(5);vec.push(-2);vec.push(3);vec.push(3);\n'
            'vec.sort();int result[1];int i;\n'
            'for(i=0;i<4;i++){outnum(vec.at(i,result));out(32);outnum(result[0]);out(32);}\n'
            'outnum(vec.find_sorted(3));out(32);outnum(vec.find_sorted(7));\n',
            encoding="utf-8",
        )
        expected = b"1 -2 1 3 1 3 1 5 1 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "algorithm.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_vector_equal_range_and_sorted_unique_match_python(self):
        rng = Random(266)
        limits = [-(1 << 63), (1 << 63) - 1]
        random_vector = [*limits, *limits, *(rng.randrange(-60, 61) for _ in range(252))]
        queries = [*limits, *range(-70, 71)]
        vectors = [[], [limits[0]], [7] * 256, random_vector]
        input_lines = [str(len(vectors))]
        expected_lines = []
        for vector in vectors:
            ordered = sorted(vector)
            unique = sorted(set(vector))
            input_lines.extend((" ".join(map(str, (len(vector), *vector))), " ".join(map(str, queries))))
            for value in queries:
                lower = bisect_left(ordered, value)
                upper = bisect_right(ordered, value)
                expected_lines.append(f"{lower} {upper} {upper - lower}")
            expected_lines.append(" ".join(map(str, (len(unique), *unique))))
        source = self.directory / "vector-unique.y"
        source.write_text(
            '#include <algorithm.y>\n#include <stdio.y>\n'
            'IntVector vector;int range[2];int value[1];'
            'int cases;cases=read_int();int step;int i;int n;int q;int size;int matches;'
            'for(step=0;step<cases;step++){vector.init();n=read_int();'
            'for(i=0;i<n;i++){vector.push(read_int());}'
            'vector.sort();for(i=0;i<143;i++){q=read_int();matches=vector.equal_range(q,range);'
            'outnum(range[0]);out(32);outnum(range[1]);out(32);outnum(matches);out(10);}'
            'size=vector.sort_unique();outnum(size);'
            'for(i=0;i<vector.length();i++){vector.at(i,value);out(32);outnum(value[0]);}out(10);}\n',
            encoding="utf-8",
        )
        stdin = ("\n".join(input_lines) + "\n").encode()
        expected = ("\n".join(expected_lines) + "\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "vector-unique.ir", stdin=stdin), expected)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_max_heap_orders_values_and_preserves_capacity_and_instances(self):
        source = self.directory / "priority.y"
        source.write_text(
            '#include <algorithm.y>\n'
            'IntMaxHeap heap;heap.init();IntMaxHeap other;other.init();'
            'int result[1];result[0]=77;'
            'outnum(heap.pop(result));out(result[0]);out(32);'
            'int i;for(i=0;i<256;i++){heap.push(i);}'
            'other.push(-9223372036854775808);other.push(-7);other.push(-7);'
            'outnum(heap.push(999));out(32);'
            'int ok;ok=1;for(i=255;i>=0;i--){'
            'if(heap.peek(result)!=1 || result[0]!=i){ok=0;}'
            'if(heap.pop(result)!=1 || result[0]!=i){ok=0;}}'
            'outnum(ok);outnum(heap.length());out(32);'
            'other.pop(result);outnum(result[0]);out(32);'
            'other.pop(result);outnum(result[0]);out(32);'
            'other.pop(result);outnum(result[0]);out(32);outnum(other.length());',
            encoding="utf-8",
        )
        expected = b"0M 0 10 -7 -7 -9223372036854775808 0"
        self.assert_run(self.cli(source, "-o", self.directory / "priority.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_queue_wraparound_and_independent_instances(self):
        source = self.directory / "queue.y"
        source.write_text(
            '#include <algorithm.y>\n#include <process.y>\n'
            'IntQueue queue;IntQueue second;queue.init();second.init();'
            'int i;int result[1];\n'
            'for(i=0;i<256;i++){if(queue.push(i)!=1){exit_process(5);}}\n'
            'outnum(queue.push(999));out(32);outnum(queue.length());out(32);'
            'second.push(9);second.pop(result);outnum(result[0]);out(32);\n'
            'for(i=0;i<128;i++){queue.pop(result);'
            'if(result[0]!=i){exit_process(6);}queue.push(256+i);}\n'
            'queue.peek(result);outnum(result[0]);out(32);\n'
            'for(i=128;i<384;i++){queue.pop(result);if(result[0]!=i){exit_process(7);}}\n'
            'outnum(queue.length());out(32);outnum(queue.pop(result));out(32);outnum(result[0]);\n',
            encoding="utf-8",
        )
        expected = b"0 256 9 128 0 0 383"
        self.assert_run(self.cli(source, "-o", self.directory / "queue.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_large_integer_math_library(self):
        source = self.directory / "integer-math.y"
        source.write_text(
            '#include <math.y>\n'
            'outnum(pow_int(-1,1000000001));out(32);'
            'outnum(pow_int(2,60));out(32);outnum(pow_int(-9223372036854775808,1));out(32);'
            'outnum(isqrt(9223372036854775807));out(32);outnum(isqrt(2));out(32);'
            'outnum(gcd(-9223372036854775808,12));out(32);outnum(lcm(-6,4));\n',
            encoding="utf-8",
        )
        expected = b"-1 1152921504606846976 -9223372036854775808 3037000499 1 4 12"
        self.assert_run(self.cli(source, "-o", self.directory / "integer-math.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_substring_search_handles_repeated_prefixes_and_unicode(self):
        source = self.directory / "string-find.y"
        source.write_text(
            '#include <string.y>\n'
            'int text[256];int pattern[64];int i;'
            'for(i=0;i<256;i++){text[i]=65;}for(i=0;i<64;i++){pattern[i]=65;}'
            'text[255]=66;pattern[63]=66;'
            'outnum(string_find(text,256,pattern,64));out(32);'
            'pattern[63]=67;outnum(string_find(text,256,pattern,64));out(32);'
            'outnum(string_find(text,256,pattern,0));out(32);\n'
            'int unicode[10]="A\U0001f642\u4e2d\u6587\U0001f642";'
            'int needle[4]="\u4e2d\u6587";outnum(string_find(unicode,5,needle,2));\n',
            encoding="utf-8",
        )
        expected = b"192 -1 0 2"
        self.assert_run(self.cli(source, "-o", self.directory / "string-find.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_prepared_string_matchers_reuse_independent_patterns(self):
        source = self.directory / "prepared-string-matcher.y"
        source.write_text(
            '#include <matcher.y>\n'
            'int text[256]="ababab🙂文";int pattern[256]="abab🙂";'
            'int suffix[256]="🙂文";StringMatcher left;StringMatcher right;'
            'left.init();right.init();outnum(left.find(text,8));out(32);'
            'outnum(left.set_pattern(pattern,5));out(32);'
            'outnum(right.set_pattern(suffix,2));out(32);'
            'pattern[0]=120;outnum(left.find(text,8));out(32);'
            'outnum(right.find(text,8));out(32);'
            'outnum(left.set_pattern(pattern,257));out(32);'
            'outnum(left.find(text,8));out(32);'
            'outnum(right.find(text,7));out(32);'
            'outnum(right.set_pattern(pattern,0));out(32);'
            'outnum(right.find(text,0));out(32);outnum(left.find(text,8));\n',
            encoding="utf-8",
        )
        expected = b"0 0 0 2 6 -1 2 -1 0 0 2"
        self.assert_run(self.cli(source, "-o", self.directory / "prepared-match.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_file_sync_flushes_writes_and_preserves_read_position(self):
        source = self.directory / "file-sync.y"
        fixture = self.directory / "sync.bin"
        source.write_text(
            '#include <file.y>\n#include <process.y>\n'
            'File sample;sample.init();int path[16]="sync.bin";int data[2];'
            'if(sample.sync()!=(-1) || sample.open(path,8,FILE_REPLACE)!=0){exit_process(1);}'
            'data[0]=65;data[1]=66;'
            'if(sample.write(data,2)!=2 || sample.sync()!=0 || sample.tell()!=2){exit_process(2);}'
            'if(sample.seek(0,SEEK_START)!=0 || sample.read(data,1)!=1 || data[0]!=65 ||'
            'sample.sync()!=0 || sample.tell()!=1 || sample.read(data,1)!=1 || data[0]!=66){exit_process(3);}'
            'if(sample.close()!=0 || sample.open(path,8,FILE_READ)!=0 ||'
            'sample.sync()!=(-1) || sample.close()!=0){exit_process(4);}'
            'outnum(2);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "sync.ir"), b"2")
        self.assertEqual(fixture.read_bytes(), b"AB")
        self.compile(source)
        self.assert_run(self.run_native(), b"2")
        self.assertEqual(fixture.read_bytes(), b"AB")

    def test_buffered_file_reader_tracks_logical_position_across_reads(self):
        fixture = self.directory / "字节 🙂.bin"
        data = bytes(range(256)) * 10
        fixture.write_bytes(data)
        source = self.directory / "buffered-read.y"
        source.write_text(
            '#include <buffered_file.y>\n#include <system.y>\n#include <process.y>\n'
            'int path[1024];int count;count=read_arg(0,path,1024);'
            'int bytes[1500];BufferedFileReader reader;reader.init();'
            'outnum(reader.get());out(32);outnum(reader.open(path,count));out(32);'
            'outnum(reader.open(path,count));out(32);outnum(reader.peek());out(32);'
            'outnum(reader.tell());out(32);outnum(reader.get());out(32);'
            'outnum(reader.tell());out(32);'
            'outnum(reader.seek(-9223372036854775808,SEEK_CURRENT));out(32);'
            'outnum(reader.tell());out(32);outnum(reader.read(bytes,1050));out(32);'
            'int i;for(i=0;i<1050;i++){if(bytes[i]!=(i+1)%256){exit_process(9);}}'
            'outnum(reader.tell());out(32);outnum(reader.seek(-3,SEEK_CURRENT));out(32);'
            'outnum(reader.get());out(32);outnum(reader.seek(-2,SEEK_END));out(32);'
            'outnum(reader.peek());out(32);outnum(reader.read(bytes,12));out(32);'
            'if(bytes[0]!=254 || bytes[1]!=255){exit_process(10);}'
            'outnum(reader.tell());out(32);outnum(reader.peek());out(32);'
            'outnum(reader.close());out(32);outnum(reader.open(path,count));out(32);'
            'outnum(reader.get());out(32);outnum(reader.close());\n',
            encoding="utf-8",
        )
        expected = b"-1 0 -1 0 0 0 1 -1 1 1050 1051 1048 24 2558 254 2 2560 -2 0 0 0 0"
        self.assert_run(self.cli(source, f"--arg={fixture}", "-o", self.directory / "br.ir"), expected)
        self.compile(source)
        result = subprocess.run([self.program, fixture], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, expected)

    def test_buffered_file_read_validates_the_whole_destination_before_copying(self):
        fixture = self.directory / "small.bin"
        fixture.write_bytes(b"AB")
        source = self.directory / "invalid-span.y"
        source.write_text(
            '#include <buffered_file.y>\n#include <process.y>\n'
            'BufferedFileReader reader;reader.init();int path[16]="small.bin";int data[4];'
            'data[0]=90;data[1]=91;'
            'if(reader.open(path,9)!=0 || reader.peek()!=65){exit_process(1);}'
            'if(reader.read(data,100000)!=BUFFERED_FILE_ERROR){exit_process(2);}'
            'if(reader.tell()!=0 || data[0]!=90 || data[1]!=91){exit_process(3);}'
            'if(reader.read(data,0)!=0 || reader.tell()!=0){exit_process(4);}'
            'if(reader.read(data,2)!=2 || data[0]!=65 || data[1]!=66){exit_process(5);}'
            'if(reader.tell()!=2 || reader.close()!=0){exit_process(6);}'
            'outnum(2);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "invalid-span.ir"), b"2")
        self.compile(source)
        self.assert_run(self.run_native(), b"2")

    def test_typed_csv_rows_match_vm_and_python(self):
        from tests.test_data_formats import assert_typed_csv_output, typed_csv_contract

        program, expected, destination, abandoned = typed_csv_contract(self.directory)
        source = self.directory / "std-csv.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            destination.write_bytes(b"old")
            self.assert_run(run(), expected.encode("utf-8"))
            assert_typed_csv_output(self, destination, abandoned)

    def test_csv_custom_delimiters_match_vm_and_python(self):
        from tests.test_data_formats import assert_delimited_csv_files, delimited_csv_contract

        program, expected, outputs, sentinel, rows, cases = delimited_csv_contract(self.directory)
        source = self.directory / "csv-delimiters.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            for output in outputs:
                output.write_bytes(b"old")
            self.assert_run(run(), expected.encode("utf-8"))
            assert_delimited_csv_files(self, outputs, sentinel, rows, cases)

    def test_csv_buffer_bounds_and_initialization_match_vm(self):
        from tests.test_data_formats import assert_csv_buffer_output, csv_buffer_contract

        program, expected, output = csv_buffer_contract(self.directory)
        source = self.directory / "csv-bounds.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            output.write_bytes(b"old")
            self.assert_run(run(), expected.encode())
            assert_csv_buffer_output(self, output)

    def test_csv_reader_streams_quoted_records_and_handles_errors(self):
        fixture = self.directory / "表格 🙂.csv"
        rows = [["雪🙂", '"quoted"', "line\r\nbreak", "", "comma,embedded"],
                ["a" * 1024], ["a" * 1021 + "文"], [""]]
        rng = Random(198)
        for _ in range(72):
            rows.append(["".join(rng.choices('abé🙂雪,"\r\n ', k=rng.randrange(1, 28)))
                         for _ in range(rng.randrange(1, 7))])
        with fixture.open("w", encoding="utf-8", newline="") as output:
            csv.writer(output).writerows(rows)
        with fixture.open("ab") as output:
            output.write(b"last,value,")
        rows.append(["last", "value", ""])
        mixed = self.directory / "mixed.csv"
        mixed.write_bytes(b"line1\rline2\n\r\nlast")
        malformed = []
        for index, value in enumerate((b'a"b', b'"without close', b'"a"b',
                                       b'\xff\n', b'a' * 1025)):
            path = self.directory / f"malformed-{index}.csv"
            path.write_bytes(value)
            malformed.append(path)
        source = self.directory / "read-csv.y"
        source.write_text(
            '#include <csv.y>\n#include <system.y>\n#include <process.y>\n'
            'int path[1024];int path_length;'
            'CsvReader reader;reader.init();int text[1025];int length[1];'
            'int a;int i;int status;'
            'for(a=0;a<args_count();a++){'
            'path_length=read_arg(a,path,1024);'
            'if(reader.open(path,path_length)!=0){exit_process(2);}'
            'if(a==0){'
            'text[0]=379;length[0]=17;'
            'if(reader.next(text,1,length)!=CSV_SHORT_BUFFER || text[0]!=379 ||'
            'length[0]!=17 || reader.row_ended()!=0){exit_process(9);}}'
            'status=reader.next(text,1025,length);'
            'while(status==CSV_FIELD){'
            'if(text[length[0]]!=0){exit_process(4);}'
            'outnum(length[0]);out(58);'
            'for(i=0;i<length[0];i++){out(text[i]);}'
            'outnum(reader.row_ended());out(10);'
            'status=reader.next(text,1025,length);}'
            'outnum(status);out(10);'
            'if(reader.next(text,1025,length)!=status){exit_process(3);}'
            'if(reader.close()!=0){exit_process(8);}}\n',
            encoding="utf-8",
        )

        def expected_rows(records):
            fields = (f"{len(field)}:{field}{int(index + 1 == len(row))}\n"
                      for row in records for index, field in enumerate(row))
            return "".join(fields).encode() + b"0\n"

        expected = (expected_rows(rows)
                    + expected_rows([["line1"], ["line2"], [""], ["last"]])
                    + b"-3\n" * 4 + b"-4\n")
        arguments = [fixture, mixed, *malformed]
        vm = self.cli(source, *(f"--arg={path}" for path in arguments),
                      "-o", self.directory / "reader.ir")
        self.assertEqual(vm.returncode, 0, vm.stderr.decode("utf-8", errors="replace"))
        self.assert_run(vm, expected)
        self.compile(source)
        result = subprocess.run([self.program, *arguments], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, expected)

    def test_array_cells_can_supply_another_array_subscript(self):
        source = self.directory / "nested-subscript.y"
        source.write_text(
            'class Lookup{int keys[3];int values[4];'
            'void put(){keys[1]=2;values[keys[1]]=40;values[keys[1]]+=1;'
            'values[keys[1]]++;}int value(){return values[keys[1]];}};'
            'int values[4];int indices[3];indices[0]=2;int index;index=0;'
            'int matrix[3][4];matrix[indices[index]][indices[0]]=17;'
            'values[indices[index]]=7;values[indices[0]]+=8;values[indices[0]]++;'
            'outnum(values[indices[index]]);out(32);'
            'int address;address=&values[indices[0]];'
            'outnum(*address);out(32);outnum(matrix[indices[index]][indices[0]]);out(32);'
            'Lookup table;table.put();outnum(table.value());out(32);'
            'int load_data(int data[4],int offsets[3]){return data[offsets[0]];}'
            'outnum(load_data(values,indices));\n',
            encoding="utf-8",
        )
        expected = b"16 16 17 42 16"
        vm = self.cli(source, "-o", self.directory / "nested-subscript.ir")
        self.assertEqual(vm.returncode, 0, vm.stderr.decode("utf-8", errors="replace"))
        self.assert_run(vm, expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_owned_array_subscripts_stop_at_each_dimension(self):
        examples = (
            "int values[2];int neighbor=60;int i=2;outnum(values[i]);",
            "int values[2];int neighbor=60;int i=-1;values[i]=42;",
            "int values[2];int i=1;outnum(values[i+1]);",
            "int rows[2][3];int i=0;int j=3;outnum(rows[i][j]);",
            "class Box{int values[2];int read(int i){return this.values[i];}};Box box;outnum(box.read(2));",
        )
        for index, program in enumerate(examples):
            with self.subTest(program=program):
                source = self.directory / f"bounds-{index}.y"
                source.write_text(program, encoding="utf-8")
                vm = self.cli(source)
                self.assertEqual((vm.returncode, vm.stdout), (1, b""))
                self.assertIn(b"array index out of bounds", vm.stderr)
                self.compile(source)
                native = self.run_native()
                self.assertEqual((native.returncode, native.stdout), (1, b""))
                self.assertIn(b"array index out of bounds", native.stderr)

    def test_array_parameter_capacity_remains_caller_controlled(self):
        source = self.directory / "parameter buffer capacity.y"
        source.write_text(
            "int read_at(int data[1],int i){return data[i];}"
            "int data[4];data[3]=42;outnum(read_at(data,3));",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"42")
        self.compile(source)
        self.assert_run(self.run_native(), b"42")

    def test_uninitialized_numeric_storage_is_zero_each_time_declared(self):
        source = self.directory / "reused frame.y"
        source.write_text(
            "int touch(int fill){int scalar;int slots[3];"
            "if(fill){scalar=9;slots[2]=8;}return fill+scalar+slots[2];}"
            "outnum(touch(1));out(58);outnum(touch(0));out(58);"
            "int i;for(i=0;i<2;i++){int local;outnum(local);local=99;}",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"18:0:00")
        self.compile(source)
        self.assert_run(self.run_native(), b"18:0:00")

    def test_defer_unwinds_only_the_executed_scopes_in_reverse_order(self):
        source = self.directory / "deferred cleanup.y"
        source.write_text(
            "void emit(int value){outnum(value);out(32);}"
            "int choose(int flag){int current=3;defer emit(current);current=4;"
            "if(flag){defer emit(2);return 17;}defer emit(6);return 23;}"
            "outnum(choose(1));out(32);outnum(choose(0));out(32);"
            "int i;for(i=0;i<3;i++){defer emit(7+i);if(i==0){continue;}if(i==1){break;}}"
            "switch(i){case 1:defer emit(11);emit(12);break;default:defer emit(99);}"
            "int defer=20;defer emit(defer);defer emit(21);",
            encoding="utf-8",
        )
        expected = b"2 4 17 6 4 23 7 8 12 11 21 20 "
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_object_fields_initialize_per_instance_and_use_element_stride(self):
        source = self.directory / "object defaults.y"
        source.write_text(
            "int global=73;int calls=0;"
            "int next(int value){calls+=1;return value+calls;}"
            "class Pair{int left=5;int right=next(this.left);"
            "int sum(){return left+right;}};"
            "class Group{Pair pairs[2];int text[4]=\"AB\";};"
            "int read_at(Pair values[1],int index){return values[index];}"
            "Pair first;Pair second;Group group;Pair values[2];int index=1;"
            "first.left=99;"
            "outnum(global);out(32);outnum(second.sum());out(32);"
            "outnum(group.pairs[index]);out(32);outnum(group.text[0]+group.text[1]+group.text[3]);out(32);"
            "outnum(values[1]);out(32);outnum(values[index]);out(32);"
            "outnum(read_at(values,index));out(32);outnum(&values[1]-&values[0]);out(32);outnum(calls);",
            encoding="utf-8",
        )
        expected = b"73 12 5 131 5 5 5 2 6"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_object_array_elements_support_fields_methods_and_addresses(self):
        source = self.directory / "object array members.y"
        source.write_text(
            "class Item{int values[3];int base=8;"
            "int bump(int amount){base+=amount;return base;}};"
            "class Group{Item members[2];};"
            "Group groups[2];int i=1;int j=0;"
            "groups[i].members[j].values[i+1]=13;"
            "groups[i].members[j].values[i+1]+=4;"
            "groups[i].members[j].base++;"
            "int address=&groups[i].members[j].values[2];"
            "outnum(*address);out(32);"
            "outnum(groups[i].members[j].bump(3));out(32);"
            "outnum(groups[0].members[0].base);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"17 12 8")
        self.compile(source)
        self.assert_run(self.run_native(), b"17 12 8")

    def test_reference_parameters_update_the_callers_object_and_numeric_cell(self):
        source = self.directory / "reference parameters.y"
        source.write_text(
            "class Counter{int base=3;int total=7;"
            "int add(int amount){total+=amount;return total;}int identity(){return &this;}};"
            "int mutate(ref Counter counter,ref int value){value=counter.add(value);return counter.identity();}"
            "Counter data[2];int i=1;int input=5;"
            "outnum(mutate(&data[i],&input)==&data[1]);out(32);"
            "outnum(input);out(32);outnum(data[i].total);out(32);outnum(data[0].total);",
            encoding="utf-8",
        )
        expected = b"1 12 12 7"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        ir = self.directory / "references.ir"
        self.assertEqual(self.cli(source, "--target", "ir", "--debug-symbols", "-o", ir).returncode, 0)
        debugged = self.cli(ir, "--from-ir", "--debug", "--break", "mutate", stdin=b"print value\ncontinue\n")
        self.assertEqual(debugged.returncode, 0, debugged.stderr)
        self.assertRegex(debugged.stderr, rb"value \[[0-9]+\] = 5")
        self.assertEqual(debugged.stdout, expected)

    def test_csv_writer_round_trips_fields_and_atomically_replaces_output(self):
        fixture = self.directory / "结果 🙂.csv"
        source = self.directory / "write-csv.y"
        source.write_text(
            '#include <csv_writer.y>\n#include <system.y>\n#include <process.y>\n'
            'int path[1024];int count;count=read_arg(0,path,1024);'
            'int field[1024];CsvWriter writer;writer.init();'
            'if(writer.begin(path,count)!=0 || writer.begin(path,count)!=CSV_IO_ERROR){exit_process(2);}'
            'field[0]=38634;field[1]=128578;field[2]=44;field[3]=34;'
            'field[4]=13;field[5]=10;field[6]=120;'
            'if(writer.write_field(field,7)!=0){exit_process(3);}'
            'if(args_count()==2){exit_process(writer.abort());}'
            'field[0]=55296;'
            'if(writer.write_field(field,1)!=CSV_INVALID ||'
            'writer.write_field(field,1025)!=CSV_FIELD_TOO_LONG){exit_process(4);}'
            'int i;for(i=0;i<257;i++){field[i]=128578;}'
            'if(writer.write_field(field,257)!=CSV_FIELD_TOO_LONG ||'
            'writer.write_field(field,0)!=0 || writer.end_row()!=0 || writer.end_row()!=0){exit_process(5);}'
            'for(i=0;i<1024;i++){field[i]=34;}'
            'if(writer.write_field(field,1024)!=0){exit_process(6);}'
            'if(writer.commit()!=0 || writer.end_row()!=CSV_IO_ERROR || writer.abort()!=0){exit_process(7);}\n',
            encoding="utf-8",
        )
        self.compile(source)

        def run_vm(*args):
            return self.cli(source, *(f"--arg={arg}" for arg in args),
                            "-o", self.directory / "writer.ir")

        def run_native(*args):
            return subprocess.run([self.program, *args], cwd=self.directory,
                                  capture_output=True, timeout=5)

        for backend in (run_vm, run_native):
            with self.subTest(backend=backend.__name__):
                fixture.write_bytes(b"original bytes")
                self.assert_run(backend(fixture, "abort"), b"")
                self.assertEqual(fixture.read_bytes(), b"original bytes")
                self.assert_run(backend(fixture), b"")
                with fixture.open(encoding="utf-8", newline="") as input_file:
                    self.assertEqual(list(csv.reader(input_file, strict=True)),
                                     [['雪🙂,"\r\nx', ""], [""], ['"' * 1024]])
                self.assertTrue(fixture.read_bytes().endswith(b"\r\n"))
                self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_string_map_matches_dictionary_across_wrapped_collision_chains(self):
        def home(key):
            value = 212627
            for point in map(ord, key):
                value = (value * 65599 + (point & 2147483647)) % 2147483647
            return (value ^ (value // 256)) & 127

        colliding = []
        for index in range(20_000):
            key = f"雪🙂-{index}"
            if home(key) == 125:
                colliding.append(key)
            if len(colliding) == 30:
                break
        self.assertEqual(len(colliding), 30)
        keys = ["", "a\0🙂", "A", "a", "文" * 64, *colliding,
                *(f"key-{index}" for index in range(158))]
        actions = [(1, key, index) for index, key in enumerate(keys[:130])]
        actions += [(1, keys[0], -17), (3, colliding[0], 0), (3, colliding[19], 0)]
        actions += [(2, key, 0) for key in keys]
        rng = Random(201)
        for _ in range(450):
            actions.append((rng.randrange(1, 4), rng.choice(keys),
                            rng.randrange(-(1 << 63), 1 << 63)))
        actions += [(2, "x" * 65, 0), (1, "x" * 65, 33), (3, "x" * 65, 0)]
        model = {}
        expected = []
        inputs = [str(len(actions))]
        for operation, key, value in actions:
            result = 177
            if len(key) > 64:
                status = -1
            elif operation == 1:
                if key in model:
                    model[key] = value
                    status = 0
                elif len(model) == 128:
                    status = -1
                else:
                    model[key] = value
                    status = 1
            elif operation == 2:
                status = int(key in model)
                result = model.get(key, result)
            else:
                status = int(key in model)
                model.pop(key, None)
            inputs.append(" ".join(map(str, (operation, len(key), *map(ord,key), value))))
            expected.append(f"{status} {result} {len(model)}")

        source = self.directory / "string-map.y"
        source.write_text(
            '#include <string_map.y>\n#include <stdio.y>\n#include <process.y>\n'
            'StringIntMap map;map.init();int key[65];int result[1];'
            'int size;int i;int j;int n;int action;int value;int status;'
            'n=read_int();for(i=0;i<n;i++){'
            'action=read_int();size=read_int();'
            'for(j=0;j<size;j++){key[j]=read_int();}'
            'value=read_int();result[0]=177;'
            'if(action==1){status=map.put(key,size,value);}'
            'if(action==2){status=map.get(key,size,result);}'
            'if(action==3){status=map.remove(key,size);}'
            'outnum(status);out(32);outnum(result[0]);out(32);outnum(map.size());out(10);}'
            'int slot;slot=map.next_slot(-1);'
            'while(slot>=0){'
            'if(map.read_entry(slot,key,0,result)!=(-2)){exit_process(3);}'
            'size=map.read_entry(slot,key,65,result);'
            'if(size<0 || key[size]!=0){exit_process(4);}'
            'outnum(result[0]);'
            'for(j=0;j<size;j++){out(32);outnum(key[j]);}out(10);'
            'slot=map.next_slot(slot);}\n',
            encoding="utf-8",
        )
        stdin = ("\n".join(inputs)+"\n").encode()
        self.compile(source, "-O0")
        for result in (self.cli(source, "-o", self.directory / "string-map.ir", stdin=stdin),
                       self.run_native(stdin=stdin)):
            self.assertEqual((result.returncode, result.stderr), (0, b""), result.stderr)
            lines = result.stdout.decode().splitlines()
            self.assertEqual(lines[:len(actions)], expected)
            restored = {}
            for line in lines[len(actions):]:
                value, *points = map(int, line.split())
                key = "".join(map(chr, points))
                self.assertNotIn(key, restored)
                restored[key] = value
            self.assertEqual(restored, model)

    def test_csv_group_counts_example_replaces_only_complete_results(self):
        source = ROOT / "examples" / "csv_group_counts.y"
        import_file = self.directory / "导入🙂.csv"
        export_file = self.directory / "导出🙂.csv"
        rows = [["day", "group", "note"], ["Mon", "雪🙂", "first"],
                ["Tue", "", "empty"], ["Wed", "雪🙂", "repeated"],
                ["Thu", 'a,"b', "quoted field"], ["Fri", 'a,"b', "repeated"]]
        with import_file.open("w", encoding="utf-8-sig", newline="") as output:
            csv.writer(output).writerows(rows)
        self.compile(source)
        bad_input = self.directory / "缺列.csv"
        bad_input.write_bytes(b"day,group\r\nMon,value\r\nTue\r\n")

        def run_vm(path, column, *flags):
            return self.cli(source, f"--arg={path}", f"--arg={export_file}", f"--arg={column}",
                            *(f"--arg={flag}" for flag in flags),
                            "-o", self.directory / "csv-group.ir")

        def run_native(path, column, *flags):
            return subprocess.run([self.program, path, export_file, column, *flags],
                                  cwd=self.directory, capture_output=True, timeout=5)

        for backend in (run_vm, run_native):
            with self.subTest(backend=backend.__name__):
                export_file.write_bytes(b"previous CSV")
                self.assert_run(backend(import_file, "-1"), b"", 2)
                self.assert_run(backend(bad_input, "1"), b"", 3)
                self.assertEqual(export_file.read_bytes(), b"previous CSV")
                self.assert_run(backend(import_file, "1"), b"")
                with export_file.open(encoding="utf-8", newline="") as input_file:
                    reader = csv.reader(input_file, strict=True)
                    self.assertEqual(next(reader), ["key", "count"])
                    self.assertEqual(dict(reader), {"雪🙂": "2", "": "1", 'a,"b': "2"})
                without_bom = export_file.read_bytes()
                self.assert_run(backend(import_file, "1", "--bad"), b"", 2)
                self.assertEqual(export_file.read_bytes(), without_bom)
                self.assert_run(backend(import_file, "1", "--bom"), b"")
                self.assertEqual(export_file.read_bytes(), b"\xef\xbb\xbf" + without_bom)

    def test_iso_offsets_match_the_host_calendar_from_saved_ir(self):
        from tests.test_calendar_contracts import iso_offset_program

        code, expected = iso_offset_program()
        source = self.directory / "calendar with fixed offsets.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "fixed offsets.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_utc_text_conversions_match_the_host_calendar_after_linking(self):
        from tests.test_calendar_contracts import utc_text_program

        code, expected = utc_text_program()
        source = self.directory / "utc-text.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode())

    def test_embedded_time_zones_match_python_on_native_target(self):
        from zoneinfo import ZoneInfoNotFoundError

        from tests.test_calendar_contracts import timezone_comparison_program

        try:
            code, expected = timezone_comparison_program()
        except ZoneInfoNotFoundError as error:
            self.skipTest(f"requires Python IANA time zone data: {error}")
        source = self.directory / "local-time-zones.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode())

    def test_utc_time_matches_calendar_across_epoch_and_leap_centuries(self):
        from datetime import datetime, timedelta, timezone

        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        minimum, maximum = -62_135_596_800_000, 253_402_300_799_999
        values = [minimum, minimum + 1, -86_400_001, -86_400_000, -86_399_999,
                  -1001, -1000, -999, -1, 0, 1, 999, 1000, maximum - 1, maximum]
        for year in (4, 100, 400, 1582, 1600, 1700, 1800, 1900, 1969, 2000, 2100, 2400):
            dt = datetime(year, 3, 1, tzinfo=timezone.utc)
            millis = (dt - epoch).days * 86_400_000
            values.extend((millis - 1, millis, millis + 1))
        rng = Random(203)
        values.extend(rng.randrange(minimum, maximum + 1) for _ in range(238))
        source = self.directory / "utc-time.y"
        source.write_text(
            '#include <utc_time.y>\n#include <stdio.y>\n#include <process.y>\n'
            'UtcDateTime dt;UtcDateTime parsed;int output[25];int result[1];'
            'int i;int n;n=read_int();'
            'int value;for(i=0;i<n;i++){value=read_int();'
            'if(dt.from_millis(value)!=0 || dt.to_millis(result)!=0 || result[0]!=value){exit_process(2);}'
            'output[0]=77;if(dt.format(output,24)!=(-2) || output[0]!=77){exit_process(3);}'
            'if(dt.format(output,25)!=24 || output[24]!=0){exit_process(4);}'
            'print_str(output,24);out(10);'
            'if(parsed.parse(output,24)!=0 || parsed.to_millis(result)!=0 || result[0]!=value){exit_process(5);}}'
            'int invalid[25]="1900-02-29T20:00:00.1Z";'
            'if(parsed.parse(invalid,22)!=(-1) || parsed.from_millis(-62135596800001)!=(-1) ||'
            'parsed.from_millis(253402300800000)!=(-1) || parsed.to_millis(result)!=0 || result[0]!=value){exit_process(6);}'
            'int fractional[25]="1970-01-01T00:00:00.03Z";'
            'if(parsed.parse(fractional,23)!=0 || parsed.to_millis(result)!=0 || result[0]!=30){exit_process(7);}'
            'int integral[25]="1969-12-31T23:59:59Z";'
            'if(parsed.parse(integral,20)!=0 || parsed.to_millis(result)!=0 || result[0]!=(-1000)){exit_process(8);}'
            'integral[0]=-9223372036854775808;'
            'if(parsed.parse(integral,20)!=(-1) || parsed.to_millis(result)!=0 || result[0]!=(-1000)){exit_process(9);}\n',
            encoding="utf-8",
        )
        expected = "".join(
            (epoch + timedelta(milliseconds=value)).isoformat(timespec="milliseconds").replace("+00:00", "Z") + "\n"
            for value in values).encode()
        stdin = ("\n".join(map(str, [len(values), *values])) + "\n").encode()
        vm = self.cli(source, "-o", self.directory / "utc-time.ir", stdin=stdin)
        self.assertEqual(vm.returncode, 0, vm.stderr.decode("utf-8", errors="replace"))
        self.assert_run(vm, expected)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_atomic_compare_exchange_preserves_observed_value_and_handles_contention(self):
        source = self.directory / "atomic-exchange.y"
        source.write_text(
            '#include <thread.y>\n#include <process.y>\n'
            'AtomicInt number;Barrier gate;'
            'if(number.init(-5)!=0 || gate.init(7)!=0){exit_process(2);}'
            'int observed[1];observed[0]=77;'
            'outnum(number.compare_exchange(4,11,observed));out(32);outnum(observed[0]);out(32);'
            'outnum(number.compare_exchange(-5,0,observed));out(32);outnum(observed[0]);out(32);'
            'outnum(atomic_compare_exchange(number.id(),0,105,-1));out(32);'
            'number.load(observed);outnum(observed[0]);out(32);'
            'outnum(atomic_compare_exchange(gate.handle,0,100,observed));out(32);'
            'int add_many(int count){'
            'if(gate.wait()<0){return -1;}'
            'int i;int current[1];int prior;int status;'
            'if(number.load(current)!=0){return -2;}'
            'i=0;while(i<count){'
            'prior=current[0];status=number.compare_exchange(prior,prior+1,current);'
            'if(status<0){return -3;}'
            'if(status==1){current[0]=prior+1;i++;}}return i;}'
            'int handles[6];int i;'
            'for(i=0;i<6;i++){handles[i]=thread_start(&add_many,400);if(handles[i]<1){exit_process(4);}}'
            'if(gate.wait()<0){exit_process(5);}'
            'for(i=0;i<6;i++){if(thread_join(handles[i],observed)!=0 || observed[0]!=400){exit_process(6);}}'
            'if(number.load(observed)!=0 || observed[0]!=2400){exit_process(7);}'
            'outnum(observed[0]);out(32);number.close();gate.close();'
            'outnum(number.compare_exchange(2400,0,observed));out(32);outnum(observed[0]);\n',
            encoding="utf-8",
        )
        expected = b"0 -5 1 -5 -1 0 -1 2400 -1 2400"
        self.assert_run(self.cli(source, "-o", self.directory / "cas.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_countdown_latch_releases_all_waiters_and_rejects_overdecrement(self):
        source = self.directory / "countdown-latch.y"
        source.write_text(
            '#include <latch.y>\n#include <process.y>\n'
            'CountDownLatch latch;'
            'if(latch.init(-1)!=(-1) || latch.init(4)!=0 || latch.init(0)!=(-1)){exit_process(2);}'
            'if(latch.wait_for(20)!=0 || latch.wait_for(-1)!=(-1) || latch.close()!=(-1) ||'
            'latch.count_down(5)!=(-1) || latch.remaining()!=4){exit_process(3);}'
            'int wait_for_completion(int unused){return latch.wait_for(1500);}'
            'int complete_two(int unused){return latch.count_down(2);}'
            'int handles[5];int i;int value[1];'
            'for(i=0;i<3;i++){handles[i]=thread_start(&wait_for_completion,0);}'
            'for(i=3;i<5;i++){handles[i]=thread_start(&complete_two,0);}'
            'if(latch.wait()!=1){exit_process(4);}'
            'int leaders;leaders=0;'
            'for(i=0;i<5;i++){'
            'if(thread_join(handles[i],value)!=0){exit_process(5);}'
            'if(i<3 && value[0]!=1){exit_process(6);}'
            'if(i>=3){if(value[0]<0 || value[0]>1){exit_process(7);}leaders+=value[0];}}'
            'outnum(leaders);out(32);outnum(latch.remaining());out(32);'
            'outnum(latch.count_down(1));out(32);outnum(latch.wait_for(0));out(32);'
            'outnum(latch.close());out(32);outnum(latch.wait_for(0));out(32);'
            'outnum(latch.init(0));out(32);outnum(latch.wait());out(32);outnum(latch.close());\n',
            encoding="utf-8",
        )
        expected = b"1 0 -1 1 0 -1 0 1 0"
        self.assert_run(self.cli(source, "-o", self.directory / "latch.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_base64_matches_python_and_rejects_malformed_padding(self):
        rng = Random(215)
        sizes = [*range(16), 62, 63, 64, 65, 255, 256, 257, 1023, 1024]
        data = [bytes(rng.randrange(256) for _ in range(size)) for size in sizes]
        invalid = ("A", "=", "AA=A", "A===", "====", "AA A", "A_==", "/x==",
                   "//9=", "TQ==AAAA", "AéAA", "QQ==\nAAA")
        inputs = [str(len(data))]
        expected = []
        for payload in data:
            inputs.append(" ".join(map(str, [len(payload), *payload])))
            expected.append(base64.b64encode(payload).decode("ascii"))

        inputs.append(str(len(invalid)))
        for token in invalid:
            inputs.append(" ".join(map(str, [len(token), *map(ord, token)])))

        source = self.directory / "base64.y"
        source.write_text(
            '#include <base64.y>\n#include <stdio.y>\n#include <process.y>\n'
            'int bytes[1369];int original[1024];int i;int j;int size;int total;int length;'
            'total=read_int();for(i=0;i<total;i++){'
            'size=read_int();for(j=0;j<size;j++){original[j]=read_int();bytes[j]=original[j];}'
            'length=((size+2)/3)*4;'
            'if(base64_encode(bytes,size,bytes,length)!=BASE64_SHORT){exit_process(3);}'
            'if(base64_encode(bytes,size,bytes,1369)!=length || bytes[length]!=0){exit_process(4);}'
            'print_str(bytes,length);out(10);'
            'if(base64_decode(bytes,length,bytes,1024)!=size){exit_process(5);}'
            'for(j=0;j<size;j++){if(bytes[j]!=original[j]){exit_process(6);}}}'
            'total=read_int();for(i=0;i<total;i++){'
            'size=read_int();for(j=0;j<size;j++){bytes[j]=read_int();}'
            'original[0]=512;'
            'if(base64_decode(bytes,size,original,1024)!=BASE64_INVALID || original[0]!=512){exit_process(7);}}'
            'bytes[0]=1;bytes[1]=255;bytes[2]=3;'
            'if(base64_encode(bytes,3,slice(bytes,1,5),5)!=BASE64_INVALID || bytes[1]!=255){exit_process(8);}'
            'bytes[0]=81;bytes[1]=81;bytes[2]=61;bytes[3]=61;'
            'if(base64_decode(bytes,4,slice(bytes,1,1),1)!=BASE64_INVALID || bytes[1]!=81){exit_process(9);}'
            'if(base64_decode(bytes,4,original,0)!=BASE64_SHORT || original[0]!=512){exit_process(10);}'
            '\n',
            encoding="utf-8",
        )
        stdin = ("\n".join(inputs) + "\n").encode()
        output = ("\n".join(expected) + "\n").encode("ascii")
        self.assert_run(self.cli(source, "-o", self.directory / "base64.ir", stdin=stdin), output)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), output)

    def test_codec_slice_extents_and_adjacent_cells_match_vm(self):
        from tests.test_data_formats import codec_buffer_program

        source = self.directory / "codec spans.y"
        source.write_text(codec_buffer_program(), encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"codec bounds ok\n")

    def test_typed_encoders_match_python_from_saved_ir(self):
        from tests.test_data_formats import typed_encoding_program

        code, expected = typed_encoding_program(self.directory)
        source = self.directory / "typed encoding.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "encoding.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_url_form_quoting_matches_vm_and_python(self):
        from tests.test_data_formats import form_quoting_program

        code, expected = form_quoting_program()
        source = self.directory / "url-form.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.cli(source), expected.encode())
        self.assert_run(self.run_native(), expected.encode())

    def test_byte_pipe_keeps_variable_length_records_atomic_with_concurrent_senders(self):
        source = self.directory / "byte-pipe.y"
        source.write_text(
            '#include <byte_pipe.y>\n#include <process.y>\n#include <system.y>\n'
            'BytePipe pipe;Barrier gate;'
            'if(pipe.init()!=0 || gate.init(5)!=0 || pipe.init()!=(-1)){exit_process(2);}'
            'int output[255];int size[1];size[0]=77;output[0]=55;'
            'if(pipe.try_receive(output,255,size)!=BYTE_MESSAGE_WAIT || size[0]!=77){exit_process(3);}'
            'int empty[1];if(pipe.send(empty,0)!=1 || pipe.try_receive(output,0,size)!=1 || size[0]!=0){exit_process(4);}'
            'empty[0]=256;if(pipe.send(empty,1)!=(-1)){exit_process(5);}'
            'int sender(int identity){'
            'int data[255];int index;int size;int sequence;int sent;'
            'if(gate.wait()<0){return -1;}'
            'for(sequence=0;sequence<27;sequence++){'
            'size=3+((identity*61+sequence*19)%253);'
            'data[0]=identity;data[1]=sequence;'
            'for(index=2;index<size;index++){data[index]=(identity+sequence+index)%256;}'
            'sent=pipe.send(data,size);if(sent!=1){return -2;}}return 0;}'
            'int handles[4];int i;int j;int status;int seen[4];int tag;'
            'for(i=0;i<4;i++){seen[i]=0;}'
            'for(i=0;i<4;i++){handles[i]=thread_start(&sender,i);}'
            'if(gate.wait()<0){exit_process(6);}'
            'i=0;while(i<108){'
            'size[0]=77;output[0]=55;'
            'status=pipe.try_receive(output,2,size);'
            'if(size[0]!=77 || output[0]!=55){exit_process(7);}'
            'if(status==BYTE_MESSAGE_WAIT){sleep_millis(1);}'
            'else{'
            'if(status!=BYTE_MESSAGE_SHORT || pipe.try_receive(output,255,size)!=1){exit_process(8);}'
            'tag=output[0];if(tag<0 || tag>3 || output[1]!=seen[tag] ||'
            'size[0]!=3+((tag*61+seen[tag]*19)%253)){exit_process(9);}'
            'for(j=2;j<size[0];j++){if(output[j]!=(tag+seen[tag]+j)%256){exit_process(10);}}'
            'seen[tag]++;i++;}}'
            'for(i=0;i<4;i++){if(thread_join(handles[i],size)!=0 || size[0]!=0 || seen[i]!=27){exit_process(11);}}'
            'if(pipe.seal()!=0 || pipe.try_receive(output,255,size)!=0 || pipe.send(output,0)!=(-1) ||'
            'pipe.close()!=0 || gate.close()!=0){exit_process(12);}'
            'outnum(108);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "records.ir"), b"108")
        self.compile(source)
        self.assert_run(self.run_native(), b"108")

    def test_byte_pipe_timed_receive_preserves_partial_state_and_observes_seal(self):
        source = self.directory / "timed-records.y"
        source.write_text(
            '#include <byte_pipe.y>\n#include <process.y>\n#include <system.y>\n'
            'BytePipe pipe;IntChannel start;'
            'if(pipe.init()!=0 || start.init(1)!=0){exit_process(2);}'
            'int bytes[4];bytes[0]=90;int length[1];length[0]=91;'
            'int before;before=monotonic_millis();'
            'if(pipe.receive_for(bytes,4,length,-1)!=(-1) ||'
            'pipe.receive_for(bytes,4,length,30)!=BYTE_MESSAGE_WAIT ||'
            'monotonic_millis()-before<18 || bytes[0]!=90 || length[0]!=91){exit_process(3);}'
            'int send_then_close(int ignored){'
            'int item[4];item[0]=65;item[1]=0;item[2]=66;'
            'if(start.send(1)!=1 || sleep_millis(30)!=0 || pipe.send(item,3)!=1){return 5;}'
            'return pipe.seal();}'
            'Thread worker;worker.init();int status[1];'
            'if(worker.start(&send_then_close,0)!=0 || start.receive_for(status,1000)!=1){exit_process(4);}'
            'if(pipe.receive_for(bytes,2,length,1500)!=BYTE_MESSAGE_SHORT || bytes[0]!=90 || length[0]!=91){exit_process(5);}'
            'if(pipe.receive(bytes,4,length)!=1 || length[0]!=3 || bytes[0]!=65 || bytes[1]!=0 || bytes[2]!=66){exit_process(6);}'
            'if(pipe.receive(bytes,4,length)!=0 || worker.join(status)!=0 || status[0]!=0 || pipe.close()!=0){exit_process(7);}'
            'start.seal();start.close();outnum(length[0]);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "timed.ir"), b"3")
        self.compile(source)
        self.assert_run(self.run_native(), b"3")

    def test_byte_pipe_seal_wakes_full_queue_sender_without_publishing_partial_record(self):
        source = self.directory / "sealed-records.y"
        source.write_text(
            '#include <byte_pipe.y>\n#include <process.y>\n#include <system.y>\n'
            'BytePipe pipe;IntChannel stage;'
            'if(pipe.init()!=0 || stage.init(1)!=0){exit_process(2);}'
            'int payload[255];int n;for(n=0;n<255;n++){payload[n]=n;}'
            'if(pipe.send(payload,255)!=1){exit_process(3);}'
            'int blocked(int unused){int second[2];second[0]=77;'
            'if(stage.send(1)!=1){return 4;}return pipe.send(second,1);}'
            'Thread task;task.init();int completion[1];'
            'if(task.start(&blocked,0)!=0 || stage.receive_for(completion,1000)!=1){exit_process(4);}'
            'if(task.try_join(completion)!=1 || pipe.seal()!=0 ||'
            'task.join(completion)!=0 || completion[0]!=(-1)){exit_process(5);}'
            'int size[1];int output[255];'
            'if(pipe.try_receive(output,255,size)!=1 || size[0]!=255){exit_process(6);}'
            'for(n=0;n<255;n++){if(output[n]!=n){exit_process(7);}}'
            'if(pipe.try_receive(output,255,size)!=0 || pipe.close()!=0 ||'
            'stage.seal()!=0 || stage.close()!=0){exit_process(8);}'
            'outnum(size[0]);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "sealed.ir"), b"255")
        self.compile(source)
        self.assert_run(self.run_native(), b"255")

    def test_csv_worker_pipeline_round_trips_binary_and_preserves_destination_on_failure(self):
        source = ROOT / "examples" / "csv_worker_pipeline.y"
        fixture = self.directory / "原始 🙂.bin"
        output = self.directory / "编码 🙂.csv"
        rng = Random(217)
        payload = bytes(rng.randrange(256) for _ in range(8193))
        self.compile(source)

        def run_vm(path):
            return self.cli(source, f"--arg={path}", f"--arg={output}",
                            "-o", self.directory / "csv-worker.ir")

        def run_native(path):
            return subprocess.run([self.program, path, output], cwd=self.directory,
                                  capture_output=True, timeout=5)

        for backend in (run_vm, run_native):
            with self.subTest(backend=backend.__name__):
                output.write_bytes(b"previous")
                self.assert_run(backend(self.directory / "missing.bin"), b"", 4)
                self.assertEqual(output.read_bytes(), b"previous")
                self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])
                for value in (b"", payload):
                    fixture.write_bytes(value)
                    self.assert_run(backend(fixture), b"")
                    with output.open(encoding="utf-8", newline="") as stream:
                        rows = csv.reader(stream, strict=True)
                        self.assertEqual(next(rows), ["base64"])
                        restored = b"".join(base64.b64decode(row[0], validate=True) for row in rows)
                    self.assertEqual(restored, value)
                    self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_url_component_codec_round_trips_unicode_and_validates_escapes(self):
        rng = Random(219)
        alphabet = "Ab+-/?% &雪🙂工\x00~:#[]"
        values = ["", "+", "a + b", "/path/file?param=中#节", "\x00", "🙂" * 1024,
                  *("".join(rng.choices(alphabet, k=rng.randrange(0, 19))) for _ in range(73))]
        invalid = ("%", "%7", "%0G", "%ED%A0%80", "%C0%AF", "%F4%90%80%80", "中", "%ff")
        inputs = [str(len(values))]
        expected = []
        for value in values:
            encoded = quote(value, safe="")
            self.assertEqual(unquote(encoded, errors="strict"), value)
            inputs.append(" ".join(map(str, [len(value), *map(ord, value)])))
            expected.append(encoded)
        inputs.append(str(len(invalid)))
        for malformed in invalid:
            inputs.append(" ".join(map(str, [len(malformed), *map(ord, malformed)])))

        source = self.directory / "url-components.y"
        source.write_text(
            '#include <url_codec.y>\n#include <stdio.y>\n#include <process.y>\n'
            'UrlComponentCodec codec;int points[4097];int check[1024];int text[12289];'
            'int i;int j;int max;int n;int length;'
            'max=read_int();for(i=0;i<max;i++){'
            'n=read_int();for(j=0;j<n;j++){points[j]=read_int();check[j]=points[j];}'
            'text[0]=300;'
            'if(codec.encode(points,n,text,0)!=URL_CODEC_SHORT || text[0]!=300){exit_process(2);}'
            'length=codec.encode(points,n,text,12289);'
            'if(length<0 || text[length]!=0){exit_process(3);}'
            'print_str(text,length);out(10);'
            'if(codec.decode(text,length,text,n)!=URL_CODEC_SHORT){exit_process(4);}'
            'if(codec.decode(text,length,text,4097)!=n || text[n]!=0){exit_process(5);}'
            'for(j=0;j<n;j++){if(text[j]!=check[j]){exit_process(6);}}}'
            'max=read_int();for(i=0;i<max;i++){'
            'n=read_int();for(j=0;j<n;j++){text[j]=read_int();}'
            'points[0]=79;if(codec.decode(text,n,points,4097)!=URL_CODEC_INVALID || points[0]!=79){exit_process(7);}}'
            'int alternate[12]="+%e9%9b%aa";'
            'if(codec.decode(alternate,10,points,4097)!=2 || points[0]!=43 || points[1]!=38634){exit_process(8);}\n',
            encoding="utf-8",
        )
        stdin = ("\n".join(inputs) + "\n").encode()
        output = ("\n".join(expected) + "\n").encode("ascii")
        self.assert_run(self.cli(source, "-o", self.directory / "url.ir", stdin=stdin), output)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), output)

    def test_host_path_object_preserves_state_after_invalid_components_and_reports_basename(self):
        root = self.directory / "路径 🙂"
        root.mkdir()
        (root / "文件.雪").touch()
        source = self.directory / "host-path.y"
        source.write_text(
            '#include <path_object.y>\n#include <stdio.y>\n#include <process.y>\n'
            'HostPath path;HostPath other;path.init();other.init();'
            'int text[1024];int size;size=read_arg(0,text,1024);'
            'if(path.assign(text,size)!=size || path.kind()!=PATH_DIRECTORY || other.length()!=0){exit_process(2);}'
            'int name[16]="文件.雪";int extra[4]="..";'
            'if(path.append(extra,2)!=PATH_INVALID_COMPONENT || path.length()!=size){exit_process(3);}'
            'if(path.append(name,4)<0 || path.kind()!=PATH_FILE){exit_process(4);}'
            'int value; text[0]=77;'
            'if(path.basename(text,4)!=PATH_SHORT_BUFFER || text[0]!=77){exit_process(5);}'
            'value=path.basename(text,1024);print_str(text,value);out(10);'
            'value=path.copy_to(text,1024);if(text[value]!=0){exit_process(6);}'
            'text[value]=47;text[value+1]=47;'
            'if(other.assign(text,value+2)!=value+2){exit_process(7);}'
            'value=other.basename(text,1024);print_str(text,value);out(10);'
            'int drive[16]="C:leaf";other.assign(drive,6);'
            'value=other.basename(text,1024);print_str(text,value);out(10);'
            'int sep[4]="///";other.assign(sep,3);'
            'if(other.basename(text,1024)!=0 || text[0]!=0){exit_process(8);}'
            'text[0]=55296;'
            'if(other.assign(text,1)!=PATH_INVALID_COMPONENT || other.length()!=3){exit_process(9);}\n',
            encoding="utf-8",
        )
        final = "leaf" if self.target == WINDOWS else "C:leaf"
        expected = f"文件.雪\n文件.雪\n{final}\n".encode()
        self.assert_run(self.cli(source, f"--arg={root}", "-o", self.directory / "path.ir"),
                        expected)
        self.compile(source)
        result = subprocess.run([self.program, root], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, expected)

    def test_binary_records_validate_crc_and_preserve_cursor_on_failure(self):
        source = self.directory / "records.y"
        payloads = [bytes((255, 0, 65)), b"", "雪🙂".encode()]
        wire = b"".join(len(payload).to_bytes(2, "big") + payload +
                        crc32(payload).to_bytes(4, "big") for payload in payloads)
        source.write_text(
            '#include <record_buffer.y>\n#include <process.y>\n'
            'BinaryRecord record;BinaryRecord copied;record.init();copied.init();'
            'int input[1018];int output[1018];int serialized[1024];int length[1];'
            'input[0]=255;input[1]=0;input[2]=65;'
            'if(record.append(input,3)!=3 || record.append(input,0)!=0){exit_process(2);}'
            'int value[5]="雪🙂";int n;n=utf8_encode(value,2,input,1018);'
            'if(n!=7 || record.append(input,n)!=7){exit_process(3);}'
            'int i;int size;size=record.copy_to(serialized,1024);'
            'for(i=0;i<size;i++){outnum(serialized[i]);out(32);}out(10);'
            'if(copied.assign(serialized,size)!=size){exit_process(4);}'
            'length[0]=77;output[0]=17;'
            'if(copied.next(output,2,length)!=BINARY_RECORD_SHORT || length[0]!=77 || output[0]!=17){exit_process(5);}'
            'if(copied.next(output,1018,length)!=1 || length[0]!=3 || output[0]!=255 || output[1]!=0 || output[2]!=65){exit_process(6);}'
            'if(copied.next(output,0,length)!=1 || length[0]!=0 || copied.next(output,1018,length)!=1 ||'
            'length[0]!=7 || copied.next(output,1018,length)!=0){exit_process(7);}'
            'if(copied.rewind()!=0 || copied.next(output,1018,length)!=1 || length[0]!=3){exit_process(8);}'
            'serialized[size-1]=serialized[size-1]^1;'
            'if(copied.assign(serialized,size)!=size || copied.next(output,1018,length)!=1 ||'
            'copied.next(output,1018,length)!=1){exit_process(9);}'
            'length[0]=77;output[0]=17;'
            'if(copied.next(output,1018,length)!=BINARY_RECORD_BAD ||'
            'copied.next(output,1018,length)!=BINARY_RECORD_BAD || length[0]!=77 || output[0]!=17){exit_process(10);}'
            'record.init();for(i=0;i<1018;i++){input[i]=i%256;}'
            'if(record.append(input,1018)!=1018 || record.size()!=1024 ||'
            'record.append(input,0)!=BINARY_RECORD_SHORT || record.size()!=1024){exit_process(11);}\n',
            encoding="utf-8",
        )
        expected = ("".join(f"{byte} " for byte in wire) + "\n").encode()
        result = self.cli(source, "-o", self.directory / "binary-records.ir")
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assert_run(result, expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_binary_record_reads_into_an_overlapping_payload_view(self):
        source = self.directory / "record-overlap.y"
        source.write_text(
            '#include <record_buffer.y>\n#include <process.y>\n'
            'BinaryRecord record;record.init();int input[4];int result[1];result[0]=99;'
            'input[0]=65;input[1]=0;input[2]=255;input[3]=90;'
            'if(record.append(input,4)!=4){exit_process(1);}'
            'if(record.next(input,4,input)!=BINARY_RECORD_BAD || input[0]!=65 ||'
            'record.data.position!=0){exit_process(2);}'
            'if(record.next(&record.data.storage[3],4,result)!=1 || result[0]!=4 ||'
            'record.next(input,4,result)!=0){exit_process(3);}'
            'int i;for(i=3;i<7;i++){outnum(record.data.storage[i]);out(32);}\n',
            encoding="utf-8",
        )
        expected = b"65 0 255 90 "
        self.assert_run(self.cli(source, "-o", self.directory / "record-overlap.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_buffered_atomic_sync_leaves_original_target_until_commit(self):
        source = self.directory / "atomic-sync.y"
        fixture = self.directory / "target.bin"
        source.write_text(
            '#include <byte_file.y>\n#include <process.y>\n'
            'BufferedAtomicWriter writer;writer.init();File original;original.init();'
            'int path[16]="target.bin";int data[2];'
            'if(writer.sync()!=(-1) || writer.begin(path,10)!=0){exit_process(1);}'
            'if(writer.write_byte(65)!=1 || writer.write_byte(0)!=1 || writer.sync()!=0){exit_process(2);}'
            'if(original.open(path,10,FILE_READ)!=0 || original.read(data,1)!=1 || data[0]!=79 ||'
            'original.close()!=0){exit_process(3);}'
            'if(writer.write_byte(255)!=1 || writer.write_byte(66)!=1 || writer.sync()!=0 ||'
            'writer.commit()!=0 || writer.sync()!=(-1)){exit_process(4);}'
            'outnum(4);\n',
            encoding="utf-8",
        )
        fixture.write_bytes(b"Original")
        self.assert_run(self.cli(source, "-o", self.directory / "atomic-sync.ir"), b"4")
        self.assertEqual(fixture.read_bytes(), b"A\0\xffB")
        fixture.write_bytes(b"Original")
        self.compile(source)
        self.assert_run(self.run_native(), b"4")
        self.assertEqual(fixture.read_bytes(), b"A\0\xffB")

    def test_buffered_atomic_writer_flushes_bulk_and_preserves_existing_path_on_abort(self):
        fixture = self.directory / "缓冲 🙂.bin"
        source = self.directory / "write-buffered.y"
        source.write_text(
            '#include <byte_file.y>\n#include <system.y>\n#include <process.y>\n'
            'BufferedAtomicWriter file;file.init();int path[1024];int length;length=read_arg(0,path,1024);'
            'if(file.write_byte(1)!=(-1) || file.begin(path,length)!=0 || file.begin(path,length)!=(-1)){exit_process(2);}'
            'int i;for(i=0;i<2051;i++){if(file.write_byte(i%256)!=1){exit_process(3);}}'
            'if(args_count()==2){exit_process(file.abort());}'
            'int data[2050];for(i=0;i<2050;i++){data[i]=(i+77)%256;}'
            'data[2049]=300;'
            'if(file.write(data,2050)!=(-1) || file.write_byte(300)!=(-1)){exit_process(4);}'
            'data[2049]=(2049+77)%256;'
            'if(file.write(data,2050)!=2050 || file.write(data,600)!=600 ||'
            'file.write(&data[600],500)!=500 || file.write(data,2)!=2 || file.flush()!=0 ||'
            'file.write_byte(0)!=1 || file.commit()!=0 || file.commit()!=(-1)){exit_process(5);}\n',
            encoding="utf-8",
        )
        bulk = bytes((i + 77) % 256 for i in range(2050))
        expected = bytes(i % 256 for i in range(2051)) + bulk + bulk[:1100] + b"MN\0"
        self.compile(source)

        def run_vm(*arguments):
            return self.cli(source, *(f"--arg={arg}" for arg in arguments),
                            "-o", self.directory / "write-buffered.ir")

        def run_native(*arguments):
            return subprocess.run([self.program, *arguments], cwd=self.directory,
                                  capture_output=True, timeout=5)

        for backend in (run_vm, run_native):
            with self.subTest(backend=backend.__name__):
                fixture.write_bytes(b"previous")
                self.assert_run(backend(fixture, "abort"), b"")
                self.assertEqual(fixture.read_bytes(), b"previous")
                self.assert_run(backend(fixture), b"")
                self.assertEqual(fixture.read_bytes(), expected)
                self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_argument_reader_handles_unicode_empty_values_and_separator(self):
        source = self.directory / "arguments.y"
        source.write_text(
            '#include <arguments.y>\n#include <stdio.y>\n#include <process.y>\n'
            'ArgumentReader parser;parser.init();int output[1050];int status;int n;'
            'status=parser.next();'
            'while(status!=ARG_END){'
            'outnum(status);out(58);'
            'if(status>0){'
            'output[0]=99;'
            'if(parser.name(output,0)!=ARG_SHORT_BUFFER || output[0]!=99){exit_process(2);}'
            'n=parser.name(output,1050);print_str(output,n);'
            'if(status==ARG_LONG_OPTION || status==ARG_SHORT_OPTION){'
            'out(58);outnum(parser.has_value());out(58);'
            'output[0]=88;'
            'n=parser.take_value(output,0);'
            'if(n!=ARG_SHORT_BUFFER && n!=ARG_READ_ERROR){exit_process(3);}'
            'if(output[0]!=88){exit_process(4);}'
            'n=parser.take_value(output,1050);'
            'if(n<0){outnum(n);}else{outnum(n);out(58);print_str(output,n);}}}'
            'out(10);status=parser.next();}'
            'if(parser.name(output,1050)!=ARG_READ_ERROR){exit_process(5);}\n',
            encoding="utf-8",
        )
        arguments = ["雪🙂", "--name=文件", "--empty=", "-n", "-12", "--spaced", "a b",
                     "-" ,"x" * 1024, "--", "--literal", "", "-3"]
        expected = "1:雪🙂\n2:name:1:2:文件\n2:empty:1:0:\n3:n:0:3:-12\n2:spaced:0:3:a b\n1:-\n-2:\n1:--literal\n1:\n1:-3\n".encode()
        self.assert_run(self.cli(source, *(f"--arg={arg}" for arg in arguments),
                                 "-o", self.directory / "arguments.ir"), expected)
        self.compile(source)
        result = subprocess.run([self.program, *arguments], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, expected)
        self.assert_run(self.cli(source, "--arg=--last"), b"2:last:0:-1\n")
        native = subprocess.run([self.program, "--last"], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(native, b"2:last:0:-1\n")

    def test_argument_reader_checks_copy_ranges_and_moves_overlapping_slices(self):
        source = self.directory / "argument-slice.y"
        source.write_text(
            '#include <arguments.y>\n#include <process.y>\n'
            'ArgumentReader parser;parser.init();int output[8];output[0]=77;'
            'if(parser.next()!=ARG_POSITIONAL){exit_process(1);}'
            'if(parser.copy_part(2,1,output,8)!=ARG_READ_ERROR ||'
            'parser.copy_part(-1,1,output,8)!=ARG_READ_ERROR ||'
            'parser.copy_part(0,7,output,8)!=ARG_READ_ERROR || output[0]!=77){exit_process(2);}'
            'if(parser.copy_part(0,4,&parser.text[1],5)!=4){exit_process(3);}'
            'int i;for(i=0;i<5;i++){out(parser.text[i]);}'
            'if(parser.text[5]!=0){exit_process(4);}\n',
            encoding="utf-8",
        )
        argument = "甲🙂Abcd"
        expected = "甲甲🙂Ab".encode()
        self.assert_run(self.cli(source, f"--arg={argument}", "-o", self.directory / "arg-slice.ir"), expected)
        self.compile(source)
        played = subprocess.run([self.program, argument], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(played, expected)

    def test_monotonic_stopwatch_pause_resume_and_deadline_accept_zero_budget(self):
        source = self.directory / "stopwatch.y"
        source.write_text(
            '#include <stopwatch.y>\n#include <process.y>\n'
            'Stopwatch watch;watch.init();Deadline limit;limit.init();'
            'if(watch.elapsed()!=0 || watch.pause()!=(-1) || limit.remaining()!=(-1) ||'
            'limit.expired()!=(-1) || limit.start(-1)!=(-1)){exit_process(2);}'
            'if(limit.start(0)!=0 || limit.expired()!=1 || limit.remaining()!=0){exit_process(3);}'
            'if(watch.resume()!=0 || watch.resume()!=(-1) || sleep_millis(30)!=0){exit_process(4);}'
            'int start;start=watch.pause();'
            'if(start<20 || watch.elapsed()!=start || sleep_millis(20)!=0 || watch.elapsed()!=start){exit_process(5);}'
            'if(watch.resume()!=0 || sleep_millis(30)!=0 || watch.pause()<start+20){exit_process(6);}'
            'if(watch.restart()!=0 || watch.pause()<0 || limit.start(30)!=0){exit_process(7);}'
            'int remaining;remaining=limit.remaining();'
            'if(remaining<0 || remaining>30 || sleep_millis(50)!=0 || limit.remaining()!=0 || limit.expired()!=1){exit_process(8);}'
            'if(limit.start(9223372036854775807)!=(-1) || limit.expired()!=1){exit_process(9);}'
            'for(int i=0;i<12;i++){int before=monotonic_millis();'
            'if(sleep_millis(2)!=0 || monotonic_millis()-before<2){exit_process(10);}}'
            'outnum(1);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "stopwatch.ir"), b"1")
        self.compile(source)
        self.assert_run(self.run_native(), b"1")

    def test_text_line_reader_preserves_tokens_on_failed_conversion_and_recovers_after_truncation(self):
        source = self.directory / "text-line.y"
        source.write_text(
            '#include <text_line.y>\n#include <process.y>\n'
            'TextLineReader reader;int value[1];int word[1024];int size[1];'
            'if(reader.init(STREAM_STDOUT)!=0 || reader.next_word(word,1024,size)!=TEXT_LINE_INVALID ||'
            'reader.read()!=TEXT_LINE_READY){exit_process(2);}'
            'word[0]=88;size[0]=77;'
            'if(reader.next_word(word,2,size)!=TEXT_LINE_SHORT || word[0]!=88 || size[0]!=77 ||'
            'reader.next_word(word,1024,size)!=TEXT_LINE_READY){exit_process(3);}'
            'print_str(word,size[0]);out(10);'
            'if(reader.next_fixed(2,value)!=1 || value[0]!=(-125)){exit_process(4);}'
            'if(reader.next_fixed(2,value)!=TEXT_LINE_INVALID || value[0]!=(-125) ||'
            'reader.next_word(word,1024,size)!=1){exit_process(5);}'
            'print_str(word,size[0]);out(10);'
            'if(reader.next_fixed(0,value)!=1 || value[0]!=4 || reader.next_word(word,1024,size)!=0){exit_process(6);}'
            'if(reader.read()!=TEXT_LINE_TRUNCATED || reader.next_fixed(0,value)!=TEXT_LINE_INVALID){exit_process(7);}'
            'if(reader.read()!=TEXT_LINE_READY || reader.next_word(word,1024,size)!=0){exit_process(8);}'
            'if(reader.read()!=TEXT_LINE_READY || reader.next_fixed(0,value)!=1 || value[0]!=50){exit_process(9);}'
            'if(reader.read()!=TEXT_LINE_END){exit_process(10);}'
            'outnum(value[0]);\n',
            encoding="utf-8",
        )
        stdin = ("雪🙂\t-1.25 nope 4 \r\n" + "字"*1024 + "\r\n\n50").encode()
        expected = "雪🙂\nnope\n50".encode()
        self.assert_run(self.cli(source, "-o", self.directory / "text-line.ir", stdin=stdin), expected)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_terminal_totals_example_formats_decimal_and_reports_line_failures(self):
        source = ROOT / "examples" / "terminal_totals.y"
        self.compile(source)
        fixtures = (
            ((), b"  1.23\t-2.00\r\n\r\n3\n", 0, b"2.23 3\n", b""),
            (("--scale", "3"), b"1.2 -.003  7e-3\n", 0, b"1.204 3\n", b""),
            (("--scale=0",), b"-9223372036854775808\n", 0, b"-9223372036854775808 1\n", b""),
            (("--scale=0",), b"9223372036854775807 1\n", 4, b"", b""),
            ((), b"1.2\r\nbanana\r\n", 3, b"", b"Invalid decimal on line 2\n"),
            ((), b"1\n" + b"0" * 1024 + b"\n", 3, b"", b"Line exceeds capacity: 2\n"),
            (("--scale=19",), b"5\n", 2, b"", b""),
            (("--unknown",), b"5\n", 2, b"", b""),
        )
        for flags, stdin, status, stdout, stderr in fixtures:
            with self.subTest(flags=flags, status=status):
                vm = self.cli(source, *(f"--arg={flag}" for flag in flags),
                              "-o", self.directory / "totals.ir", stdin=stdin)
                native = subprocess.run([self.program, *flags], cwd=self.directory,
                                        input=stdin, capture_output=True, timeout=5)
                for result in (vm, native):
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (status, stdout, stderr))

    def test_text_columns_reserves_whole_fields_and_formats_signed_int64(self):
        source = self.directory / "columns.y"
        source.write_text(
            '#include <cli_table.y>\n#include <stdio.y>\n#include <process.y>\n'
            'TextColumns row;int name[8]="雪🙂";int output[1024];'
            'if(row.init(2)!=0 || row.append(name,2,4,0)!=0 || row.append_int(-12,4)!=0){exit_process(2);}'
            'if(row.append_int(-9223372036854775808,1)!=0 || row.init(-1)!=(-1)){exit_process(3);}'
            'int size;size=row.copy_to(output,1024);print_str(output,size);out(10);'
            'output[0]=68;'
            'if(row.copy_to(output,size)!=(-2) || output[0]!=68){exit_process(4);}'
            'if(row.init(1)!=0){exit_process(5);}'
            'int bad[4];bad[0]=10;'
            'if(row.append(bad,1,4,0)!=(-1) || row.append_int(0,1022)!=0 ||'
            'row.append_int(1,1)!=(-2) || row.copy_to(output,1024)!=1022 || output[1021]!=48){exit_process(6);}\n',
            encoding="utf-8",
        )
        expected = ("雪🙂" + " "*5 + "-12  -9223372036854775808\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "columns.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_hex_codec_round_trips_all_bytes_and_preserves_invalid_destinations(self):
        source = self.directory / "hex.y"
        source.write_text(
            '#include <hex.y>\n#include <stdio.y>\n#include <process.y>\n'
            'int buffer[514];int i;'
            'for(i=0;i<256;i++){buffer[i]=i;}'
            'if(hex_encode(buffer,256,buffer,512)!=HEX_SHORT || buffer[255]!=255 ||'
            'hex_encode(buffer,256,buffer,514)!=512 || buffer[512]!=0){exit_process(2);}'
            'print_str(buffer,512);out(10);'
            'if(hex_decode(buffer,512,buffer,256)!=256){exit_process(3);}'
            'for(i=0;i<256;i++){if(buffer[i]!=i){exit_process(4);}}'
            'int mixed[8]="fFa00b";'
            'if(hex_decode(mixed,6,buffer,2)!=HEX_SHORT || buffer[0]!=0 ||'
            'hex_decode(mixed,6,buffer,3)!=3 || buffer[0]!=255 || buffer[1]!=160 || buffer[2]!=11){exit_process(5);}'
            'int invalid[8]="S0fzz";'
            'if(hex_decode(invalid,5,buffer,256)!=HEX_BAD || hex_decode(invalid,4,buffer,256)!=HEX_BAD ||'
            'buffer[0]!=255){exit_process(6);}'
            'if(hex_encode(buffer,3,slice(buffer,1,7),7)!=HEX_BAD || buffer[1]!=160){exit_process(7);}'
            'if(hex_encode(buffer,0,buffer,1)!=0 || buffer[0]!=0){exit_process(8);}\n',
            encoding="utf-8",
        )
        expected = bytes(range(256)).hex().encode() + b"\n"
        self.assert_run(self.cli(source, "-o", self.directory / "hex.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    @unittest.skipUnless(sys.platform == "win32", "requires Windows file sharing modes")
    def test_file_replace_recovers_after_a_transient_sharing_lock(self):
        from ctypes import WinDLL, wintypes

        kernel = WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        source = self.directory / "replace locked.y"
        source.write_text(
            '#include <file.y>\n#include <system.y>\n#include <stdio.y>\n'
            'int staged[1024];int output[1024];'
            'int from_size;from_size=read_arg(0,staged,1024);'
            'int to_size;to_size=read_arg(1,output,1024);'
            'out(65);flush_stdout();outnum(file_replace_path(staged,from_size,output,to_size));',
            encoding="utf-8",
        )
        ir = self.directory / "replace locked.ir"
        compiled = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        self.compile(source)
        staged = self.directory / "待发布.tmp"
        target = self.directory / "已存在.txt"
        commands = {
            "vm": [sys.executable, "-X", "utf8", str(ROOT / "main.py"), "--from-ir", str(ir),
                   f"--arg={staged}", f"--arg={target}"],
            "native": [str(self.program), str(staged), str(target)],
        }
        for name, command in commands.items():
            with self.subTest(backend=name):
                staged.write_bytes(b"new")
                target.write_bytes(b"old")
                # Other readers are allowed, but replacement waits for the handle to close.
                handle = create(str(target), 0x80000000, 3, None, 3, 0, None)
                self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
                log = self.directory / "output.txt"
                try:
                    with log.open("wb") as output, subprocess.Popen(
                        command, cwd=self.directory, stdout=output, stderr=subprocess.PIPE,
                    ) as process:
                        try:
                            for _ in range(300):
                                if log.read_bytes().startswith(b"A") or process.poll() is not None:
                                    break
                                time.sleep(0.01)
                            self.assertTrue(log.read_bytes().startswith(b"A"))
                            time.sleep(0.04)
                            self.assertEqual(target.read_bytes(), b"old")
                            self.assertTrue(close(handle))
                            handle = None
                            _, errors = process.communicate(timeout=5)
                            self.assertEqual((process.returncode, log.read_bytes(), errors), (0, b"A0", b""))
                        finally:
                            if process.poll() is None:
                                process.kill()
                    self.assertEqual(target.read_bytes(), b"new")
                    self.assertFalse(staged.exists())
                finally:
                    if handle is not None:
                        close(handle)

    def test_file_copy_atomically_replaces_unicode_path_and_respects_cancellation(self):
        fixture = self.directory / "原件🙂.bin"
        output = self.directory / "副本🙂.bin"
        source = self.directory / "file-copy.y"
        source.write_text(
            '#include <file_copy.y>\n#include <system.y>\n#include <process.y>\n'
            'int from[1024];int to[1024];int one;int two;int token;token=0;'
            'one=read_arg(0,from,1024);two=read_arg(1,to,1024);'
            'AtomicInt cancelled;'
            'if(args_count()==3){if(cancelled.init(1)!=0){exit_process(3);}token=cancelled.id();}'
            'FileCopy copier;outnum(copier.run(from,one,to,two,token));'
            'if(token!=0){cancelled.close();}\n',
            encoding="utf-8",
        )
        self.compile(source)

        def run_vm(*args):
            return self.cli(source, *(f"--arg={arg}" for arg in args),
                            "-o", self.directory / "copy.ir")

        def run_native(*args):
            return subprocess.run([self.program, *args], cwd=self.directory,
                                  capture_output=True, timeout=5)

        payload = Random(235).randbytes(12_345)
        for backend in (run_vm, run_native):
            with self.subTest(backend=backend.__name__):
                fixture.write_bytes(payload)
                output.write_bytes(b"previous")
                self.assert_run(backend(fixture, output, "cancel"), b"-2")
                self.assert_run(backend(self.directory / "missing", output), b"-1")
                self.assertEqual(output.read_bytes(), b"previous")
                self.assert_run(backend(fixture, output), b"12345")
                self.assertEqual(output.read_bytes(), payload)
                self.assert_run(backend(fixture, fixture), b"12345")
                self.assertEqual(fixture.read_bytes(), payload)
                fixture.write_bytes(b"")
                self.assert_run(backend(fixture, output), b"0")
                self.assertEqual(output.read_bytes(), b"")
                self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_csv_bom_opt_in_round_trips_spreadsheet_exports_without_changing_plain_open(self):
        source = self.directory / "bom-y.y"
        fixture = self.directory / "统计🙂.csv"
        plain = self.directory / "partial-prefix.csv"
        source.write_text(
            '#include <csv_writer.y>\n#include <system.y>\n#include <process.y>\n'
            'CsvWriter writer;writer.init();CsvReader reader;reader.init();'
            'int path[1024];int length;length=read_arg(0,path,1024);'
            'int text[1025];int size[1];int field[8]="雪🙂";'
            'if(writer.begin_with_bom(path,length)!=0 || writer.write_field(field,2)!=0 || writer.commit()!=0){exit_process(2);}'
            'if(reader.open(path,length)!=0 || reader.next(text,1025,size)!=CSV_FIELD || size[0]!=3 ||'
            'text[0]!=65279 || reader.close()!=0){exit_process(3);}'
            'if(reader.open_with_bom(path,length)!=0 || reader.next(text,1025,size)!=CSV_FIELD ||'
            'size[0]!=2 || text[0]!=38634 || text[1]!=128578 || reader.next(text,1025,size)!=CSV_EOF ||'
            'reader.close()!=0){exit_process(4);}'
            'length=read_arg(1,path,1024);'
            'if(reader.open_with_bom(path,length)!=0 || reader.next(text,1025,size)!=CSV_FIELD ||'
            'size[0]!=2 || text[0]!=65279 || text[1]!=65 || reader.close()!=0){exit_process(5);}'
            'length=read_arg(2,path,1024);'
            'if(reader.open_with_bom(path,length)!=0 || reader.next(text,1025,size)!=CSV_FIELD ||'
            'size[0]!=1 || text[0]!=65534 || reader.close()!=0){exit_process(6);}'
            'outnum(1);\n',
            encoding="utf-8",
        )
        double_bom = self.directory / "double-bom.csv"
        double_bom.write_bytes("\ufeff\ufeffA\n".encode())
        plain.write_bytes("\ufffe,value\n".encode())
        argv = (fixture, double_bom, plain)
        self.assert_run(self.cli(source, *(f"--arg={arg}" for arg in argv),
                                 "-o", self.directory / "csv-bom.ir"), b"1")
        self.assertEqual(fixture.read_bytes(), b"\xef\xbb\xbf" + "雪🙂\r\n".encode())
        self.compile(source)
        result = subprocess.run([self.program, *argv], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, b"1")
        with fixture.open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(list(csv.reader(stream, strict=True)), [["雪🙂"]])

    def test_stable_priority_queue_matches_heapq_with_fifo_ties_and_capacity(self):
        rng = Random(238)
        actions = [(1, 7, index) for index in range(260)]
        actions.extend((3, 0, 0) for _ in range(261))
        actions.extend((rng.randrange(1, 4), rng.choice([-9, -1, 0, 1, 9, -(1 << 63), (1 << 63) - 1]),
                        rng.randrange(-50_000, 50_001)) for _ in range(720))
        heap = []
        expected = []
        for ticket, (operation, priority, payload) in enumerate(actions):
            if operation == 1:
                status = int(len(heap) < 256)
                if status:
                    heappush(heap, (priority, ticket, payload))
                result = (87, 88)
            elif heap:
                rank, _, value = heappop(heap) if operation == 3 else heap[0]
                status, result = 1, (rank, value)
            else:
                status, result = 0, (87, 88)
            expected.append(f"{status} {result[0]} {result[1]} {len(heap)}")
        source = self.directory / "stable-priority.y"
        source.write_text(
            '#include <int_heap.y>\n#include <stdio.y>\n'
            'StablePriorityQueue queue;queue.init();'
            'int i;int n;n=read_int();int data[2];int priority;int payload;int action;int status;'
            'for(i=0;i<n;i++){action=read_int();priority=read_int();payload=read_int();'
            'data[0]=87;data[1]=88;'
            'if(action==1){status=queue.push(priority,payload);}'
            'if(action==2){status=queue.peek(data);}'
            'if(action==3){status=queue.pop(data);}'
            'outnum(status);out(32);outnum(data[0]);out(32);outnum(data[1]);out(32);outnum(queue.size());out(10);}\n',
            encoding="utf-8",
        )
        command = [str(len(actions)), *(" ".join(map(str, item)) for item in actions)]
        stdin = ("\n".join(command) + "\n").encode()
        expected_bytes = ("\n".join(expected) + "\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "queue.ir", stdin=stdin), expected_bytes)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), expected_bytes)

    def test_disjoint_set_matches_connectivity_model_and_preserves_rejected_inputs(self):
        size = 256
        rng = Random(239)
        actions = [(1, i - 1, i) for i in range(1, 80)]
        actions += [(rng.randrange(1, 4), rng.randrange(-5, size + 5),
                     rng.randrange(-5, size + 5)) for _ in range(750)]
        model = list(range(size))
        expected = []
        for operation, first, second in actions:
            if not 0 <= first < size or (operation < 3 and not 0 <= second < size):
                result = -1
            elif operation == 3:
                result = model.count(model[first])
            else:
                left, right = model[first], model[second]
                if operation == 1:
                    result = int(left != right)
                    if result:
                        model = [left if entry == right else entry for entry in model]
                else:
                    result = int(left == right)
            expected.append(f"{result} {len(set(model))}")
        source = self.directory / "components.y"
        source.write_text(
            '#include <union_find.y>\n#include <stdio.y>\n#include <process.y>\n'
            'DisjointSet ds;DisjointSet other;'
            'if(ds.init(256)!=0 || ds.init(257)!=(-1) || other.init(0)!=0 || other.root(0)!=(-1)){exit_process(2);}'
            'int i;int n;n=read_int();int operation;int a;int b;int status;'
            'for(i=0;i<n;i++){operation=read_int();a=read_int();b=read_int();'
            'if(operation==1){status=ds.merge(a,b);}'
            'if(operation==2){status=ds.connected(a,b);}'
            'if(operation==3){status=ds.component_size(a);}'
            'outnum(status);out(32);outnum(ds.component_count());out(10);}'
            'if(other.component_count()!=0 || ds.init(3)!=0 || ds.connected(1,2)!=0 ||'
            'ds.merge(1,2)!=1 || ds.component_size(2)!=2 || ds.component_count()!=2){exit_process(3);}\n',
            encoding="utf-8",
        )
        input_lines = [str(len(actions)), *(" ".join(map(str, action)) for action in actions)]
        stdin = ("\n".join(input_lines) + "\n").encode()
        output = ("\n".join(expected) + "\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "components.ir", stdin=stdin), output)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), output)

    def test_csv_components_counts_unique_names_and_rejects_non_pairs(self):
        source = ROOT / "examples" / "csv_components.y"
        csv_file = self.directory / "关系🙂.csv"
        self.compile(source)
        rows = [["红", "雪🙂"], ["雪🙂", '引号,"'], ["其他", "另一个"], ["红", "雪🙂"],
                ["另一\n行", "另一\n行"], ["另一个", "其他"]]

        def cli(*parameters):
            return self.cli(source, *(f"--arg={arg}" for arg in parameters),
                            "-o", self.directory / "components-example.ir")

        def native(*parameters):
            return subprocess.run([self.program, *parameters], cwd=self.directory,
                                  capture_output=True, timeout=5)

        for runner in (cli, native):
            with self.subTest(runner=runner.__name__):
                for records, status, expected in ((rows, 0, b"6 3 6\n"), ([], 0, b"0 0 0\n"),
                                                   ([["only"]], 4, b""),
                                                   ([["a", "b", "extra"]], 4, b""),
                                                   ([["", "empty"]], 4, b"")):
                    with csv_file.open("w", newline="", encoding="utf-8-sig") as target:
                        csv.writer(target).writerows(records)
                    self.assert_run(runner(csv_file), expected, status)

    def test_text_repetition_matches_python_from_saved_ir(self):
        from tests.test_text_boundaries import repeated_text_program

        code, expected = repeated_text_program()
        source = self.directory / "text repetition.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "text repetition.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TREPEAT", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_whitespace_split_matches_python_from_saved_ir(self):
        from tests.test_text_boundaries import whitespace_split_program

        code, expected = whitespace_split_program()
        source = self.directory / "whitespace split.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "whitespace split.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TSPLITWS", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_bounded_split_matches_python_and_reads_old_three_operand_ir(self):
        from tests.test_text_boundaries import bounded_delimiter_split_program

        code, expected = bounded_delimiter_split_program()
        source = self.directory / "bounded split.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "bounded split.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode("utf-8"))

        intermediate.write_text(
            "TEXT 417c427c43\nMOV %90 EAX\nTEXT 7c\nMOV %91 EAX\n"
            "TSPLIT %90 %91 0\nMOV %92 EAX\nMOV %93 EBX\nTVIEW %92\nTOUT EAX\nTCLOSE %92\nOUT 10\n"
            "TSPLIT %90 %91 %93 1\nMOV %92 EAX\nTVIEW %92\nTOUT EAX\nTCLOSE %92\nOUT 10\n",
            encoding="utf-8",
        )
        self.assert_run(self.cli(intermediate, "--from-ir"), b"A\nB|C\n")
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"A\nB|C\n")

    def test_splitlines_matches_python_from_saved_ir(self):
        from tests.test_text_boundaries import line_split_program

        code, expected = line_split_program()
        source = self.directory / "line boundaries.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "line boundaries.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TSPLITLN", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode("utf-8"))

    def test_recursive_glob_matches_vm_python_and_does_not_traverse_directory_links(self):
        from tests.test_library_reliability import recursive_glob_contract, recursive_glob_links_contract

        for make_fixture in (recursive_glob_contract, recursive_glob_links_contract):
            with self.subTest(fixture=make_fixture.__name__):
                fixture = self.directory / make_fixture.__name__
                fixture.mkdir()
                code, expected = make_fixture(fixture)
                source = self.directory / "recursive paths.y"
                source.write_text(code, encoding="utf-8")
                intermediate = self.directory / "recursive paths.ir"
                result = self.cli(source, "--target", "ir", "-o", intermediate)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.compile(intermediate, "--from-ir")
                self.assert_run(self.run_native(), expected.encode("utf-8"))

    def test_sha256_incremental_state_and_padding_match_python_from_saved_ir(self):
        from tests.test_hash import sha256_reference_program

        code, expected = sha256_reference_program()
        source = self.directory / "sha256 vectors.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "sha256 vectors.ir"
        compiled = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode("ascii"))

    def test_directory_mkdir_typed_path_and_concurrent_parent_creation(self):
        from tests.test_library_reliability import MKDIR_CONTRACT, MKDIR_OUTPUT, assert_mkdir_tree, mkdir_fixture

        source = self.directory / "create directory.y"
        source.write_text(MKDIR_CONTRACT, encoding="utf-8")
        intermediate = self.directory / "create directory.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        for name, run in (
            ("vm", lambda root: self.cli(intermediate, "--from-ir", f"--arg={root}")),
            ("native", lambda root: subprocess.run([self.program, root], capture_output=True, timeout=10)),
        ):
            with self.subTest(target=name):
                root = self.directory / name
                mkdir_fixture(root)
                self.assert_run(run(root), MKDIR_OUTPUT.encode("ascii"))
                assert_mkdir_tree(self, root)

        source.write_text(
            'result::Status main(){using auto requested=args::get(0)?;'
            'return fs::mkdir(requested.view(),parents=true,exist_ok=true);}',
            encoding="utf-8",
        )
        self.compile(source)
        deep_path = self.directory / "shared" / "中" / "🍐"
        children = []
        try:
            for _ in range(6):
                children.append(subprocess.Popen([self.program, deep_path],
                                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE))
            for child in children:
                self.assertEqual(child.communicate(timeout=10), (b"", b""))
                self.assertEqual(child.returncode, 0)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
        self.assertTrue(deep_path.is_dir())

    def test_list_search_and_reverse_match_python_in_native_programs(self):
        from tests.test_collection_contracts import list_edit_helpers_program

        code, expected = list_edit_helpers_program()
        source = self.directory / "list queries.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode("utf-8"))

    def test_stable_list_sort_preserves_equal_key_and_nan_order_from_saved_ir(self):
        from tests.test_collection_contracts import stable_sort_program

        code, expected = stable_sort_program()
        source = self.directory / "stable sort.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "stable sort.ir"
        artifact = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(artifact.returncode, 0, artifact.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode("ascii"))

    def test_text_strip_and_affixes_match_python_and_preserve_legacy_trim_ir(self):
        from tests.test_text_boundaries import strip_and_affix_program

        code, expected = strip_and_affix_program()
        source = self.directory / "strip text.y"
        source.write_text(code, encoding="utf-8")
        intermediate = self.directory / "strip text.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TSTRIP", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected.encode("utf-8"))

        intermediate.write_text(
            "TEXT 20e6a2a8e38080\nMOV %90 EAX\n"
            "TTRIM %90\nMOV %91 EAX\nTVIEW %91\nTOUT EAX\nTCLOSE %91\nOUT 10\n"
            "TSTRIP %90 0\nOUTNUM EAX\nOUT 10\n"
            "TSTRIP %90 4\nOUTNUM EAX\nOUT 10\n",
            encoding="ascii",
        )
        expected_ir = "梨\n-2\n-2\n".encode()
        self.assert_run(self.cli(intermediate, "--from-ir"), expected_ir)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected_ir)

    def test_text_splitter_retains_empty_fields_and_retries_small_buffers(self):
        source = self.directory / "text-splitter.y"
        source.write_text(
            '#include <delimited_text.y>\n#include <stdio.y>\n#include <process.y>\n'
            'int input[16]="🙂雪🙂🙂文🙂";TextSplitter parser;parser.init();'
            'int output[4097];int size[1];'
            'if(parser.rewind()!=PART_INVALID || parser.next(output,4097,size)!=PART_END ||'
            'parser.assign(input,6,128578)!=0){exit_process(2);}'
            'if(parser.next(output,1,size)!=PART_FOUND || size[0]!=0 || output[0]!=0){exit_process(3);}'
            'input[0]=55296;size[0]=77;output[0]=88;'
            'if(parser.assign(input,1,128578)!=PART_INVALID || parser.next(output,1,size)!=PART_SHORT ||'
            'size[0]!=77 || output[0]!=88){exit_process(4);}'
            'int status;status=parser.next(output,4097,size);'
            'while(status==PART_FOUND){outnum(size[0]);out(58);print_str(output,size[0]);out(10);'
            'status=parser.next(output,4097,size);}'
            'if(status!=PART_END || parser.rewind()!=0 || parser.next(output,4097,size)!=1 || size[0]!=0){exit_process(5);}'
            'int zeros[3];zeros[0]=88;zeros[1]=0;zeros[2]=89;'
            'if(parser.assign(zeros,3,0)!=0 || parser.next(output,2,size)!=1 || size[0]!=1 || output[0]!=88 ||'
            'parser.next(output,2,size)!=1 || size[0]!=1 || output[0]!=89 || parser.next(output,2,size)!=0){exit_process(6);}'
            'if(parser.assign(zeros,0,0)!=0 || parser.next(output,1,size)!=1 || size[0]!=0 ||'
            'parser.next(output,1,size)!=0){exit_process(7);}\n',
            encoding="utf-8",
        )
        expected = "1:雪\n0:\n1:文\n0:\n".encode()
        self.assert_run(self.cli(source, "-o", self.directory / "text-splitter.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_byte_cursor_borrows_input_and_preserves_position_on_failed_conversion(self):
        source = self.directory / "byte-cursor.y"
        source.write_text(
            '#include <byte_cursor.y>\n#include <process.y>\n'
            'int input[20];int values[4];ByteCursor cursor;'
            'input[0]=254;input[1]=255;input[2]=255;input[3]=255;input[4]=255;input[5]=255;input[6]=255;input[7]=255;'
            'input[8]=233;input[9]=155;input[10]=170;input[11]=255;'
            'if(cursor.init(input,12)!=0 || cursor.init(input,100001)!=BYTE_CURSOR_BAD){exit_process(2);}'
            'if(cursor.take(8,BYTE_ORDER_LITTLE,values)!=BYTE_CURSOR_OK || values[0]!=(-2) || cursor.position()!=8){exit_process(3);}'
            'values[0]=77;'
            'if(cursor.read_utf8(3,values,0)!=BYTE_CURSOR_SHORT || values[0]!=77 || cursor.position()!=8 ||'
            'cursor.read_utf8(3,&input[1],1)!=BYTE_CURSOR_BAD || cursor.position()!=8){exit_process(4);}'
            'if(cursor.read_utf8(3,values,1)!=1 || values[0]!=38634 || cursor.position()!=11){exit_process(5);}'
            'if(cursor.read_utf8(1,values,1)!=BYTE_CURSOR_BAD || cursor.position()!=11 || values[0]!=38634 ||'
            'cursor.take(2,BYTE_ORDER_BIG,values)!=BYTE_CURSOR_END || cursor.position()!=11){exit_process(6);}'
            'input[11]=49;'
            'if(cursor.take(1,BYTE_ORDER_BIG,values)!=BYTE_CURSOR_OK || values[0]!=49 || cursor.remaining()!=0){exit_process(7);}'
            'if(cursor.seek(7)!=0 || cursor.take(2,BYTE_ORDER_BIG,values)!=BYTE_CURSOR_OK || values[0]!=65513){exit_process(8);}'
            'outnum(cursor.position());\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "cursor.ir"), b"9")
        self.compile(source)
        self.assert_run(self.run_native(), b"9")

    def test_unsigned_varint_uses_canonical_base128_and_keeps_failed_cursor_unchanged(self):
        values = [0, 1, 127, 128, 16383, 16384, 2**31-1, 2**32, 2**62, 2**63-1]
        rng = Random(248)
        values.extend(rng.randrange(2**63) for _ in range(93))

        def varint(number):
            encoded = bytearray()
            while number >= 128:
                encoded.append((number & 127) | 128)
                number >>= 7
            return bytes(encoded + bytes([number]))

        source = self.directory / "varint.y"
        source.write_text(
            '#include <byte_cursor.y>\n#include <hex.y>\n#include <stdio.y>\n#include <process.y>\n'
            'BinaryBuffer writer;ByteCursor input;int bytes[1024];int values[1];int text[32];'
            'int n;n=read_int();int i;int count;int length;int number;'
            'for(i=0;i<n;i++){'
            'number=read_int();writer.init();'
            'if(writer.write_varint(number)!=1 || writer.write_varint(-1)!=(-1)){exit_process(2);}'
            'count=writer.copy_to(bytes,1024);length=hex_encode(bytes,count,text,32);'
            'if(input.init(bytes,count)!=0 || input.take_varint(values)!=1 || values[0]!=number ||'
            'input.remaining()!=0 || input.take_varint(values)!=BYTE_CURSOR_END){exit_process(3);}'
            'print_str(text,length);out(10);}'
            'bytes[0]=128;bytes[1]=0;values[0]=31;'
            'if(input.init(bytes,1)!=0 || input.take_varint(values)!=BYTE_CURSOR_END || input.position()!=0 ||'
            'input.init(bytes,2)!=0 || input.take_varint(values)!=BYTE_CURSOR_BAD || input.position()!=0 ||'
            'values[0]!=31){exit_process(4);}'
            'for(i=0;i<9;i++){bytes[i]=255;}bytes[9]=1;'
            'if(input.init(bytes,10)!=0 || input.take_varint(values)!=BYTE_CURSOR_BAD || values[0]!=31){exit_process(5);}'
            'writer.init();for(i=0;i<1017;i++){writer.write_int(0,1,BYTE_ORDER_BIG);}'
            'if(writer.write_varint(9223372036854775807)!=0 || writer.size()!=1017){exit_process(6);}\n',
            encoding="utf-8",
        )
        stdin = ("\n".join(map(str, [len(values), *values])) + "\n").encode()
        expected = "".join(varint(value).hex() + "\n" for value in values).encode()
        self.assert_run(self.cli(source, "-o", self.directory / "varint.ir", stdin=stdin), expected)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_binary_bulk_append_and_cursor_copy_leave_buffers_intact_on_failure(self):
        source = self.directory / "binary-spans.y"
        source.write_text(
            '#include <byte_cursor.y>\n#include <process.y>\n'
            'BinaryBuffer writer;writer.init();ByteCursor reader;'
            'int data[1024];int output[1024];int i;'
            'for(i=0;i<1024;i++){data[i]=i%256;}'
            'if(writer.append(data,511)!=511 || writer.size()!=511 || writer.append(data,514)!=(-2)){exit_process(2);}'
            'data[511]=256;'
            'if(writer.append(data,512)!=(-1) || writer.size()!=511){exit_process(3);}'
            'data[511]=255;'
            'if(writer.append(&data[511],513)!=513 || writer.copy_to(output,1024)!=1024 ||'
            'reader.init(output,1024)!=0){exit_process(4);}'
            'data[0]=229;'
            'if(reader.copy(data,10,9)!=BYTE_CURSOR_SHORT || data[0]!=229 || reader.position()!=0 ||'
            'reader.copy(&output[3],10,12)!=BYTE_CURSOR_BAD || reader.position()!=0){exit_process(5);}'
            'if(reader.copy(data,1024,1024)!=1024 || reader.position()!=1024 || reader.remaining()!=0){exit_process(6);}'
            'for(i=0;i<1024;i++){'
            'if(i<511 && data[i]!=i%256){exit_process(7);}'
            'if(i>=511 && data[i]!=i%256){exit_process(8);}}'
            'output[3]=300;data[0]=41;'
            'if(reader.seek(0)!=0 || reader.copy(data,4,1024)!=BYTE_CURSOR_BAD ||'
            'reader.position()!=0 || data[0]!=41){exit_process(9);}'
            'outnum(writer.size());\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "bytes.ir"), b"1024")
        self.compile(source)
        self.assert_run(self.run_native(), b"1024")

    def test_event_log_streams_timestamped_records_and_rejects_corrupt_entries(self):
        source = self.directory / "event-log.y"
        output = self.directory / "事件 🙂.bin"
        corrupt = self.directory / "broken.bin"
        truncated = self.directory / "truncated.bin"
        raw = bytearray(b"YEL\1")
        for timestamp, tag, payload in ((-1000, 1, b""), (42, 254, bytes(range(256))*2)):
            item = (timestamp.to_bytes(8, "big", signed=True) + bytes([tag]) +
                    (b"\0" if not payload else b"\x80\x04") + payload)
            raw += item + crc32(item).to_bytes(4, "big")
        corrupt.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        truncated.write_bytes(raw[:-4])
        source.write_text(
            '#include <event_log.y>\n#include <system.y>\n#include <process.y>\n'
            'EventLogWriter writer;writer.init();EventLogReader reader;reader.init();'
            'int path[1024];int length;length=read_arg(0,path,1024);'
            'int bytes[512];int data[3];int i;'
            'if(writer.begin(path,length)!=0 || writer.write(-1000,1,bytes,0)!=0){exit_process(2);}'
            'for(i=0;i<512;i++){bytes[i]=i%256;}'
            'if(writer.write(42,256,bytes,512)!=EVENT_LOG_BAD || writer.write(42,254,bytes,512)!=512){exit_process(3);}'
            'if(args_count()==2){exit_process(writer.abort());}'
            'if(writer.commit()!=0 || reader.open(path,length)!=0){exit_process(4);}'
            'if(reader.next(bytes,0,data)!=1 || data[0]!=(-1000) || data[1]!=1 || data[2]!=0){exit_process(5);}'
            'bytes[0]=77;'
            'if(reader.next(bytes,25,data)!=EVENT_LOG_SHORT || bytes[0]!=77 || data[0]!=(-1000)){exit_process(6);}'
            'if(reader.next(bytes,512,data)!=1 || data[0]!=42 || data[1]!=254 || data[2]!=512){exit_process(7);}'
            'for(i=0;i<512;i++){if(bytes[i]!=i%256){exit_process(8);}}'
            'if(reader.next(bytes,512,data)!=0 || reader.close()!=0){exit_process(9);}'
            'for(i=1;i<3;i++){length=read_arg(i,path,1024);'
            'if(reader.open(path,length)!=0 || reader.next(bytes,512,data)!=1 ||'
            'reader.next(bytes,512,data)!=EVENT_LOG_BAD || reader.next(bytes,512,data)!=EVENT_LOG_BAD ||'
            'reader.close()!=0){exit_process(10);}}'
            'outnum(512);\n',
            encoding="utf-8",
        )
        self.compile(source)

        def vm(*args):
            return self.cli(source, *(f"--arg={arg}" for arg in args),
                             "-o", self.directory / "event-log.ir")

        def native(*args):
            return subprocess.run([self.program, *args], cwd=self.directory,
                                  capture_output=True, timeout=5)

        for backend in (vm, native):
            with self.subTest(backend=backend.__name__):
                output.write_bytes(b"previous")
                self.assert_run(backend(output, "abort"), b"")
                self.assertEqual(output.read_bytes(), b"previous")
                self.assert_run(backend(output, corrupt, truncated), b"512")
                self.assertEqual(output.read_bytes(), raw)
                self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_qualified_field_array_is_passed_by_reference_in_globals_locals_and_methods(self):
        source = self.directory / "qualified-field-argument.y"
        source.write_text(
            'int mutate(int cells[8],int n){cells[n]+=9;return cells[n];}'
            'class Storage{int cells[8];};'
            'class Record{Storage item;int check(){item.cells[2]=8;return mutate(this.item.cells,2);}};'
            'Record global;global.item.cells[1]=11;outnum(mutate(global.item.cells,1));out(32);'
            'outnum(global.item.cells[1]);out(32);outnum(global.check());out(32);'
            'int local(){Record inside;inside.item.cells[3]=33;return mutate(inside.item.cells,3);}'
            'outnum(local());\n',
            encoding="utf-8",
        )
        expected = b"20 20 17 42"
        self.assert_run(self.cli(source, "-o", self.directory / "field-argument.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_fixed_decimal_large_tokens_use_bounded_storage_and_exact_trailing_zeroes(self):
        source = self.directory / "long-fixed.y"
        source.write_text(
            '#include <text_line.y>\n#include <process.y>\n'
            'TextLineReader reader;reader.init(STREAM_STDOUT);int result[1];'
            'if(reader.read()!=1 || reader.next_fixed(3,result)!=1 || result[0]!=1200 ||'
            'reader.next_fixed(0,result)!=0){exit_process(2);}'
            'if(reader.read()!=1 || reader.next_fixed(3,result)!=TEXT_LINE_INVALID || result[0]!=1200){exit_process(3);}'
            'int text[4096];int i;'
            'text[0]=49;for(i=1;i<4096;i++){text[i]=48;}'
            'text[4091]=101;text[4092]=45;text[4093]=52;text[4094]=48;text[4095]=57;'
            'if(parse_fixed(text,4096,0,result)!=0 || result[0]!=1200){exit_process(4);}'
            'text[4090]=101;text[4091]=45;text[4092]=52;text[4093]=48;text[4094]=56;text[4095]=57;'
            'if(parse_fixed(text,4096,0,result)!=1 || result[0]!=1){exit_process(5);}'
            'text[100]=49;'
            'if(parse_fixed(text,4096,0,result)!=0 || result[0]!=1){exit_process(6);}'
            'outnum(result[0]);\n',
            encoding="utf-8",
        )
        stdin = ("0001.2" + "0"*800 + "\n1.2" + "0"*800 + "1\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "long-fixed.ir", stdin=stdin), b"1")
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), b"1")

    def test_utf8_file_reader_preserves_next_lead_byte_after_invalid_continuation(self):
        fixture = self.directory / "逐字🙂.txt"
        fixture.write_bytes(b"a"*1023 + "🙂".encode() + b"\x00\xe9XY\xed\xa0\x80\xf0\x9f")
        source = self.directory / "file-scalar.y"
        source.write_text(
            '#include <utf8_file.y>\n#include <system.y>\n#include <process.y>\n'
            'Utf8FileReader reader;reader.init();'
            'int path[1024];int length;length=read_arg(0,path,1024);'
            'if(reader.open(path,length)!=0){exit_process(2);}'
            'int i;for(i=0;i<1023;i++){if(reader.read_char()!=97){exit_process(3);}}'
            'if(reader.tell()!=1023 || reader.read_char()!=128578 || reader.tell()!=1027 || '
            'reader.read_char()!=0 || reader.tell()!=1028){exit_process(4);}'
            'int ch;'
            'for(i=0;i<7;i++){ch=reader.read_char();outnum(ch);out(32);outnum(reader.tell());out(10);}'
            'if(reader.close()!=0 || reader.open(path,length)!=0 || reader.tell()!=0 || '
            'reader.read_char()!=97 || reader.close()!=0){exit_process(5);}\n',
            encoding="utf-8",
        )
        expected = b"-2 1029\n88 1030\n89 1031\n-2 1034\n-2 1036\n-1 1036\n-1 1036\n"
        self.assert_run(self.cli(source, f"--arg={fixture}", "-o", self.directory / "unicode-file.ir"), expected)
        self.compile(source)
        result = subprocess.run([self.program, fixture], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, expected)

    def test_utf8_file_reader_drains_truncated_and_malformed_lines_without_eating_the_next(self):
        fixture = self.directory / "缓冲行🙂.txt"
        fixture.write_bytes("雪🙂文\r\n".encode()+b"A\xe9Z\n\r\nlast\x00\r")
        source = self.directory / "file-lines.y"
        source.write_text(
            '#include <utf8_file.y>\n#include <system.y>\n#include <process.y>\n'
            'Utf8FileReader reader;reader.init();int path[1024];int n;n=read_arg(0,path,1024);'
            'if(reader.open(path,n)!=0){exit_process(2);}'
            'int text[32];int size[1];size[0]=96;'
            'if(reader.read_line(text,0,size)!=UTF8_FILE_IO || reader.tell()!=0 || size[0]!=96){exit_process(3);}'
            'if(reader.read_line(text,3,size)!=0 || size[0]!=2 || text[0]!=38634 || text[1]!=128578 || '
            'text[2]!=0 || reader.tell()!=12){exit_process(4);}'
            'if(reader.read_line(text,32,size)!=UTF8_FILE_INVALID || size[0]!=1 || text[0]!=65 || '
            'text[1]!=0 || reader.tell()!=16){exit_process(5);}'
            'if(reader.read_line(text,32,size)!=1 || size[0]!=0 || reader.tell()!=18){exit_process(6);}'
            'if(reader.read_line(text,32,size)!=1 || size[0]!=6 || text[4]!=0 || text[5]!=13 || '
            'text[6]!=0 || reader.tell()!=24){exit_process(7);}'
            'if(reader.read_line(text,32,size)!=UTF8_FILE_EOF || size[0]!=6 || reader.close()!=0){exit_process(8);}'
            'outnum(24);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, f"--arg={fixture}", "-o", self.directory / "file-lines.ir"), b"24")
        self.compile(source)
        result = subprocess.run([self.program, fixture], cwd=self.directory,
                                capture_output=True, timeout=5)
        self.assert_run(result, b"24")

    def test_utf8_file_seek_uses_logical_byte_offsets_and_preserves_pushback_on_failure(self):
        fixture = self.directory / "seek.txt"
        fixture.write_bytes(b"\xe2Z\xc3\xa9\n")
        source = self.directory / "utf8-seek.y"
        source.write_text(
            '#include <utf8_file.y>\n#include <process.y>\n'
            'Utf8FileReader reader;reader.init();int path[16]="seek.txt";'
            'if(reader.seek(0,SEEK_START)!=UTF8_FILE_IO || reader.open(path,8)!=0){exit_process(1);}'
            'if(reader.read_char()!=UTF8_FILE_INVALID || reader.tell()!=1){exit_process(2);}'
            'if(reader.seek(-9223372036854775808,SEEK_CURRENT)!=UTF8_FILE_IO ||'
            'reader.tell()!=1 || reader.read_char()!=90){exit_process(3);}'
            'if(reader.seek(0,SEEK_START)!=0 || reader.read_char()!=UTF8_FILE_INVALID ||'
            'reader.seek(0,SEEK_CURRENT)!=1 || reader.read_char()!=90){exit_process(4);}'
            'if(reader.read_char()!=233 || reader.tell()!=4 || reader.seek(-2,SEEK_CURRENT)!=2 ||'
            'reader.read_char()!=233){exit_process(5);}'
            'if(reader.seek(-2,SEEK_END)!=3 || reader.read_char()!=UTF8_FILE_INVALID ||'
            'reader.read_char()!=10 || reader.read_char()!=UTF8_FILE_EOF){exit_process(6);}'
            'if(reader.seek(0,SEEK_END)!=5 || reader.tell()!=5 || reader.close()!=0){exit_process(7);}'
            'outnum(5);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "seek.ir"), b"5")
        self.compile(source)
        self.assert_run(self.run_native(), b"5")

    def test_bit_set_matches_python_through_word_boundaries_and_sparse_iteration(self):
        points = [0, 1, 62, 63, 64, 125, 126, 127, 1023]
        actions = [(1, value) for value in points]
        actions.extend((4, value) for value in [-1, *points, 1024])
        actions.extend((1, value) for value in range(1024))
        actions.extend((6, value) for value in [-1, *points, 1024])
        actions.extend((5, value) for value in [62, 63, 125, 126, 1023])
        actions.extend((6, value) for value in [-1, *points, 1024])
        rng = Random(262)
        actions.extend((rng.randrange(1, 7), rng.randrange(-5, 1030)) for _ in range(1200))
        model = set()
        expected = []
        for operation, point in actions:
            if operation == 4:
                status = min((value for value in model if value > point), default=-1) if -1 <= point < 1024 else -1
            elif operation == 6:
                status = next((value for value in range(point + 1, 1024) if value not in model), -1) if -1 <= point < 1024 else -1
            elif not 0 <= point < 1024:
                status = -1
            elif operation in (1, 5):
                status = int(point not in model)
                if operation == 5:
                    model.symmetric_difference_update([point])
                else:
                    model.add(point)
            else:
                status = int(point in model)
                if operation == 3:
                    model.discard(point)
            expected.append(f"{status} {len(model)}")
        source = self.directory / "bitset.y"
        source.write_text(
            '#include <bit_set.y>\n#include <stdio.y>\n#include <process.y>\n'
            'BitSet bits;BitSet empty;'
            'if(bits.init(1024)!=0 || bits.init(1025)!=(-1) || empty.init(0)!=0 || empty.next_set(-1)!=(-1) || empty.next_unset(-1)!=(-1)){exit_process(2);}'
            'int n;n=read_int();int i;int action;int point;int status;'
            'for(i=0;i<n;i++){action=read_int();point=read_int();'
            'if(action==1){status=bits.add(point);}if(action==2){status=bits.contains(point);}'
            'if(action==3){status=bits.remove(point);}if(action==4){status=bits.next_set(point);}'
            'if(action==5){status=bits.toggle(point);}if(action==6){status=bits.next_unset(point);}'
            'outnum(status);out(32);outnum(bits.size());out(10);}'
            'if(bits.init(1)!=0 || bits.size()!=0 || bits.next_set(-1)!=(-1)){exit_process(3);}\n',
            encoding="utf-8",
        )
        stdin = (str(len(actions)) + "\n" + "".join(f"{op} {point}\n" for op,point in actions)).encode()
        output = ("\n".join(expected) + "\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "bits.ir", stdin=stdin), output)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), output)

    def test_udp_preserves_message_boundaries_and_peer_info_on_loopback(self):
        source = self.directory / "datagrams.y"
        source.write_text(
            '#include <udp.y>\n#include <system.y>\n#include <process.y>\n'
            'int host[46];int length;length=read_arg(0,host,46);'
            'UdpSocket left;UdpSocket right;left.init();right.init();'
            'if(left.bind(host,length,0)!=0 || right.bind(host,length,0)!=0){exit_process(2);}'
            'if(left.set_read_timeout(120)!=0 || right.set_read_timeout(120)!=0 ||'
            'left.set_write_timeout(120)!=0){exit_process(3);}'
            'int first;first=left.local_port();int second;second=right.local_port();'
            'if(first<=0 || second<=0 || first==second){exit_process(4);}'
            'int message[4];message[0]=0;message[1]=255;message[2]=65;message[3]=256;'
            'int data[4];data[0]=77;data[3]=99;'
            'int address[46];address[0]=88;int port[1];port[0]=89;'
            'outnum(left.send_to(message,4,host,length,second));out(32);'
            'outnum(right.receive_from(data,4,address,46,port));out(32);'
            'outnum(left.send_to(message,3,host,length,second));out(32);'
            'outnum(right.receive_from(data,1,address,46,port));out(32);'
            'outnum(data[0]);outnum(address[0]);outnum(port[0]);out(32);'
            'outnum(left.send_to(message,3,host,length,second));out(32);'
            'outnum(right.receive_from(data,4,address,1,port));out(32);'
            'outnum(data[0]);outnum(address[0]);outnum(port[0]);out(32);'
            'outnum(left.send_to(message,3,host,length,second));out(32);'
            'outnum(right.receive_from(data,4,data,4,port));out(32);'
            'outnum(right.receive_from(data,4,address,46,port));out(32);'
            'if(port[0]!=first || address[length]!=0){exit_process(5);}'
            'int i;for(i=0;i<length;i++){if(address[i]!=host[i]){exit_process(6);}}'
            'for(i=0;i<4;i++){outnum(data[i]);out(32);}'
            'outnum(right.send_to(message,0,host,length,first));out(32);'
            'outnum(left.receive_from(data,0,address,46,port));out(32);'
            'if(port[0]!=second || data[0]!=0){exit_process(7);}'
            'outnum(left.receive_from(data,4,address,46,port));out(32);'
            'outnum(left.close());outnum(right.close());',
            encoding="utf-8",
        )
        expected = b"-1 -2 3 -3 778889 3 -3 778889 3 -1 3 0 255 65 99 0 0 -2 00"
        hosts = ["127.0.0.1"]
        if socket.has_ipv6:
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
                    probe.bind(("::1", 0))
                hosts.append("::1")
            except OSError:
                pass
        self.compile(source, "-O0")
        for host in hosts:
            with self.subTest(host=host):
                self.assert_run(self.cli(source, f"--arg={host}"), expected)
                result = subprocess.run([str(self.program), host], cwd=self.directory,
                                        capture_output=True, timeout=5)
                self.assert_run(result, expected)

    def test_tcp_classes_exchange_bytes_on_loopback(self):
        self._check_tcp_classes("127.0.0.1")

    def test_net_wait_observes_multiple_sockets_and_keeps_outputs_on_error(self):
        source = self.directory / "multi socket wait.y"
        source.write_text(
            '#include <net.y>\n'
            'int host[10]="127.0.0.1";'
            'TcpListener first;TcpListener second;first.init();second.init();'
            'TcpStream client;TcpStream peer;client.init();peer.init();'
            'if(first.listen(host,9,0)!=0 || second.listen(host,9,0)!=0){exit_process(1);}'
            'int handles[3];int interests[3];int events[3];'
            'handles[0]=first.handle;handles[1]=second.handle;handles[2]=-1;'
            'interests[0]=NET_READ;interests[1]=NET_READ;interests[2]=0;'
            'events[0]=9;events[1]=8;events[2]=7;'
            'outnum(net_wait(handles,interests,events,3,0));outnum(events[0]);'
            'outnum(events[1]);outnum(events[2]);out(32);'
            'if(client.connect(host,9,second.local_port())!=0){exit_process(2);}'
            'outnum(net_wait(handles,interests,events,3,1000));outnum(events[0]);'
            'outnum(events[1]);outnum(events[2]);out(32);'
            'interests[0]=NET_WRITE;events[0]=9;outnum(net_wait(handles,interests,events,3,0));'
            'outnum(events[0]);out(32);'
            'if(peer.adopt(second.accept())!=0){exit_process(3);}'
            'handles[0]=client.handle;handles[1]=peer.handle;interests[0]=NET_WRITE;'
            'int data[1];data[0]=65;client.send(data,1);'
            'outnum(net_wait(handles,interests,events,3,1000));outnum(events[0]);'
            'outnum(events[1]);outnum(events[2]);out(32);'
            'outnum(net_wait(handles,interests,handles,3,0));out(32);'
            'if(peer.receive_for(data,1,1000)!=1){exit_process(4);}out(data[0]);'
            'client.shutdown_write();interests[0]=0;'
            'outnum(net_wait(handles,interests,events,3,1000));outnum(peer.receive_for(data,1,1000));'
            'client.close();peer.close();first.close();second.close();',
            encoding="utf-8",
        )
        expected = b"0000 1010 -19 2210 -1 A10"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_socket_endpoint_parses_ports_and_preserves_state_on_invalid_input(self):
        source = self.directory / "endpoint.y"
        source.write_text(
            '#include <endpoint.y>\n#include <stdio.y>\n#include <process.y>\n'
            'SocketEndpoint address;address.init();int data[260];int host[254];int text[262];int size[1];'
            'if(address.port()!=(-1) || address.copy_host(host,254)!=(-1) || address.format(text,262)!=(-1)){exit_process(1);}'
            'int state;int length;while(try_read_line(data,260,size)==1){'
            'state=address.parse(data,size[0]);outnum(state);out(32);outnum(address.port());out(32);'
            'host[0]=88;text[0]=89;'
            'if(address.copy_host(host,1)!=(-2) || address.format(text,1)!=(-2) ||'
            'host[0]!=88 || text[0]!=89){exit_process(2);}'
            'length=address.copy_host(host,254);print_str(host,length);out(32);'
            'length=address.format(text,262);print_str(text,length);out(10);}\n',
            encoding="utf-8",
        )
        samples = (
            ("localhost:00080", ("localhost", 80, "localhost:80")),
            ("[::ffff:127.0.0.1]:65535", ("::ffff:127.0.0.1", 65535, "[::ffff:127.0.0.1]:65535")),
            ("[::1]:65536", None),
            ("2001:db8::1:4", None),
            ("[::1]80", None),
            ("[123]:80", None),
            ("bad host:12", None),
            ("foo:+5", None),
            ("", None),
            ("127.0.0.1:0", ("127.0.0.1", 0, "127.0.0.1:0")),
            ("xn--wgv71a119e.example:443", ("xn--wgv71a119e.example", 443, "xn--wgv71a119e.example:443")),
        )
        stdout = []
        for _, parsed in samples:
            if parsed is not None:
                host, port, formatted = parsed
            stdout.append(f"{0 if parsed is not None else -1} {port} {host} {formatted}")
        stdin = ("\n".join(text for text, _ in samples) + "\n").encode()
        expected = ("\n".join(stdout) + "\n").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "endpoint.ir", stdin=stdin), expected)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_tcp_reports_local_and_peer_endpoints_and_preserves_short_buffer(self):
        addresses = ["127.0.0.1"]
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
                probe.bind(("::1", 0))
        except OSError:
            pass
        else:
            addresses.append("::1")
        for address in addresses:
            with self.subTest(address=address):
                length = len(address)
                source = self.directory / "network-endpoints.y"
                source.write_text(
                    '#include <net.y>\n#include <stdio.y>\n#include <process.y>\n'
                    f'int ip[46]="{address}";int host[46];int port[1];int n;'
                    'TcpListener listener;listener.init();TcpStream client;client.init();'
                    'TcpStream server;server.init();'
                    f'if(listener.listen(ip,{length},0)!=0){{exit_process(2);}}'
                    'n=listener.local_endpoint(host,46,port);int expected;expected=listener.local_port();'
                    f'if(n!={length} || port[0]!=expected){{exit_process(3);}}'
                    'print_str(host,n);out(32);'
                    f'if(client.connect(ip,{length},expected)!=0 || server.adopt(listener.accept())!=0){{exit_process(4);}}'
                    'port[0]=7;host[0]=88;outnum(client.peer_endpoint(host,1,port));'
                    'out(host[0]);outnum(port[0]);out(32);'
                    'n=client.peer_endpoint(host,46,port);'
                    f'if(n!={length} || port[0]!=expected){{exit_process(5);}}'
                    'print_str(host,n);out(32);n=client.local_endpoint(host,46,port);'
                    'expected=port[0];n=server.peer_endpoint(host,46,port);'
                    f'if(n!={length} || port[0]!=expected){{exit_process(6);}}'
                    'print_str(host,n);out(32);client.close();outnum(client.peer_endpoint(host,46,port));'
                    'server.close();listener.close();',
                    encoding="utf-8",
                )
                expected = f"{address} -2X7 {address} {address} -1".encode()
                self.assert_run(self.cli(source, "-o", self.directory / "endpoints.ir"), expected)
                self.compile(source)
                self.assert_run(self.run_native(), expected)

    def test_tcp_classes_exchange_bytes_on_ipv6_loopback(self):
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
                probe.bind(("::1", 0))
        except OSError as error:
            self.skipTest(f"IPv6 loopback is unavailable: {error}")
        self._check_tcp_classes("::1")

    def test_tcp_timed_connect_uses_numeric_loopback_and_restores_blocking_mode(self):
        source = self.directory / "tcp-connect-for.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n#include <system.y>\n'
            'int address[46];int length;length=read_arg(0,address,46);'
            'TcpListener listener;TcpStream client;TcpStream peer;'
            'listener.init();client.init();peer.init();'
            'if(listener.listen(address,length,0)!=0){exit_process(2);}'
            'int port;port=listener.local_port();'
            'if(client.connect_for(address,length,port,0)!=(-1) ||'
            'client.connect_for(address,length,port,2147483648)!=(-1) ||'
            'client.connect_for(address,length,0,100)!=(-1)){exit_process(3);}'
            'if(client.connect_for(address,length,port,300)!=0 ||'
            'client.connect_for(address,length,port,300)!=(-1) || peer.adopt(listener.accept())!=0){exit_process(4);}'
            'int data[1]; data[0]=70;'
            'if(client.send(data,1)!=1 || peer.receive(data,1)!=1 || data[0]!=70){exit_process(5);}'
            'client.close();peer.close();listener.close();'
            'int refused;refused=client.connect_for(address,length,port,120);'
            'if(refused!=(-1) && refused!=(-2)){exit_process(6);}'
            'if(listener.listen(address,length,0)!=0 ||'
            'client.connect_for(address,length,listener.local_port(),300)!=0 ||'
            'peer.adopt(listener.accept())!=0){exit_process(7);}'
            'data[0]=66;if(peer.send(data,1)!=1 || client.receive(data,1)!=1){exit_process(8);}'
            'out(data[0]);client.close();peer.close();listener.close();\n',
            encoding="utf-8",
        )
        self.compile(source)
        hosts = ["127.0.0.1"]
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
                probe.bind(("::1", 0))
        except OSError:
            pass
        else:
            hosts.append("::1")
        for host in hosts:
            with self.subTest(host=host):
                self.assert_run(self.cli(source, f"--arg={host}", "-o", self.directory / "connect.ir"), b"B")
                result = subprocess.run([self.program, host], cwd=self.directory,
                                        capture_output=True, timeout=5)
                self.assert_run(result, b"B")

    @unittest.skipUnless(sys.platform == "linux", "requires Linux link wrapping")
    def test_tcp_timed_connect_reports_timeout_from_a_pending_local_socket(self):
        shim = self.directory / "timeouts.c"
        shim.write_text(
            "#include <errno.h>\n#include <poll.h>\n#include <sys/socket.h>\n"
            "int __wrap_connect(int fd, const struct sockaddr *a, socklen_t n) {\n"
            "    (void)fd; (void)a; (void)n; errno = EINPROGRESS; return -1;\n"
            "}\n"
            "int __wrap_poll(struct pollfd *fds, nfds_t count, int timeout) {\n"
            "    return count == 1 && timeout == 73 && (fds[0].events & POLLOUT) ? 0 : -1;\n"
            "}\n",
            encoding="ascii",
        )
        source = self.directory / "timed-connect.y"
        source.write_text(
            '#include <net.y>\nint address[46]="127.0.0.1";'
            'TcpStream stream;stream.init();outnum(stream.connect_for(address,9,1,73));'
            'out(32);outnum(stream.handle);\n', encoding="utf-8")
        # Python's socket implementation already exposes this deadline as TimeoutError.
        services = SystemServices()
        memory = [0] * (MEMORY_SIZE + 7)
        memory[-3] = 0
        memory[:4] = [8, 9, 1, 73]
        memory[8:17] = map(ord, "127.0.0.1")
        with patch("socket.socket") as socket_type:
            stream = socket_type.return_value
            stream.connect.side_effect = TimeoutError(errno.ETIMEDOUT, "test deadline")
            self.assertEqual(services.invoke(107, memory), -2)
            stream.settimeout.assert_called_once_with(.073)
            stream.close.assert_called_once_with()
            self.assertEqual(services.sockets, {})

        compiler = shutil.which("gcc")
        if not compiler:
            self.skipTest("requires GCC")
        wrapper = self.directory / "gcc-wrapper"
        import shlex
        wrapper.write_text(f'#!/bin/sh\nexec {shlex.quote(compiler)} "$@" '
                           f'{shlex.quote(str(shim))} -Wl,--wrap=connect -Wl,--wrap=poll\n')
        wrapper.chmod(0o755)
        self.compile(source, "--cc", wrapper)
        self.assert_run(self.run_native(), b"-2 0")

    def test_tcp_connect_by_local_hostname(self):
        self._check_tcp_classes("127.0.0.1", hostname="localhost")

    def _check_tcp_classes(self, address, *, hostname=None):
        source = self.directory / "tcp.y"
        if hostname is None:
            connect = f"status=client.connect(address,{len(address)},port);"
        else:
            connect = (f'int host[254]="{hostname}";\n'
                       f"status=client.connect_host(host,{len(hostname)},port);")
        source.write_text(
            '#include <net.y>\n#include <file.y>\n#include <algorithm.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream client;TcpStream peer;File file;IntVector vec;\n'
            'listener.init();client.init();peer.init();file.init();vec.init();\n'
            f'int address[46]="{address}";\n'
            f'int status;status=listener.listen(address,{len(address)},0);'
            'outnum(status);out(32);if(status!=0){exit_process(3);}\n'
            'outnum(listener.set_accept_timeout(20));out(32);'
            'outnum(listener.accept());out(32);listener.set_accept_timeout(1000);\n'
            'int port;port=listener.local_port();\n'
            + connect +
            'outnum(status);out(32);if(status!=0){exit_process(4);}\n'
            'int accepted;accepted=listener.accept();outnum(peer.adopt(accepted));out(32);\n'
            'outnum(listener.close());out(32);\n'
            'int data[3];data[0]=0;data[1]=65;data[2]=255;\n'
            'outnum(peer.set_read_timeout(20));out(32);\n'
            'outnum(peer.receive(data,1));out(32);peer.set_read_timeout(1000);\n'
            'outnum(client.send(data,3));out(32);\n'
            'int i;for(i=0;i<3;i++){outnum(peer.receive(data,1));out(32);outnum(data[0]);out(32);}\n'
            'outnum(client.close());out(32);outnum(peer.receive(data,1));out(32);\n'
            'outnum(peer.close());out(32);outnum(peer.receive(data,1));\n',
            encoding="utf-8",
        )
        expected = b"0 0 -2 0 0 0 0 -2 3 1 0 1 65 1 255 0 0 0 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "tcp.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_tcp_shutdown_write_keeps_receive_side_open(self):
        source = self.directory / "tcp-shutdown.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream client;TcpStream peer;'
            'listener.init();client.init();peer.init();'
            'int address[46]="127.0.0.1";'
            'if(listener.listen(address,9,0)!=0){exit_process(3);}'
            'if(client.connect(address,9,listener.local_port())!=0){exit_process(4);}'
            'if(peer.adopt(listener.accept())!=0){exit_process(5);}'
            'listener.close();outnum(client.set_read_timeout(1000));out(32);'
            'outnum(peer.set_read_timeout(1000));out(32);'
            'int data[1];data[0]=65;outnum(client.send(data,1));out(32);'
            'outnum(client.shutdown_write());out(32);outnum(client.send(data,1));out(32);'
            'outnum(peer.receive(data,1));out(data[0]);out(32);'
            'outnum(peer.receive(data,1));out(32);'
            'data[0]=66;outnum(peer.send(data,1));out(32);'
            'outnum(client.receive(data,1));out(data[0]);out(32);'
            'outnum(client.close());out(32);outnum(peer.close());',
            encoding="utf-8",
        )
        expected = b"0 0 1 0 -1 1A 0 1 1B 0 0"
        self.assert_run(self.cli(source, "-o", self.directory / "tcp-shutdown.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_debug_symbols_round_trip_through_exported_ir(self):
        source = self.directory / "symbol-source.y"
        source.write_text(
            "class Counter{int read(){return 65;}};Counter counter;out(counter.read());",
            encoding="utf-8",
        )
        ir = self.directory / "symbols.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", ir)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        text = ir.read_text(encoding="utf-8")
        self.assertIn("// y-symbol Counter.read ", text)
        commands = self.directory / "debug-commands.txt"
        commands.write_text("bt\nc\n", encoding="utf-8")
        result = self.cli(ir, "--from-ir", "--debug-commands", commands,
                          "--breakpoint", "Counter.read")
        self.assertEqual((result.returncode, result.stdout), (0, b"A"), result.stderr)
        self.assertIn(b"[Counter.read]", result.stderr)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), b"A")
        ir.write_text("// y-symbol Counter.read 0 999999\n" + text, encoding="utf-8")
        invalid = self.cli(ir, "--from-ir", "--debug-commands", commands,
                           "--breakpoint", "Counter.read")
        self.assertEqual(invalid.returncode, 1)
        self.assertIn(b":1:1: error: debug symbol 'Counter.read' is outside the IR", invalid.stderr)

    def test_namespaces_round_trip_debug_symbols_and_native_calls(self):
        source = ROOT / "tests/cases/t148_namespaces.y"
        ir = self.directory / "namespaces.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", ir)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        text = ir.read_text(encoding="utf-8")
        self.assertIn("// y-symbol second::Point.previous ", text)
        self.assertIn('// y-object second::Point.previous this ', text)
        self.assertIn("// y-symbol $inferred_copy ", text)
        commands = self.directory / "debug-commands.txt"
        commands.write_text("bt\nprint this.x\nc\n", encoding="utf-8")
        debugged = self.cli(ir, "--from-ir", "--debug-commands", commands,
                            "--breakpoint", "second::Point.previous")
        expected = b"12 22 105 13 7 4 2.5 3.75 4.5"
        self.assertEqual((debugged.returncode, debugged.stdout), (0, expected), debugged.stderr)
        self.assertIn(b"[second::Point.previous]", debugged.stderr)
        self.assertRegex(debugged.stderr, rb"this\.x \[\d+\] = 2\.5")
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_generic_classes_round_trip_debug_layout_and_native_results(self):
        source = ROOT / "tests/cases/t149_generic_classes.y"
        ir = self.directory / "generic classes.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", ir)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        commands = self.directory / "debug-commands.txt"
        commands.write_text("print this.second\nc\n", encoding="utf-8")
        result = self.cli(ir, "--from-ir", "--debug-commands", commands,
                          "--breakpoint", "collections::Pair<int,real>.copied")
        expected = b"4 2.5 2.5 10 2.5"
        self.assertEqual((result.returncode, result.stdout), (0, expected), result.stderr)
        self.assertRegex(result.stderr, rb"this\.second \[\d+\] = 2\.5")
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_generic_methods_round_trip_receiver_and_argument_debug_symbols(self):
        source = ROOT / "tests/cases/t166_generic_methods.y"
        ir = self.directory / "generic methods.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", ir)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        commands = self.directory / "debug-commands.txt"
        commands.write_text("print this.bias\nprint a\nc\nc\n", encoding="utf-8")
        result = self.cli(ir, "--from-ir", "--debug-commands", commands, "--breakpoint", "Calc.sum<int,int>")
        expected = b"11 5.75 14 2.75 7.5 8.25 5.75 2.5"
        self.assertEqual((result.returncode, result.stdout), (0, expected), result.stderr)
        self.assertRegex(result.stderr, rb"this\.bias \[\d+\] = 2")
        self.assertRegex(result.stderr, rb"a \[\d+\] = 4")
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_switch_evaluates_computed_selector_once(self):
        source = self.directory / "switch.y"
        source.write_text(
            "int calls;int pick(){calls=calls+1;return 2;}int letter(){return 65;}"
            "switch(pick()){case 2:out(letter());case 65:out(88);default:out(66);}"
            "outnum(calls);"
            "int n;n=2;switch(n+1){case 3:out(67);break;default:out(88);}"
            "switch(n*2){case 3:out(88);break;default:out(68);}",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "switch.ir"), b"AB1CD")
        self.compile(source)
        self.assert_run(self.run_native(), b"AB1CD")

    @unittest.skipUnless(sys.platform == "linux", "requires a Linux pseudoterminal")
    def test_linux_pseudoterminal_detects_streams_and_round_trips_unicode(self):
        import pty
        import select
        import termios

        source = self.directory / "pty.y"
        source.write_text(
            '#include <stdio.y>\n'
            'outnum(is_terminal(STREAM_STDIN));outnum(is_terminal(STREAM_STDOUT));'
            'outnum(is_terminal(STREAM_STDERR));out(32);out(in());'
            'int text[3];int count[1];try_read_line(text,3,count);print_str(text,3);out(10);',
            encoding="utf-8",
        )
        self.compile(source)
        master, slave = pty.openpty()
        payload = "甲🙂".encode()
        try:
            attrs = termios.tcgetattr(slave)
            attrs[3] &= ~termios.ECHO
            termios.tcsetattr(slave, termios.TCSANOW, attrs)
            with subprocess.Popen([str(self.program)], cwd=self.directory,
                                  stdin=slave, stdout=slave, stderr=slave) as process:
                try:
                    os.write(master, payload + b"\n")
                    output = bytearray()
                    deadline = time.monotonic() + 5
                    expected = b"111 " + payload + b"\r\n"
                    while len(output) < len(expected):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not select.select([master], [], [], remaining)[0]:
                            self.fail(f"pseudoterminal output timed out: {bytes(output)!r}")
                        output.extend(os.read(master, 4096))
                    self.assertEqual(process.wait(timeout=5), 0)
                    self.assertEqual(output, expected)
                finally:
                    if process.poll() is None:
                        process.kill()
        finally:
            os.close(master)
            os.close(slave)

    def test_bulk_text_preserves_unicode_prefix_and_nul_termination(self):
        source = self.directory / "text-output.y"
        source.write_text(
            '#include <stdio.y>\n'
            'int text[260];text[0]=65;text[1]=0;text[2]=120;print_str(text,3);'
            'int i;for(i=0;i<257;i++){text[i]=20013;}'
            'text[257]=128578;text[258]=55296;text[259]=90;'
            'print_error(text,260);out(88);',
            encoding="utf-8",
        )
        self.compile(source)
        vm = self.cli(source, "-o", self.directory / "output-text.ir")
        for result in (vm, self.run_native()):
            self.assertEqual((result.returncode, result.stdout), (1, b"A"), result.stderr)
            prefix = ("中" * 257 + "🙂").encode()
            self.assertTrue(result.stderr.startswith(prefix), result.stderr)
            self.assertIn(b"invalid Unicode character", result.stderr[len(prefix):])

    def test_terminal_objects_separate_standard_output_and_error(self):
        source = self.directory / "terminal-object.y"
        source.write_text(
            '#include <terminal.y>\n'
            'Terminal text;text.init(STREAM_STDOUT);Terminal errors;errors.init(STREAM_STDERR);'
            'int prompt[8]="输入";text.write(prompt,2);text.flush();'
            'int notice[8]="诊断";errors.write_line(notice,2);'
            'int response[8];int size[1];text.try_read_line(response,8,size);'
            'text.write_line(response,size[0]);int number[1];text.try_read_int(number);'
            'text.write_int(number[0]);out(32);errors.write_int(-9223372036854775808);'
            'outnum(text.input_is_terminal());outnum(errors.output_is_terminal());',
            encoding="utf-8",
        )
        data = "中🙂\r\n42\n".encode()
        expected = (0, "输入中🙂\n42 00".encode(), "诊断\n-9223372036854775808".encode())
        self.compile(source)
        for result in (self.cli(source, "-o", self.directory / "terminal-object.ir", stdin=data),
                       self.run_native(data)):
            self.assertEqual((result.returncode, result.stdout, result.stderr), expected)

    def test_redirected_streams_are_not_terminals(self):
        source = self.directory / "terminal-streams.y"
        source.write_text(
            '#include <stdio.y>\n'
            'outnum(is_terminal(STREAM_STDIN));'
            'outnum(is_terminal(STREAM_STDOUT));'
            'outnum(is_terminal(STREAM_STDERR));out(32);'
            'outnum(is_terminal(-1));out(32);outnum(is_terminal(3));',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "terminal-streams.ir"), b"000 -1 -1")
        self.compile(source)
        self.assert_run(self.run_native(), b"000 -1 -1")

    def test_raw_terminal_services_observe_live_register_addresses(self):
        cases = (
            ("integer-pc", "MOV %0 -5\nSYS 28\nOUT 88\nEXIT 0\nOUT 65\n", b"3\n", b"A"),
            ("line-pc", "MOV %0 -5\nMOV %1 2\nMOV %2 3\nSYS 26\nOUT 88\nEXIT 0\n"
                        "NOP\nNOP\nOUT 66\nOUTNUM %3\n", b"\x07\n", b"B1"),
            ("frame", "MOV %0 -3\nSYS 28\nMOV $0 67\nOUT %10\n", b"10\n", b"C"),
            ("write-pc", "MOV %0 -5\nMOV %1 1\nMOV %2 1\n" + "NOP\n" * 62 + "SYS 27\n", b"", b"A"),
        )
        for name, instructions, stdin, expected in cases:
            with self.subTest(case=name):
                source = self.directory / f"{name}.ir"
                source.write_text(instructions, encoding="utf-8")
                self.assert_run(self.cli(source, "--from-ir", stdin=stdin), expected)
                self.compile(source, "--from-ir")
                self.assert_run(self.run_native(stdin=stdin), expected)

    def test_terminal_rejects_invalid_integer_destination_without_consuming_stdin(self):
        source = self.directory / "terminal-int-span.ir"
        source.write_text(
            "MOV %0 100000\nMOV %7 77\n"
            "SYS 28\nOUTNUM EAX\nOUT 32\nOUTNUM %7\nOUT 32\n"
            "MOV %0 -8\nSYS 28\nOUTNUM EAX\nOUT 32\nOUTNUM %7\nOUT 32\n"
            "MOV %0 7\nSYS 28\nOUTNUM EAX\nOUT 32\nOUTNUM %7\nOUT 32\n"
            "SYS 28\nOUTNUM EAX\nOUT 32\nOUTNUM %7\nOUT 32\n"
            "SYS 28\nOUTNUM EAX\nOUT 32\nOUTNUM %7\n",
            encoding="utf-8",
        )
        stdin = b"\t-9223372036854775808\r\n9223372036854775808"
        expected = b"0 77 0 77 1 -9223372036854775808 0 -9223372036854775808 -1 -9223372036854775808"
        self.assert_run(self.cli(source, "--from-ir", stdin=stdin), expected)
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_terminal_rejects_invalid_line_span_without_consuming_stdin(self):
        source = self.directory / "terminal-line-span.ir"
        source.write_text(
            "MOV %0 99998\nMOV %1 3\nMOV %2 7\nMOV %7 77\nMOV %99998 88\n"
            "SYS 26\nOUTNUM EAX\nOUT %99998\nOUTNUM %7\nOUT 32\n"
            "MOV %1 2\nMOV %2 100000\n"
            "SYS 26\nOUTNUM EAX\nOUT %99998\nOUTNUM %7\nOUT 32\n"
            "MOV %2 7\nSYS 26\nOUTNUM EAX\nOUT %99998\nOUTNUM %7\nOUT 32\n"
            "IN EAX\nOUT EAX\n",
            encoding="utf-8",
        )
        stdin = b"A\r\nB"
        expected = b"-2X77 -2X77 1A1 B"
        self.assert_run(self.cli(source, "--from-ir", stdin=stdin), expected)
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(stdin=stdin), expected)

    def test_terminal_read_line_can_mix_single_character_reads(self):
        source = self.directory / "terminal-line.y"
        source.write_text(
            '#include <stdio.y>\n'
            'int text[5];text[0]=88;int count[1];count[0]=9;'
            'outnum(try_read_line(text,0,count));out(text[0]);outnum(count[0]);out(32);'
            'outnum(try_read_line(text,5,count));outnum(count[0]);'
            'out(text[0]);out(text[1]);out(text[2]);out(32);'
            'out(read_char());out(32);'
            'outnum(try_read_line(text,1,count));outnum(count[0]);outnum(text[0]);out(32);'
            'outnum(try_read_line(text,5,count));outnum(count[0]);outnum(text[0]);',
            encoding="utf-8",
        )
        data = b"A\0B\r\nCY\r"
        expected = b"-2X9 13A\0B C 000 -100"
        self.assert_run(self.cli(source, "-o", self.directory / "terminal-line.ir", stdin=data), expected)
        self.compile(source)
        self.assert_run(self.run_native(data), expected)

    def test_file_read_line_consumes_truncation_and_preserves_nul(self):
        data = self.directory / "line-data"
        data.write_bytes("甲🙂long\r\n\nX\0\rZ\nY".encode("utf-8") + b"\xff")
        source = self.directory / "file-line.y"
        source.write_text(
            '#include <file.y>\n#include <process.y>\n'
            'File file;file.init();int name[16]="line-data";'
            'if(file.open(name,9,FILE_READ)!=0){exit_process(3);}'
            'int text[5];int size[1];int n;int i;int capacity;'
            'for(i=0;i<6;i++){'
            'capacity=5;if(i==0){capacity=3;}if(i==5){capacity=0;}'
            'n=file.try_read_line(text,capacity,size);'
            'outnum(n);out(58);outnum(size[0]);out(10);'
            'int j;for(j=0;j<size[0];j++){out(text[j]);}'
            'out(10);}'
            'file.close();outnum(file.try_read_line(text,5,size));',
            encoding="utf-8",
        )
        expected = ("0:2\n甲🙂\n1:0\n\n1:4\nX\0\rZ\n-3:1\nY\n-1:0\n\n-2:0\n\n-4").encode()
        self.assert_run(self.cli(source, "-o", self.directory / "file-line.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_thread_group_preserves_order_and_reuses_slots_after_shared_deadline(self):
        source = self.directory / "thread-group.y"
        source.write_text(
            '#include <thread_group.y>\n#include <process.y>\n'
            'Semaphore permit;if(permit.init(0)!=0){exit_process(1);}'
            'int square(int value){if(permit.acquire_for(3000)!=1){return -1;}return value*value;}'
            'ThreadGroup group;group.init();int result[1];result[0]=99;'
            'if(group.start(&square,2)!=0 || group.start(&square,4)!=1 || group.start(&square,6)!=2 ||'
            'group.size()!=3 || group.pending_count()!=3){exit_process(2);}'
            'int start;start=monotonic_millis();'
            'if(group.wait_for(30)!=1 || monotonic_millis()-start<15 || group.pending_count()!=3 ||'
            'group.result(0,result)!=1 || result[0]!=99 || group.clear()!=(-1)){exit_process(3);}'
            'if(permit.release()!=0 || permit.release()!=0 || permit.release()!=0 || group.wait_for(2000)!=0 ||'
            'group.pending_count()!=0){exit_process(4);}'
            'int i;for(i=0;i<3;i++){if(group.result(i,result)!=0){exit_process(5);}outnum(result[0]);out(32);}'
            'if(group.clear()!=0 || group.size()!=0 || group.status(0)!=(-1) || group.start(&square,7)!=0 ||'
            'permit.release()!=0 || group.wait()!=0 || group.result(0,result)!=0 || permit.close()!=0){exit_process(6);}'
            'outnum(result[0]);\n',
            encoding="utf-8",
        )
        expected = b"4 16 36 49"
        self.assert_run(self.cli(source, "-o", self.directory / "group.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_thread_group_retains_successful_results_alongside_worker_faults(self):
        source = self.directory / "group-fault.y"
        source.write_text(
            '#include <thread_group.y>\n#include <process.y>\n'
            'int divide(int value){return 100/value;}'
            'ThreadGroup group;group.init();'
            'if(group.start(&divide,0)!=0 || group.start(&divide,4)!=1 || group.wait()!=0 ||'
            'group.pending_count()!=0){exit_process(1);}'
            'int result[1];result[0]=99;'
            'if(group.status(0)!=(-2) || group.result(0,result)!=(-2) || result[0]!=99 ||'
            'group.result(1,result)!=0){exit_process(2);}'
            'outnum(result[0]);if(group.clear()!=0){exit_process(3);}\n',
            encoding="utf-8",
        )
        self.compile(source)
        for result in (self.cli(source, "-o", self.directory / "group-fault.ir"), self.run_native()):
            self.assertEqual((result.returncode, result.stdout), (0, b"25"), result.stderr)
            self.assertEqual(result.stderr.count(b"division by zero"), 1)

    def test_timed_join_waits_preserves_live_handle_and_reaps_completed_worker(self):
        source = self.directory / "join_for.y"
        source.write_text(
            '#include <thread.y>\n#include <system.y>\n#include <process.y>\n'
            'Semaphore permit;if(permit.init(0)!=0){exit_process(1);}'
            'int task(int answer){if(permit.acquire_for(3000)!=1){return -8;}'
            'sleep_millis(25);return answer;}'
            'Thread worker;worker.init();if(worker.start(&task,65)!=0){exit_process(2);}'
            'int result[1];result[0]=88;int handle;handle=worker.id();'
            'if(worker.join_for(result,-1)!=(-1) || worker.join_for(result,2147483648)!=(-1) ||'
            'worker.join_for(result,0)!=1 || worker.id()!=handle || result[0]!=88){exit_process(3);}'
            'int start;start=monotonic_millis();'
            'if(worker.join_for(result,30)!=1 || worker.id()!=handle || result[0]!=88 ||'
            'monotonic_millis()-start<15){exit_process(4);}'
            'if(permit.release()!=0){exit_process(5);}'
            'start=monotonic_millis();'
            'if(worker.join_for(result,3000)!=0 || result[0]!=65 || worker.id()!=0 ||'
            'monotonic_millis()-start>=2000){exit_process(6);}'
            'if(worker.join_for(result,0)!=(-1) || permit.close()!=0){exit_process(7);}'
            'out(result[0]);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "join-for.ir"), b"A")
        self.compile(source)
        self.assert_run(self.run_native(), b"A")

    def test_try_join_polling_preserves_destination_until_completion(self):
        source = self.directory / "try_join.y"
        source.write_text(
            '#include <thread.y>\n#include <system.y>\n#include <process.y>\n'
            'Semaphore permit;if(permit.init(0)!=0){exit_process(1);}'
            'int task(int answer){if(permit.acquire_for(2000)!=1){return -8;}return answer;}'
            'Thread worker;worker.init();if(worker.start(&task,65)!=0){exit_process(2);}'
            'int result[1];result[0]=88;'
            'if(worker.try_join(result)!=1||result[0]!=88){exit_process(3);}'
            'if(permit.release()!=0){exit_process(4);}'
            'int deadline;deadline=monotonic_millis()+2000;'
            'int code;code=worker.try_join(result);'
            'while(code==1 && monotonic_millis()<deadline){sleep_millis(1);code=worker.try_join(result);}'
            'if(code!=0||result[0]!=65||worker.try_join(result)!=-1){exit_process(5);}'
            'out(result[0]);if(permit.close()!=0){exit_process(6);}',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "try_join.ir"), b"A")
        self.compile(source)
        self.assert_run(self.run_native(), b"A")

    def test_barriers_reuse_generations_and_break_on_timeout_or_cancellation(self):
        source = self.directory / "barrier.y"
        source.write_text(
            '#include <thread.y>\n#include <process.y>\n'
            'Barrier cycle;AtomicInt leaders;'
            'if(cycle.init(3)!=0 || leaders.init(0)!=0){exit_process(2);}'
            'int repeat(int round_limit){'
            'int i;int status;int result[1];'
            'for(i=0;i<round_limit;i++){status=cycle.wait_for(1200);'
            'if(status<0){return status;}if(status==1){leaders.add(1,result);}}'
            'return round_limit;}'
            'Thread a;Thread b;Thread c;a.init();b.init();c.init();'
            'if(a.start(&repeat,12)!=0 || b.start(&repeat,12)!=0 || c.start(&repeat,12)!=0){exit_process(3);}'
            'int value[1];'
            'if(a.join(value)!=0 || value[0]!=12 || b.join(value)!=0 || value[0]!=12 ||'
            'c.join(value)!=0 || value[0]!=12){exit_process(4);}'
            'leaders.load(value);outnum(value[0]);out(32);'
            'outnum(cycle.close());outnum(leaders.close());out(10);'
            'Barrier gate;Semaphore started;'
            'outnum(gate.init(2));out(32);started.init(0);'
            'outnum(gate.wait_for(-2));out(32);'
            'outnum(gate.wait_for(10));out(32);outnum(gate.wait_for(0));out(32);'
            'outnum(gate.reset());out(32);'
            'int pending(int unused){started.release();return gate.wait();}'
            'if(a.start(&pending,0)!=0 || started.acquire_for(1200)!=1){exit_process(5);}'
            'outnum(gate.cancel());out(32);outnum(a.join(value));outnum(value[0]);out(32);'
            'outnum(gate.reset());outnum(gate.close());outnum(started.close());out(32);'
            'Barrier single;outnum(single.init(1));outnum(single.wait_for(0));'
            'outnum(single.wait());outnum(single.close());',
            encoding="utf-8",
        )
        expected = b"12 00\n0 -1 -2 -3 0 0 0-3 000 0110"
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_channel_batch_shares_fifo_with_scalar_and_preserves_unused_cells(self):
        source = self.directory / "batch.y"
        source.write_text(
            '#include <thread.y>\n'
            'IntChannel pipe;outnum(pipe.init(4));out(32);'
            'int data[6];int received[6];int i;'
            'for(i=0;i<6;i++){data[i]=(i+1)*11;received[i]=77;}'
            'outnum(pipe.try_receive_batch(received,0,6));out(32);'
            'outnum(pipe.send_batch(data,0,6));outnum(pipe.try_send(99));out(32);'
            'outnum(pipe.try_receive_batch(received,2,2));out(32);'
            'for(i=0;i<6;i++){outnum(received[i]);out(32);}'
            'outnum(pipe.send(50));outnum(pipe.send_batch(data,4,2));outnum(pipe.seal());out(32);'
            'outnum(pipe.try_receive_batch(received,0,6));out(32);'
            'for(i=0;i<6;i++){outnum(received[i]);out(32);}'
            'outnum(pipe.try_receive_batch(received,0,6));out(32);'
            'outnum(pipe.send_batch(data,0,1));out(32);'
            'outnum(pipe.try_receive_batch(received,-1,1));out(32);'
            'outnum(pipe.try_receive_batch(received,9223372036854775807,1));out(32);'
            'outnum(pipe.try_receive_batch(received,0,0));out(32);'
            'outnum(pipe.close());',
            encoding="utf-8",
        )
        expected = b"0 -2 40 2 77 77 11 22 77 77 110 4 33 44 50 55 77 77 0 -1 -1 -1 -1 0"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_timed_channel_operations_preserve_order_and_distinguish_timeout_from_end(self):
        source = self.directory / "timed_channel.y"
        source.write_text(
            '#include <thread.y>\n#include <process.y>\n'
            'IntChannel channel;if(channel.init(1)!=0){exit_process(1);}'
            'int send_and_seal(int value){'
            '    if(channel.send_for(value,2000)!=1){return -7;}'
            '    return channel.seal();'
            '}'
            'int item[1];item[0]=55;'
            'if(channel.receive_for(item,0)!=-2||item[0]!=55){exit_process(2);}'
            'if(channel.receive_for(item,15)!=-2||item[0]!=55){exit_process(3);}'
            'if(channel.send_for(65,-1)!=-1||channel.receive_for(item,2147483648)!=-1){exit_process(4);}'
            'if(channel.send_for(65,0)!=1||channel.send_for(88,15)!=0){exit_process(5);}'
            'Thread worker;worker.init();if(worker.start(&send_and_seal,66)!=0){exit_process(6);}'
            'if(channel.receive_for(item,2000)!=1){exit_process(7);}out(item[0]);'
            'if(channel.receive_for(item,2000)!=1){exit_process(8);}out(item[0]);'
            'if(channel.receive_for(item,2000)!=0||item[0]!=66){exit_process(9);}'
            'if(channel.send_for(67,100)!=-1){exit_process(10);}'
            'int joined[1];if(worker.join(joined)!=0||joined[0]!=0){exit_process(11);}'
            'if(channel.close()!=0){exit_process(12);}',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "timed_channel.ir"), b"AB")
        self.compile(source)
        self.assert_run(self.run_native(), b"AB")

    def test_framed_tcp_retries_partial_frames_and_detects_truncation(self):
        source = self.directory / "framed.y"
        source.write_text(
            '#include <framed_tcp.y>\n#include <thread.y>\n#include <process.y>\n'
            'int address[46]="127.0.0.1";AtomicInt port;port.init(0);'
            'Semaphore listening;listening.init(0);Semaphore prefix;prefix.init(0);'
            'Semaphore resume;resume.init(0);'
            'int server(int ignored){'
            'TcpListener listener;listener.init();TcpStream raw;raw.init();'
            'if(listener.listen(address,9,0)!=0 || listener.set_accept_timeout(1600)!=0){return -10;}'
            'port.store(listener.local_port());listening.release();'
            'if(raw.adopt(listener.accept())!=0 || raw.set_read_timeout(1600)!=0){return -11;}'
            'int bytes[4096];int count[1];bytes[0]=0;bytes[1]=0;'
            'if(raw.send_all(bytes,2)!=2){return -12;}prefix.release();'
            'if(resume.acquire_for(1600)!=1){return -13;}'
            'bytes[0]=0;bytes[1]=3;bytes[2]=65;bytes[3]=66;bytes[4]=67;'
            'if(raw.send_all(bytes,5)!=5){return -14;}'
            'if(raw.read_exact(bytes,4,count)!=1 || bytes[0]+bytes[1]+bytes[2]+bytes[3]!=0){return -15;}'
            'if(raw.read_exact(bytes,4,count)!=1 || bytes[0]!=0 || bytes[1]!=0 || bytes[2]!=16 || bytes[3]!=0){return -16;}'
            'if(raw.read_exact(bytes,4096,count)!=1 || count[0]!=4096){return -17;}'
            'int i;for(i=0;i<4096;i++){if(bytes[i]!=i%256){return -18;}}'
            'bytes[0]=0;bytes[1]=0;bytes[2]=0;bytes[3]=4;bytes[4]=88;'
            'if(raw.send_all(bytes,5)!=5 || raw.close()!=0){return -19;}'
            'return 9;}'
            'Thread worker;worker.init();'
            'if(worker.start(&server,0)!=0 || listening.acquire_for(1600)!=1){exit_process(2);}'
            'int result[1];port.load(result);FramedTcpStream link;link.init();'
            'if(link.connect(address,9,result[0])!=0 || prefix.acquire_for(1600)!=1){exit_process(3);}'
            'link.set_read_timeout(20);int data[16];data[0]=88;result[0]=77;'
            'outnum(link.receive_frame(data,16,result));outnum(result[0]);outnum(data[0]);out(32);'
            'resume.release();link.set_read_timeout(1600);'
            'outnum(link.receive_frame(data,2,result));outnum(result[0]);outnum(data[0]);out(32);'
            'outnum(link.receive_frame(data,16,result));outnum(result[0]);'
            'out(data[0]);out(data[1]);out(data[2]);out(32);'
            'outnum(link.send_frame(data,0));out(32);int large[4096];int i;'
            'for(i=0;i<4096;i++){large[i]=i%256;}'
            'large[4095]=-1;outnum(link.prepare_frame(large,4096));'
            'large[4095]=255;outnum(link.prepare_frame(large,4096));'
            'outnum(link.prepare_frame(data,3));outnum(link.flush_frame());'
            'outnum(link.flush_frame());out(32);'
            'outnum(link.receive_frame(data,16,result));outnum(result[0]);out(data[0]);out(32);'
            'outnum(link.receive_frame(data,16,result));out(32);'
            'outnum(worker.join(result));outnum(result[0]);outnum(link.close());',
            encoding="utf-8",
        )
        expected = b"-27788 -37788 13ABC 1 -10-110 -43A -4 090"
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_tcp_workers_isolate_sockets_and_clean_files_on_failure(self):
        source = self.directory / "worker_tcp.y"
        source.write_text(
            '#include <file.y>\n#include <net.y>\n#include <thread.y>\n#include <process.y>\n'
            'int address[46]="127.0.0.1";'
            'TcpListener outside;outside.init();'
            'if(outside.listen(address,9,0)!=0){exit_process(2);}'
            'Semaphore ready;ready.init(0);AtomicInt port;port.init(0);'
            'int serve(int fault){'
            '    TcpListener server;server.init();'
            '    if(server.listen(address,9,0)!=0 || server.set_accept_timeout(1200)!=0){return -1;}'
            '    if(outside.close()!=-1){return -2;}'
            '    File transcript;transcript.init();int name[8]="记录甲";'
            '    if(fault!=0){name[2]=20057;}'
            '    if(transcript.open(name,3,FILE_REPLACE)!=0){return -3;}'
            '    port.store(server.local_port());ready.release();'
            '    TcpStream peer;peer.init();if(peer.adopt(server.accept())!=0){return -4;}'
            '    int bytes[4];int read[1];peer.set_read_timeout(1200);'
            '    if(peer.read_exact(bytes,2,read)!=1 || transcript.write(bytes,2)!=2){return -5;}'
            '    bytes[0]+=fault;if(peer.send_all(bytes,2)!=2){return -6;}'
            '    if(fault!=0){return 1/(fault-1);}'
            '    return 9;'
            '}'
            'Thread worker;worker.init();int published[1];int status[1];'
            'int i;for(i=0;i<2;i++){'
            '    if(worker.start(&serve,i)!=0 || ready.acquire_for(1800)!=1){exit_process(3);}'
            '    port.load(published);TcpStream client;client.init();int bytes[4]="AB";int read[1];'
            '    if(client.connect(address,9,published[0])!=0){exit_process(4);}'
            '    client.set_read_timeout(1200);'
            '    if(client.send_all(bytes,2)!=2 || client.read_exact(bytes,2,read)!=1){exit_process(5);}'
            '    out(bytes[0]);out(bytes[1]);client.close();'
            '    status[0]=77;outnum(worker.join(status));outnum(status[0]);'
            '    outnum(client.connect(address,9,published[0]));out(32);'
            '}'
            'if(outside.local_port()<=0 || outside.close()!=0){exit_process(6);}'
            'ready.close();port.close();',
            encoding="utf-8",
        )
        self.compile(source, "-O0")
        for launch in (lambda: self.cli(source), self.run_native):
            paths = [self.directory / name for name in ("记录甲", "记录乙")]
            for path in paths:
                path.unlink(missing_ok=True)
            result = launch()
            self.assertEqual((result.returncode, result.stdout), (0, b"AB09-1 BB-277-1 "), result.stderr)
            self.assertEqual(result.stderr.count(b"division by zero"), 1)
            self.assertEqual([path.read_bytes() for path in paths], [b"AB", b"AB"])

    def test_workers_use_and_close_private_filesystem_handles(self):
        (self.directory / "parent.txt").write_bytes(b"AB")
        source = self.directory / "worker_files.y"
        source.write_text(
            '#include <file.y>\n#include <thread.y>\n#include <process.y>\n'
            'int rootName[16]="parent.txt";int rootFile;'
            'rootFile=file_open(rootName,10,FILE_READ);'
            'int write_on_worker(int fault){'
            '    int name[8]="结果甲";if(fault!=0){name[2]=20057;}'
            '    int handle;handle=file_open(name,3,FILE_REPLACE);'
            '    if(handle<=0 || handle==rootFile || file_read_char(rootFile)!=-3){return -9;}'
            '    int bytes[8]="ok";if(file_write(handle,bytes,2)!=2){return -8;}'
            '    Directory directory;directory.init();int here[2]=".";'
            '    if(directory.open(here,1)!=0){return -7;}'
            '    int entry[256];int kind[1];if(directory.read(entry,256,kind)<=0){return -6;}'
            '    if(fault!=0){return 1/(fault-1);}'
            '    return handle;'
            '}'
            'Thread one;Thread two;one.init();two.init();'
            'if(one.start(&write_on_worker,0)!=0||two.start(&write_on_worker,1)!=0){exit_process(2);}'
            'int completed[1];int failed[1];failed[0]=37;'
            'if(one.join(completed)!=0 || completed[0]<=0 || two.join(failed)!=-2){exit_process(3);}'
            'if(failed[0]!=37 || file_read_char(completed[0])!=-3){exit_process(4);}'
            'out(file_read_char(rootFile));file_close(rootFile);',
            encoding="utf-8",
        )
        self.compile(source)
        for launch in (lambda: self.cli(source, "-o", self.directory / "worker_files.ir"), self.run_native):
            paths = [self.directory / name for name in ("结果甲", "结果乙")]
            for path in paths:
                path.unlink(missing_ok=True)
            result = launch()
            self.assertEqual((result.returncode, result.stdout), (0, b"A"), result.stderr)
            self.assertIn(b"division by zero", result.stderr)
            self.assertEqual([path.read_bytes() for path in paths], [b"ok", b"ok"])

    def test_vm_classifies_windows_junction_metadata_as_other(self):
        def entry(name, flags):
            return SimpleNamespace(name=name, stat=lambda **_: SimpleNamespace(
                st_mode=stat.S_IFDIR, st_file_attributes=flags))

        services = SystemServices()
        records = [entry("junction", stat.FILE_ATTRIBUTE_REPARSE_POINT), entry("directory", 0)]
        services.directories[1] = [iter(records), None]
        memory = [0] * MEMORY_SIZE
        with patch("src.vm.system.sys", SimpleNamespace(platform="win32")):
            self.assertEqual(services._directory_call(12, memory, (1, 10, 20, 40)), 8)
            self.assertEqual(memory[40], 3)
            self.assertEqual(services._directory_call(12, memory, (1, 10, 20, 40)), 9)
            self.assertEqual(memory[40], 2)

    @unittest.skipUnless(sys.platform == "win32", "requires a Windows drive-relative path")
    def test_drive_relative_directory_uses_the_current_directory_on_that_drive(self):
        drive = self.directory.drive
        if len(drive) != 2 or drive[1] != ":":
            self.skipTest("temporary directory is not on a drive-letter path")
        (self.directory / "yc-drive-entry-773").touch()
        source = self.directory / "drive_relative.y"
        source.write_text(
            '#include <file.y>\n#include <system.y>\n#include <string.y>\n'
            'int drive[8];int length;length=read_arg(0,drive,8);'
            'int name[256];int kind[1];int marker[32]="yc-drive-entry-773";'
            'Directory directory;directory.init();'
            'if(directory.open(drive,length)!=0){exit_process(2);}'
            'int size;int found;found=0;size=directory.read(name,256,kind);'
            'while(size>0){'
            'if(size==18 && string_find(name,size,marker,18)==0 && kind[0]==PATH_FILE){found=1;}'
            'size=directory.read(name,256,kind);}'
            'outnum(found);directory.close();',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, f"--arg={drive}"), b"1")
        self.compile(source)
        executed = subprocess.run([str(self.program), drive], cwd=self.directory,
                                  capture_output=True, timeout=5)
        self.assert_run(executed, b"1")

    def test_directory_iterates_unicode_entries_and_retries_small_buffers(self):
        directory = self.directory / "样本🙂"
        directory.mkdir()
        (directory / "报告🙂.txt").write_bytes(b"temporary test")
        (directory / "目录").mkdir()
        source = self.directory / "directory.y"
        source.write_text(
            '#include <file.y>\n#include <stdio.y>\n'
            'Directory dir;dir.init();int path[8]="样本🙂";int empty[8]="空目录";'
            'int name[16];name[0]=88;int kind[1];kind[0]=99;'
            'outnum(dir.open(path,3));out(32);outnum(dir.open(path,3));out(32);'
            'outnum(dir.read(name,1,kind));out(name[0]);outnum(kind[0]);out(10);'
            'int n;n=dir.read(name,16,kind);while(n>0){'
            'outnum(kind[0]);out(32);print_str(name,n);out(10);'
            'n=dir.read(name,16,kind);}'
            'outnum(n);outnum(dir.close());out(32);outnum(dir.remove_empty(path,3));out(32);'
            'outnum(dir.create(empty,3));outnum(dir.create(empty,3));'
            'outnum(dir.remove_empty(empty,3));outnum(dir.remove_empty(empty,3));',
            encoding="utf-8",
        )
        vm = self.cli(source, "-o", self.directory / "directory.ir")
        self.compile(source)
        for result in (vm, self.run_native()):
            self.assertEqual((result.returncode, result.stderr), (0, b""))
            lines = result.stdout.decode("utf-8").splitlines()
            self.assertEqual(lines[0], "0 -1 -2X99")
            self.assertEqual(set(lines[1:-1]), {"1 报告🙂.txt", "2 目录"})
            self.assertEqual(lines[-1], "00 -1 0-10-1")
        self.assertFalse((self.directory / "空目录").exists())

    def test_exclusive_file_creation_has_only_one_worker_winner(self):
        source = self.directory / "exclusive.y"
        source.write_text(
            '#include <file.y>\n#include <thread.y>\n#include <process.y>\n'
            'Semaphore start;start.init(0);AtomicInt winner;winner.init(-1);'
            'int path[16]="创建🙂";'
            'int attempt(int number){'
            'if(start.acquire_for(1500)!=1){return -1;}'
            'File file;file.init();if(file.open(path,3,FILE_CREATE_NEW)!=0){return 0;}'
            'int marker[1];marker[0]=65+number;'
            'if(file.write(marker,1)!=1 || file.seek(0,SEEK_START)!=0){return -2;}'
            'if(file.read_char()!=marker[0] || file.close()!=0){return -3;}'
            'winner.store(number);return 1;}'
            'int threads[8];int i;'
            'for(i=0;i<8;i++){threads[i]=thread_start(&attempt,i);if(threads[i]<=0){exit_process(2);}}'
            'for(i=0;i<8;i++){start.release();}'
            'int result[1];int count;count=0;'
            'for(i=0;i<8;i++){if(thread_join(threads[i],result)!=0 || result[0]<0){exit_process(3);}'
            'count+=result[0];}'
            'outnum(count);out(32);winner.load(result);'
            'File file;file.init();outnum(file.open(path,3,FILE_CREATE_NEW));out(32);'
            'if(file.open(path,3,FILE_READ)!=0){exit_process(4);}'
            'if(file.read_char()!=65+result[0]){exit_process(5);}'
            'outnum(file.close());winner.close();start.close();',
            encoding="utf-8",
        )
        self.compile(source, "-O0")
        for launch in (lambda: self.cli(source), self.run_native):
            target = self.directory / "创建🙂"
            target.unlink(missing_ok=True)
            self.assert_run(launch(), b"1 -1 0")
            self.assertIn(target.read_bytes(), [bytes([65 + i]) for i in range(8)])

    def test_file_replace_and_remove_paths_keep_destination_on_failure(self):
        source = self.directory / "change_file.y"
        source.write_text(
            '#include <file.y>\n'
            'int draft[16]="暂存🙂";int final_path[16]="目标🙂";int folder[16]="目录";'
            'int invalid[2];invalid[0]=88;invalid[1]=0;'
            'File file;file.init();'
            'outnum(file.replace_path(draft,3,invalid,2));out(32);'
            'outnum(file_path_kind(draft,3));out(32);'
            'outnum(file.replace_path(draft,3,final_path,3));out(32);'
            'outnum(file.replace_path(draft,3,final_path,3));out(32);'
            'outnum(file.open(final_path,3,FILE_READ));out(file.read_char());file.close();out(32);'
            'outnum(file.remove_path(folder,2));out(32);'
            'outnum(file.remove_path(final_path,3));out(32);'
            'outnum(file.remove_path(final_path,3));',
            encoding="utf-8",
        )
        self.compile(source)
        for launch in (lambda: self.cli(source), self.run_native):
            draft = self.directory / "暂存🙂"
            final_path = self.directory / "目标🙂"
            folder = self.directory / "目录"
            folder.mkdir(exist_ok=True)
            draft.write_bytes(b"new")
            final_path.write_bytes(b"old")
            self.assert_run(launch(), b"-1 1 0 -1 0n -1 0 -1")
            self.assertTrue(folder.is_dir())
            self.assertFalse(draft.exists())
            self.assertFalse(final_path.exists())

    def test_atomic_file_preserves_previous_contents_and_retries_publication(self):
        source = self.directory / "atomic.y"
        source.write_text(
            '#include <atomic_file.y>\n'
            'int path[16]="目录/结果";int retry[16]="目录/重试";'
            'int first_bytes[4]="AB";int other[4]="NO";'
            'int first_byte(int path[16],int length){'
            'File input;input.init();int result;result=-1;'
            'if(input.open(path,length,FILE_READ)==0){result=input.read_char();input.close();}'
            'return result;}'
            'AtomicFile first;first.init();AtomicFile second;second.init();'
            'outnum(first.begin(path,5));outnum(second.begin(path,5));'
            'outnum(first.write(first_bytes,2));outnum(second.write(other,2));'
            'out(first_byte(path,5));out(32);'
            'outnum(first.commit());outnum(second.abort());outnum(second.abort());'
            'out(first_byte(path,5));out(32);'
            'outnum(first.begin(retry,5));outnum(first.write(other,2));'
            'outnum(directory_create(retry,5));outnum(first.commit());'
            'outnum(first.write(first_bytes,2));outnum(directory_remove(retry,5));'
            'outnum(first.commit());out(first_byte(retry,5));',
            encoding="utf-8",
        )
        folder = self.directory / "目录"
        folder.mkdir()
        self.compile(source, "-O0")
        for launch in (lambda: self.cli(source), self.run_native):
            (folder / "结果").write_bytes(b"old")
            (folder / "重试").unlink(missing_ok=True)
            self.assert_run(launch(), b"0022o 000A 020-1-100N")
            self.assertEqual({path.name for path in folder.iterdir()}, {"结果", "重试"})
            self.assertEqual((folder / "结果").read_bytes(), b"AB")
            self.assertEqual((folder / "重试").read_bytes(), b"NO")

    def test_file_info_preserves_state_for_missing_paths_and_reports_precise_size(self):
        path = self.directory / "资料🙂"
        path.write_bytes(b"recent")
        moment = 1_735_000_000_123_456_700
        os.utime(path, ns=(moment, moment))
        actual = path.stat().st_mtime_ns // 1_000_000
        (self.directory / "目录").mkdir()
        if self.target in LINUX_TARGETS:
            (self.directory / "链接").symlink_to(path)
        source = self.directory / "info.y"
        source.write_text(
            '#include <file.y>\n#include <system.y>\n'
            'int path[8]="资料🙂";int empty[8]="无此";int folder[8]="目录";int link[8]="链接";'
            'FileInfo info;info.init();'
            'outnum(info.read_path(path,3));outnum(info.kind());outnum(info.size());'
            'out(32);outnum(info.modified_millis());out(32);'
            'outnum(info.read_path(empty,2));outnum(info.read_path(path,0));out(32);'
            'outnum(info.kind());outnum(info.size());outnum(info.modified_millis());out(32);'
            'outnum(info.read_path(folder,2));outnum(info.kind());outnum(info.size());'
            'if(host_platform()==2){out(32);outnum(info.read_path(link,2));outnum(info.kind());outnum(info.size());}',
            encoding="utf-8",
        )
        link = " 130" if self.target in LINUX_TARGETS else ""
        expected = f"116 {actual} 0-1 16{actual} 120{link}".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_file_path_kind_matches_unicode_files_and_directories(self):
        (self.directory / "文件 🙂").write_bytes(b"present")
        (self.directory / "目录 🙂").mkdir()
        source = self.directory / "kind.y"
        source.write_text(
            '#include <file.y>\n'
            'int regular[16]="文件 🙂";int directory[16]="目录 🙂";'
            'int missing[16]="missing";int inside[16]="文件 🙂/child";'
            'outnum(file_path_kind(regular,4));out(32);'
            'outnum(file_path_kind(directory,4));out(32);'
            'outnum(file_path_kind(missing,7));out(32);'
            'outnum(file_path_kind(inside,10));out(32);'
            'outnum(file_path_kind(regular,5));out(32);'
            'outnum(file_path_kind(regular,0));',
            encoding="utf-8",
        )
        expected = b"1 2 0 0 -1 -1"
        self.assert_run(self.cli(source, "-o", self.directory / "kind.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_switch_break_respects_branches_and_nested_control_flow(self):
        source = self.directory / "switch-break.y"
        source.write_text(
            "int n;n=0;while(n<3){n++;switch(n){"
            "case 1:continue;out(88);"
            "case 2:if(n==2){break;}out(88);"
            "default:out(66);break;out(88);}"
            "out(67);}"
            "int k;k=1;switch(k){case 1:if(k==0){break;}out(65);default:out(68);}"
            "switch(k){case 1:switch(k){case 1:out(69);break;default:out(88);}"
            "out(70);break;default:out(88);}",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "switch-break.ir"), b"CBCADEF")
        self.compile(source)
        self.assert_run(self.run_native(), b"CBCADEF")

    def test_known_program_counter_targets_preserve_faults_and_output(self):
        source = self.directory / "static-pc.ir"
        cases = (
            ("MOV EAX 65\nJMP EIP\nADD EIP 1\nOUT 88\nOUT EAX\nSUB EIP -1\n"
             "OUT 88\nOUTNUM EIP\nEXIT 0\n", b"A7", 0, b""),
            ("ADD EIP -3\n", b"", 1, b"IR instruction 0: negative jump target"),
            ("ADD EIP 9223372036854775807\n", b"", 1, b"IR instruction 0: integer overflow"),
            ("NOP\nADD EIP 9223372036854775807\n", b"", 1, b"IR instruction 1: integer overflow"),
            ("SUB EIP -9223372036854775808\n", b"", 1, b"IR instruction 0: integer overflow"),
        )
        for ir, output, status, diagnostic in cases:
            with self.subTest(ir=ir):
                source.write_text(ir, encoding="utf-8")
                vm = self.cli(source, "--from-ir")
                self.compile(source, "--from-ir", "-O", "0")
                native = self.run_native()
                self.assertEqual((vm.returncode, vm.stdout, vm.stderr),
                                 (native.returncode, native.stdout, native.stderr))
                self.assertEqual((native.returncode, native.stdout), (status, output))
                self.assertIn(diagnostic, native.stderr)

    def test_grouped_logical_negation_preserves_short_circuit_and_scalar_not(self):
        source = self.directory / "grouped-not.y"
        source.write_text(
            'int visits=0;int tick(int value){visits++;return value;}'
            'if(!(1==2 && tick(5)==5)){out(65);}'
            'if(!(1==1 || tick(5)==5)){out(88);}else{out(66);}'
            'if(!(!(tick(2)==2))){out(67);}'
            'int n;n=0;while(!(n>=3)){n++;}'
            'outnum(visits);outnum(n);if(!0){out(68);}\n',
            encoding="utf-8",
        )
        expected = b"ABC13D"
        exported = self.directory / "grouped-not.ir"
        self.assert_run(self.cli(source, "-o", exported), expected)
        self.assertIn("RF\n", exported.read_text(encoding="utf-8"))
        self.compile(exported, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_mixed_logical_precedence_preserves_short_circuit(self):
        source = self.directory / "logical-precedence.y"
        source.write_text(
            "int calls;int touch(int n){calls++;return n;}"
            "if(0==1 && touch(1)==1 || touch(1)==1){out(65);}"
            "if(1==1 || touch(0)==1 && touch(0)==1){out(66);}"
            "if((1==1 || touch(0)==1) && touch(0)==1){out(88);}"
            "if(0==1 && 1/0==0 || 1==1){out(68);}"
            "outnum(calls);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "logical.ir"), b"ABD2")
        self.compile(source)
        self.assert_run(self.run_native(), b"ABD2")

    def test_scalar_conditions_work_with_loops_and_short_circuit(self):
        source = self.directory / "scalar conditions.y"
        source.write_text(
            'int calls=0;int tick(int value){calls++;return value;}'
            'if(-2){out(65);}if(0 && tick(1)){out(88);}'
            'if(1 || tick(0)){out(66);}if(!tick(0)){out(67);}'
            'int count=0;while(1){count++;if(count>=3){break;}}'
            'while(0){out(88);}for(int i=2;i;i--){out(68);}'
            'if(tick(0)+2){out(69);}outnum(count);outnum(calls);',
            encoding="utf-8",
        )
        expected = b"ABCDDE32"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_condition_values_preserve_short_circuit_and_scalar_arithmetic(self):
        source = self.directory / "condition values.y"
        source.write_text(
            'int calls=0;int touch(int n){calls++;return n;}'
            'int greater(int a,int b){return a>b;}'
            'int value=1==0 && touch(2)>1;outnum(value);'
            'value=greater(3,2) || touch(2)>1;outnum(value);'
            'value=!(3<=2 || touch(1)!=1);outnum(value);'
            'outnum(greater(4,5));outnum(greater(4,4));outnum(calls);'
            'outnum(2+3);outnum(!0);'
            'int echo(int n){return n;}outnum(echo(4>=3 && 0==0));'
            'outnum(!(!(touch(3)>2)));outnum(calls);',
            encoding="utf-8",
        )
        expected = b"0110015-1112"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_byte_buffer_exceeds_vm_cell_limit_and_rejects_partial_writes(self):
        source = self.directory / "byte buffer.y"
        source.write_text(
            '#include <byte_buffer.y>\n'
            'ByteBuffer bytes;bytes.init();'
            'int data[2048];int i;for(i=0;i<2048;i++){data[i]=0;}data[0]=255;data[2047]=42;'
            'outnum(bytes.open(1));out(32);'
            'for(i=0;i<512;i++){if(bytes.append(data,2048)!=2048){out(88);break;}}'
            'outnum(bytes.size());out(32);'
            'data[1]=256;outnum(bytes.write(0,data,2));out(32);'
            'outnum(bytes.append(data,2));out(32);'
            'outnum(bytes.read(0,data,2));out(32);outnum(data[0]);out(32);outnum(data[1]);out(32);'
            'outnum(bytes.read(1048575,data,2));out(32);outnum(data[0]);out(32);'
            'bytes.resize(1048575);bytes.resize(1048576);'
            'bytes.read(1048575,data,1);outnum(data[0]);out(32);'
            'int stale=bytes.handle;outnum(bytes.close());out(32);'
            'outnum(byte_buffer_call(3,stale,0,0,0));out(32);'
            'outnum(bytes.open(BYTE_BUFFER_MAX_BYTES+1));out(32);outnum(bytes.open(0));'
            'bytes.close();',
            encoding="utf-8",
        )
        expected = b"0 1048576 -1 -1 2 255 0 -1 255 0 0 -1 -1 0"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_byte_buffer_handles_are_private_to_their_thread(self):
        source = self.directory / "thread byte buffers.y"
        source.write_text(
            '#include <byte_buffer.y>\n#include <thread.y>\n'
            'int worker(int foreign){'
            'if(byte_buffer_call(3,foreign,0,0,0)!=-1){return -2;}'
            'ByteBuffer own;own.init();if(own.open(12)!=0){return -3;}return own.handle;}'
            'ByteBuffer local;local.init();local.open(0);'
            'Thread task;task.init();outnum(task.start(&worker,local.handle));out(32);'
            'int result[1];outnum(task.join(result));out(32);'
            'outnum(result[0]>0);out(32);outnum(byte_buffer_call(3,result[0],0,0,0));out(32);'
            'outnum(local.close());',
            encoding="utf-8",
        )
        expected = b"0 0 1 -1 0"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_dictionary_rehash_preserves_keys_and_values_in_vm_and_native(self):
        source = ROOT / "tests" / "cases" / "t183_dictionary_growth.y"
        expected = b"19900 105 5 6 -1 1 10"
        self.assert_run(self.cli("run", "--vm", source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_number_buffers_grow_past_vm_memory_and_preserve_typed_cells(self):
        source = self.directory / "number-buffers.y"
        source.write_text(
            '#include <number_buffer.y>\n'
            'IntBuffer ints;outnum(ints.open());out(32);'
            'int chunk[1000];chunk[0]=7;chunk[999]=-9223372036854775808;'
            'int total=0;for(int i=0;i<110;i++){total+=ints.extend(chunk);}'
            'outnum(total);out(32);outnum(ints.length());out(32);'
            'int saved=0;outnum(ints.get(109999,&saved));out(32);outnum(saved);out(32);'
            'int dest[3]=[11,22,33];outnum(ints.read(109999,dest));out(32);outnum(dest[0]);out(32);'
            'outnum(ints.read(109999,slice(dest,1,1)));out(32);outnum(dest[1]);out(32);'
            'outnum(ints.write(110000,[9]));out(32);outnum(ints.read(110000,slice(dest,3,0)));out(32);'
            'outnum(ints.resize(110001));out(32);ints.get(110000,&saved);outnum(saved);out(32);'
            'outnum(ints.close());out(32);outnum(ints.get(0,&saved));out(10);'
            'RealBuffer numbers;outnum(numbers.open(2));out(32);'
            'outnum(numbers.extend([1.25,-0.0]));out(32);'
            'real nan=real_from_bits(0x7ff8_0000_0000_0007);outnum(numbers.append(nan));out(32);'
            'real values[4]=[7.5,7.5,7.5,7.5];outnum(numbers.read(0,slice(values,1,3)));out(32);'
            'outnum(values[0]);out(32);outnum(values[1]);out(32);'
            'outnum(real_bits(values[2])==0x8000_0000_0000_0000);out(32);'
            'outnum(real_bits(values[3])==0x7ff8_0000_0000_0007);out(32);'
            'outnum(numbers.set(0,6));out(32);real first;outnum(numbers.get(0,&first));out(32);'
            'outnum(first);out(32);outnum(numbers.close());',
            encoding="utf-8",
        )
        expected = (
            b"0 110000 110000 1 -9223372036854775808 -1 11 1 -9223372036854775808 -1 0 0 0 0 -1\n"
            b"0 2 1 3 7.5 1.25 1 1 1 1 6 0"
        )
        self.assert_run(self.cli(source, "-o", self.directory / "number-buffers.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_packed_buffer_reads_writes_and_checksums_large_binary_files(self):
        source = self.directory / "packed files.y"
        source.write_text(
            '#include <byte_buffer.y>\n#include <file.y>\n#include <system.y>\n'
            'int path[1024];int length;ByteBuffer bytes;bytes.init();bytes.open(0);'
            'File input;File output;input.init();output.init();'
            'length=read_arg(0,path,1024);if(input.open(path,length,FILE_READ_REGULAR)!=0){exit_process(1);}'
            'length=read_arg(1,path,1024);if(output.open(path,length,FILE_WRITE)!=0){exit_process(2);}'
            'outnum(bytes.append_file(input.handle,1048577));out(32);'
            'outnum(bytes.append_file(input.handle,8));out(32);outnum(bytes.size());out(32);'
            'outnum(bytes.crc32(0,bytes.size()));out(32);outnum(bytes.crc32(bytes.size(),0));out(32);'
            'outnum(bytes.crc32(bytes.size(),1));out(32);'
            'outnum(bytes.append_file(output.handle,8));out(32);'
            'outnum(bytes.write_file(input.handle,0,7));out(32);'
            'outnum(bytes.write_file(output.handle,-1,4));out(32);'
            'outnum(bytes.write_file(output.handle,257,bytes.size()-257));'
            'if(output.close()!=0 || input.close()!=0 || bytes.close()!=0){exit_process(3);}',
            encoding="utf-8",
        )
        payload = bytes(range(256)) * 4096
        original = self.directory / "input.bin"
        original.write_bytes(payload)
        vm_output = self.directory / "vm output.bin"
        native_output = self.directory / "native output.bin"
        expected = f"1048576 0 1048576 {crc32(payload)} 0 -1 -1 -1 -1 1048319".encode()
        self.assert_run(self.cli(source, f"--arg={original}", f"--arg={vm_output}"), expected)
        self.compile(source)
        native = subprocess.run([str(self.program), str(original), str(native_output)], cwd=self.directory,
                                capture_output=True, timeout=10)
        self.assert_run(native, expected)
        self.assertEqual(original.read_bytes(), payload)
        self.assertEqual(vm_output.read_bytes(), payload[257:])
        self.assertEqual(native_output.read_bytes(), payload[257:])

    def test_named_c_adapter_links_from_application_source(self):
        source = self.directory / "native extension.y"
        source.write_text(
            'int scale(int a,int b){asm("NCALL scale_END 2\\n");return EAX;}'
            'extern int sample();extern int host_value();extern int blend(int left,int right);'
            'outnum(scale(8,-3));out(32);outnum(sample());out(32);outnum(host_value()>0);'
            'out(32);outnum(blend(9,3));',
            encoding="utf-8",
        )
        bridge = self.directory / "app adapter.c"
        bridge.write_text(
            '#include <stdint.h>\n'
            '#ifdef _WIN32\n#include <windows.h>\n#endif\n'
            'int64_t y_ext_scale_END(const int64_t *args, int64_t count) {\n'
            '    return count == 2 ? args[0] * 5 + args[1] : -1;\n'
            '}\n'
            'int64_t y_ext_sample(const int64_t *args, int64_t count) {\n'
            '    (void)args;\n'
            '    return count == 0 ? -17 : -1;\n'
            '}\n'
            'int64_t y_ext_blend(const int64_t *args, int64_t count) {\n'
            '    return count == 2 ? args[0] - args[1] : -1;\n'
            '}\n'
            'int64_t y_ext_host_value(const int64_t *args, int64_t count) {\n'
            '    (void)args;\n'
            '    if (count != 0) return -1;\n'
            '#ifdef _WIN32\n'
            '    return GetDoubleClickTime();\n'
            '#else\n'
            '    return 1;\n'
            '#endif\n'
            '}\n',
            encoding="utf-8",
        )
        vm = self.cli(source)
        self.assertEqual(vm.returncode, 1)
        self.assertIn(b"native extension 'scale_END' requires a native target", vm.stderr)
        options = ("--native-source", bridge)
        if self.target == WINDOWS:
            options += ("--native-lib", "user32")
        self.compile(source, *options)
        self.assert_run(self.run_native(), b"37 -17 1 6")

    @unittest.skipUnless(sys.platform == "linux", "requires Linux shared-library runtime paths")
    def test_linux_native_program_can_move_with_its_dynamic_library(self):
        bundle = self.directory / "bundle"
        libraries = bundle / "libs, shared"
        libraries.mkdir(parents=True)
        header = self.directory / "score.hpp"
        header.write_text("namespace metrics { int score(int); }\n", encoding="utf-8")
        library_source = self.directory / "score.cpp"
        library_source.write_text('#include "score.hpp"\nint metrics::score(int value){return value + 7;}\n',
                                  encoding="utf-8")
        shared = libraries / "libyc_fixture.so.7"
        command = cplusplus_command(compiler_command(self.target, None, dynamic_linux=True))
        completed = subprocess.run([*command, "-fPIC", "-shared", "-Wl,-soname," + shared.name,
                                    str(library_source), "-o", str(shared)], capture_output=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        source = self.directory / "caller.y"
        source.write_text('#include cpp "score.hpp"\nextern cpp c_int score(c_int) as metrics::score;\noutnum(score(5));',
                          encoding="utf-8")
        manifest = self.directory / "yproject.toml"
        manifest.write_text('[project]\nsource="caller.y"\ntarget="native"\noutput="bundle/program"\n'
                            '[native]\nlibraries=["bundle/libs, shared/libyc_fixture.so.7"]\n'
                            'rpaths=["$ORIGIN/libs, shared"]\n', encoding="utf-8")
        result = self.cli("run")
        self.assert_run(result, b"12")
        if readelf := shutil.which("readelf"):
            tags = subprocess.run([readelf, "-d", str(bundle / "program")], capture_output=True, timeout=15, check=True)
            self.assertIn(b"$ORIGIN/libs, shared", tags.stdout)
        relocated = self.directory / "relocated"
        bundle.rename(relocated)
        result = subprocess.run([str(relocated / "program")], cwd=self.directory,
                                env={key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"},
                                capture_output=True, timeout=15)
        self.assert_run(result, b"12")

    def test_typed_c_and_cpp_imports_link_a_prebuilt_library(self):
        source = self.directory / "library calls.y"
        source.write_text(
            'extern c i32 abs(i32 value);\n'
            'extern c ptr get_token();extern c i16 check_token(ptr token);\n'
            'extern c void set_number(u8 value);extern c i32 read_number();\n'
            'extern cpp i32 project(i32 x) as vendor::metrics::project;\n'
            'extern cpp u64 wide(u64 x) as vendor::metrics::project;\n'
            'extern cpp i32 combine(i32,i32,i32,i32,i32,i32,i32);\n'
            'set_number(42);outnum(read_number());out(32);outnum(check_token(get_token()));out(32);'
            'outnum(abs(-12));out(32);outnum(project(-10));out(32);outnum(wide(-3));out(32);'
            'outnum(combine(1,2,3,4,5,6,7));',
            encoding="utf-8",
        )
        c_source, cpp_source = self.directory / "fixture.c", self.directory / "fixture.cpp"
        c_source.write_text(
            '#include <stdint.h>\n'
            'static uint8_t number;\n'
            'void *get_token(void) { return &number; }\n'
            'int16_t check_token(void *token) { return token == &number ? -7 : 0; }\n'
            'void set_number(uint8_t value) { number = value; }\n'
            'int32_t read_number(void) { return number; }\n',
            encoding="utf-8",
        )
        cpp_source.write_text(
            '#include <stdint.h>\n'
            'namespace vendor { namespace metrics {\n'
            'int32_t project(int32_t value) { return value + 33; }\n'
            'uint64_t project(uint64_t value) { return value + 1; }\n'
            '} }\n'
            'int32_t combine(int32_t a,int32_t b,int32_t c,int32_t d,int32_t e,int32_t f,int32_t g) {\n'
            '    return a + 2*b + 3*c + 4*d + 5*e + 6*f + 7*g;\n'
            '}\n',
            encoding="utf-8",
        )
        environment = None
        try:
            command = compiler_command(self.target, None, dynamic_linux=True)
        except NativeError:
            discovered = discover_msvc() if self.target == WINDOWS and not os.environ.get("Y_CC") else None
            if discovered is None:
                raise
            compiler, environment = discovered
            command = [compiler]
        driver_name = Path(command[0]).stem.lower()
        if driver_name == "cl":
            librarian = Path(command[0]).with_name("lib.exe")
            if not librarian.is_file():
                tool = shutil.which("lib")
                if tool is None:
                    self.skipTest("requires the MSVC librarian")
                librarian = Path(tool)
            if environment is None and not (os.environ.get("INCLUDE") and os.environ.get("LIB")):
                discovered = discover_msvc()
                environment = discovered[1] if discovered is not None else None
            units = ((c_source, "fixture-c.obj", ["/TC", "/std:c11"]),
                     (cpp_source, "fixture-cpp.obj", ["/TP", "/std:c++17", "/EHsc"]))
            objects = []
            for unit, filename, flags in units:
                obj = self.directory / filename
                run_compiler([*command, "/nologo", "/utf-8", "/MD", "/O2", "/c", *flags, "/Fo" + str(obj), str(unit)],
                             timeout=120, environment=environment)
                objects.append(str(obj))
            library = self.directory / "vendor library.lib"
            run_compiler([str(librarian), "/NOLOGO", "/OUT:" + str(library), *objects], timeout=120,
                         environment=environment)
        else:
            if driver_name == "zig":
                archive = [command[0], "ar"]
            elif tool := shutil.which("ar"):
                archive = [tool]
            else:
                self.skipTest("requires an archive tool")
            objects = [self.directory / "fixture-c.o", self.directory / "fixture-cpp.o"]
            for driver, unit, obj in zip((command, cplusplus_command(command)), (c_source, cpp_source), objects):
                # Build a release archive without Zig's debug-mode sanitizer dependency.
                run_compiler([*driver, "-O2", "-c", str(unit), "-o", str(obj)], timeout=120)
            library = self.directory / "vendor library.a"
            run_compiler([*archive, "rcs", str(library), *map(str, objects)], timeout=120)
        ir = self.directory / "library calls.ir"
        emitted = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(emitted.returncode, 0, emitted.stderr)
        vm = self.cli(ir, "--from-ir")
        self.assertEqual(vm.returncode, 1)
        self.assertIn(b"foreign function 'set_number' requires a native target", vm.stderr)
        self.compile(ir, "--from-ir", "--native-lib", library)
        self.assert_run(self.run_native(), b"42 -7 12 23 -2 140")

    def test_typed_c_import_links_without_cpp_and_can_be_exported_as_c(self):
        source = self.directory / "c-imports.y"
        program = 'extern c i32 absolute(i32 value) as abs;outnum(absolute(-19));'
        options = ()
        if self.target == WINDOWS:
            program += 'extern c u32 click_interval() as GetDoubleClickTime;outnum(click_interval()>0);'
            options = ("--native-lib", "user32")
        source.write_text(program, encoding="utf-8")
        c_output = self.directory / "c-imports.c"
        emitted = self.cli(source, "--target", "c", "-o", c_output)
        self.assertEqual(emitted.returncode, 0, emitted.stderr)
        self.assertIn("extern int32_t abs(int32_t);", c_output.read_text(encoding="utf-8"))
        self.compile(source, *options)
        self.assert_run(self.run_native(), b"191" if self.target == WINDOWS else b"19")

    def test_typed_foreign_import_reports_narrowing_and_cpp_exceptions(self):
        library = self.directory / "fixture.cpp"
        library.write_text(
            '#include <stdint.h>\n#include <stdexcept>\n'
            'int32_t checked(uint8_t value) {\n'
            '    if (value == 7) throw value;\n'
            '    if (value == 8) throw std::runtime_error("invalid state\\nplease retry");\n'
            '    return value;\n}\n',
            encoding="utf-8",
        )
        source = self.directory / "foreign error.y"
        source.write_text(
            '#include <system.y>\n'
            'extern cpp i32 checked(u8 value);\n'
            'int value=256;if(args_count()==1){value=7;}if(args_count()==2){value=8;}outnum(checked(value));\n',
            encoding="utf-8",
        )
        self.compile(source, "--native-source", library, "--native-debug")
        for args, diagnostic in (([], b"foreign argument 1 out of range for u8"),
                                 (["throw"], b"C++ foreign function threw an exception in checked"),
                                 (["throw", "std"], b"in checked: invalid state please retry")):
            with self.subTest(args=args):
                result = subprocess.run([str(self.program), *args], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertIn(diagnostic, result.stderr)
                self.assertIn(f"{source}:2".encode("utf-8"), result.stderr)

    def test_native_headers_bind_c_float_and_cpp_overloads_and_templates(self):
        source = self.directory / "floating-imports.y"
        source.write_text(
            'extern c f32 scale_c(f32 value,i32 factor);\n'
            'extern cpp f32 choose32(f32 left,f64 right) as vendor::numeric::choose;\n'
            'extern cpp f64 choose64(f64 left,f32 right) as vendor::numeric::choose;\n'
            'extern cpp f64 doubled(f64 value) as vendor::numeric::twice;\n'
            'int a=scale_c(f32bits(1.25),2);'
            'int b=choose32(a,f64bits(0.5));'
            'int c=choose64(f64bits(-1.5),b);'
            'outnum(a==f32bits(2.5));outnum(b==f32bits(3.0));'
            'outnum(c==f64bits(-4.5));outnum(doubled(c)==f64bits(-9.0));'
            'outnum(doubled(f64bits(-0.0))==f64bits(-0.0));',
            encoding="utf-8",
        )
        headers = self.directory / "native includes"
        headers.mkdir()
        (headers / "scale.h").write_text(
            "#include <stdint.h>\nfloat scale_c(float value, int32_t factor);\n", encoding="utf-8"
        )
        cpp_header = headers / "numeric.hpp"
        cpp_header.write_text(
            "namespace vendor::numeric {\n"
            "float choose(float left, double right);\n"
            "double choose(double left, float right);\n"
            "template<class T> T twice(T value) { return value + value; }\n"
            "}\n",
            encoding="utf-8",
        )
        unit_c = self.directory / "scale.c"
        unit_c.write_text(
            '#include <scale.h>\nfloat scale_c(float value, int32_t factor) { return value * factor; }\n',
            encoding="utf-8",
        )
        unit_cpp = self.directory / "numeric.cpp"
        unit_cpp.write_text(
            '#include <numeric.hpp>\nnamespace vendor::numeric {\n'
            'float choose(float left, double right) { return left + static_cast<float>(right); }\n'
            'double choose(double left, float right) { return left - right; }\n'
            '}\n',
            encoding="utf-8",
        )
        self.compile(source, "--native-source", unit_c, "--native-source", unit_cpp,
                     "--native-include-dir", headers, "--native-c-header", "<scale.h>",
                     "--native-cpp-header", cpp_header)
        self.assert_run(self.run_native(), b"11111")

    def test_native_headers_reject_signatures_before_replacing_an_executable(self):
        self.program.write_bytes(b"previous build")
        header = self.directory / "numbers.h"
        header.write_text("static inline float score(float value) { return value; }\n", encoding="utf-8")
        source = self.directory / "bad-header.y"
        declaration = self.directory / "binding-declaration.y"
        source.write_text('#include "binding-declaration.y"\noutnum(score(4));\n', encoding="utf-8")
        for linkage, option, diagnostic in (
            ("c", "--native-c-header", b"Y foreign signature mismatch for score"),
            ("cpp", "--native-cpp-header", b"static_cast"),
        ):
            with self.subTest(linkage=linkage):
                declaration.write_text(
                    f"// A binding declared in an included file.\n\nextern {linkage} i32 score(i32 value);\n",
                    encoding="utf-8",
                )
                result = self.cli(source, "--target", "native", option, header, "-o", self.program)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertRegex(result.stderr, rb"binding-declaration\.y(?::3:|\(3(?:,\d+)?\))")
                self.assertEqual(self.program.read_bytes(), b"previous build")

                intermediate = self.directory / f"bad-header-{linkage}.ir"
                exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", intermediate)
                self.assertEqual(exported.returncode, 0, exported.stderr)
                from_ir = self.cli(intermediate, "--from-ir", "--check-native", option, header)
                self.assertEqual(from_ir.returncode, 1, from_ir.stderr)
                self.assertRegex(from_ir.stderr, rb"binding-declaration\.y(?::3:|\(3(?:,\d+)?\))")

    def test_check_native_validates_bindings_without_running_or_publishing(self):
        source = self.directory / "check-native.y"
        header = self.directory / "numbers.h"
        header.write_text("int score(int value);\n", encoding="utf-8")
        implementation = self.directory / "numbers.c"
        implementation.write_text(
            '#include "numbers.h"\nint score(int value) { return value + 1; }\n',
            encoding="utf-8",
        )
        source.write_text(
            "extern c i32 score(i32 value); outnum(score(4));",
            encoding="utf-8",
        )
        output = self.directory / "output"
        output.mkdir()
        previous = output / (source.stem + self.program.suffix)
        previous.write_bytes(b"previous build")
        flags = ("--check-native", "--diagnostic-format", "json", "--native-c-header", header)
        self.assert_run(self.cli(source, *flags, "--native-source", implementation), b"")
        self.assertEqual(previous.read_bytes(), b"previous build")
        self.assertEqual(list(output.iterdir()), [previous])

        missing_definition = self.cli(source, *flags)
        self.assertEqual(missing_definition.returncode, 1)
        diagnostic = json.loads(missing_definition.stderr)
        self.assertEqual(diagnostic["severity"], "error")
        self.assertIn("toolchain failed", diagnostic["message"])
        self.assertIn("score", "\n".join(diagnostic["details"]))

        header.write_text("float score(float value);\n", encoding="utf-8")
        mismatch = self.cli(source, *flags)
        self.assertEqual(mismatch.returncode, 1)
        diagnostic = json.loads(mismatch.stderr)
        self.assertIn("Y foreign signature mismatch for score", "\n".join(diagnostic["details"]))
        self.assertEqual(previous.read_bytes(), b"previous build")

    def test_run_native_forwards_arguments_stdin_and_exit_status(self):
        source = self.directory / "run-native.y"
        source.write_text(
            '#include <stdio.y>\n#include <system.y>\n'
            'int text[32];read_arg(0,text,32);int number=0;try_read_int(&number);'
            'outnum(args_count());out(32);out(text[0]);out(32);outnum(number);asm("EXIT 7\\n");',
            encoding="utf-8",
        )
        expected = "1 前 7".encode("utf-8")
        options = ("--run-native", "--arg", "前 缀")
        self.assert_run(self.cli(source, *options, stdin=b"7\n"), expected, 7)
        self.assertFalse((self.directory / "output").exists())
        self.assert_run(self.cli(source, *options, "-o", self.program, stdin=b"7\n"), expected, 7)
        check_executable(self.program, self.target)

        manifest = self.directory / "yproject.toml"
        manifest.write_text('[project]\nsource="run-native.y"\ntarget="native"\n', encoding="utf-8")
        args = ("run", "--project", manifest)
        self.assert_run(self.cli(*args, "--", "前 缀", "--flag", "", stdin=b"7\n"), "3 前 7".encode(), 7)
        self.assert_run(self.cli(*args, "--target", "vm", "--", "前 缀", stdin=b"7\n"), expected, 7)
        self.assertFalse((self.directory / "output").exists())
        generated = self.cli(*args, "--target", "ir")
        self.assertEqual(generated.returncode, 2)
        self.assertIn(b"requires vm or a native target matching this host", generated.stderr)

    def test_native_defines_are_shared_by_cpp_sources_and_generated_code(self):
        (self.directory / "configured.h").write_text(
            "static inline int from_c(void) { return BASE; }\n",
            encoding="utf-8",
        )
        (self.directory / "configured.hpp").write_text(
            "namespace demo { int from_cpp(); }\n",
            encoding="utf-8",
        )
        (self.directory / "configured.cpp").write_text(
            '#include "configured.hpp"\nint demo::from_cpp() { return BASE * SCALE; }\n',
            encoding="utf-8",
        )
        source = self.directory / "defines.y"
        source.write_text(
            '#include c "configured.h"\n#include cpp "configured.hpp"\n'
            "extern c c_int fromC() as from_c;extern cpp c_int fromCpp() as demo::from_cpp;\n"
            "outnum(fromC());out(32);outnum(fromCpp());",
            encoding="utf-8",
        )
        manifest = self.directory / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="defines.y"\n'
            '[native]\nsources=["configured.cpp"]\ndefines=["BASE=3","SCALE=2"]\n'
            '[profiles.dev.native]\ndefines=["BASE=5","SCALE=(2 + 1)"]\n'
            '[tests.linkage]\nsource="defines.y"\ntarget="native"\nstdout="5 15"\n',
            encoding="utf-8",
        )
        result = self.cli("--project", manifest, "--build-profile", "dev", "--native-define", "BASE=7", "--run-native")
        self.assertEqual((result.returncode, result.stdout), (0, b"7 21"), result.stderr)
        result = self.cli("test", "--project", manifest, "--build-profile", "dev")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, b"PASS linkage"), result.stderr)
        invalid = self.cli("--project", manifest, "--native-define", "bad-macro=1", "--check-native")
        self.assertEqual(invalid.returncode, 1)
        self.assertIn(b"invalid native macro definition", invalid.stderr)

    @unittest.skipUnless(os.name == "posix", "requires pkg-config and system zlib development files")
    def test_project_packages_link_system_zlib_through_a_local_dependency(self):
        pkg = shutil.which("pkg-config")
        if not pkg or subprocess.run([pkg, "--exists", "zlib"], timeout=10).returncode:
            self.skipTest("pkg-config cannot locate zlib")
        library = self.directory / "compression library"
        (library / "lib").mkdir(parents=True)
        (library / "lib" / "compression.y").write_text(
            '#include c <zlib.h>\nextern c ulong bound(ulong n) as compressBound;', encoding="utf-8",
        )
        (library / "yproject.toml").write_text(
            '[library]\nname="compression"\nversion="1.0.0"\n[native]\npackages=["zlib >= 1.0"]\n', encoding="utf-8",
        )
        source = self.directory / "zlib.y"
        source.write_text('#include <compression.y>\noutnum(bound(100));', encoding="utf-8")
        manifest = self.directory / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="zlib.y"\n[dependencies]\ncompression={path="compression library"}\n', encoding="utf-8",
        )
        self.compile(source, "--project", manifest)
        self.assert_run(self.run_native(), b"113")
        doctor = self.cli("doctor", "--project", manifest, "--check-native", "--json")
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertEqual(json.loads(doctor.stdout)["nativePackages"], ["zlib >= 1.0"])
        missing = self.cli("--project", manifest, "--package", "yc_test_missing_pkg_5395", "--check-native")
        self.assertEqual(missing.returncode, 1)
        self.assertIn(b"pkg-config could not resolve", missing.stderr)
        incompatible = self.cli("--project", manifest, "--target", "native", "--package", "zlib<0.1",
                                "-o", self.program)
        self.assertEqual(incompatible.returncode, 1)
        self.assertIn(b"zlib < 0.1", incompatible.stderr)
        self.assert_run(self.run_native(), b"113")

    def test_project_tests_can_verify_vm_and_native_with_separate_artifacts(self):
        (self.directory / "number.y").write_text("outnum(5*9);", encoding="utf-8")
        (self.directory / "text.y").write_text("out(89);", encoding="utf-8")
        manifest = self.directory / "yproject.toml"
        manifest.write_text(
            '[project]\nsource="number.y"\n'
            '[tests.arithmetic]\ntarget="both"\nstdout="45"\n'
            '[tests.output]\nsource="text.y"\ntarget="vm"\nstdout="Y"\n',
            encoding="utf-8",
        )
        result = self.cli("test", "--project", manifest, "--jobs", "2", "--target", "both", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([(item["name"], item["passed"]) for item in json.loads(result.stdout)],
                         [("arithmetic", True), ("output", True)])
        manifest.write_text(manifest.read_text(encoding="utf-8").replace('stdout="45"', 'stdout="46"'),
                            encoding="utf-8")
        wrong = self.cli("test", "--project", manifest, "arithmetic", "--json")
        self.assertEqual(wrong.returncode, 1, wrong.stderr)
        self.assertEqual([failure.split(": ", 1)[0] for failure in json.loads(wrong.stdout)[0]["failures"]],
                         ["vm", "native"])

    def test_project_uses_manifest_paths_and_allows_command_line_overrides(self):
        project = self.directory / "project with spaces"
        for name in ("src", "include", "native"):
            (project / name).mkdir(parents=True)
        (project / "src/main.y").write_text(
            '#include <version.y>\nextern cpp i32 version(i32 value) as demo::version;\n'
            'outnum(version(RELEASE));', encoding="utf-8",
        )
        (project / "include/version.y").write_text("#define RELEASE 17\n", encoding="utf-8")
        (project / "native/api.hpp").write_text(
            "#include <concepts>\n#include <stdint.h>\n"
            "namespace demo { static_assert(std::integral<int32_t>); int32_t version(int32_t); }\n",
            encoding="utf-8",
        )
        (project / "native/api.cpp").write_text(
            '#include "api.hpp"\nint32_t demo::version(int32_t value) {return value + 1;}\n',
            encoding="utf-8",
        )
        manifest = project / "yproject.toml"
        manifest.write_text(
            '[project]\nsource = "src/main.y"\ntarget = "native"\n'
            f'output = "build/{self.program.name}"\n'
            'include_dirs = ["include"]\nstrict_includes = true\n'
            '[native]\ncpp_standard = 20\nsources = ["native/api.cpp"]\n'
            'cpp_headers = ["native/api.hpp"]\ninclude_dirs = ["native"]\n',
            encoding="utf-8-sig",
        )
        built = self.cli("--project", project)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertEqual(built.stdout, b"")
        executable = project / "build" / self.program.name
        check_executable(executable, self.target)
        self.assert_run(subprocess.run([str(executable)], capture_output=True, timeout=5), b"18")
        previous = executable.read_bytes()
        self.assert_run(self.cli("--project", project, "--check"), b"")
        self.assert_run(self.cli("--project", project, "--check-native"), b"")
        alternate = self.directory / "export.ir"
        exported = self.cli("--project", manifest, "--target", "ir", "-o", alternate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("demo::version", alternate.read_text(encoding="utf-8"))
        exported = self.cli("--project", project, "--target", "ir")
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertTrue((project / "output/IR.txt").is_file())
        self.assertEqual(executable.read_bytes(), previous)

        manifest.write_text("[project]\nsoruce = 'src/main.y'\n", encoding="utf-8")
        result = self.cli("--project", project, "--check", "--diagnostic-format", "json")
        self.assertEqual(result.returncode, 1)
        diagnostic = json.loads(result.stderr)
        self.assertEqual(Path(diagnostic["path"]), manifest)
        self.assertIn("unknown setting project.soruce", diagnostic["message"])

    def test_cpp_vectors_accept_y_arrays_and_preserve_aliases_and_output_capacity(self):
        header = self.directory / "vectors.hpp"
        header.write_text(
            "#pragma once\n#include <stdint.h>\n#include <vector>\nnamespace demo {\n"
            "inline std::vector<double> scale(const std::vector<double>& input, double factor) {\n"
            "    auto copy = input; for (auto& item : copy) item *= factor; return copy;\n}\n"
            "inline int32_t touch(std::vector<int32_t>& left, const std::vector<int32_t>& right) {\n"
            "    if (&left != &right) return -99; left[0] += 5; return right[0];\n}\n"
            "inline std::vector<int32_t> ends(std::vector<int32_t> input) {\n"
            "    return {input.back(), input.front()};\n}\n"
            "inline const std::vector<int32_t>& constants() {\n"
            "    static const std::vector<int32_t> result = {13, 17}; return result;\n}\n"
            "inline void grow(std::vector<int32_t>& input) { input.push_back(0); }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "vectors.y"
        source.write_text(
            '#include cpp "vectors.hpp"\n'
            'extern cpp std_vector_real scale(std_vector_ref_real input,real factor) as demo::scale;'
            'extern cpp i32 touch(std_vector_mut_i32 left,std_vector_ref_i32 right) as demo::touch;'
            'extern cpp std_vector_i32 ends(std_vector_i32 input) as demo::ends;'
            'extern cpp std_vector_ref_i32 constants() as demo::constants;'
            'auto values=[1.5,2,3];real result[3];real shortResult[2]=[87,88];'
            'outnum(scale(values,2,result));out(32);outnum(result[0]);out(32);'
            'outnum(scale(values,2,shortResult));out(32);outnum(shortResult[1]);out(32);'
            'auto ints=[4,8,12];int selected[2];'
            'outnum(touch(ints,ints));out(32);outnum(ints[0]);out(32);'
            'outnum(ends(ints,selected));out(32);outnum(selected[0]);out(32);outnum(selected[1]);out(32);'
            'outnum(constants(selected));out(32);outnum(selected[1]);',
            encoding="utf-8",
        )
        expected = b"3 3 -2 88 9 9 2 12 9 2 17"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "vectors.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        source.write_text(
            '#include cpp "vectors.hpp"\n'
            'extern cpp void grow(std_vector_mut_i32 input) as demo::grow;'
            'int input[1]=[5];grow(input);',
            encoding="utf-8",
        )
        self.compile(source)
        failure = self.run_native()
        self.assertEqual(failure.returncode, 1)
        self.assertIn(b"foreign vector changed its fixed Y array length", failure.stderr)

        for text, message in (
            ("extern c void wrong(std_vector_i32 value);", b"std::vector bindings require C++ linkage"),
            ("extern cpp void grow(std_vector_mut_i32 input);"
             "int[1] sample(){return [1];}grow(sample());", b"requires a writable fixed-length array"),
        ):
            with self.subTest(text=text):
                source.write_text(text, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual(rejected.returncode, 1)
                self.assertIn(message, rejected.stderr)

    def test_cpp_deques_round_trip_arrays_and_check_mutable_aliases(self):
        header = self.directory / "deques.hpp"
        header.write_text(
            "#include <cstdint>\n#include <deque>\n#include <vector>\nnamespace demo {\n"
            "inline std::deque<int32_t> ends(std::deque<int32_t> input) { return {input.back(),input.front()}; }\n"
            "inline int32_t touch(std::deque<int32_t>& a,const std::deque<int32_t>& b) {\n"
            "    a[0]+=4; return &a==&b ? b[0] : -1;\n}\n"
            "inline void mixed(std::deque<int32_t>& a,const std::vector<int32_t>& b) { a[0]=b[0]; }\n"
            "inline void grow(std::deque<int32_t>& input) { input.push_front(0); }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "deques.y"
        preface = ('#include cpp "deques.hpp"\n'
                   'extern cpp std_deque_i32 ends(std_deque_i32 v) as demo::ends;'
                   'extern cpp i32 touch(std_deque_mut_i32 a,std_deque_ref_i32 b) as demo::touch;'
                   'extern cpp void mixed(std_deque_mut_i32 a,std_vector_ref_i32 b) as demo::mixed;'
                   'extern cpp void grow(std_deque_mut_i32 v) as demo::grow;'
                   'int values[3]=[5,6,7];')
        source.write_text(
            preface + 'int output[2];int shortOutput[1]=[17];outnum(touch(values,values));out(32);'
            'outnum(ends(values,output));out(32);outnum(output[0]);out(32);outnum(output[1]);out(32);'
            'outnum(ends(values,shortOutput));out(32);outnum(shortOutput[0]);out(32);'
            'mixed(values,output);outnum(values[0]);',
            encoding="utf-8",
        )
        intermediate = self.directory / "deques.ir"
        self.assertEqual(self.cli(source, "--target", "ir", "-o", intermediate).returncode, 0)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"9 2 7 9 -2 17 7")

        for code, diagnostic in (("mixed(values,values);", b"overlapping foreign buffers"),
                                 ("grow(values);", b"foreign deque changed its fixed Y array length")):
            with self.subTest(code=code):
                source.write_text(preface + code, encoding="utf-8")
                self.compile(source)
                failure = self.run_native()
                self.assertEqual(failure.returncode, 1)
                self.assertIn(diagnostic, failure.stderr)

    def test_real32_foreign_sequences_convert_each_element_for_c_and_cpp(self):
        (self.directory / "float-array.h").write_text(
            "#include <stddef.h>\n"
            "static inline void scale(float *values, size_t count) {\n"
            "    for (size_t i = 0; i < count; ++i) values[i] *= 2.0f;\n}\n",
            encoding="utf-8",
        )
        (self.directory / "float-vector.hpp").write_text(
            "#include <vector>\nnamespace demo {\n"
            "inline std::vector<float> echo(const std::vector<float>& values) { return values; }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "real32-sequences.y"
        source.write_text(
            '#include c "float-array.h"\n#include cpp "float-vector.hpp"\n'
            'extern c void scale(array_inout_real32 values);'
            'extern cpp std_vector_real32 echo(std_vector_ref_real32 values) as demo::echo;'
            'real source[3]=[-0.0,1.0000000596046448,1.000000059604645];'
            'real copied[3];outnum(echo(source,copied));out(32);'
            'outnum(real_bits(copied[0])==0x8000000000000000);out(32);'
            'outnum(copied[1]==1.0);out(32);outnum(copied[2]>1.0);out(32);'
            'scale(source);outnum(real_bits(source[0])==0x8000000000000000);out(32);'
            'outnum(source[1]==2.0);out(32);outnum(source[2]>2.0);',
            encoding="utf-8",
        )
        expected = b"3 1 1 1 1 1 1"
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_cpp_fixed_span_extent_matches_overloads_and_infers_result_arrays(self):
        (self.directory / "fixed-span.hpp").write_text(
            '#include <cstdint>\n#include <span>\n'
            'namespace demo {\n'
            'inline int32_t sum(std::span<const int32_t>) { return -99; }\n'
            'inline int32_t sum(std::span<const int32_t, 3> values) { return values[0]+values[1]+values[2]; }\n'
            'inline void shift(std::span<double, 2> values) { values[1] += values[0]; }\n'
            'struct Item { float value; };\n'
            'inline std::span<const Item, 2> sample() {\n'
            '    static constexpr Item values[2]{{1.25f}, {3.5f}}; return std::span<const Item, 2>(values);\n'
            '}\n}\n', encoding="utf-8",
        )
        source = self.directory / "fixed-span.y"
        declarations = (
            '#include <system.y>\n#include cpp "fixed-span.hpp"\n'
            'extern record value Item(real32 value) as demo::Item;\n'
            'extern cpp i32 sum(std_span_in_i32_3 values) as demo::sum;\n'
            'extern cpp i32 dynamicSum(std_span_in_i32 values) as demo::sum;\n'
            'extern cpp void shift(std_span_inout_real_2 values) as demo::shift;\n'
            'extern cpp std_span_in_Item_2 sample() as demo::sample;\n'
        )
        source.write_text(
            declarations + 'int values[5]=[1,2,3,4,5];'
            'if(args_count()==1){int count=2;sum(slice(values,0,count));}'
            'outnum(sum(slice(values,1,3)));out(32);outnum(dynamicSum(values));out(32);'
            'real sampleValues[2]=[1.5,2.25];shift(sampleValues);outnum(sampleValues[1]);out(32);'
            'auto records=sample();outnum(len(records));out(32);outnum(records[1].value);\n',
            encoding="utf-8",
        )
        intermediate = self.directory / "fixed-span.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("std_span_in_record[demo::Item/real32:value]_2", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"9 -99 3.75 2 3.5")
        invalid = subprocess.run([str(self.program), "wrong-length"], capture_output=True, timeout=5)
        self.assertEqual((invalid.returncode, invalid.stdout), (1, b""))
        self.assertIn(b"std::span requires 3 elements", invalid.stderr)

        source.write_text(declarations + 'int values[2];sum(values);', encoding="utf-8")
        invalid = self.cli(source, "--check")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"native std::span argument requires 3 elements", invalid.stderr)

    def test_packed_byte_foreign_borrows_preserve_aliases_and_keep_data_until_return(self):
        (self.directory / "views.hpp").write_text(
            '#include <cstdint>\n#include <span>\nnamespace demo {\n'
            'inline int64_t change(std::span<uint8_t, 3> bytes, std::span<const uint8_t> tail) {\n'
            '    if (bytes.data() + 1 != tail.data()) return -1;\n'
            '    bytes[1] = 200;\n    return tail[0];\n}\n}\n',
            encoding="utf-8",
        )
        (self.directory / "views.h").write_text(
            '#include <stddef.h>\n#include <stdint.h>\n'
            'static inline int64_t read_after_close(const uint8_t *bytes, size_t count, void (*close_owner)(void)) {\n'
            '    close_owner();\n    return count ? bytes[0] : -1;\n}\n',
            encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text('[project]\nsource="views.y"\nentry="main"\n', encoding="utf-8")
        source = self.directory / "views.y"
        source.write_text(
            '#include c "views.h"\n#include cpp "views.hpp"\n#include <system.y>\n'
            'import std.bytes as bytes;\nimport std.result as r;\n'
            'extern callback Release() returns void;\n'
            'extern c i64 read_and_close(packed_span_in_u8, Release) as read_after_close;\n'
            'extern cpp i64 change(packed_std_span_inout_u8_3, packed_std_span_in_u8) as demo::change;\n'
            'bytes::Buffer buffer;\nvoid release(){buffer.close();}\n'
            'r::Status main(){buffer=bytes::allocate(3)?;auto span=buffer.view();auto tail=span.slice(1,2)?;'
            'outnum(change(span,tail));out(" ");outnum(read_and_close(tail,&release));out(" ");'
            'auto stale=tail.get(0);outnum(stale.is_ok());'
            'if(args_count()>0){outnum(change(span,tail));}return r::success();}\n',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"200 200 0")
        rejected = subprocess.run([str(self.program), "late"], cwd=self.directory, capture_output=True, timeout=5)
        self.assertEqual((rejected.returncode, rejected.stdout), (1, b"200 200 0"))
        self.assertIn(b"invalid or closed packed byte span", rejected.stderr)

    def test_native_writable_parameters_reject_static_byte_spans_before_invocation(self):
        (self.directory / "bytes.h").write_text(
            "#include <stdint.h>\n#include <stddef.h>\n"
            "static inline int read_byte(const uint8_t *p, size_t count){return count == 2 ? p[1] : -1;}\n"
            "static inline void change_byte(uint8_t *p, size_t count){if(count) p[0]=1;}\n", encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text('[project]\nsource="bytes.y"\nentry="main"\n', encoding="utf-8")
        source = self.directory / "bytes.y"
        source.write_text(
            '#include c "bytes.h"\n#include <system.y>\nimport std.bytes as bytes;\n'
            'extern c i32 read_byte(packed_span_in_u8);\n'
            'extern c void change_byte(packed_span_inout_u8);\n'
            r'int main(){auto signature=b"\0\xFF";outnum(read_byte(signature));'
            'if(args_count()>0){change_byte(signature);}return 0;}\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"255")
        denied = subprocess.run([str(self.program), "write"], cwd=self.directory, capture_output=True, timeout=5)
        self.assertEqual((denied.returncode, denied.stdout), (1, b"255"))
        self.assertIn(b"writable native argument received a read-only byte span", denied.stderr)

    def test_cpp_spans_select_cxx20_and_copy_results_back_to_y(self):
        header = self.directory / "views.hpp"
        header.write_text(
            "#include <span>\n#include <stdint.h>\nnamespace demo {\n"
            "inline std::span<const double> tail(std::span<const double> values) { return values.subspan(1); }\n"
            "inline float add(std::span<float> values, const float *raw, size_t count) {\n"
            "    if (raw != values.data() || count != values.size()) return -1.0f;\n"
            "    values[0] += 2.0f; return raw[0];\n}\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "views.y"
        source.write_text(
            '#include cpp "views.hpp"\n'
            'extern cpp std_span_in_real tail(std_span_in_real values) as demo::tail;'
            'extern cpp real32 add(std_span_inout_real32 values,span_in_real32 raw) as demo::add;'
            'real values[3]=[3.0,4.0,5.0];real output[2];real tooShort[1]=[88.0];'
            'outnum(tail(values,output));out(32);outnum(output[0]);out(32);outnum(output[1]);out(32);'
            'outnum(tail(values,tooShort));out(32);outnum(tooShort[0]);out(32);'
            'outnum(add(values,values,3));out(32);outnum(values[0]);',
            encoding="utf-8",
        )
        expected = b"2 4 5 -2 88 5 5"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        rejected = self.cli(source, "--check-native", "--cpp-standard", "17", "--diagnostic-format", "json")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("std::span bindings require C++20", json.loads(rejected.stderr)["message"])

        intermediate = self.directory / "views.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir", "--cpp-standard", "20")
        self.assert_run(self.run_native(), expected)

    def test_cpp_standard_applies_to_application_sources_and_adapter(self):
        header = self.directory / "concepts.hpp"
        header.write_text(
            "#pragma once\n#include <concepts>\n#include <stdint.h>\n"
            "namespace demo { template<std::integral T> T twice(T value) { return value + value; }\n"
            "int32_t score(int32_t value); }\n",
            encoding="utf-8",
        )
        implementation = self.directory / "concepts.cpp"
        implementation.write_text(
            '#include "concepts.hpp"\n'
            'namespace demo { int32_t score(int32_t value) { return twice(value) + 1; } }\n',
            encoding="utf-8",
        )
        source = self.directory / "concepts.y"
        source.write_text(
            '#include cpp "concepts.hpp"\n'
            'extern cpp i32 score(i32 value) as demo::score;outnum(score(8));',
            encoding="utf-8",
        )
        flags = ("--native-source", implementation, "--cpp-standard", "20")
        self.assert_run(self.cli(source, "--check-native", *flags), b"")
        self.compile(source, *flags)
        self.assert_run(self.run_native(), b"17")

    def test_cpp_fixed_arrays_return_y_arrays_with_inferred_types_and_lengths(self):
        (self.directory / "fixed.hpp").write_text(
            "#include <array>\n#include <stdint.h>\nnamespace demo {\n"
            "inline const std::array<double, 3>& constants() {\n"
            "    static const std::array<double, 3> result = {1.25, 2.5, 3.75}; return result;\n}\n"
            "inline std::array<double, 3> shifted(const std::array<double, 3>& values, double offset) {\n"
            "    auto copy = values; for (auto& value : copy) value += offset; return copy;\n}\n"
            "inline int32_t touch(std::array<int32_t, 2>& left, const std::array<int32_t, 2>& right) {\n"
            "    if (&left != &right) return -1; ++left[0]; return right[0];\n}\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "fixed.y"
        source.write_text(
            '#include cpp "fixed.hpp"\n'
            'extern cpp std_array_ref_real_3 constants() as demo::constants;'
            'extern cpp std_array_real_3 shifted(std_array_ref_real_3 input,real delta) as demo::shifted;'
            'extern cpp i32 touch(std_array_mut_i32_2 left,std_array_ref_i32_2 right) as demo::touch;'
            'auto values=constants();auto other=shifted(constants(),2);'
            'auto ints=[4,5];outnum(len(values));out(32);outnum(values[0]);out(32);'
            'outnum(other[1]);out(32);outnum(constants()[2]);out(32);'
            'outnum(touch(ints,ints));out(32);outnum(ints[0]);',
            encoding="utf-8",
        )
        expected = b"3 1.25 4.5 3.75 5 5"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "fixed.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        source.write_text(
            '#include cpp "fixed.hpp"\n'
            'extern cpp std_array_ref_real_3 constants() as demo::constants;'
            'outnum(constants()[0]);',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"1.25")

        source.write_text(
            'extern cpp i32 wrong(std_array_ref_i32_3 input);int values[2];wrong(values);',
            encoding="utf-8",
        )
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"native std::array argument requires 3 elements", rejected.stderr)

    def test_value_records_are_y_objects_and_copy_nested_numeric_fields(self):
        (self.directory / "values.h").write_text(
            "#include <stdint.h>\n#include <stdbool.h>\n"
            "struct Point { int32_t id; double x; bool valid; };\n"
            "struct Sample { float weights[2]; };\n"
            "struct Frame { struct Sample items[2]; double top; };\n"
            "static inline struct Point make(int32_t id) { return (struct Point){id, id + 0.5, id > 0}; }\n"
            "static inline double measure(struct Point value, int32_t extra) { return value.x + extra; }\n"
            "static inline int32_t update(struct Point *value) { value->x = 99.0; return 2; }\n"
            "static inline struct Frame frame(void) { return (struct Frame){{{{1.f,2.f}},{{3.f,4.f}}},7.5}; }\n",
            encoding="utf-8",
        )
        (self.directory / "values.hpp").write_text(
            "namespace demo { struct Reading { float weight; };\n"
            "inline const Reading& saved() { static const Reading value{4.25f}; return value; }\n"
            "inline void update(Reading& value) { value.weight += 2.0f; }\n}\n",
            encoding="utf-8",
        )
        source = self.directory / "value-records.y"
        source.write_text(
            '#include c "values.h"\n#include cpp "values.hpp"\n'
            'extern record value Point(i32 id,real x,bool valid) as struct Point;'
            'extern record sample(real32 weights[2]) as struct Sample;'
            'extern record value Frame(sample items[2],real top) as struct Frame;'
            'extern record value Reading(real32 weight) as demo::Reading;'
            'extern c Point make(i32 id);extern c real measure(Point value,i32 extra);'
            'extern c i32 update(inout_Point value);extern c Frame frame();'
            'extern cpp constref_Reading saved() as demo::saved;'
            'extern cpp void adjust(ref_Reading value) as demo::update;'
            'Point p=make(3);auto copy=p;'
            'outnum(measure(p,update(&p)));out(32);outnum(p.x);out(32);outnum(copy.x);out(32);'
            'outnum(!copy.valid);out(32);'
            'auto f=frame();outnum(f.items[1].weights[0]);out(32);outnum(frame().top);out(32);'
            'auto reading=saved();adjust(&reading);outnum(reading.weight);out(32);outnum(saved().weight);',
            encoding="utf-8",
        )
        expected = b"5.5 99 3.5 0 3 7.5 6.25 4.25"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "value-records.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        source.write_text(
            'extern record value Item(i32 count) as struct Item;'
            'extern c void update(inout_Item value);Item item;update(item);',
            encoding="utf-8",
        )
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"argument requires the address of an object of type Item", rejected.stderr)

    def test_cpp_record_sequences_use_element_counts_and_multicell_layout(self):
        (self.directory / "point-containers.hpp").write_text(
            "#include <array>\n#include <span>\n#include <vector>\n#include <stdint.h>\nnamespace demo {\n"
            "struct Point { int32_t id; double x; };\n"
            "inline std::array<Point, 2> pair() { return {Point{1,1.25}, Point{2,2.5}}; }\n"
            "inline std::vector<Point> flipped(const std::vector<Point>& values) { return {values[1],values[0]}; }\n"
            "inline void bump(std::span<Point> values) { for (auto& point : values) point.x += 10.0; }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "point-containers.y"
        source.write_text(
            '#include cpp "point-containers.hpp"\n'
            'extern record value Point(i32 id,real x) as demo::Point;'
            'extern cpp std_array_Point_2 pair() as demo::pair;'
            'extern cpp std_vector_Point flipped(std_vector_ref_Point input) as demo::flipped;'
            'extern cpp void bump(std_span_inout_Point input) as demo::bump;'
            'auto points=pair();Point output[2];Point tooShort[1];tooShort[0].x=88;'
            'outnum(points[1].x);out(32);outnum(pair()[0].x);out(32);'
            'outnum(flipped(points,output));out(32);outnum(output[0].x);out(32);'
            'outnum(flipped(points,tooShort));out(32);outnum(tooShort[0].x);out(32);'
            'bump(output);outnum(output[1].x);',
            encoding="utf-8",
        )
        expected = b"2.5 1.25 2 2.5 -2 88 11.25"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "point-containers.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_cpp_optional_values_preserve_presence_and_reference_updates(self):
        header = self.directory / "optional-demo.hpp"
        header.write_text(
            "#pragma once\n"
            "#include <stdint.h>\n"
            "#include <optional>\n"
            "namespace demo {\n"
            "struct Point { double x; int32_t id; };\n"
            "inline std::optional<Point> find(int32_t id) {\n"
            "    if (id < 0) return std::nullopt;\n"
            "    return Point{id + 0.25, id};\n"
            "}\n"
            "inline std::optional<double> score(const std::optional<Point>& point) {\n"
            "    if (!point) return std::nullopt;\n"
            "    return point->x + point->id;\n"
            "}\n"
            "inline void change(std::optional<Point>& point, double factor) {\n"
            "    if (factor < 0) point.reset();\n"
            "    else if (point) point->x *= factor;\n"
            "}\n"
            "inline int32_t small(std::optional<int8_t> value) { return value ? *value : -1; }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "optional-demo.y"
        source.write_text(
            "#include cpp \"optional-demo.hpp\"\n"
            "extern record value Point(real x,i32 id) as demo::Point;\n"
            "extern optional MaybePoint(Point);\n"
            "extern optional MaybeScore(real);\n"
            "extern optional Small(i8);\n"
            "extern cpp MaybePoint find(i32 id) as demo::find;\n"
            "extern cpp MaybeScore score(constref_MaybePoint point) as demo::score;\n"
            "extern cpp void change(ref_MaybePoint point,real factor) as demo::change;\n"
            "extern cpp i32 convert_small(Small item) as demo::small;\n"
            "auto none=find(-10);\n"
            "auto some=find(2);\n"
            "outnum(none.present);out(32);outnum(none.value.x);out(32);\n"
            "outnum(some.present);out(32);outnum(some.value.x);out(32);\n"
            "outnum(score(&some).value);out(32);\n"
            "outnum(score(find(3)).value);out(32);\n"
            "real first_score(const MaybePoint points[]){return score(points[0]).value;}\n"
            "auto points=[some];outnum(first_score(points));out(32);\n"
            "change(&some,2);\n"
            "outnum(some.value.x);out(32);\n"
            "change(&some,-1);\n"
            "outnum(some.present);out(32);outnum(some.value.id);out(32);\n"
            "Small small;\n"
            "small.value=9999;\n"
            "outnum(convert_small(small));out(32);\n"
            "small.present=true;small.value=8;\n"
            "outnum(convert_small(small));\n",
            encoding="utf-8",
        )
        expected = b"0 0 1 2.25 4.25 6.25 4.25 4.5 0 0 -1 8"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "optional.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("record[std::optional<demo::Point>/bool:present/", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_cpp_public_byte_results_use_independent_packed_storage(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "codec.hpp"
        header.write_text(
            '#include <cstdint>\n#include <span>\n#include <vector>\n'
            'inline std::vector<uint8_t> load() { return {255,0,42}; }\n'
            'inline std::span<const uint8_t> tail(std::span<const uint8_t> data){ return data.subspan(1); }\n',
            encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\ncodec="codec.y"\n', encoding="utf-8",
        )
        generated = self.cli("bind-header", header, "--cpp-standard", "20", "--packed-arg", "tail:1",
                             "--export", "load=load", "--export", "tail=tail", "-o", self.directory / "codec.y")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        binding = (self.directory / "codec.y").read_text(encoding="utf-8")
        self.assertIn("extern cpp owned_std_vector_u8", binding)
        self.assertIn("extern cpp owned_std_span_in_u8", binding)
        source = self.directory / "main.y"
        source.write_text(
            'import codec;\nimport std.result as r;\n'
            'r::Status main(){using auto data=codec::load()?;'
            'using auto tail=codec::tail(data=data.view())?;data.view().set(1,7)?;'
            'outnum(tail.size());outnum(tail.view().get(0)?);outnum(tail.view().get(1)?);'
            'return r::success();}', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"2042")

    def test_cpp_expected_byte_results_own_the_success_payload(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "bytes.hpp"
        header.write_text(
            '#include <cstdint>\n#include <expected>\n#include <span>\n#include <vector>\n'
            'enum class Error : int16_t { missing = -27 };\n'
            'inline std::expected<std::vector<uint8_t>,Error> fetch(bool supported) {\n'
            '    if (!supported) return std::unexpected(Error::missing);\n'
            '    return std::vector<uint8_t>{255,0,42};\n}\n'
            'inline std::expected<std::span<const uint8_t,2>,Error> sample() {\n'
            '    static const uint8_t values[]{17,99};\n'
            '    return std::span<const uint8_t,2>(values);\n}\n', encoding="utf-8",
        )
        module = self.directory / "bytes.y"
        generated = self.cli("bind-header", header, "--cpp-standard", "23", "--export", "fetch=fetch",
                             "--export", "sample=sample", "-o", module)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        manifest = self.directory / "yproject.toml"
        manifest.write_text('[project]\nsource="main.y"\nentry="main"\n[modules]\ncodec="bytes.y"\n', encoding="utf-8")
        source = self.directory / "main.y"
        source.write_text(
            'import codec;\nimport std.result as r;\n'
            'r::Status main(){using auto value=codec::fetch(true)?;'
            'outnum(value.size());out("|");outnum(value.view().get(0)?);out("|");'
            'outnum(codec::fetch(false).error().code);out("|");'
            'using auto sample=codec::sample()?;sample.view().set(0,23)?;'
            'using auto again=codec::sample()?;outnum(again.view().get(0)?);return r::success();}\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"3|255|-27|17")

    def test_cpp_text_records_generate_distinct_input_and_result_layouts(self):
        from src.header_bindings import load_clang

        try:
            load_clang()
        except OSError as error:
            self.skipTest(str(error))
        header = self.directory / "labels.hpp"
        header.write_text(
            '#include <optional>\n#include <string>\n#include <string_view>\n'
            'inline std::optional<std::string_view> reflect(const std::optional<std::string_view>& text) {'
            'return text;}\n'
            'inline std::optional<std::string> invalid() {return std::string("\\xff",1);}\n', encoding="utf-8",
        )
        (self.directory / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[modules]\nlabels="labels.y"\n', encoding="utf-8",
        )
        bindings = self.directory / "labels.y"
        generated = self.cli("bind-header", header, "--export", "reflect=reflect", "--export", "invalid=invalid",
                             "-o", bindings)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        declaration = bindings.read_text(encoding="utf-8")
        self.assertIn("(literal_std_string_view);", declaration)
        self.assertIn("(owned_std_string_view);", declaration)
        source = self.directory / "main.y"
        source.write_text(
            'import labels;\nimport std.option as options;\nimport std.result as r;\n'
            r'r::Status main(){using auto value=labels::reflect(options::some(u8"猫\0!"))?;'
            'out(value.value()?);using auto none=labels::reflect(options::none<text>())?;'
            'outnum(none.is_some());outnum(labels::invalid().is_ok());return r::success();}', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), "猫\0!00".encode("utf-8"))

    def test_cpp_text_records_keep_borrowed_storage_live_during_callbacks(self):
        (self.directory / "inspect.hpp").write_text(
            '#include <cstdint>\n#include <optional>\n#include <string_view>\n'
            'inline int64_t observe(std::optional<std::string_view> text, void (*release)()) {'
            'release();return text && *text == "abcdef" ? static_cast<unsigned char>((*text)[0]) : -1;}\n',
            encoding="utf-8",
        )
        source = self.directory / "main.y"
        source.write_text(
            '#include cpp "inspect.hpp"\nimport std.text as strings;\nimport std.result as r;\n'
            'extern optional Search(literal_std_string_view);\nextern callback Release() returns void;\n'
            'extern cpp i64 observe(Search item,Release release);\n'
            'strings::OwnedText original;int peak;\n'
            'void release(){original.close();try{'
            'using auto copies=collections::TextList();'
            'for(int i=0;i<512;i++){copies.append("乙🍐")?;}'
            'peak=len(copies);}catch(r::Error error){peak=error.code;}}\n'
            'r::Status run(){original=strings::concat(u8"abc",u8"def")?;Search item;'
            'item.present=true;item.value=original.view();'
            'outnum(observe(item,&release));out(32);outnum(peak);'
            'outnum(byte_len(original.view()));return r::success();}\n'
            'run();', encoding="utf-8",
        )
        self.compile(source)
        closed = self.run_native()
        self.assertEqual((closed.returncode, closed.stdout), (1, b"97 512"))
        self.assertIn(b"invalid owned text", closed.stderr)

    def test_cpp_tuples_and_pairs_use_named_y_fields(self):
        header = self.directory / "tuple-demo.hpp"
        header.write_text(
            "#pragma once\n"
            "#include <cstdint>\n"
            "#include <optional>\n"
            "#include <tuple>\n"
            "#include <utility>\n"
            "namespace demo {\n"
            "using Pair = std::pair<int32_t, double>;\n"
            "using Bundle = std::tuple<Pair, std::optional<double>, bool>;\n"
            "inline Bundle make(int32_t count) {\n"
            "    return {{count, count + 0.5}, count / 2.0, true};\n"
            "}\n"
            "inline double merge(Bundle value) {\n"
            "    const auto& first = std::get<0>(value);\n"
            "    return first.first + first.second + std::get<1>(value).value_or(0.0);\n"
            "}\n"
            "inline void update(Bundle& value) {\n"
            "    std::get<0>(value).second *= 2;\n"
            "    std::get<1>(value).reset();\n"
            "    std::get<2>(value) = false;\n"
            "}\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "tuple-demo.y"
        source.write_text(
            "#include cpp \"tuple-demo.hpp\"\n"
            "extern optional MaybeScore(real);\n"
            "extern record value Pair(i32 count,real score) as std::pair<int32_t,double>;\n"
            "extern tuple Bundle(Pair pair,MaybeScore reading,bool enabled);\n"
            "extern cpp Bundle make(i32 count) as demo::make;\n"
            "extern cpp real merge(Bundle value) as demo::merge;\n"
            "extern cpp void update(ref_Bundle value) as demo::update;\n"
            "auto result=make(6);\n"
            "outnum(result.pair.count);out(32);outnum(result.pair.score);out(32);\n"
            "outnum(result.reading.present);out(32);outnum(result.reading.value);out(32);\n"
            "outnum(merge(result));out(32);\n"
            "update(&result);\n"
            "outnum(result.enabled);out(32);outnum(result.reading.present);out(32);\n"
            "outnum(result.reading.value);out(32);outnum(result.pair.score);out(32);\n"
            "outnum(merge(result));\n",
            encoding="utf-8",
        )
        expected = b"6 6.5 1 3 15.5 0 0 0 13 19"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "tuple.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("record[std::tuple<", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_cpp_monostate_supports_empty_variant_alternatives_and_effectful_returns(self):
        (self.directory / "empty-variant.hpp").write_text(
            '#include <cstdint>\n#include <variant>\n'
            'using Choice = std::variant<std::monostate, int32_t>;\n'
            'inline int32_t calls;\n'
            'inline Choice toggle(Choice choice) {\n'
            '    if (choice.index() == 0) return int32_t{42};\n'
            '    return std::monostate{};\n'
            '}\n'
            'inline std::monostate record(std::monostate item) { ++calls; return item; }\n', encoding="utf-8",
        )
        source = self.directory / "empty-variant.y"
        declarations = (
            '#include <system.y>\n#include cpp "empty-variant.hpp"\n'
            'extern variant Choice(monostate empty,i32 number);\n'
            'extern cpp Choice toggle(Choice value);\n'
            'extern cpp monostate record(monostate value);\n'
            'extern cpp i32 calls() as get calls;\n'
        )
        source.write_text(
            declarations + 'Choice start;'
            'if(args_count()==1){start.empty=1;toggle(start);}'
            'auto number=toggle(start);outnum(number.index);out(32);outnum(number.number);out(32);'
            'number.empty=7;auto empty=toggle(number);outnum(empty.index);out(32);outnum(empty.empty);out(32);'
            'outnum(record(0));out(32);outnum(calls());\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"1 42 0 0 0 1")
        invalid = subprocess.run([str(self.program), "invalid"], capture_output=True, timeout=5)
        self.assertEqual((invalid.returncode, invalid.stdout), (1, b""))
        self.assertIn(b"field empty out of range for monostate", invalid.stderr)

        source.write_text("extern c monostate impossible();", encoding="utf-8")
        invalid = self.cli(source, "--check")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"std::monostate bindings require C++ linkage", invalid.stderr)

    def test_cpp_expected_selects_cxx23_and_copies_only_the_active_value(self):
        (self.directory / "expected.hpp").write_text(
            "#include <cstdint>\n#include <expected>\n#include <optional>\n"
            "using Reading = std::expected<int8_t, int16_t>;\n"
            "inline Reading fetch(int32_t code) {\n"
            "    if (code < 0) return std::unexpected<int16_t>{-17};\n"
            "    return static_cast<int8_t>(code);\n"
            "}\n"
            "inline int32_t active(const Reading& reading) { return reading ? *reading : reading.error(); }\n"
            "inline void flip(Reading& reading) {\n"
            "    if (reading) reading = std::unexpected<int16_t>{-10};\n"
            "    else reading = int8_t{4};\n"
            "}\n"
            "inline std::optional<Reading> nested() { return fetch(-1); }\n"
            "using Completion = std::expected<void, int32_t>;\n"
            "inline Completion finish(bool success) {\n"
            "    if (success) return {};\n"
            "    return std::unexpected<int32_t>{123};\n"
            "}\n"
            "inline bool complete(const Completion& value) { return value.has_value(); }\n",
            encoding="utf-8",
        )
        source = self.directory / "expected.y"
        declarations = (
            '#include cpp "expected.hpp"\n'
            "extern expected Reading(i8 score,i16 failure);\n"
            "extern optional Nested(Reading);\n"
            "extern expected Completion(void done,i32 failure);\n"
            "extern cpp Reading fetch(i32 code);\n"
            "extern cpp i32 active(constref_Reading value);\n"
            "extern cpp void flip(ref_Reading value);\n"
            "extern cpp Nested nested();\n"
            "extern cpp Completion finish(bool success);\n"
            "extern cpp bool complete(constref_Completion value);\n"
        )
        source.write_text(
            declarations + "auto result=fetch(8);outnum(result.present);out(32);\n"
            "result.failure=999999;outnum(active(result));out(32);\n"
            "result.present=false;result.score=300;result.failure=-11;outnum(active(result));out(32);\n"
            "flip(&result);outnum(result.present);out(32);outnum(result.score);out(32);outnum(result.failure);out(32);\n"
            "auto value=nested();outnum(value.present);out(32);outnum(value.value.present);out(32);"
            "outnum(value.value.failure);out(32);\n"
            "auto done=finish(true);outnum(complete(done));out(32);outnum(done.done);out(32);\n"
            "done=finish(false);outnum(complete(done));out(32);outnum(done.failure);\n",
            encoding="utf-8",
        )
        rejected = self.cli(source, "--check-native", "--cpp-standard", "20")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"std::expected bindings require C++23", rejected.stderr)
        intermediate = self.directory / "expected.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 8 -11 1 4 0 1 0 -17 1 0 0 123")

        source.write_text("extern expected Reading(i32 value,i32 error);extern c Reading invalid();", encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"std::expected bindings require C++ linkage", rejected.stderr)

    def test_cpp_variant_values_validate_only_the_active_alternative(self):
        (self.directory / "variant.hpp").write_text(
            "#include <cstdint>\n#include <optional>\n#include <variant>\n"
            "using Reading = std::variant<int8_t, std::optional<double>, int8_t>;\n"
            "inline Reading make() { return Reading(std::in_place_index<1>, 4.5); }\n"
            "inline double measure(Reading value) {\n"
            "    if (value.index() == 1) return std::get<1>(value).value_or(-1);\n"
            "    if (value.index() == 2) return std::get<2>(value) + 20;\n"
            "    return std::get<0>(value);\n}\n"
            "inline void update(Reading& value) { value.emplace<2>(7); }\n",
            encoding="utf-8",
        )
        source = self.directory / "variant.y"
        declarations = (
            '#include cpp "variant.hpp"\n'
            "extern optional Maybe(real);\n"
            "extern variant Reading(i8 first,Maybe measurement,i8 last);\n"
            "extern cpp Reading make();\n"
            "extern cpp real measure(Reading value);\n"
            "extern cpp void update(ref_Reading value);\n"
        )
        source.write_text(
            declarations + "auto value=make();\n"
            "outnum(value.index);out(32);outnum(value.measurement.present);out(32);\n"
            "value.first=999;value.last=999;outnum(measure(value));out(32);\n"
            "update(&value);outnum(value.index);out(32);outnum(value.first);out(32);\n"
            "outnum(value.measurement.present);out(32);outnum(value.measurement.value);out(32);\n"
            "outnum(value.last);out(32);outnum(measure(value));\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "variant.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("record[std::variant<", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 1 4.5 2 0 0 0 7 27")

        for change, diagnostic in (
            ("value.index=3;", b"field index is not a valid variant index"),
            ("value.index=0;value.first=128;", b"field first out of range for i8"),
        ):
            with self.subTest(change=change):
                source.write_text(declarations + "auto value=make();" + change + "outnum(measure(value));",
                                  encoding="utf-8")
                self.compile(source)
                result = self.run_native()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)

    def test_cpp_complex_values_map_components_and_compose_with_other_records(self):
        (self.directory / "complex-values.hpp").write_text(
            "#include <complex>\n#include <optional>\n#include <tuple>\n"
            "using Wave = std::complex<double>;\n"
            "using Small = std::complex<float>;\n"
            "using Packet = std::tuple<Wave, std::optional<Small>>;\n"
            "inline Packet package(Wave wave) { return {wave, Small{2.5f, -3.75f}}; }\n"
            "inline void rotate(Wave& wave) { wave *= Wave{0.0, 1.0}; }\n",
            encoding="utf-8",
        )
        source = self.directory / "complex-values.y"
        source.write_text(
            '#include cpp "complex-values.hpp"\n'
            "extern record value Wave(real horizontal,real vertical) as std::complex<double>;\n"
            "extern record value Small(real32 x,real32 y) as std::complex<float>;\n"
            "extern optional MaybeSmall(Small);\n"
            "extern tuple Packet(Wave reading,MaybeSmall auxiliary);\n"
            "extern cpp real magnitude(constref_Wave value) as std::abs;\n"
            "extern cpp Wave conjugate(constref_Wave value) as std::conj;\n"
            "extern cpp void rotate(ref_Wave value);\n"
            "extern cpp Packet package(Wave value);\n"
            "Wave wave;wave.horizontal=3;wave.vertical=4;\n"
            "outnum(magnitude(wave));out(32);outnum(conjugate(wave).vertical);out(32);\n"
            "rotate(&wave);outnum(wave.horizontal);out(32);outnum(wave.vertical);out(32);\n"
            "auto data=package(wave);outnum(data.reading.horizontal);out(32);"
            "outnum(data.auxiliary.present);out(32);outnum(data.auxiliary.value.x);out(32);"
            "outnum(data.auxiliary.value.y);out(32);\n"
            "wave.vertical=0.0;outnum(real_bits(conjugate(wave).vertical));\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "complex-values.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"5 -4 -4 3 -4 1 2.5 -3.75 -9223372036854775808")


    def test_foreign_long_long_types_survive_cpp_templates_and_ir_round_trip(self):
        (self.directory / "native-long-long.h").write_text(
            'static long long fixture = -7;\n'
            'static long long *wide_address(void) { return &fixture; }\n'
            'static long long read_wide(const long long *value) { return *value; }\n',
            encoding="utf-8",
        )
        (self.directory / "native-long-long.hpp").write_text(
            '#include <cstdint>\n#include <optional>\n#include <utility>\n'
            'namespace demo {\n'
            'inline int32_t select(long) { return 1; }\n'
            'inline int32_t select(long long) { return 2; }\n'
            'template<class T, T N> inline T fixed() { return N; }\n'
            'using Packet = std::pair<long long, unsigned long long>;\n'
            'inline Packet pack(long long value, unsigned long long bits) { return {value,bits}; }\n'
            'inline std::optional<unsigned long long> keep(unsigned long long value) { return value; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "native-long-long.y"
        source.write_text(
            '#include c "native-long-long.h"\n#include cpp "native-long-long.hpp"\n'
            'extern pointer Wide as long long;\n'
            'extern pointer ReadWide as const long long;\n'
            'extern c Wide address() as wide_address;\n'
            'extern c llong readWide(ReadWide address) as read_wide;\n'
            'extern cpp i32 nativeLong(long value) as demo::select;\n'
            'extern cpp i32 nativeWide(llong value) as demo::select;\n'
            'extern cpp ullong fixed() as demo::fixed<unsigned long long,31>;\n'
            'extern record value Packet(llong value,ullong bits) as std::pair<long long,unsigned long long>;\n'
            'extern optional Maybe(ullong);\n'
            'extern cpp Packet pack(llong value,ullong bits) as demo::pack;\n'
            'extern cpp Maybe keep(ullong value) as demo::keep;\n'
            'outnum(nativeLong(0));out(32);outnum(nativeWide(0));out(32);outnum(fixed());out(32);'
            'auto [value,bits]=pack(-9223372036854775808,-1);outnum(value);out(32);outnum(bits);out(32);'
            'auto item=keep(-2);outnum(item.value);out(32);outnum(readWide(address()));\n',
            encoding="utf-8",
        )
        intermediate = self.directory / "native-long-long.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        ir = intermediate.read_text(encoding="utf-8")
        self.assertIn("demo::fixed<unsigned%20long%20long,31>", ir)
        self.assertIn("std::pair<long%20long,unsigned%20long%20long>", ir)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 2 31 -9223372036854775808 -1 -2 -7")

    def test_foreign_typed_pointer_references_and_arrays_preserve_native_types(self):
        (self.directory / "pointer-cells.h").write_text(
            '#include <stdint.h>\n#include <stddef.h>\n'
            'struct Number { int32_t value; };\n'
            'static struct Number first = {11};\n'
            'static struct Number second = {12};\n'
            'static void prepare(struct Number **item) { *item = &first; }\n'
            'static int32_t value_of(const struct Number *item) { return item->value; }\n'
            'static void write_list(struct Number **items, size_t count) {\n'
            '    if (count == 2) { items[0] = &first; items[1] = &second; }\n'
            '}\n', encoding="utf-8",
        )
        (self.directory / "pointer-cells.hpp").write_text(
            '#include <array>\n#include <cstdint>\n'
            'namespace demo {\n'
            'struct Number { int32_t value; };\n'
            'inline Number first{21};\ninline Number second{22};\n'
            'inline void fill(Number *&item) { item = &first; }\n'
            'inline int32_t read(Number * const &item) { return item->value; }\n'
            'inline Number * const &record() { static Number *saved = &second; return saved; }\n'
            'inline std::array<Number *,2> items() { return {&first, &second}; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "pointer-cells.y"
        declarations = (
            '#include c "pointer-cells.h"\n#include cpp "pointer-cells.hpp"\n'
            'extern pointer Number as struct Number;\n'
            'extern pointer ConstNumber as const struct Number;\n'
            'extern pointer CppNumber as demo::Number;\n'
            'extern c void prepare(out_Number item);\n'
            'extern c i32 valueOf(ConstNumber item) as value_of;\n'
            'extern c void writeList(array_out_Number items) as write_list;\n'
            'extern cpp void fill(ref_CppNumber item) as demo::fill;\n'
            'extern cpp i32 read(constref_CppNumber item) as demo::read;\n'
            'extern cpp constref_CppNumber saved() as demo::record;\n'
            'extern cpp std_array_CppNumber_2 items() as demo::items;\n'
        )
        source.write_text(
            declarations + 'int entry=0;prepare(&entry);outnum(valueOf(entry));out(32);'
            'int cells[2];writeList(cells);outnum(valueOf(cells[1]));out(32);'
            'fill(&entry);outnum(read(entry));out(32);entry=saved();outnum(read(entry));out(32);'
            'auto list=items();outnum(read(list[0]));out(32);outnum(read(list[1]));\n', encoding="utf-8",
        )
        intermediate = self.directory / "pointer-cells.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        ir = intermediate.read_text(encoding="utf-8")
        self.assertIn("out_pointer[struct:Number]", ir)
        self.assertIn("std_array_pointer[demo::Number]_2", ir)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"11 12 21 22 21 22")

        source.write_text(declarations + 'real wrong=1;fill(&wrong);', encoding="utf-8")
        invalid = self.cli(source, "--check")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"argument requires the address of a value of type int", invalid.stderr)

    def test_cpp_conversion_operators_select_exact_result_and_receiver_qualifiers(self):
        (self.directory / "conversions.hpp").write_text(
            '#include <cstdint>\n'
            'namespace demo {\n'
            'class Gauge {\n'
            '    double value;\n'
            'public:\n'
            '    explicit Gauge(double initial) : value(initial) {}\n'
            '    explicit operator bool() const & { return value > 0; }\n'
            '    explicit operator double() const & { return value; }\n'
            '    explicit operator int32_t() && { value = -value; return 17; }\n'
            '};\n}\n', encoding="utf-8",
        )
        source = self.directory / "conversions.y"
        declarations = (
            '#include cpp "conversions.hpp"\n'
            'extern pointer Handle as demo::Gauge;\n'
            'extern pointer ReadOnly as const demo::Gauge;\n'
            'extern cpp Handle create(real value) as new demo::Gauge;\n'
            'extern cpp void release(Handle value) as delete demo::Gauge;\n'
            'extern cpp bool ready(ReadOnly value) as const_convert demo::Gauge &;\n'
            'extern cpp real reading(ReadOnly value) as const_convert demo::Gauge &;\n'
            'extern cpp i32 commit(Handle value) as convert demo::Gauge &&;\n'
        )
        source.write_text(
            declarations + 'void test(){int gauge=create(3.25);defer release(gauge);'
            'outnum(ready(gauge));out(32);outnum(reading(gauge));out(32);outnum(commit(gauge));out(32);'
            'outnum(ready(gauge));out(32);outnum(reading(gauge));}test();\n', encoding="utf-8",
        )
        intermediate = self.directory / "conversions.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FCALL cpp.const_convert.lvalue demo::Gauge", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 3.25 17 0 -3.25")

        source.write_text(declarations + 'extern cpp i32 invalid(ReadOnly value) as convert demo::Gauge &&;',
                          encoding="utf-8")
        invalid = self.cli(source, "--check")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"typed C++ conversion receiver must match the class and const qualification", invalid.stderr)

    def test_cpp_bitset_maps_each_bit_without_narrowing_to_a_machine_word(self):
        (self.directory / "bitset.hpp").write_text(
            '#include <bitset>\n#include <optional>\n'
            'using Mask = std::bitset<70>;\n'
            'inline std::optional<Mask> select(bool present) {\n'
            '    if (!present) return {};\n'
            '    Mask result; result.set(0).set(65).set(69); return result;\n'
            '}\n'
            'inline Mask rotate(Mask value) { return value << 1; }\n'
            'inline void toggle(Mask &value) { value.flip(69); }\n',
            encoding="utf-8",
        )
        source = self.directory / "bitset.y"
        declarations = (
            '#include cpp "bitset.hpp"\n'
            'extern record value Mask(bool bits[70]) as std::bitset<70>;\n'
            'extern optional Reading(Mask);\n'
            'extern cpp Reading select(bool present);\n'
            'extern cpp Mask rotate(Mask value);\n'
            'extern cpp void toggle(ref_Mask value);\n'
        )
        source.write_text(
            declarations + 'auto [present,mask]=select(true);outnum(present);out(32);'
            'outnum(mask.bits[69]);out(32);outnum(mask.bits[67]);out(32);'
            'auto shifted=rotate(mask);outnum(shifted.bits[66]);out(32);outnum(shifted.bits[1]);out(32);'
            'toggle(&mask);outnum(mask.bits[69]);out(32);auto empty=select(false);'
            'outnum(empty.present);out(32);outnum(empty.value.bits[65]);\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"1 1 0 1 1 0 0 0")

        source.write_text(declarations.replace("bits[70]", "bits[69]") + "select(true);", encoding="utf-8")
        invalid = self.cli(source, "--check-native")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"std::bitset length mismatch", invalid.stderr)

    def test_native_long_double_uses_exact_abi_and_real_cells(self):
        (self.directory / "extended.h").write_text(
            "static inline long double midpoint(long double a, long double b) { return (a + b) / 2.0L; }\n"
            "static inline void write_extended(long double *value) { *value = 6.25L; }\n",
            encoding="utf-8",
        )
        (self.directory / "extended.hpp").write_text(
            "#include <complex>\n#include <vector>\n"
            "inline double precision(double) { return 32.0; }\n"
            "inline long double precision(long double value) { return value + 0.125L; }\n"
            "inline void increment(long double &value) { value += 0.5L; }\n"
            "inline long double sum_extended(const std::vector<long double>& values) {\n"
            "    long double sum = 0;\n"
            "    for (auto value : values) sum += value;\n"
            "    return sum;\n"
            "}\n"
            "inline long double apply_extended(long double (*callback)(long double), long double value) {\n"
            "    return callback(value) + 0.5L;\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "extended.y"
        source.write_text(
            '#include c "extended.h"\n#include cpp "extended.hpp"\n'
            "extern c long_double midpoint(long_double a,long_double b);\n"
            "extern c void writeExtended(out_long_double x) as write_extended;\n"
            "extern cpp long_double precise(long_double value) as precision;\n"
            "extern cpp real regular(real value) as precision;\n"
            "extern cpp void increment(ref_long_double value);\n"
            "extern cpp long_double sumExtended(std_vector_ref_long_double values) as sum_extended;\n"
            "extern callback Adjust(long_double) returns long_double;\n"
            "extern cpp long_double applyExtended(Adjust callback,long_double value) as apply_extended;\n"
            "extern record value Wave(long_double re,long_double im) as std::complex<long double>;\n"
            "extern cpp Wave conjugate(constref_Wave value) as std::conj;\n"
            "real adjust(real value){return value+0.25;}\n"
            "auto value=midpoint(3,4);increment(&value);outnum(value);out(32);\n"
            "outnum(precise(value));out(32);outnum(regular(value));out(32);\n"
            "writeExtended(&value);outnum(value);out(32);\n"
            "real items[2]=[2.5,3.75];outnum(sumExtended(items));out(32);\n"
            "outnum(applyExtended(&adjust,2.25));out(32);\n"
            "Wave wave;wave.re=1.5;wave.im=2.25;outnum(conjugate(wave).im);\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "extended.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"4 4.125 32 6.25 6.25 3 -2.25")

    def test_native_unicode_code_unit_types_select_exact_overloads_and_validate_width(self):
        (self.directory / "units.h").write_text(
            "#include <uchar.h>\n"
            "static inline char16_t identity16(char16_t input) { return input; }\n"
            "static inline char32_t identity32(char32_t input) { return input; }\n",
            encoding="utf-8",
        )
        (self.directory / "units.hpp").write_text(
            "#include <cstdint>\n"
            "inline int32_t classify(char8_t) { return 8; }\n"
            "inline int32_t classify(char16_t) { return 16; }\n"
            "inline int32_t classify(char32_t) { return 32; }\n",
            encoding="utf-8",
        )
        source = self.directory / "units.y"
        declarations = (
            '#include c "units.h"\n#include cpp "units.hpp"\n'
            "extern c char16_t identity16(char16_t input);\n"
            "extern c char32_t identity32(char32_t input);\n"
            "extern cpp i32 eight(char8_t input) as classify;\n"
            "extern cpp i32 sixteen(char16_t input) as classify;\n"
            "extern cpp i32 thirtyTwo(char32_t input) as classify;\n"
        )
        source.write_text(
            declarations + "outnum(identity16(65535));out(32);outnum(identity32(4294967295));out(32);"
            "outnum(eight(255));out(32);outnum(sixteen(55296));out(32);outnum(thirtyTwo(1114112));",
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"65535 4294967295 8 16 32")
        rejected = self.cli(source, "--check-native", "--cpp-standard", "17")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"char8_t bindings require C++20", rejected.stderr)

        source.write_text(declarations + "outnum(identity16(65536));", encoding="utf-8")
        self.compile(source)
        rejected = self.run_native()
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"foreign argument 1 out of range for char16_t", rejected.stderr)
        intermediate = self.directory / "units.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("// y-native-cpp-feature char8_t", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        rejected = self.run_native()
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"foreign argument 1 out of range for char16_t", rejected.stderr)

        source.write_text("extern c char8_t invalid(char8_t input);", encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"char8_t bindings require C++20", rejected.stderr)

    def test_cpp_u8string_selects_cxx20_and_preserves_utf8_byte_sequences(self):
        (self.directory / "u8string.hpp").write_text(
            '#include <cstdint>\n#include <string>\n#include <string_view>\n'
            'inline int32_t byteCount(const std::u8string &text) { return static_cast<int32_t>(text.size()); }\n'
            'inline std::u8string_view echo(std::u8string_view text) { return text; }\n'
            'inline std::u8string invalid() { return {char8_t(0xc0),char8_t(0x80)}; }\n', encoding="utf-8",
        )
        source = self.directory / "u8string.y"
        source.write_text(
            '#include cpp "u8string.hpp"\n'
            'extern cpp i32 byteCount(std_u8string_ref value);\n'
            'extern cpp std_u8string_view echo(std_u8string_view value);\n'
            'extern cpp std_u8string invalid();\n'
            'int data[4]=[65,38634,128512,0];int decoded[4];\n'
            'outnum(byteCount(data,4));out(32);outnum(echo(data,4,decoded,4));out(32);'
            'outnum(decoded[2]);out(32);outnum(decoded[3]);out(32);'
            'outnum(invalid(decoded,4));out(32);outnum(decoded[0]);\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"9 4 128512 0 -1 65")
        result = self.cli(source, "--check-native", "--cpp-standard", "17")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"std::u8string bindings require C++20", result.stderr)

    def test_cpp_utf16_and_utf32_strings_preserve_code_points_and_reject_invalid_units(self):
        (self.directory / "unicode-units.hpp").write_text(
            '#include <cstdint>\n#include <string>\n#include <string_view>\n'
            'inline int32_t units16(std::u16string_view text) { return static_cast<int32_t>(text.size()); }\n'
            'inline int32_t units32(const std::u32string &text) { return static_cast<int32_t>(text.size()); }\n'
            'inline std::u16string_view echo16(std::u16string_view text) { return text; }\n'
            'inline std::u32string reverse32(std::u32string text) { return {text.rbegin(),text.rend()}; }\n'
            'inline std::u16string bad16() { return {u\'A\', char16_t(0xd800)}; }\n'
            'inline std::u32string bad32() { return {U\'A\', char32_t(0x110000)}; }\n',
            encoding="utf-8",
        )
        source = self.directory / "unicode-units.y"
        source.write_text(
            '#include <system.y>\n#include cpp "unicode-units.hpp"\n'
            'extern cpp i32 units16(std_u16string_view value);\n'
            'extern cpp i32 units32(std_u32string_ref value);\n'
            'extern cpp std_u16string_view echo16(std_u16string_view value);\n'
            'extern cpp std_u32string reverse32(auto_std_u32string value);\n'
            'extern cpp std_u16string bad16();\nextern cpp std_u32string bad32();\n'
            'int text[4]=[65,128512,0,38634];int output[5];\n'
            'if(args_count()==1){text[0]=55296;units16(text,4);}\n'
            'outnum(units16(text,4));out(32);outnum(units32(text,4));out(32);'
            'outnum(echo16(text,4,output,5));out(32);outnum(output[1]);out(32);outnum(output[2]);out(32);'
            'outnum(reverse32("雪😀",output,5));out(32);out(output[0]);out(output[1]);out(32);'
            'output[0]=99;outnum(bad16(output,5));out(32);outnum(bad32(output,5));out(32);'
            'outnum(echo16(text,4,output,2));out(32);outnum(output[0]);\n',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), "5 4 4 128512 0 2 😀雪 -1 -1 -2 99".encode("utf-8"))
        invalid = subprocess.run([str(self.program), "surrogate"], capture_output=True, timeout=5)
        self.assertEqual((invalid.returncode, invalid.stdout), (1, b""))
        self.assertIn(b"invalid Unicode", invalid.stderr)

    def test_cpp_string_variables_copy_text_and_store_owned_values(self):
        (self.directory / "string-fields.hpp").write_text(
            '#include <string>\n#include <string_view>\n'
            'struct Label { std::string name = "first"; std::wstring wide = L"wide"; };\n'
            'inline std::string global_label = "global";\n'
            'inline const std::string_view stable_view("x\\0y", 3);\n',
            encoding="utf-8",
        )
        source = self.directory / "string-fields.y"
        declarations = (
            '#include cpp "string-fields.hpp"\n'
            'extern pointer Handle as Label;\n'
            'extern cpp Handle create() as new Label;\n'
            'extern cpp void release(Handle label) as delete Label;\n'
            'extern cpp std_string read(Handle label) as get_field Label::name;\n'
            'extern cpp void write(Handle label,auto_std_string text) as set_field Label::name;\n'
            'extern cpp std_wstring wide(Handle label) as get_field Label::wide;\n'
            'extern cpp void writeWide(Handle label,auto_std_wstring text) as set_field Label::wide;\n'
            'extern cpp std_string globalName() as get global_label;\n'
            'extern cpp void setGlobal(auto_std_string text) as set global_label;\n'
            'extern cpp std_string_view view() as get stable_view;\n'
        )
        source.write_text(
            declarations + 'void test(){int handle=create();defer release(handle);int cells[16];'
            'outnum(read(handle,cells,16));out(32);'
            'write(handle,"雪😀");outnum(read(handle,cells,16));out(32);out(cells[0]);out(cells[1]);out(32);'
            'writeWide(handle,"😀雪");outnum(wide(handle,cells,16));out(32);out(cells[0]);out(cells[1]);out(32);'
            'setGlobal("新的");outnum(globalName(cells,16));out(32);out(cells[0]);out(cells[1]);out(32);'
            'outnum(view(cells,16));out(32);outnum(cells[1]);}test();\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), "5 2 雪😀 2 😀雪 2 新的 3 0".encode("utf-8"))

        source.write_text(declarations + 'extern cpp void invalid(std_string_view value) as set stable_view;',
                          encoding="utf-8")
        result = self.cli(source, "--check")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"foreign variable bindings require a scalar, pointer, record, or supported C++ string type",
                      result.stderr)

    def test_cpp_std_array_fields_copy_nested_values_and_preserve_fixed_shape(self):
        (self.directory / "array-fields.hpp").write_text(
            '#include <array>\n#include <cstdint>\n'
            'struct Sample { float value; };\n'
            'struct Batch {\n'
            '    std::array<Sample, 2> items;\n'
            '    std::array<bool, 2> flags;\n'
            '    int16_t raw[2];\n'
            '};\n'
            'struct Fractions { std::array<float, 2> readings; };\n'
            'inline Batch origin() { return {{{Sample{1.25f}, Sample{2.5f}}}, {true,false}, {4,5}}; }\n'
            'inline void adjust(Batch &batch) {\n'
            '    batch.items[1].value += batch.items[0].value;\n'
            '    batch.flags[0] = batch.flags[1];\n'
            '    batch.raw[1] += batch.raw[0];\n'
            '}\n'
            'inline Fractions fractions() { return {{2.75f, 5.25f}}; }\n',
            encoding="utf-8",
        )
        source = self.directory / "array-fields.y"
        declarations = (
            '#include cpp "array-fields.hpp"\n'
            'extern record value Sample(real32 value) as Sample;\n'
            'extern record value Batch(std_array_Sample_2 items,std_array_bool_2 flags,i16 raw[2]) as Batch;\n'
            'extern cpp Batch origin();\nextern cpp void adjust(ref_Batch batch);\n'
        )
        source.write_text(
            declarations + 'auto batch=origin();auto [items,flags,raw]=batch;outnum(len(items));out(32);'
            'outnum(items[0].value);out(32);outnum(flags[0]);out(32);'
            'adjust(&batch);outnum(batch.items[1].value);out(32);outnum(!batch.flags[0]);out(32);'
            'outnum(batch.raw[1]);out(32);outnum(raw[1]);\n', encoding="utf-8",
        )
        intermediate = self.directory / "array-fields.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        ir = intermediate.read_text(encoding="utf-8")
        self.assertIn("std_array[record[Sample/real32:value]/2]:items", ir)
        self.assertIn("array[i16/2]:raw", ir)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"2 1.25 1 3.75 1 9 5")

        source.write_text(
            '#include cpp "array-fields.hpp"\n'
            'extern record value Fractions(std_array_real32_2 readings) as Fractions;\n'
            'extern cpp Fractions fractions();outnum(fractions().readings[1]);\n',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"5.25")

        source.write_text(declarations.replace("std_array_Sample_2", "std_array_Sample_3") + "origin();",
                          encoding="utf-8")
        invalid = self.cli(source, "--check-native")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"record field type mismatch for Batch.items", invalid.stderr)

    def test_foreign_native_integer_and_wide_character_types_match_platform(self):
        (self.directory / "integer-widths.h").write_text(
            '#include <wchar.h>\n'
            'static inline wchar_t next_unit(wchar_t unit) { return (wchar_t)(unit + 1); }\n'
            'static inline wint_t wide_eof(void) { return WEOF; }\n'
            'static inline int actual_short(short value, unsigned short other) { return value - other; }\n',
            encoding="utf-8",
        )
        (self.directory / "integer-widths.hpp").write_text(
            '#include <optional>\n'
            'inline int selected(wchar_t) { return 99; }\n'
            'inline int selected(int) { return 2; }\n'
            'inline std::optional<unsigned int> keep(unsigned int value) { return value; }\n',
            encoding="utf-8",
        )
        source = self.directory / "integer-widths.y"
        source.write_text(
            '#include <system.y>\n#include c "integer-widths.h"\n#include cpp "integer-widths.hpp"\n'
            'extern c wchar_t nextUnit(wchar_t value) as next_unit;\n'
            'extern c wint_t wideEof() as wide_eof;\n'
            'extern c c_int actualShort(short value,ushort other) as actual_short;\n'
            'extern cpp c_int wideTag(wchar_t value) as selected;\n'
            'extern cpp c_int intTag(c_int value) as selected;\n'
            'extern optional Maybe(c_uint);\n'
            'extern cpp Maybe keep(c_uint value);\n'
            'if(args_count()==1){outnum(nextUnit(-1));out(32);}\n'
            'if(args_count()==2){actualShort(1,65536);}\n'
            'if(args_count()==3){intTag(2147483648);}\n'
            'outnum(nextUnit(65));out(32);outnum(wideTag(65));out(32);outnum(intTag(65));out(32);'
            'outnum(actualShort(-3,1));out(32);outnum(wideEof());out(32);'
            'auto item=keep(4294967295);outnum(item.present);out(32);outnum(item.value);\n',
            encoding="utf-8",
        )
        self.compile(source)
        eof = b"65535" if self.target == WINDOWS else b"4294967295"
        expected = b"66 99 2 -4 " + eof + b" 1 4294967295"
        self.assert_run(self.run_native(), expected)
        for count, argument, kind in ((1, 1, "wchar_t"), (2, 2, "ushort"), (3, 1, "c_int")):
            result = subprocess.run([str(self.program), *(["check"] * count)], capture_output=True, timeout=5)
            if count == 1 and self.target == LINUX:
                self.assert_run(result, b"0 " + expected)
            else:
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                self.assertIn(f"foreign argument {argument} out of range for {kind}".encode(), result.stderr)

    def test_cpp_member_fields_bind_through_typed_receivers(self):
        (self.directory / "member-fields.hpp").write_text(
            '#include <cstdint>\n'
            'namespace demo {\n'
            'struct Vector { double x; double y; };\n'
            'struct Base { const int32_t tag = 9; };\n'
            'struct Sensor : Base { double offset = 2.5; double auxiliary = 0; Vector point{1.25, 3.5}; };\n'
            'inline const Sensor &fixture() { static Sensor sensor; return sensor; }\n'
            'inline const Sensor *staticSensor() { return &fixture(); }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "member-fields.y"
        declarations = (
            '#include <system.y>\n#include cpp "member-fields.hpp"\n'
            'extern pointer Handle as demo::Sensor;\n'
            'extern pointer ReadOnly as const demo::Sensor;\n'
            'extern record value Vector(real x,real y) as demo::Vector;\n'
            'extern cpp Handle create() as new demo::Sensor;\n'
            'extern cpp void release(Handle sensor) as delete demo::Sensor;\n'
            'extern cpp ReadOnly fixture() as demo::staticSensor;\n'
            'extern cpp i32 serial(ReadOnly sensor) as get_field demo::Sensor::tag;\n'
            'extern cpp real offset(Handle sensor) as get_field demo::Sensor::offset;\n'
            'extern cpp void setOffset(Handle sensor,real value) as set_field demo::Sensor::offset;\n'
            'extern cpp Vector point(Handle sensor) as get_field demo::Sensor::point;\n'
            'extern cpp void setPoint(Handle sensor,Vector point) as set_field demo::Sensor::point;\n'
        )
        source.write_text(
            declarations + 'void run(){int sensor=create();defer release(sensor);'
            'outnum(serial(fixture()));out(32);outnum(offset(sensor));out(32);'
            'setOffset(sensor,4.75);outnum(offset(sensor));out(32);'
            'auto value=point(sensor);value.y=value.x+2;setPoint(sensor,value);outnum(point(sensor).y);}\n'
            'if(args_count()==1){offset(0);}run();\n', encoding="utf-8",
        )
        intermediate = self.directory / "member-fields.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("FCALL cpp.get_field demo::Sensor::point", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"9 2.5 4.75 3.25")
        result = subprocess.run([str(self.program), "null"], capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout), (1, b""))
        self.assertIn(b"C++ member receiver is null", result.stderr)

        for binding, check, diagnostic in (
            ('extern cpp void wrong(ReadOnly sensor,real value) as set_field demo::Sensor::offset;', '--check',
             b"typed C++ field receiver must match the class and const qualification"),
            ('extern cpp void immutable(Handle sensor,i32 value) as set_field demo::Sensor::tag; immutable(0,1);',
             '--check-native', b"variable type or const qualification mismatch"),
            ('extern cpp i32 mismatch(Handle sensor) as get_field demo::Sensor::auxiliary; mismatch(0);',
             '--check-native', b"variable type or const qualification mismatch"),
        ):
            with self.subTest(binding=binding):
                source.write_text(declarations + binding, encoding="utf-8")
                result = self.cli(source, check)
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                self.assertIn(diagnostic, result.stderr)

    def test_cpp_chrono_time_points_preserve_epoch_units_and_nested_values(self):
        (self.directory / "time-points.hpp").write_text(
            "#include <chrono>\n#include <optional>\n"
            "using Clock = std::chrono::system_clock;\n"
            "using Millis = std::chrono::milliseconds;\n"
            "using Stamp = std::chrono::time_point<Clock, Millis>;\n"
            "inline Stamp from_ticks(int64_t ticks) { return Stamp{Millis{ticks}}; }\n"
            "inline void advance(Stamp& point, Millis by) { point += by; }\n"
            "inline std::optional<Stamp> normalize(Stamp point) {\n"
            "    return point < Stamp{} ? std::nullopt : std::optional<Stamp>{point};\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "time-points.y"
        declarations = (
            '#include cpp "time-points.hpp"\n'
            "extern record value Millis(i64 ticks) as std::chrono::milliseconds;\n"
            "extern record value Stamp(Millis sinceEpoch) as "
            "std::chrono::time_point<std::chrono::system_clock,std::chrono::milliseconds>;\n"
            "extern optional MaybeStamp(Stamp);\n"
            "extern cpp Stamp fromTicks(i64 ticks) as from_ticks;\n"
            "extern cpp void advance(ref_Stamp point,Millis by);\n"
            "extern cpp MaybeStamp normalize(Stamp point);\n"
        )
        source.write_text(
            declarations + "auto point=fromTicks(-250);Millis offset;offset.ticks=500;\n"
            "outnum(point.sinceEpoch.ticks);out(32);\n"
            "auto empty=normalize(point);outnum(empty.present);out(32);\n"
            "advance(&point,offset);auto selected=normalize(point);\n"
            "outnum(selected.present);out(32);outnum(selected.value.sinceEpoch.ticks);\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "time-points.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"-250 0 1 250")

        invalid_layout = declarations.replace("Stamp(Millis sinceEpoch)", "Stamp(i64 sinceEpoch)")
        source.write_text(invalid_layout, encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"std::chrono::time_point requires one duration field", rejected.stderr)

        mismatched = declarations.replace("Millis(i64 ticks) as std::chrono::milliseconds",
                                          "Millis(i64 ticks) as std::chrono::microseconds")
        source.write_text(mismatched + "outnum(fromTicks(10).sinceEpoch.ticks);", encoding="utf-8")
        rejected = self.cli(source, "--check-native")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"std::chrono::time_point duration mismatch", rejected.stderr)

    def test_cpp_chrono_durations_keep_representation_and_units(self):
        (self.directory / "chrono-values.hpp").write_text(
            "#include <array>\n#include <chrono>\n#include <optional>\n"
            "using Millis = std::chrono::milliseconds;\n"
            "using Fractions = std::chrono::duration<double, std::ratio<1,100>>;\n"
            "inline Millis twice(Millis value) { return value * 2; }\n"
            "inline Millis as_millis(Fractions value) { return std::chrono::duration_cast<Millis>(value); }\n"
            "inline std::optional<Fractions> half(Fractions value) { return value / 2; }\n"
            "inline void adjust(Millis &value) { value -= Millis{5}; }\n"
            "inline void change(std::array<Millis, 2> &values) { values[1] += values[0]; }\n",
            encoding="utf-8",
        )
        source = self.directory / "chrono-values.y"
        declarations = (
            '#include cpp "chrono-values.hpp"\n'
            "extern record value Millis(i64 ticks) as std::chrono::milliseconds;\n"
            "extern record value Fractions(real count) as std::chrono::duration<double,std::ratio<1,100>>;\n"
            "extern optional Half(Fractions);\n"
            "extern cpp Millis twice(Millis value);\n"
            "extern cpp Millis asMillis(Fractions value) as as_millis;\n"
            "extern cpp Half half(Fractions value);\n"
            "extern cpp void adjust(ref_Millis value);\n"
            "extern cpp void change(std_array_mut_Millis_2 values);\n"
        )
        source.write_text(
            declarations + "Millis value;value.ticks=-3000;Fractions partial;partial.count=12.5;\n"
            "outnum(twice(value).ticks);out(32);adjust(&value);outnum(value.ticks);out(32);\n"
            "outnum(asMillis(partial).ticks);out(32);auto data=half(partial);"
            "outnum(data.present);out(32);outnum(data.value.count);out(32);\n"
            "Millis values[2];values[0].ticks=3;values[1].ticks=8;change(values);outnum(values[1].ticks);\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "chrono-values.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"-6000 -3005 125 1 6.25 11")

        for invalid, check, diagnostic in (
            (declarations.replace("i64 ticks", "i32 ticks") + "Millis value;twice(value);", "--check-native",
             b"std::chrono::duration representation mismatch"),
            (declarations.replace("i64 ticks", "u64 ticks") + "Millis value;twice(value);", "--check-native",
             b"std::chrono::duration representation mismatch"),
            ("extern record value Millis(i64 first,i64 second) as std::chrono::milliseconds;", "--check",
             b"std::chrono::duration requires one numeric field"),
            ("extern record value Millis(i64 ticks) as std::chrono::milliseconds;extern c void invalid(Millis value);",
             "--check", b"std::chrono::duration bindings require C++ linkage"),
        ):
            with self.subTest(diagnostic=diagnostic):
                source.write_text(invalid, encoding="utf-8")
                result = self.cli(source, check)
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                self.assertIn(diagnostic, result.stderr)

    def test_foreign_boolean_sequences_keep_typed_y_arrays_and_integer_cells(self):
        (self.directory / "flags.h").write_text(
            "#include <stdbool.h>\n#include <stddef.h>\n"
            "static inline bool any(const bool *flags, size_t count) {\n"
            "    for (size_t i = 0; i < count; i++) if (flags[i]) return true;\n"
            "    return false;\n}\n"
            "static inline void invert(bool *flags, size_t count) {\n"
            "    for (size_t i = 0; i < count; i++) flags[i] = !flags[i];\n}\n",
            encoding="utf-8",
        )
        (self.directory / "flags.hpp").write_text(
            "#include <array>\n#include <vector>\n"
            "inline std::array<bool, 2> flags() { return {false, true}; }\n"
            "inline void flip(std::vector<bool>& input) { input.flip(); }\n"
            "inline std::vector<bool> reverse(const std::vector<bool>& input) {\n"
            "    return {input.rbegin(), input.rend()};\n}\n",
            encoding="utf-8",
        )
        source = self.directory / "flags.y"
        source.write_text(
            '#include <system.y>\n#include c "flags.h"\n#include cpp "flags.hpp"\n'
            "extern c bool any(array_in_bool input);\n"
            "extern c void invert(array_inout_bool input);\n"
            "extern cpp std_array_bool_2 flags();\n"
            "extern cpp void flip(std_vector_mut_bool input);\n"
            "extern cpp std_vector_bool reverse(std_vector_ref_bool input);\n"
            "bool read(const bool input[]){return any(input);}\n"
            "int raw[2]=[0,1];if(args_count()>0){raw[0]=2;}\n"
            "outnum(!any(raw));out(32);auto values=flags();outnum(!values[0]);out(32);\n"
            "flip(values);outnum(values[0]);out(32);bool output[2];\n"
            "outnum(reverse(values,output));out(32);outnum(output[1]);out(32);\n"
            "invert(output);outnum(read(output));out(32);outnum(!output[1]);\n",
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"0 1 1 2 1 1 1")
        invalid = subprocess.run([str(self.program), "invalid"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"buffer argument 1 out of range for bool", invalid.stderr)

    def test_cpp_object_bindings_call_std_string_from_y(self):
        self.compile(ROOT / "examples" / "native_cpp_string.y", "--strict-includes",
                     "--native-cpp-header", "string")
        self.assert_run(self.run_native(), b"2 1 1\n")

    def test_foreign_unicode_calls_c_and_cpp_standard_libraries(self):
        self.compile(ROOT / "examples" / "native_cpp_unicode.y", "--strict-includes",
                     "--native-c-header", "string.h", "--native-cpp-header", "string")
        self.assert_run(self.run_native(), "11 4\n你好 🙂\n".encode("utf-8"))

    def test_native_headers_in_source_resolve_relative_to_include_and_survive_ir_export(self):
        folder = self.directory / "bindings"
        folder.mkdir()
        header = folder / "sample header.h"
        header.write_text('static int16_t scale(int16_t value) { return value * 3; }\n', encoding="utf-8")
        (folder / "binding.y").write_text(
            '#ifdef DISABLED\n#include c "missing.h"\n#endif\n'
            '#include c "sample header.h"\nextern c i16 scale(i16 value);\n',
            encoding="utf-8",
        )
        source = self.directory / "main.y"
        source.write_text('#include "bindings/binding.y"\noutnum(scale(14));\n', encoding="utf-8")
        self.compile(source, "--strict-includes", "--native-c-header", header)
        self.assert_run(self.run_native(), b"42")

        exported = self.directory / "exported.ir"
        self.assertEqual(self.cli(source, "--target", "ir", "-o", exported).returncode, 0)
        self.assertIn("y-native-header c ", exported.read_text(encoding="utf-8"))
        self.compile(exported, "--from-ir")
        self.assert_run(self.run_native(), b"42")

        raw_c = self.directory / "exported.c"
        self.assertEqual(self.cli(exported, "--from-ir", "--target", "c", "-o", raw_c).returncode, 0)
        self.assertIn(f'#include "{header.resolve().as_posix()}"', raw_c.read_text(encoding="utf-8"))

    def test_explicit_cpp_templates_support_integral_arguments_and_nested_names(self):
        header = self.directory / "templates.hpp"
        header.write_text(
            '#include <stdint.h>\nnamespace demo {\n'
            'template<int X, int Y> struct Policy { static constexpr int32_t value = X + Y; };\n'
            'template<class Mode, int Bias> struct Box {\n'
            '    template<class Extra> int32_t score() const { return Mode::value + Bias + Extra::value; }\n'
            '};\n'
            'template<int Offset> int32_t shift(int32_t value) { return value + Offset; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "templates.y"
        source.write_text(
            '#include cpp "templates.hpp"\n#include cpp <array>\n'
            'extern pointer box as demo::Box<demo::Policy<2, 3>, 9>;\n'
            'extern pointer array as std::array<int32_t, 3>;\n'
            'extern cpp i32 shift(i32 input) as demo::shift<-7>;\n'
            'extern cpp box create() as new demo::Box<demo::Policy<2, 3>, 9>;\n'
            'extern cpp i32 score(box self) as const_method demo::Box<demo::Policy<2,3>,9>::score<demo::Policy<4,8>>;\n'
            'extern cpp void release(box self) as delete demo::Box<demo::Policy<2,3>,9>;\n'
            'extern cpp array make_array() as new std::array<int32_t,3>;\n'
            'extern cpp u64 array_size(array self) as const_method std::array<int32_t,3>::size;\n'
            'extern cpp void drop_array(array self) as delete std::array<int32_t,3>;\n'
            'int instance=create();int values=make_array();'
            'outnum(shift(20));out(32);outnum(score(instance));out(32);outnum(array_size(values));'
            'release(instance);drop_array(values);',
            encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"13 26 3")

    def test_foreign_records_marshal_named_fields_for_c_and_cpp_by_value(self):
        c_header = self.directory / "pair.h"
        c_header.write_text(
            '#include <stdint.h>\nstruct Pair { int32_t a, b; };\n'
            'struct Pair step(struct Pair input, int32_t delta);\n', encoding="utf-8",
        )
        unit_c = self.directory / "pair.c"
        unit_c.write_text(
            '#include "pair.h"\nstruct Pair step(struct Pair input, int32_t delta) {\n'
            '    struct Pair result = {input.a + delta, input.b - delta}; return result;\n'
            '}\n', encoding="utf-8",
        )
        cpp_header = self.directory / "sample.hpp"
        cpp_header.write_text(
            '#include <stdint.h>\nnamespace demo {\n'
            'struct Sample { double amount; int32_t count; int16_t weight; };\n'
            'Sample lift(Sample input, int32_t delta);\n}\n', encoding="utf-8",
        )
        unit_cpp = self.directory / "sample.cpp"
        unit_cpp.write_text(
            '#include "sample.hpp"\nnamespace demo {\n'
            'Sample lift(Sample input, int32_t delta) {\n'
            '    return {input.amount + 0.5, input.count + delta, static_cast<int16_t>(input.weight - 1)};\n'
            '}\n}\n', encoding="utf-8",
        )
        source = self.directory / "records.y"
        source.write_text(
            '#include <system.y>\n'
            'extern record pair(i32 a,i32 b) as struct Pair;\n'
            'extern record sample(i16 weight,f64 amount,i32 count) as demo::Sample;\n'
            'extern c pair step(pair input,i32 delta);\n'
            'extern cpp sample lift(sample input,i32 delta) as demo::lift;\n'
            'int pair_data[2];pair_data[0]=10;pair_data[1]=1;'
            'int input[3];input[0]=5;input[1]=f64bits(-1.25);input[2]=10;int output[3];'
            'if(args_count()==1){step(99999,1,&pair_data[0]);}'
            'if(args_count()==2){lift(&input[0],1,99999);}'
            'if(args_count()==3){input[0]=40000;lift(&input[0],1,&output[0]);}'
            'outnum(step(&pair_data[0],2,&pair_data[0]));out(32);'
            'outnum(pair_data[0]);out(32);outnum(pair_data[1]);out(32);'
            'outnum(lift(&input[0],7,&output[0]));out(32);outnum(output[0]);out(32);'
            'outnum(output[1]==f64bits(-0.75));out(32);outnum(output[2]);',
            encoding="utf-8",
        )
        self.compile(source, "--native-c-header", c_header, "--native-cpp-header", cpp_header,
                     "--native-source", unit_c, "--native-source", unit_cpp)
        self.assert_run(self.run_native(), b"2 12 -1 3 4 1 17")
        for count, message in enumerate((
            b"foreign record argument 1 is outside Y memory",
            b"foreign record result is outside Y memory",
            b"foreign record argument 1 field weight out of range for i16",
        ), 1):
            with self.subTest(count=count):
                invalid = subprocess.run([str(self.program), *("x",) * count],
                                         capture_output=True, timeout=5)
                self.assertEqual(invalid.returncode, 1)
                self.assertEqual(invalid.stdout, b"")
                self.assertIn(message, invalid.stderr)

    def test_foreign_record_field_type_must_match_header(self):
        source = self.directory / "wrong-record.y"
        source.write_text(
            'extern record quotient(i16 quot,i32 rem) as div_t;\n'
            'extern c quotient divide(i32 numerator,i32 denominator) as div;\n'
            'int parts[2];divide(17,5,&parts[0]);', encoding="utf-8",
        )
        result = self.cli(source, "--target", "native", "--native-c-header", "stdlib.h", "-o", self.program)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"Y foreign record field type mismatch for div_t.quot", result.stderr)
        self.assertFalse(self.program.exists())

    def test_foreign_record_marshals_nested_records_arrays_and_typed_pointers(self):
        header = self.directory / "frames.h"
        header.write_text(
            '#include <stdint.h>\n'
            'struct Ticket { int32_t id; };\n'
            'struct Small { int16_t values[2]; };\n'
            'struct Frame { struct Small samples[2]; double amount; const struct Ticket *owner; };\n'
            'static struct Frame advance(struct Frame input) {\n'
            '    static const struct Ticket ticket = {17};\n'
            '    input.samples[1].values[0] += input.samples[0].values[1];\n'
            '    input.amount += 0.25; input.owner = &ticket; return input;\n'
            '}\n'
            'static int32_t read_ticket(const struct Ticket *owner) { return owner->id; }\n',
            encoding="utf-8",
        )
        cpp_header = self.directory / "frames.hpp"
        cpp_header.write_text(
            '#include <stdint.h>\nnamespace demo {\n'
            'struct Item { float values[2]; };\n'
            'struct Frame { int32_t id; Item items[2]; };\n'
            'inline Frame shift(Frame input) {\n'
            '    input.items[0].values[1] += input.items[1].values[0];\n'
            '    input.id += 3; return input;\n'
            '}\n}\n',
            encoding="utf-8",
        )
        source = self.directory / "nested.y"
        code = (
            '#include <system.y>\n'
            'extern pointer ticket as const struct Ticket;\n'
            'extern record small(i16 values[2]) as struct Small;\n'
            'extern record frame(ticket owner,small samples[2],f64 amount) as struct Frame;\n'
            'extern c frame advance(frame input);\n'
            'extern c i32 read_ticket(ticket value);\n'
            'extern record item(f32 values[2]) as demo::Item;\n'
            'extern record picture(item items[2],i32 id) as demo::Frame;\n'
            'extern cpp picture shift(picture input) as demo::shift;\n'
            'int c_data[6];c_data[2]=5;c_data[3]=6;c_data[5]=f64bits(1.0);'
            'if(args_count()==1){c_data[4]=40000;}'
            'outnum(advance(&c_data[0],&c_data[0]));out(32);'
            'outnum(c_data[3]);out(32);outnum(c_data[5]==f64bits(1.25));out(32);'
            'outnum(read_ticket(c_data[0]));out(32);'
            'int cpp_data[5];int transformed[5];'
            'cpp_data[1]=f32bits(0.5);cpp_data[2]=f32bits(2.75);cpp_data[4]=8;'
            'outnum(shift(&cpp_data[0],&transformed[0]));out(32);'
            'outnum(transformed[1]==f32bits(3.25));out(32);outnum(transformed[4]);'
        )
        source.write_text(code, encoding="utf-8")
        self.compile(source, "--native-c-header", header, "--native-cpp-header", cpp_header)
        self.assert_run(self.run_native(), b"6 11 1 17 5 1 11")
        invalid = subprocess.run([str(self.program), "x"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"field samples[].values[] out of range for i16", invalid.stderr)

        source.write_text(code.replace("i16 values[2]", "i16 values[3]"), encoding="utf-8")
        wrong = self.cli(source, "--target", "native", "--native-c-header", header,
                         "--native-cpp-header", cpp_header, "-o", self.directory / "wrong.exe")
        self.assertEqual(wrong.returncode, 1)
        self.assertIn(b"Y foreign record field type mismatch for struct Small.values", wrong.stderr)

    def test_foreign_variadic_imports_apply_c_default_promotions(self):
        header = self.directory / "variadic.h"
        header.write_text('#include <stdint.h>\nint64_t metrics(int32_t mode, ...);\n', encoding="utf-8")
        unit = self.directory / "variadic.c"
        unit.write_text(
            '#include "variadic.h"\n#include <stdarg.h>\n'
            'int64_t metrics(int32_t mode, ...) {\n'
            '    va_list ap; va_start(ap, mode);\n'
            '    int64_t count = mode ? (int64_t)va_arg(ap, unsigned int) : (int64_t)va_arg(ap, int);\n'
            '    double sample = va_arg(ap, double); va_end(ap);\n'
            '    return count + (int64_t)(sample * 4.0);\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "variadic.y"
        source.write_text(
            'extern c i64 small(i32 mode,...,i8 count,f32 sample) as metrics;\n'
            'extern c i64 large(i32 mode,...,u32 count,f64 sample) as metrics;\n'
            'outnum(small(0,-7,f32bits(1.25)));out(32);'
            'outnum(large(1,4000000000,f64bits(-2.5)));',
            encoding="utf-8",
        )
        self.compile(source, "--native-source", unit, "--native-c-header", header)
        self.assert_run(self.run_native(), b"-2 3999999990")

    def test_synchronous_foreign_callbacks_restore_nested_y_frames(self):
        header = self.directory / "callback.h"
        header.write_text(
            '#include <stdint.h>\n'
            'typedef int32_t (*Transform)(int32_t);\n'
            'static Transform last;\n'
            'static inline int32_t twice(Transform apply,int32_t value) {\n'
            '    last = apply; int32_t first = apply(value); return first+apply(value+1);\n'
            '}\n'
            'static inline int32_t call_afterward(void) { return last ? last(42) : -1; }\n',
            encoding="utf-8",
        )
        source = self.directory / "callback.y"
        source.write_text(
            '#include <system.y>\n'
            'extern callback transform(i32) returns i32;\n'
            'extern c i32 twice(transform selected,i32 value);\n'
            'extern c i32 call_afterward();\n'
            'int visits=0;'
            'int inner(int value){return value+100;}'
            'int too_big(int value){return 2147483648;}'
            'int outer(int value){visits++;if(value==10){return twice(&inner,3)+value;}return value+visits;}'
            'int run(){int keep=20;int answer=twice(&outer,10);return keep+answer;}'
            'if(args_count()==1){twice(99999,10);}'
            'if(args_count()==2){twice(&too_big,10);}'
            'outnum(run());out(32);outnum(visits);out(32);outnum(call_afterward());',
            encoding="utf-8",
        )
        self.compile(source, "--native-c-header", header)
        self.assert_run(self.run_native(), b"250 2 0")
        invalid = subprocess.run([str(self.program), "invalid"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"foreign callback argument 1 has an invalid Y entry", invalid.stderr)
        overflow = subprocess.run([str(self.program), "bad", "result"], capture_output=True, timeout=5)
        self.assertEqual(overflow.returncode, 1)
        self.assertEqual(overflow.stdout, b"")
        self.assertIn(b"foreign callback return value is out of range", overflow.stderr)

    def test_foreign_cpp_callback_marshals_floating_point_bits(self):
        header = self.directory / "callback.hpp"
        header.write_text(
            'namespace demo {\n'
            'inline double apply(double (*callback)(double), double value) { return callback(value)+0.5; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "float-callback.y"
        source.write_text(
            'extern callback transform(f64) returns f64;\n'
            'extern cpp f64 apply(transform callback,f64 value) as demo::apply;\n'
            'int adjust(int value){if(value==f64bits(2.5)){return f64bits(3.5);}return f64bits(0.0);}'
            'outnum(apply(&adjust,f64bits(2.5))==f64bits(4.0));',
            encoding="utf-8",
        )
        self.compile(source, "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"1")

    def test_real_foreign_callbacks_use_y_numeric_signatures_and_survive_ir(self):
        (self.directory / "apply64.h").write_text(
            'static double apply64(double (*callback)(double), double value) {\n'
            '    return callback(value) + 0.25;\n}\n', encoding="utf-8",
        )
        (self.directory / "apply32.hpp").write_text(
            'namespace demo {\n'
            'inline float apply32(float (*callback)(float), float value) { return callback(value); }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "real-callback.y"
        declarations = (
            '#include c "apply64.h"\n#include cpp "apply32.hpp"\n'
            'extern callback Transform64(real) returns real;\n'
            'extern callback Transform32(real32) returns real32;\n'
            'extern c real invoke64(Transform64 callback,real value) as apply64;\n'
            'extern cpp real32 invoke32(Transform32 callback,real32 value) as demo::apply32;\n'
        )
        source.write_text(
            declarations + 'outnum(invoke64(&adjust,3));out(32);'
            'outnum(invoke32(&adjust,1.5));out(32);'
            'outnum(invoke64(&analysis::twice<real>,2.5));out(32);'
            'outnum(invoke64(&analysis::twice,2.5));out(32);'
            'outnum(invoke32(&scale,2));out(32);'
            'outnum(invoke64(&convert,1.5));\n'
            'auto adjust(real value=100){return value*2+0.5;}\n'
            'auto scale(auto value=4){return value*3;}\n'
            'R convert<R>(real value){return value+1;}\n'
            'namespace analysis{T twice<T:numeric>(T value){return value*2;}}\n', encoding="utf-8",
        )
        expected = b"6.75 3.5 5.25 5.25 6 2.75"
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "real-callback.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("callback[real32/real32]", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        for function, diagnostic in (
            ('int wrong(int value){return 1;}', b"parameter 1 must be real"),
            ('int wrong(real value){return 1;}', b"must return real"),
            ('real wrong(){return 1;}', b"must take 1 arguments, got 0"),
        ):
            with self.subTest(function=function):
                source.write_text(declarations + function + 'invoke64(&wrong,3);', encoding="utf-8")
                result = self.cli(source, "--check")
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                self.assertIn(diagnostic, result.stderr)

    def test_cpp_std_function_copies_and_reentry_keep_the_correct_y_callback(self):
        (self.directory / "functor.hpp").write_text(
            '#include <functional>\n#include <stdexcept>\n#include <thread>\n'
            'namespace demo {\n'
            'using Transform = std::function<double(double)>;\n'
            'inline Transform outer;\n'
            'inline double call(Transform f, double value) {\n'
            '    if (value == 3) { outer = f; return f(value); }\n'
            '    return f(value) + outer(1);\n'
            '}\n'
            'inline double apply(const Transform &f, double value) {\n'
            '    Transform copy = f; return copy(value);\n'
            '}\n'
            'inline double later() { return outer(9); }\n'
            'inline int32_t cross(const std::function<void()> &f) {\n'
            '    bool rejected = false;\n'
            '    std::thread worker([&] {\n'
            '        try { f(); } catch (const std::logic_error &) { rejected = true; }\n'
            '    });\n'
            '    worker.join(); f(); return rejected;\n'
            '}\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "functor.y"
        declarations = (
            '#include <system.y>\n#include cpp "functor.hpp"\n'
            'extern callback Transform(real) returns real;\n'
            'extern callback Task() returns void;\n'
            'extern cpp real invoke(std_function_Transform f,real value) as demo::call;\n'
            'extern cpp real apply(std_function_ref_Transform f,real value) as demo::apply;\n'
            'extern cpp real later() as demo::later;\n'
            'extern cpp i32 cross(std_function_ref_Task f) as demo::cross;\n'
        )
        source.write_text(
            declarations + 'int visits=0;void notify(){visits++;}\n'
            'T twice<T:numeric>(T value){return value*2;}\n'
            'real outer(real value){if(value==3){return invoke(&twice,2);}return value+0.25;}\n'
            'auto transform=&twice<real>;'
            'outnum(invoke(&outer,3));out(32);outnum(apply(transform,3.25));out(32);'
            'outnum(cross(&notify));out(32);outnum(visits);\n'
            'if(args_count()==1){later();}\n', encoding="utf-8",
        )
        self.compile(source)
        expected = b"5.25 6.5 1 1"
        self.assert_run(self.run_native(), expected)
        result = subprocess.run([str(self.program), "expired"], capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout), (1, expected))
        self.assertIn(b"Y callback is inactive on this thread", result.stderr)

        intermediate = self.directory / "functor.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        ir = intermediate.read_text(encoding="utf-8")
        self.assertIn("std_function[real/real]", ir)
        self.assertIn("std_function_ref[void]", ir)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        for program, diagnostic in (
            (declarations + 'int wrong(int value){return value;} apply(&wrong,3);', b"parameter 1 must be real"),
            (declarations + 'extern c void impossible(std_function_Task f);', b"require C++ linkage"),
            (declarations + 'extern cpp void impossible(std_function_Missing f);', b"declared foreign callback alias"),
            ('extern callback Task() returns void; extern cpp void run(std_function_Task f); run(0);',
             b"pass a function address with & for a typed callback"),
        ):
            with self.subTest(diagnostic=diagnostic):
                source.write_text(program, encoding="utf-8")
                result = self.cli(source, "--check")
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                self.assertIn(diagnostic, result.stderr)

    def test_foreign_typed_pointer_callback_matches_standard_c_bsearch(self):
        header = self.directory / "search-fixture.h"
        header.write_text(
            '#include <stdint.h>\n'
            'static const void *test_array(void) { static const int32_t values[] = {2, 5, 8, 21}; return values; }\n'
            'static const void *test_key(int32_t value) { static int32_t key; key = value; return &key; }\n'
            'static int32_t read_value(const void *value) { return *(const int32_t *)value; }\n',
            encoding="utf-8",
        )
        source = self.directory / "bsearch.y"
        source.write_text(
            '#include c <stdlib.h>\n#include c "search-fixture.h"\n'
            'extern pointer read_ptr as const void;\n'
            'extern callback comparator(read_ptr,read_ptr) returns i32;\n'
            'extern c read_ptr test_array();\n'
            'extern c read_ptr test_key(i32 value);\n'
            'extern c i32 read_value(read_ptr address);\n'
            'extern c ptr search(read_ptr key,read_ptr base,u64 count,u64 size,comparator compare) as bsearch;\n'
            'int compare(int left,int right){int a=read_value(left);int b=read_value(right);'
            'if(a<b){return -1;}if(a>b){return 1;}return 0;}\n'
            'int found=search(test_key(8),test_array(),4,4,&compare);'
            'if(found!=0){outnum(read_value(found));}out(32);'
            'outnum(search(test_key(10),test_array(),4,4,&compare)==0);',
            encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"8 1")

    def test_foreign_scalar_references_use_shared_storage_and_copy_back(self):
        header = self.directory / "reference.hpp"
        header.write_text(
            '#include <stdint.h>\nnamespace model {\n'
            'inline void update(int32_t &first, int32_t &second) { first+=2; second*=3; }\n'
            'inline int32_t &inspect(int32_t &value) { return value; }\n'
            'inline void incompatible(int32_t &first, double &second) { first=1; second=2; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "reference.y"
        source.write_text(
            '#include <system.y>\n'
            'extern c i32 parse(cstr text,cstr format,...,out_i32 value) as sscanf;\n'
            'extern cpp void update(ref_i32 first,ref_i32 second) as model::update;\n'
            'extern cpp ref_i32 inspect(ref_i32 value) as model::inspect;\n'
            'extern cpp void incompatible(ref_i32 first,ref_f64 second) as model::incompatible;\n'
            'int text[3]="10";int format[3]="%d";int value;'
            'if(args_count()==1){parse(&text[0],2,&format[0],2,100000);}'
            'if(args_count()==2){incompatible(&value,&value);}'
            'outnum(parse(&text[0],2,&format[0],2,&value));out(32);'
            'update(&value,&value);outnum(value);out(32);outnum(inspect(&value));',
            encoding="utf-8",
        )
        self.compile(source, "--native-c-header", "stdio.h", "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"1 36 36")
        for options, diagnostic in ((["invalid"], b"foreign reference argument 5 is outside Y memory"),
                                    (["wrong", "alias"], b"references to one cell must have the same scalar type")):
            with self.subTest(options=options):
                result = subprocess.run([str(self.program), *options], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertIn(diagnostic, result.stderr)

    def test_real_foreign_references_share_cells_and_copy_back_numeric_results(self):
        (self.directory / "real-view.h").write_text(
            'static inline double triple(const double *value) { return *value * 3; }\n', encoding="utf-8",
        )
        header = self.directory / "real-refs.hpp"
        header.write_text(
            'namespace demo {\n'
            'inline double &update(double &left, double &right) { left += 0.5; right *= 2; return left; }\n'
            'inline const double &inspect(const double &value) { return value; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "real-refs.y"
        source.write_text(
            '#include c <math.h>\n#include c "real-view.h"\n#include cpp "real-refs.hpp"\n'
            'real whole=0;auto fractional=split(5.75,&whole);'
            'auto modified=update(&whole,&whole);whole+=1;'
            'outnum(fractional);out(32);outnum(modified);out(32);outnum(inspect(&whole)+0.5);out(32);\n'
            'real read(const ref real n){return inspect(n)+triple(&n);}\n'
            'real read_item(const real n[]){return read(n[0]);}\n'
            'auto values=[2.25];outnum(read_item(values));\n'
            'extern c real split(real value,out_real whole) as modf;\n'
            'extern c real triple(in_real value);\n'
            'extern cpp ref_real update(ref_real first,ref_real second) as demo::update;\n'
            'extern cpp constref_real inspect(constref_real value) as demo::inspect;',
            encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"0.75 11 12.5 9")
        source.write_text(
            'extern c real split(real value,out_real whole) as modf;int whole=0;split(1.5,&whole);',
            encoding="utf-8",
        )
        rejected = self.cli(source, "--check")
        self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
        self.assertIn(b"address of a value of type real", rejected.stderr)

    def test_real_foreign_arrays_pass_known_lengths_and_copy_back_selected_rows(self):
        (self.directory / "real-array.h").write_text(
            '#include <stddef.h>\n'
            'static double total(const double *values, size_t count) {\n'
            '    double sum = 0;\n'
            '    for (size_t i = 0; i < count; ++i) sum += values[i];\n'
            '    return sum;\n}\n'
            'static void scale(double *values, size_t count, double multiplier) {\n'
            '    for (size_t i = 0; i < count; ++i) values[i] *= multiplier;\n}\n',
            encoding="utf-8",
        )
        source = self.directory / "real-native-array.y"
        declarations = (
            'extern c real sumArray(array_in_real values) as total;\n'
            'extern c real sumRaw(span_in_f64 values) as total;\n'
            'extern c void scaleArray(array_inout_real values,real factor) as scale;\n'
        )
        source.write_text(
            '#include c "real-array.h"\n'
            'auto matrix=[[1.25,2.5],[3.75,4.5]];int calls=0;'
            'int choose(){calls++;return 1;}real sumRow(ref real row[2]){return sumArray(row);}'
            'outnum(sumArray(matrix));out(32);scaleArray(matrix[choose()],2);'
            'outnum(sumRow(&matrix[1]));out(32);outnum(sumRaw(&matrix[0][0],4));out(32);outnum(calls);\n'
            + declarations, encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"12 16.5 20.25 1")

        for text, message in (
            ('int items[2];sumArray(items);', b"native array argument has the wrong element type"),
            ('void probe(real items[2]){sumArray(items);}', b"requires an array with a known length"),
            ('real items[2];sumArray(items,2);', b"expects 1 arguments, got 2"),
        ):
            with self.subTest(text=text):
                source.write_text(declarations + text, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(message, rejected.stderr)

    def test_integer_and_named_foreign_arrays_derive_lengths_without_real_source(self):
        header = self.directory / "array-enum.hpp"
        header.write_text(
            '#include <stddef.h>\n#include <stdint.h>\nnamespace demo {\n'
            'enum class Level : uint16_t { high = 9 };\n'
            'inline void fill(Level *values, size_t count) {\n'
            '    for (size_t i = 0; i < count; ++i) values[i] = Level::high;\n}\n'
            'inline int32_t total(const int32_t *values, size_t count) {\n'
            '    int32_t sum = 0;\n'
            '    for (size_t i = 0; i < count; ++i) sum += values[i];\n'
            '    return sum;\n}\n}\n', encoding="utf-8",
        )
        source = self.directory / "native-array-enum.y"
        source.write_text(
            '#include cpp "array-enum.hpp"\n'
            'auto rows=[[1,2],[3,4]];fill(rows[1]);outnum(total(rows));out(32);outnum(rows[1][1]);\n'
            'extern scalar level(u16) as demo::Level;\n'
            'extern cpp void fill(array_out_level values) as demo::fill;\n'
            'extern cpp i32 total(array_in_i32 values) as demo::total;\n', encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"21 9")

    def test_foreign_text_aliases_derive_unicode_lengths_and_stop_at_zero(self):
        header = self.directory / "auto-text.hpp"
        header.write_text(
            '#include <stddef.h>\n#include <string>\nnamespace demo {\n'
            'inline size_t bytes(const std::string &text) { return text.size(); }\n}\n',
            encoding="utf-8",
        )
        source = self.directory / "auto-text.y"
        source.write_text(
            '#include c <string.h>\n#include c <wchar.h>\n#include cpp "auto-text.hpp"\n'
            'auto values=[65,0,90];int exact[2]=[65,66];'
            'outnum(byteLength("中🙂"));out(32);outnum(byteLength(values));out(32);'
            'outnum(byteLength(exact));out(32);outnum(byteLength(""));out(32);'
            'outnum(wideLength("中🙂"));out(32);outnum(cppLength("中🙂"));out(32);'
            'outnum(byteLength("\\u4e2d🙂"));out(32);outnum(wideLength("\\u4e2d🙂"));out(32);'
            'outnum(cppLength("中\\0x"));\n'
            'extern c u64 byteLength(auto_cstr text) as strlen;\n'
            'extern c u64 wideLength(auto_wcstr text) as wcslen;\n'
            'extern cpp u64 cppLength(auto_std_string_ref text) as demo::bytes;\n',
            encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        width = 3 if self.target == WINDOWS else 2
        self.assert_run(self.run_native(), f"7 1 2 0 {width} 7 7 {width} 5".encode())

    def test_foreign_typed_pointers_use_native_c_and_cpp_types(self):
        self.compile(ROOT / "examples" / "native_c_time.y", "--strict-includes",
                     "--native-c-header", "time.h")
        self.assert_run(self.run_native(), b"Thu Jan  1 00:00:00 1970\n")
        header = self.directory / "objects.hpp"
        header.write_text(
            '#include <stdint.h>\nnamespace demo {\n'
            'struct Packet {\n'
            '    explicit Packet(int32_t length) : length_(length) {}\n'
            '    int32_t length_;\n'
            '    int32_t size() const { return length_; }\n'
            '};\n'
            'inline int32_t width(const Packet *packet) { return packet->length_ + 7; }\n'
            'inline int32_t width(void *) { return -1; }\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "typed-pointers.y"
        source.write_text(
            'extern pointer packet as demo::Packet;\n'
            'extern pointer packet_view as const demo::Packet;\n'
            'extern cpp packet create(i32 length) as new demo::Packet;\n'
            'extern cpp i32 size(packet_view self) as const_method demo::Packet::size;\n'
            'extern cpp i32 width(packet_view value) as demo::width;\n'
            'extern cpp void release(packet self) as delete demo::Packet;\n'
            'int object=create(9);outnum(size(object));out(32);outnum(width(object));release(object);',
            encoding="utf-8",
        )
        self.compile(source, "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"9 16")

    def test_foreign_named_scalars_match_integer_aliases_and_scoped_enums(self):
        c_header = self.directory / "named-types.h"
        c_header.write_text(
            'typedef unsigned long Counter;\n'
            'enum Status { LOW = -1, HIGH = 7 };\n'
            'static Counter adjust(Counter value) { return value + 2; }\n'
            'static enum Status status(enum Status value) { return value == LOW ? HIGH : LOW; }\n',
            encoding="utf-8",
        )
        header = self.directory / "named-types.hpp"
        header.write_text(
            '#include <stdint.h>\nnamespace demo {\n'
            'enum class Code : uint8_t { saved = 11, pending = 15 };\n'
            'inline Code respond(Code code) { return code == Code::saved ? Code::pending : Code::saved; }\n'
            'inline Code respond(uint8_t) { return static_cast<Code>(0); }\n'
            'inline const Code &update(Code &code, const Code &other) { code = other; return code; }\n'
            'struct Packet { Code states[2]; };\n'
            'inline Packet reverse(Packet p) { return {p.states[1], p.states[0]}; }\n'
            '}\n',
            encoding="utf-8",
        )
        source = self.directory / "named-scalars.y"
        storage = "u32" if os.name == "nt" else "u64"
        code = (
            '#include <system.y>\n'
            f'extern scalar counter({storage}) as Counter;\n'
            'extern scalar state(i32) as enum Status;\n'
            'extern scalar code(u8) as demo::Code;\n'
            'extern record packet(code states[2]) as demo::Packet;\n'
            'extern c counter adjust(counter value);\n'
            'extern c state status(state value);\n'
            'extern cpp code respond(code value) as demo::respond;\n'
            'extern cpp constref_code update(ref_code target,constref_code input) as demo::update;\n'
            'extern cpp packet reverse(packet value) as demo::reverse;\n'
            'if(args_count()==1){respond(256);}'
            'outnum(adjust(4294967290));out(32);outnum(status(-1));out(32);'
            'outnum(respond(11));out(32);'
            'int values[2];values[0]=11;values[1]=15;reverse(&values[0],&values[0]);'
            'outnum(values[0]);out(32);outnum(values[1]);out(32);'
            'outnum(update(&values[0],&values[1]));out(32);outnum(values[0]);'
        )
        source.write_text(code, encoding="utf-8")
        self.compile(source, "--native-c-header", c_header, "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"4294967292 7 15 15 11 11 11")
        invalid = subprocess.run([str(self.program), "overflow"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertIn(b"out of range for demo::Code (u8)", invalid.stderr)

        source.write_text(code.replace("code(u8)", "code(i8)"), encoding="utf-8")
        wrong = self.cli(source, "--target", "native", "--native-c-header", c_header,
                         "--native-cpp-header", header, "-o", self.directory / "wrong.exe")
        self.assertEqual(wrong.returncode, 1)
        self.assertIn(b"Y foreign scalar representation mismatch for demo::Code (i8)", wrong.stderr)

    @unittest.skipUnless(os.name == "nt", "requires Windows SDK declarations")
    def test_foreign_named_scalars_can_call_windows_sdk_exports(self):
        self.compile(ROOT / "examples" / "native_windows_types.y", "--strict-includes", "--native-lib", "kernel32")
        self.assert_run(self.run_native(), b"1 16 1 1\n")

    def test_foreign_record_references_preserve_aliases_and_copy_out_reference_results(self):
        header = self.directory / "position.hpp"
        header.write_text(
            '#include <stdint.h>\nnamespace demo {\n'
            'struct Position { double x; int16_t parts[2]; };\n'
            'inline const Position &step(Position &target, const Position &other) {\n'
            '    target.parts[0] += 2; target.parts[1] += other.parts[0];\n'
            '    target.x += 0.25; return target;\n'
            '}\n}\n', encoding="utf-8",
        )
        source = self.directory / "record-reference.y"
        source.write_text(
            '#include <system.y>\n'
            'extern record position(i16 parts[2],f64 x) as demo::Position;\n'
            'extern cpp constref_position step(ref_position target,constref_position other) as demo::step;\n'
            'int data[4];data[0]=10;data[1]=20;data[2]=f64bits(1.0);int result[3];'
            'if(args_count()>0){step(&data[0],&data[1],&result[0]);}'
            'outnum(step(&data[0],&data[0],&result[0]));out(32);'
            'outnum(data[0]);out(32);outnum(data[1]);out(32);outnum(data[2]==f64bits(1.25));out(32);'
            'outnum(result[0]);out(32);outnum(result[1]);out(32);outnum(result[2]==f64bits(1.25));',
            encoding="utf-8",
        )
        self.compile(source, "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"3 12 32 1 12 32 1")
        invalid = subprocess.run([str(self.program), "overlap"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"overlapping foreign references must have the same type and address", invalid.stderr)

    @unittest.skipUnless(os.name == "nt", "requires a Windows MSVC build environment")
    def test_msvc_links_cpp_archive_from_outside_y(self):
        try:
            command, environment = compiler_setup(self.target, "cl")
        except NativeError as error:
            self.skipTest(str(error))
        executable = shutil.which(command[0])
        if executable is None:
            self.skipTest("requires an MSVC compiler")
        compiler = Path(executable)
        header = self.directory / "external.hpp"
        header.write_text('namespace external { double weighted(double); }\n', encoding="utf-8")
        unit = self.directory / "external.cpp"
        unit.write_text(
            '#include "external.hpp"\nnamespace external { double weighted(double x) { return 1.5*x; } }\n',
            encoding="utf-8",
        )
        obj = self.directory / "external.obj"
        library = self.directory / "vendor math.lib"
        run_compiler([*command, "/nologo", "/c", "/std:c++17", "/MD", "/Fo" + str(obj), str(unit)],
                     environment=environment)
        run_compiler([str(compiler.with_name("lib.exe")), "/nologo", "/out:" + str(library), str(obj)],
                     environment=environment)
        source = self.directory / "external.y"
        source.write_text(
            'extern cpp f64 weighted(f64 value) as external::weighted;'
            'outnum(weighted(f64bits(2.0))==f64bits(3.0));', encoding="utf-8",
        )
        self.compile(source, "--cc", "cl", "--native-cpp-header", header, "--native-lib", library)
        self.assert_run(self.run_native(), b"1")

    def test_foreign_text_round_trips_embedded_nul_and_preserves_output_on_failure(self):
        c_header = self.directory / "native-text.h"
        c_header.write_text(
            'static inline const char *echo_text(const char *text) { return text; }\n'
            'static inline char *mutable_text(void) { static char text[] = "ok"; return text; }\n',
            encoding="utf-8",
        )
        header = self.directory / "native-text.hpp"
        header.write_text(
            '#include <string>\n#include <string_view>\nnamespace example {\n'
            'inline const std::string &reference(const std::string &text) { return text; }\n'
            'inline std::string value(std::string text) { return text; }\n'
            'inline std::string_view view(std::string_view text) { return text; }\n'
            'inline std::string_view empty_view() { return {}; }\n'
            'inline std::string malformed() { return std::string("ok\\xf0\\x9f", 4); }\n'
            'inline const char *missing() { return nullptr; }\n'
            '}\n',
            encoding="utf-8",
        )
        source = self.directory / "foreign-text.y"
        source.write_text(
            '#include <system.y>\n'
            'extern c u64 length(cstr text) as strlen;\n'
            'extern c cstr c_echo(cstr input) as echo_text;\n'
            'extern c cstr_mut c_mutable() as mutable_text;\n'
            'extern cpp std_string_ref reference(std_string_ref text) as example::reference;\n'
            'extern cpp std_string value(std_string text) as example::value;\n'
            'extern cpp std_string_view view(std_string_view text) as example::view;\n'
            'extern cpp std_string_view empty_view() as example::empty_view;\n'
            'extern cpp std_string malformed() as example::malformed;\n'
            'extern cpp cstr missing() as example::missing;\n'
            'int input[3];input[0]=65;input[2]=128578;int output[4];'
            'if(args_count()>0){length(&input[0],3);}'
            'outnum(reference(&input[0],3,&output[0],4));out(32);'
            'outnum(output[0]);out(32);outnum(output[1]);out(32);outnum(output[2]);out(32);'
            'output[0]=99;outnum(value(&input[0],3,&output[0],2));out(32);outnum(output[0]);out(32);'
            'outnum(malformed(&output[0],4));out(32);outnum(output[0]);out(32);'
            'outnum(missing(&output[0],4));out(32);outnum(output[0]);out(32);'
            'outnum(value(&input[0],3,&output[0],4));out(32);outnum(output[2]);out(32);'
            'outnum(view(&input[0],3,&output[0],4));out(32);outnum(output[1]);out(32);'
            'outnum(empty_view(&output[0],0));out(32);'
            'outnum(c_echo(&input[2],1,&output[0],1));out(32);outnum(output[0]);out(32);'
            'outnum(c_mutable(&output[0],2));out(32);outnum(output[1]);',
            encoding="utf-8",
        )
        self.compile(source, "--native-c-header", "string.h", "--native-c-header", c_header,
                     "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"3 65 0 128578 -2 99 -1 99 -1 99 3 128578 3 0 0 1 128578 2 107")
        invalid = subprocess.run([str(self.program), "nul"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"invalid Unicode or embedded NUL in foreign text argument", invalid.stderr)

    def test_foreign_wide_text_marshals_unicode_and_checks_output_before_writing(self):
        self.compile(ROOT / "examples" / "native_cpp_wide.y", "--strict-includes")
        units = 5 if os.name == "nt" else 4
        self.assert_run(self.run_native(), f"{units} 4\n你好 🙂\n".encode("utf-8"))

        header = self.directory / "wide-text.hpp"
        header.write_text(
            '#include <string>\n#include <string_view>\nnamespace example {\n'
            'inline std::wstring_view view(std::wstring_view value) { return value; }\n'
            'inline std::wstring value(const std::wstring &text) { return text; }\n'
            'inline std::wstring malformed() { return {L\'A\', wchar_t(0xD800)}; }\n'
            'inline wchar_t *mutable_text() { static wchar_t text[] = L"B"; return text; }\n'
            'inline const wchar_t *missing() { return nullptr; }\n'
            '}\n',
            encoding="utf-8",
        )
        source = self.directory / "wide-text.y"
        source.write_text(
            '#include <system.y>\n'
            'extern c u64 length(wcstr text) as wcslen;\n'
            'extern cpp std_wstring_view view(std_wstring_view input) as example::view;\n'
            'extern cpp std_wstring copy(std_wstring_ref input) as example::value;\n'
            'extern cpp std_wstring malformed() as example::malformed;\n'
            'extern cpp wcstr_mut read_mutable() as example::mutable_text;\n'
            'extern cpp wcstr missing() as example::missing;\n'
            'int input[3];input[0]=65;input[2]=128578;int output[3];output[0]=99;'
            'if(args_count()>0){length(&input[0],3);}'
            'outnum(view(&input[0],3,&output[0],2));out(32);outnum(output[0]);out(32);'
            'outnum(malformed(&output[0],3));out(32);outnum(output[0]);out(32);'
            'outnum(missing(&output[0],3));out(32);outnum(output[0]);out(32);'
            'outnum(copy(&input[0],3,&output[0],3));out(32);'
            'outnum(output[0]);out(32);outnum(output[1]);out(32);outnum(output[2]);out(32);'
            'outnum(view(&input[0],3,&output[0],3));out(32);outnum(output[2]);out(32);'
            'outnum(read_mutable(&output[0],3));out(32);outnum(output[0]);',
            encoding="utf-8",
        )
        self.compile(source, "--native-c-header", "wchar.h", "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"-2 99 -1 99 -1 99 3 65 0 128578 3 128578 1 66")
        invalid = subprocess.run([str(self.program), "nul"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"invalid Unicode or embedded NUL in foreign text argument", invalid.stderr)

    def test_cpp_object_bindings_select_const_overloads_and_destroy_owned_objects(self):
        header = self.directory / "model.hpp"
        header.write_text(
            'namespace demo {\n'
            'inline int32_t alive_count = 0;\n'
            'class Counter {\n'
            '    int32_t value_;\n'
            'public:\n'
            '    explicit Counter(int32_t value) : value_(value) { ++alive_count; }\n'
            '    ~Counter() { --alive_count; }\n'
            '    int32_t score() { return ++value_; }\n'
            '    int32_t score() const { return value_ + 100; }\n'
            '    int32_t category() & { return 1; }\n'
            '    int32_t category() const & { return 2; }\n'
            '    int32_t category() && { return 3; }\n'
            '    int32_t category() const && { return 4; }\n'
            '};\n'
            'inline int32_t alive() { return alive_count; }\n'
            '}\n',
            encoding="utf-8",
        )
        source = self.directory / "objects.y"
        source.write_text(
            '#include <system.y>\n'
            'extern cpp ptr create(i32 value) as new demo::Counter;\n'
            'extern cpp i32 update(ptr self) as method demo::Counter::score;\n'
            'extern cpp i32 inspect(ptr self) as const_method demo::Counter::score;\n'
            'extern cpp i32 on_lvalue(ptr self) as method demo::Counter::category &;\n'
            'extern cpp i32 on_const_lvalue(ptr self) as const_method demo::Counter::category &;\n'
            'extern cpp i32 on_rvalue(ptr self) as method demo::Counter::category &&;\n'
            'extern cpp i32 on_const_rvalue(ptr self) as const_method demo::Counter::category &&;\n'
            'extern cpp void release(ptr self) as delete demo::Counter;\n'
            'extern cpp i32 alive() as demo::alive;\n'
            'if(args_count()>0){inspect(0);}'
            'int instance=create(9);outnum(alive());out(32);outnum(update(instance));out(32);'
            'outnum(inspect(instance));out(32);outnum(on_lvalue(instance));out(32);'
            'outnum(on_const_lvalue(instance));out(32);outnum(on_rvalue(instance));out(32);'
            'outnum(on_const_rvalue(instance));out(32);release(instance);outnum(alive());',
            encoding="utf-8",
        )
        missing = self.cli(source, "--target", "native", "-o", self.program)
        self.assertEqual(missing.returncode, 1)
        self.assertIn(b"C++ object bindings require --native-cpp-header", missing.stderr)
        self.compile(source, "--native-cpp-header", header)
        self.assert_run(self.run_native(), b"1 10 110 1 2 3 4 0")
        invalid = subprocess.run([str(self.program), "null"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"C++ member receiver is null", invalid.stderr)

    def test_cpp_shared_pointers_preserve_ownership_across_values_and_references(self):
        (self.directory / "owners.hpp").write_text(
            "#include <cstdint>\n#include <memory>\n"
            "namespace demo {\n"
            "inline int32_t live = 0;\n"
            "struct Meter {\n"
            "    int32_t reading;\n"
            "    explicit Meter(int32_t value) : reading(value) { ++live; }\n"
            "    ~Meter() { --live; }\n"
            "};\n"
            "inline std::shared_ptr<Meter> create(int32_t value) { return std::make_shared<Meter>(value); }\n"
            "inline std::shared_ptr<Meter> share(std::shared_ptr<Meter> value) { return value; }\n"
            "inline long owners(const std::shared_ptr<Meter>& value) { return value.use_count(); }\n"
            "inline void replace(std::shared_ptr<Meter>& value, int32_t reading) { value = create(reading); }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "owners.y"
        declarations = (
            '#include cpp "owners.hpp"\n'
            "extern pointer MeterPtr as demo::Meter;\n"
            "extern pointer MeterOwner as std::shared_ptr<demo::Meter>;\n"
            "extern cpp shared_ptr_MeterPtr create(i32 reading) as demo::create;\n"
            "extern cpp shared_ptr_MeterPtr share(shared_ptr_MeterPtr value) as demo::share;\n"
            "extern cpp long owners(shared_ptr_ref_MeterPtr value) as demo::owners;\n"
            "extern cpp void replaceOwner(shared_ptr_mut_MeterPtr value,i32 reading) as demo::replace;\n"
            "extern cpp MeterPtr borrow(MeterOwner value) as const_method std::shared_ptr<demo::Meter>::get;\n"
            "extern cpp i32 reading(MeterPtr value) as get_field demo::Meter::reading;\n"
            "extern cpp void drop(MeterOwner value) as delete std::shared_ptr<demo::Meter>;\n"
            "extern cpp i32 live() as get demo::live;\n"
        )
        source.write_text(
            declarations + "auto first=create(42);auto second=share(first);\n"
            "outnum(owners(first));out(32);outnum(reading(borrow(second)));out(32);\n"
            "replaceOwner(first,13);outnum(live());out(32);outnum(reading(borrow(first)));out(32);\n"
            "drop(first);outnum(live());out(32);outnum(owners(second));out(32);\n"
            "auto empty=share(0);outnum(owners(empty));out(32);outnum(owners(0));out(32);\n"
            "drop(empty);drop(second);outnum(live());\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "owners.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"2 42 2 13 1 1 0 0 0")

        source.write_text(declarations + "replaceOwner(0,13);", encoding="utf-8")
        self.compile(source)
        rejected = self.run_native()
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"writable shared pointer argument 1 is null", rejected.stderr)

        source.write_text("extern pointer MeterPtr as Meter;extern c shared_ptr_MeterPtr invalid();",
                          encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"std::shared_ptr bindings require C++ linkage", rejected.stderr)

    def test_cpp_object_references_borrow_native_objects_and_select_overloads(self):
        (self.directory / "object-refs.hpp").write_text(
            "#include <cstdint>\n#include <memory>\n"
            "namespace demo {\n"
            "struct Box {\n"
            "    int32_t value;\n"
            "    explicit Box(int32_t value) : value(value) {}\n"
            "    Box(const Box&) = delete;\n"
            "    Box *operator&() { return nullptr; }\n"
            "};\n"
            "inline int32_t edit(Box& b) { return ++b.value; }\n"
            "inline int32_t edit(const Box& b) { return b.value + 10; }\n"
            "inline int32_t edit(Box&& b) { b.value += 2; return b.value; }\n"
            "inline Box& identity(Box& b) { return b; }\n"
            "inline const Box& inspect(const Box& b) { return b; }\n"
            "inline void mix(std::unique_ptr<Box>, Box&) {}\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "object-refs.y"
        declarations = (
            '#include cpp "object-refs.hpp"\n'
            "extern pointer BoxHandle as demo::Box;\nextern pointer ViewHandle as const demo::Box;\n"
            "extern cpp BoxHandle make(i32 initial) as new demo::Box;\n"
            "extern cpp void destroy(BoxHandle value) as delete demo::Box;\n"
            "extern cpp i32 edit(object_ref_BoxHandle value) as demo::edit;\n"
            "extern cpp i32 read(object_constref_ViewHandle value) as demo::edit;\n"
            "extern cpp i32 moveView(object_rref_BoxHandle value) as demo::edit;\n"
            "extern cpp object_ref_BoxHandle identity(object_ref_BoxHandle value) as demo::identity;\n"
            "extern cpp object_constref_ViewHandle inspect(object_constref_BoxHandle value) as demo::inspect;\n"
            "extern cpp void mix(take_unique_ptr_BoxHandle owner,object_ref_BoxHandle borrow) as demo::mix;\n"
        )
        source.write_text(
            declarations + "auto box=make(2);defer destroy(box);auto alias=identity(box);"
            "outnum(alias==box);out(32);outnum(edit(alias));out(32);"
            "outnum(read(inspect(alias)));out(32);outnum(moveView(alias));out(32);outnum(read(box));",
            encoding="utf-8",
        )
        intermediate = self.directory / "object-refs.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 3 13 5 15")

        for program, diagnostic in (
            ("outnum(edit(0));", "C++ object reference argument 1 is null"),
            ("auto box=make(2);mix(&box,box);", "cannot transfer ownership of a borrowed C++ object"),
        ):
            with self.subTest(program=program):
                source.write_text(declarations + program, encoding="utf-8")
                self.compile(source)
                rejected = self.run_native()
                self.assertEqual(rejected.returncode, 1)
                self.assertIn(diagnostic.encode(), rejected.stderr)

        source.write_text(declarations + "extern cpp void invalid(object_ref_ViewHandle view);", encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"a const C++ pointer cannot supply a writable object reference", rejected.stderr)

    def test_cpp_unique_pointer_parameters_consume_and_clear_y_handles(self):
        (self.directory / "take-pointer.hpp").write_text(
            '#include <cstdint>\n#include <functional>\n#include <memory>\n#include <utility>\n'
            'namespace demo {\n'
            'inline int32_t alive = 0;\n'
            'struct Item {\n'
            '    int32_t value;\n'
            '    explicit Item(int32_t x) : value(x) { ++alive; }\n'
            '    ~Item() { --alive; }\n'
            '};\n'
            'inline std::unique_ptr<Item> stored;\n'
            'inline std::unique_ptr<Item> make(int32_t value) { return std::make_unique<Item>(value); }\n'
            'inline int32_t take(std::unique_ptr<Item> value, std::function<int32_t()> inspect) {\n'
            '    stored = std::move(value); return inspect();\n'
            '}\n'
            'inline std::unique_ptr<Item> drain() { return std::move(stored); }\n'
            'inline int32_t finish(std::unique_ptr<Item> value) { return value ? value->value : -1; }\n'
            'inline void both(std::unique_ptr<Item>, std::unique_ptr<Item>) {}\n'
            'inline void overlap(std::unique_ptr<Item>, Item * const &) {}\n'
            '}\n', encoding="utf-8",
        )
        source = self.directory / "take-pointer.y"
        declarations = (
            '#include <system.y>\n#include cpp "take-pointer.hpp"\n'
            'extern pointer Handle as demo::Item;\n'
            'extern callback Inspect() returns i32;\n'
            'extern cpp unique_ptr_Handle make(i32 value) as demo::make;\n'
            'extern cpp unique_ptr_Handle drain() as demo::drain;\n'
            'extern cpp i32 alive() as get demo::alive;\n'
            'extern cpp i32 take(take_unique_ptr_Handle value,std_function_Inspect check) as demo::take;\n'
            'extern cpp i32 finish(take_unique_ptr_Handle value) as demo::finish;\n'
            'extern cpp void both(take_unique_ptr_Handle first,take_unique_ptr_Handle second) as demo::both;\n'
            'extern cpp void overlap(take_unique_ptr_Handle first,constref_Handle second) as demo::overlap;\n'
        )
        source.write_text(
            declarations + 'int handle=make(62);int observed(){return handle==0;}\n'
            'if(args_count()==1){int duplicate=handle;both(&handle,&duplicate);}\n'
            'if(args_count()==2){overlap(&handle,handle);}\n'
            'outnum(take(&handle,&observed));out(32);outnum(handle);out(32);outnum(alive());out(32);'
            'handle=drain();outnum(finish(&handle));out(32);outnum(handle);out(32);outnum(alive());out(32);'
            'outnum(finish(&handle));\n', encoding="utf-8",
        )
        intermediate = self.directory / "take-pointer.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("take_unique_ptr[pointer[demo::Item]]", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"1 0 1 62 0 0 -1")
        for count, diagnostic in ((1, b"cannot transfer the same native pointer twice"),
                                  (2, b"foreign ownership slot overlaps a reference or buffer")):
            result = subprocess.run([str(self.program), *(["invalid"] * count)], capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn(diagnostic, result.stderr)

        source.write_text(declarations + 'extern c void wrong(take_unique_ptr_Handle value);', encoding="utf-8")
        invalid = self.cli(source, "--check")
        self.assertEqual(invalid.returncode, 1, invalid.stderr)
        self.assertIn(b"owning pointer parameters require C++ linkage", invalid.stderr)

    def test_cpp_unique_pointer_factory_transfers_object_lifetime_to_y(self):
        (self.directory / "factory.hpp").write_text(
            "#include <cstdint>\n#include <memory>\n"
            "namespace demo {\n"
            "inline int32_t live = 0;\n"
            "class Meter {\n"
            "    double value;\n"
            "public:\n"
            "    explicit Meter(double reading) : value(reading) { ++live; }\n"
            "    ~Meter() { --live; }\n"
            "    double read() const { return value; }\n"
            "};\n"
            "inline std::unique_ptr<Meter> make(double value) {\n"
            "    if (value < 0) return {};\n"
            "    return std::make_unique<Meter>(value);\n"
            "}\n"
            "inline std::unique_ptr<const Meter> saved() { return std::make_unique<Meter>(4.5); }\n"
            "inline int32_t alive() { return live; }\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "factory.y"
        source.write_text(
            '#include cpp "factory.hpp"\n'
            "extern pointer MeterPtr as demo::Meter;\n"
            "extern pointer MeterView as const demo::Meter;\n"
            "extern cpp unique_ptr_MeterPtr make(real value) as demo::make;\n"
            "extern cpp unique_ptr_MeterView saved() as demo::saved;\n"
            "extern cpp real read(MeterView value) as const_method demo::Meter::read;\n"
            "extern cpp void release(MeterPtr value) as delete demo::Meter;\n"
            "extern cpp void release_view(MeterView value) as delete demo::Meter;\n"
            "extern cpp i32 alive() as demo::alive;\n"
            "void check(){auto meter=make(2.25);defer release(meter);"
            "auto view=saved();defer release_view(view);"
            "outnum(alive());out(32);outnum(read(meter));out(32);outnum(read(view));out(32);}\n"
            "auto empty=make(-1);outnum(empty);out(32);release(empty);check();outnum(alive());\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "factory.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertIn("unique_ptr[pointer[demo::Meter]]", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"0 2 2.25 4.5 0")


    def test_foreign_variables_read_and_write_c_and_cpp_values(self):
        (self.directory / "variables.h").write_text(
            "#include <stdint.h>\n"
            "static int32_t count = 5;\n"
            "static const int32_t limit = 40;\n"
            "#define BATCH_SIZE ((long)12)\n"
            "enum { ACTIVE = 13 };\n"
            "static void * const empty = 0;\n",
            encoding="utf-8",
        )
        (self.directory / "variables.hpp").write_text(
            "namespace data {\n"
            "struct Sample { double weight; };\n"
            "inline Sample current{1.25};\n"
            "struct Limits { inline static const double score = 7.5; };\n"
            "enum class Status : uint8_t { ready = 9 };\n"
            "}\n",
            encoding="utf-8",
        )
        source = self.directory / "variables.y"
        source.write_text(
            '#include c "variables.h"\n#include cpp "variables.hpp"\n'
            "extern c i32 get_count() as get count;\n"
            "extern c void set_count(i32 value) as set count;\n"
            "extern c i32 get_limit() as get limit;\n"
            "extern c ptr get_empty() as get empty;\n"
            "extern c long batch_size() as get BATCH_SIZE;extern c i32 active() as get ACTIVE;\n"
            "extern record value Sample(real weight) as data::Sample;\n"
            "extern scalar Status(u8) as data::Status;\n"
            "extern cpp Sample get_sample() as get data::current;\n"
            "extern cpp void set_sample(Sample value) as set data::current;\n"
            "extern cpp real get_score() as get data::Limits::score;\n"
            "extern cpp Status ready() as get data::Status::ready;\n"
            "outnum(get_count());out(32);set_count(get_count()+get_limit());outnum(get_count());out(32);\n"
            "outnum(get_empty());out(32);outnum(get_sample().weight);out(32);\n"
            "auto sample=get_sample();sample.weight+=get_score();set_sample(sample);outnum(get_sample().weight);\n"
            "out(32);outnum(batch_size());out(32);outnum(active());out(32);outnum(ready());\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "variables.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"5 45 0 1.25 8.75 12 13 9")
        for binding, name in (
            ('#include c "variables.h"\nextern c void update(i32 value) as set limit;update(0);', "limit"),
            ('#include cpp "variables.hpp"\nextern cpp i32 probe() as get data::Limits::score;outnum(probe());',
             "data::Limits::score"),
        ):
            with self.subTest(name=name):
                source.write_text(binding, encoding="utf-8")
                result = self.cli(source, "--check-native")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"Y foreign variable type or const qualification mismatch for {name}".encode(),
                              result.stderr)


    def test_platform_integer_bindings_select_exact_types_and_check_target_width(self):
        (self.directory / "platform-integers.h").write_text(
            "#include <limits.h>\n#include <stddef.h>\n#include <stdint.h>\n"
            "static inline long echo_long(long value) { return value; }\n"
            "static inline unsigned long max_ulong(void) { return ULONG_MAX; }\n"
            "static inline unsigned long echo_ulong(unsigned long value) { return value; }\n"
            "static inline size_t next_size(size_t value) { return value + 1; }\n"
            "static inline ptrdiff_t echo_offset(ptrdiff_t value) { return value; }\n"
            "static inline intptr_t echo_signed(intptr_t value) { return value; }\n"
            "static inline uintptr_t echo_unsigned(uintptr_t value) { return value; }\n",
            encoding="utf-8",
        )
        (self.directory / "platform-integers.hpp").write_text(
            "#include <climits>\n#include <optional>\n"
            "inline std::optional<unsigned long> largest(bool enabled) {\n"
            "    return enabled ? std::optional<unsigned long>(ULONG_MAX) : std::nullopt;\n}\n"
            "inline unsigned long read_unsigned(const std::optional<unsigned long> &v) { return v.value_or(0); }\n",
            encoding="utf-8",
        )
        source = self.directory / "platform-integers.y"
        source.write_text(
            '#include <system.y>\n#include c "platform-integers.h"\n#include cpp "platform-integers.hpp"\n'
            "extern optional MaybeLong(ulong);\n"
            "extern c long echo_long(long value);extern c ulong max_ulong();\n"
            "extern c ulong echo_ulong(ulong value);extern c size_t next_size(size_t value);\n"
            "extern c ptrdiff_t echo_offset(ptrdiff_t value);extern c intptr_t echo_signed(intptr_t value);\n"
            "extern c uintptr_t echo_unsigned(uintptr_t value);\n"
            "extern cpp MaybeLong largest(bool flag);extern cpp ulong read_unsigned(constref_MaybeLong value);\n"
            "if(args_count()==1){outnum(echo_long(2147483648));}\n"
            "else if(args_count()==2){outnum(echo_ulong(-1));}\n"
            "else{\n"
            "    outnum(echo_long(-17));out(32);outnum(echo_ulong(max_ulong()));out(32);\n"
            "    outnum(next_size(-1));out(32);outnum(echo_offset(-4294967296));out(32);\n"
            "    outnum(echo_signed(-9223372036854775808));out(32);outnum(echo_unsigned(-1));out(32);\n"
            "    outnum(read_unsigned(largest(1)));\n"
            "}\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "platform-integers.ir"
        checked = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.compile(intermediate, "--from-ir")
        largest = b"4294967295" if self.target == WINDOWS else b"-1"
        self.assert_run(self.run_native(), b"-17 " + largest + b" 0 -4294967296 -9223372036854775808 -1 " + largest)
        cases = ((["signed"], b"2147483648", b"out of range for long"),
                 (["unsigned", "negative"], b"-1", b"out of range for ulong"))
        for options, output, message in cases:
            result = subprocess.run([str(self.program), *options], capture_output=True, timeout=5)
            if self.target == WINDOWS:
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
            else:
                self.assert_run(result, output)


    def test_cpp_operators_select_free_and_qualified_member_overloads(self):
        (self.directory / "operators.hpp").write_text(
            "#include <cstdint>\nnamespace demo {\n"
            "struct Reading { int32_t value; };\n"
            "inline Reading operator+(Reading a, Reading b) { return {a.value + b.value}; }\n"
            "inline Reading operator+(Reading a, int32_t b) { return {a.value * b}; }\n"
            "struct Bag {\n"
            "    int32_t values[2] = {3, 8};\n"
            "    int32_t& operator[](int32_t index) { return values[index]; }\n"
            "    const int32_t& operator[](int32_t index) const { return values[1-index]; }\n"
            "    int32_t operator()(int32_t x) const { return x + values[0]; }\n"
            "    int32_t operator&(int32_t x) & { return x + values[1]; }\n"
            "    bool operator&&(int32_t x) const { return x == values[1]; }\n"
            "    bool operator<(int32_t x) const { return values[0] < x; }\n"
            "};\n}\n",
            encoding="utf-8",
        )
        source = self.directory / "operators.y"
        source.write_text(
            '#include cpp "operators.hpp"\n'
            "extern record value Reading(i32 value) as demo::Reading;\n"
            "extern pointer Bag as demo::Bag;\n"
            "extern cpp Bag make() as new demo::Bag;\n"
            "extern cpp void dispose(Bag bag) as delete demo::Bag;\n"
            "extern cpp Reading add(Reading a,Reading b) as demo::operator +;\n"
            "extern cpp Reading multiply_by(Reading a,i32 b) as demo::operator+;\n"
            "extern cpp ref_i32 first(Bag bag,i32 index) as method demo::Bag::operator[];\n"
            "extern cpp constref_i32 reverse(Bag bag,i32 index) as const_method demo::Bag::operator[];\n"
            "extern cpp i32 call(Bag bag,i32 value) as const_method demo::Bag::operator();\n"
            "extern cpp i32 bit_and(Bag bag,i32 value) as method demo::Bag::operator& &;\n"
            "extern cpp bool logical(Bag bag,i32 value) as const_method demo::Bag::operator&&;\n"
            "extern cpp bool less(Bag bag,i32 value) as const_method demo::Bag::operator<;\n"
            "Reading a;Reading b;a.value=7;b.value=9;\n"
            "outnum(add(a,b).value);out(32);outnum(multiply_by(a,3).value);out(32);\n"
            "auto bag=make();outnum(first(bag,0));out(32);outnum(reverse(bag,0));out(32);\n"
            "outnum(call(bag,7));out(32);outnum(bit_and(bag,2));out(32);\n"
            "auto yes=logical(bag,8);outnum(yes);out(32);outnum(!less(bag,4));dispose(bag);\n",
            encoding="utf-8",
        )
        intermediate = self.directory / "operators.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        instructions = intermediate.read_text(encoding="utf-8")
        self.assertIn("FCALL cpp.method.lvalue demo::Bag::operator& ", instructions)
        self.assertIn("FCALL cpp.const_method demo::Bag::operator&& ", instructions)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"16 21 3 8 10 10 1 0")

    def test_cpp_adapter_returns_unicode_and_metadata_from_background_callback(self):
        self.compile(ROOT / "examples" / "native_cpp_adapter.y", "--strict-includes",
                     "--native-source", ROOT / "examples" / "native_cpp_adapter.cpp")
        self.assert_run(self.run_native(), "Y 和 C++ 🙂\n15 1\n".encode("utf-8"))

    def test_foreign_scalar_buffers_convert_elements_and_preserve_exact_aliases(self):
        (self.directory / "buffers.h").write_text(
            '#include <stddef.h>\n#include <stdint.h>\n'
            'static int32_t transform(const uint8_t *source, size_t size, uint8_t *dest, size_t capacity) {\n'
            '    if (size != capacity) return -1;\n'
            '    for (size_t i = 0; i < size; ++i) dest[i] = source[i] + 1;\n'
            '    return source == dest;\n'
            '}\n',
            encoding="utf-8",
        )
        (self.directory / "buffers.hpp").write_text(
            '#include <cstddef>\nnamespace demo {\n'
            'inline float accumulate(float *values, std::size_t count) {\n'
            '    for (std::size_t i = 1; i < count; ++i) values[i] += values[i-1];\n'
            '    return count ? values[count-1] : 0.0f;\n'
            '}\n}\n',
            encoding="utf-8",
        )
        source = self.directory / "buffers.y"
        source.write_text(
            '#include <system.y>\n#include c "buffers.h"\n#include cpp "buffers.hpp"\n'
            'extern c i32 transform(span_in_u8 input,span_out_u8 output);\n'
            'extern cpp f32 accumulate(span_inout_f32 values) as demo::accumulate;\n'
            'int input[4];input[0]=2;input[1]=127;input[2]=254;'
            'int output[3];output[0]=999;int fractions[3];'
            'fractions[0]=f32bits(0.25);fractions[1]=f32bits(1.5);fractions[2]=f32bits(2.0);'
            'if(args_count()==1){input[1]=256;transform(&input[0],3,&output[0],3);}'
            'if(args_count()==2){transform(&input[0],3,&input[1],3);}'
            'if(args_count()==3){transform(99999,2,&output[0],2);}'
            'outnum(transform(&input[0],3,&output[0],3));out(32);outnum(output[1]);out(32);'
            'outnum(transform(&input[0],3,&input[0],3));out(32);outnum(input[2]);out(32);'
            'outnum(accumulate(&fractions[0],3)==f32bits(3.75));out(32);'
            'outnum(fractions[1]==f32bits(1.75));out(32);'
            'outnum(accumulate(100000,0)==f32bits(0.0));',
            encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"0 128 1 255 1 1 1")
        for count, diagnostic in enumerate((
            b"foreign buffer argument 1 out of range for u8",
            b"overlapping foreign buffers must share type, address and length",
            b"foreign span_in_u8 argument at slot 1 is outside Y memory",
        ), 1):
            with self.subTest(count=count):
                result = subprocess.run([str(self.program), *("x",) * count], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertIn(diagnostic, result.stderr)

    def test_typed_foreign_spans_use_two_slots_and_check_before_entering_c(self):
        unit = self.directory / "cells.c"
        unit.write_text(
            '#include <stddef.h>\n#include <stdint.h>\n'
            'int64_t update(const int64_t *source, size_t count, int64_t *dest, size_t capacity) {\n'
            '    if (!count || !capacity) return -1;\n'
            '    dest[0] = source[count - 1];\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8",
        )
        source = self.directory / "cells.y"
        source.write_text(
            '#include <system.y>\n'
            'extern c i64 update(cells_in input,cells_out output);\n'
            'int input[2];input[1]=42;int output[1];'
            'if(args_count()==0){outnum(update(&input[0],2,&output[0],1));outnum(output[0]);}'
            'else{update(99999,2,&output[0],1);}',
            encoding="utf-8",
        )
        self.compile(source, "--native-source", unit)
        self.assert_run(self.run_native(), b"042")
        invalid = subprocess.run([str(self.program), "invalid-span"], capture_output=True, timeout=5)
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"foreign cells_in argument at slot 1 is outside Y memory", invalid.stderr)

    def test_tcp_send_all_rejects_invalid_span_before_sending_a_prefix(self):
        source = self.directory / "tcp-send-span.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n'
            'int host[16]="127.0.0.1";int payload[2048];int sample[1];'
            'TcpListener listener;listener.init();TcpStream client;client.init();TcpStream peer;peer.init();'
            'if(listener.listen(host,9,0)!=0 || client.connect(host,9,listener.local_port())!=0 ||'
            'peer.adopt(listener.accept())!=0 || peer.set_read_timeout(500)!=0 ||'
            'client.set_write_timeout(500)!=0){exit_process(1);}'
            'payload[0]=65;'
            'if(client.send_all(payload,100000)!=(-1)){exit_process(2);}'
            'payload[0]=90;'
            'if(client.send_all(payload,1)!=1 || client.shutdown_write()!=0){exit_process(3);}'
            'if(peer.receive(sample,1)!=1 || sample[0]!=90 || peer.receive(sample,1)!=0){exit_process(4);}'
            'if(peer.close()!=0 || client.close()!=0 || listener.close()!=0){exit_process(5);}'
            'outnum(90);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "tcp-send-span.ir"), b"90")
        self.compile(source)
        self.assert_run(self.run_native(), b"90")

    def test_tcp_send_all_completes_across_native_chunk_boundaries(self):
        source = self.directory / "tcp-send-all.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream client;TcpStream peer;'
            'listener.init();client.init();peer.init();int address[46]="127.0.0.1";'
            'if(listener.listen(address,9,0)!=0){exit_process(3);}'
            'if(client.connect(address,9,listener.local_port())!=0){exit_process(4);}'
            'if(peer.adopt(listener.accept())!=0){exit_process(5);}'
            'listener.close();peer.set_read_timeout(1000);'
            'int sent[4097];int got[4097];int i;for(i=0;i<4097;i++){sent[i]=0;}'
            'sent[0]=65;sent[2048]=66;sent[4096]=67;'
            'outnum(client.send_all(sent,0));out(32);'
            'outnum(client.send_all(sent,4097));out(32);'
            'client.shutdown_write();int read;read=0;int step;'
            'while(read<4097){step=peer.receive(&got[read],4097-read);'
            'if(step<=0){exit_process(6);}read=read+step;}'
            'out(got[0]);out(got[2048]);out(got[4096]);'
            'outnum(peer.receive(got,1));client.close();peer.close();',
            encoding="utf-8",
        )
        expected = b"0 4097 ABC0"
        self.assert_run(self.cli(source, "-o", self.directory / "tcp-send-all.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_tcp_write_times_out_when_peer_stops_reading(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            server.bind(("127.0.0.1", 0))
            server.listen(2)
            port = server.getsockname()[1]
            source = self.directory / "network-write-timeout.y"
            source.write_text(
                '#include <net.y>\n#include <process.y>\n'
                'int data[2048];int index;for(index=0;index<2048;index++){data[index]=65;}'
                'TcpStream client;client.init();int address[16]="127.0.0.1";'
                f'if(client.connect(address,9,{port})!=0){{exit_process(2);}}'
                'outnum(client.set_write_timeout(-1));out(32);'
                'outnum(client.set_write_timeout(30));out(32);'
                'int result;result=0;for(index=0;index<8192 && result>=0;index++){'
                'result=client.send_all(data,2048);}'
                'outnum(result);out(32);outnum(client.close());',
                encoding="utf-8",
            )
            expected = b"-1 0 -2 0"
            vm = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(source),
                 "-o", str(self.directory / "network-write-timeout.ir")],
                cwd=self.directory, capture_output=True, timeout=15,
            )
            self.assert_run(vm, expected)
            first, _ = server.accept()
            first.close()
            self.compile(source)
            self.assert_run(self.run_native(), expected)

    def test_framed_tcp_total_receive_budget_recovers_across_header_and_payload(self):
        source = self.directory / "frame-budget.y"
        source.write_text(
            '#include <framed_tcp.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream raw;FramedTcpStream framed;'
            'listener.init();raw.init();framed.init();'
            'int address[46]="127.0.0.1";'
            'if(listener.listen(address,9,0)!=0 || raw.connect(address,9,listener.local_port())!=0 ||'
            'framed.adopt(listener.accept())!=0 || framed.set_read_timeout(10)!=0){exit_process(3);}'
            'int wire[7];wire[0]=0;wire[1]=0;wire[2]=0;wire[3]=3;'
            'wire[4]=80;wire[5]=81;wire[6]=82;'
            'int output[4];int size[1];size[0]=77;output[0]=57;'
            'if(raw.send_all(wire,2)!=2){exit_process(4);}'
            'outnum(framed.receive_frame_for(output,4,size,0));out(32);'
            'if(raw.send_all(&wire[2],3)!=3){exit_process(5);}'
            'int started;started=monotonic_millis();'
            'outnum(framed.receive_frame_for(output,4,size,80));out(32);'
            'if(monotonic_millis()-started<60){exit_process(6);}'
            'outnum(size[0]);out(32);outnum(output[0]);out(32);'
            'if(raw.send_all(&wire[5],2)!=2){exit_process(7);}'
            'outnum(framed.receive_frame_for(output,2,size,100));out(32);'
            'outnum(framed.receive_frame_for(output,4,size,-1));out(32);'
            'outnum(framed.receive_frame_for(output,4,size,0));out(32);'
            'outnum(size[0]);out(32);out(output[0]);out(output[1]);out(output[2]);out(32);'
            'raw.shutdown_write();outnum(framed.receive_frame_for(output,4,size,100));'
            'framed.close();raw.close();listener.close();\n',
            encoding="utf-8",
        )
        expected = b"-2 -2 77 57 -3 -1 1 3 PQR 0"
        self.assert_run(self.cli(source, "-o", self.directory / "frame.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_packed_framed_receive_keeps_partial_and_short_frames(self):
        source = self.directory / "packed frame retry.y"
        source.write_text(
            '#include <framed_tcp.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream raw;FramedTcpStream reader;ByteBuffer output;'
            'listener.init();raw.init();reader.init();output.init();'
            'int addr[46]="127.0.0.1";'
            'if(listener.listen(addr,9,0)!=0 || raw.connect(addr,9,listener.local_port())!=0 ||'
            'reader.adopt(listener.accept())!=0 || output.open(0)!=0 || output.resize(1)!=0){exit_process(2);}'
            'int header[4];header[3]=2;int bytes[2];bytes[0]=128;bytes[1]=255;'
            'int size[1];size[0]=70;'
            'if(raw.send_all(header,4)!=4 || raw.send_all(bytes,1)!=1){exit_process(3);}'
            'if(reader.receive_buffer_until(output.handle,2,size,0)!=FRAME_TIMEOUT ||'
            'output.size()!=1 || size[0]!=70 || reader.release()!=(-1)){exit_process(4);}'
            'if(raw.send_all(&bytes[1],1)!=1){exit_process(5);}'
            'if(reader.receive_buffer_until(output.handle,1,size,0)!=FRAME_SHORT_BUFFER ||'
            'output.size()!=1 || size[0]!=70){exit_process(6);}'
            'if(reader.receive_buffer_until(output.handle,2,size,0)!=1 || size[0]!=2 ||'
            'output.read(1,bytes,2)!=2 || bytes[0]!=128 || bytes[1]!=255){exit_process(7);}'
            'header[3]=0;if(raw.send_all(header,4)!=4){exit_process(8);}'
            'if(reader.receive_frame_for(bytes,2,size,0)!=1 || size[0]!=0){exit_process(9);}'
            'if(reader.prepare_buffer(output.handle,1,2)!=0 || reader.release()!=(-1) ||'
            'reader.flush_frame()!=1 || raw.read_exact_for(header,4,1000,size)!=1 || header[3]!=2 ||'
            'raw.read_exact_for(bytes,2,1000,size)!=1 || bytes[0]!=128 || bytes[1]!=255){exit_process(10);}'
            'int socket;socket=reader.release();'
            'if(socket<=0 || reader.outgoing.handle!=0 || reader.payload.handle!=0 || tcp_close(socket)!=0){'
            'exit_process(11);}'
            'output.close();raw.close();listener.close();outnum(3);',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"3")
        self.compile(source)
        self.assert_run(self.run_native(), b"3")

    def test_tcp_per_call_budget_retains_partial_bytes_without_changing_default(self):
        source = self.directory / "tcp-read-budget.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream client;TcpStream receiver;'
            'listener.init();client.init();receiver.init();'
            'int address[46]="127.0.0.1";'
            'if(listener.listen(address,9,0)!=0 || client.connect(address,9,listener.local_port())!=0 ||'
            'receiver.adopt(listener.accept())!=0 || receiver.set_read_timeout(15)!=0){exit_process(3);}'
            'int input[2];input[0]=65;input[1]=66;'
            'int data[2];data[0]=44;data[1]=45;int progress[1];'
            'progress[0]=7;'
            'outnum(receiver.receive_for(data,1,0));out(32);'
            'outnum(receiver.read_exact_for(data,1,-1,progress));out(32);outnum(progress[0]);out(32);'
            'outnum(receiver.receive_for(data,1,2147483648));out(32);'
            'if(client.send(input,1)!=1){exit_process(4);}'
            'int start;start=monotonic_millis();'
            'outnum(receiver.read_exact_for(data,2,90,progress));out(32);'
            'int elapsed;elapsed=monotonic_millis()-start;'
            'if(elapsed<70 || elapsed>1600){exit_process(6);}'
            'outnum(progress[0]);out(32);outnum(data[0]);out(32);outnum(data[1]);out(32);'
            'if(client.send(&input[1],1)!=1){exit_process(5);}'
            'outnum(receiver.read_exact_for(&data[1],1,0,progress));out(32);'
            'outnum(progress[0]);out(32);outnum(data[1]);out(32);'
            'outnum(receiver.receive(data,1));out(32);'
            'client.shutdown_write();outnum(receiver.receive_for(data,1,100));out(32);'
            'outnum(receiver.read_exact_for(data,0,0,progress));out(32);outnum(progress[0]);'
            'receiver.close();client.close();listener.close();\n',
            encoding="utf-8",
        )
        expected = b"-2 -1 0 -1 -2 1 65 45 1 1 66 -2 0 1 0"
        self.assert_run(self.cli(source, "-o", self.directory / "budget.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_packed_tcp_transfers_large_binary_span_and_preserves_size_on_timeout(self):
        source = self.directory / "packed tcp.y"
        source.write_text(
            '#include <byte_buffer.y>\n#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream tx;TcpStream rx;'
            'listener.init();tx.init();rx.init();'
            'int addr[46]="127.0.0.1";'
            'if(listener.listen(addr,9,0)!=0 || tx.connect(addr,9,listener.local_port())!=0 ||'
            'rx.adopt(listener.accept())!=0 || rx.set_read_timeout(20)!=0){exit_process(2);}'
            'ByteBuffer input;ByteBuffer output;input.init();output.init();'
            'if(input.open(0)!=0 || input.resize(65536)!=0 || output.open(0)!=0 ||'
            'output.resize(1)!=0){exit_process(3);}'
            'int marker[1];marker[0]=255;input.write(65535,marker,1);output.write(0,marker,1);'
            'if(output.append_socket(rx.handle,65537,0)!=(-1) ||'
            'output.append_socket(rx.handle,1,2147483648)!=(-1) ||'
            'output.append_socket(listener.handle,1,0)!=(-1) ||'
            'output.append_socket(rx.handle,1,0)!=(-2) ||'
            'output.append_socket(rx.handle,1,-1)!=(-2) || output.size()!=1 ||'
            'input.send_socket(tx.handle,1,65536)!=(-1)){exit_process(4);}'
            'int sent;int got;int total;sent=0;total=0;'
            'while(sent<65536){got=input.send_socket(tx.handle,sent,65536-sent);'
            'if(got<=0){exit_process(5);}sent+=got;}'
            'if(tx.shutdown_write()!=0){exit_process(6);}'
            'while(total<65536){got=output.append_socket(rx.handle,65536-total,2000);'
            'if(got<=0){exit_process(7);}total+=got;}'
            'if(output.append_socket(rx.handle,1,2000)!=0 || output.size()!=65537 ||'
            'output.crc32(1,65536)!=input.crc32(0,65536)){exit_process(8);}'
            'if(output.append_buffer(output.handle,2,65536)!=(-1) || output.size()!=65537 ||'
            'output.append_buffer(output.handle,1,65536)!=65536 ||'
            'output.crc32(65537,65536)!=input.crc32(0,65536)){exit_process(9);}'
            'input.close();output.close();rx.close();tx.close();listener.close();outnum(total);',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"65536")
        self.compile(source)
        self.assert_run(self.run_native(), b"65536")

    def test_nonblocking_tcp_can_resume_on_same_stream_after_send_queue_fills(self):
        source = self.directory / "nonblocking tcp.y"
        source.write_text(
            '#include <byte_buffer.y>\n#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream tx;TcpStream rx;'
            'listener.init();tx.init();rx.init();'
            'int addr[46]="127.0.0.1";'
            'if(listener.listen(addr,9,0)!=0 || tx.connect(addr,9,listener.local_port())!=0 ||'
            'rx.adopt(listener.accept())!=0 || tx.set_nonblocking(1)!=0 || rx.set_nonblocking(1)!=0 ||'
            'tcp_set_nonblocking(listener.handle,1)!=(-1) || rx.set_nonblocking(2)!=(-1)){exit_process(2);}'
            'int cell[1];cell[0]=90;'
            'if(rx.receive(cell,1)!=(-2) || cell[0]!=90){exit_process(3);}'
            'ByteBuffer buffer;buffer.init();'
            'if(buffer.open(65536)!=0 || buffer.resize(65536)!=0){exit_process(4);}'
            'int queued;int got;queued=0;'
            'while(queued<33554432){got=buffer.send_socket(tx.handle,0,65536);'
            'if(got==(-2)){break;}if(got<=0){exit_process(5);}queued+=got;}'
            'if(queued<=0 || queued>=33554432 || buffer.resize(0)!=0){exit_process(6);}'
            'int limit;while(queued>0){limit=queued;if(limit>65536){limit=65536;}'
            'got=buffer.append_socket(rx.handle,limit,3000);'
            'if(got<=0 || buffer.resize(0)!=0){exit_process(7);}queued-=got;}'
            'if(tx.send(cell,1)!=1 || rx.receive_for(cell,1,1000)!=1 || cell[0]!=90){exit_process(8);}'
            'if(tx.set_nonblocking(0)!=0 || tx.shutdown_write()!=0 ||'
            'rx.receive_for(cell,1,1000)!=0){exit_process(9);}'
            'buffer.close();rx.close();tx.close();listener.close();outnum(90);',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"90")
        self.compile(source)
        self.assert_run(self.run_native(), b"90")

    def test_crc32_incrementally_mixes_packed_and_integer_bytes(self):
        source = self.directory / "mixed checksum.y"
        source.write_text(
            '#include <checksum.y>\n#include <process.y>\n'
            'ByteBuffer data;data.init();int bytes[5];'
            'bytes[0]=43;bytes[1]=128;bytes[2]=0;bytes[3]=255;bytes[4]=11;'
            'if(data.open(5)!=0 || data.append(bytes,5)!=5){exit_process(2);}'
            'Crc32 check;check.init();'
            'if(check.update_buffer(data.handle,1,3)!=3){exit_process(3);}'
            'int first;first=check.digest();'
            'if(check.update_buffer(data.handle,4,2)!=(-1) || check.digest()!=first ||'
            'check.update_buffer(data.handle,5,0)!=0 || check.digest()!=first ||'
            'check.update(&bytes[4],1)!=1){exit_process(4);}'
            'outnum(check.digest());data.close();',
            encoding="utf-8",
        )
        expected = str(crc32(bytes([128, 0, 255, 11]))).encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_tcp_zero_budget_reads_all_already_queued_chunks_and_rejects_invalid_span(self):
        source = self.directory / "tcp-multiple-chunks.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream tx;TcpStream rx;'
            'listener.init();tx.init();rx.init();'
            'int addr[46]="127.0.0.1";'
            'if(listener.listen(addr,9,0)!=0 || tx.connect(addr,9,listener.local_port())!=0 ||'
            'rx.adopt(listener.accept())!=0){exit_process(2);}'
            'int source[4096];int data[4096];int got[1];int i;'
            'for(i=0;i<4096;i++){source[i]=i%256;}'
            'if(tx.send_all(source,4096)!=4096 || tx.shutdown_write()!=0){exit_process(3);}'
            'int raw;raw=99999;'
            'if(rx.read_exact_for(raw,2,0,got)!=(-1) || got[0]!=0){exit_process(4);}'
            'if(rx.read_exact_for(data,4096,0,got)!=1 || got[0]!=4096){exit_process(5);}'
            'for(i=0;i<4096;i++){if(data[i]!=i%256){exit_process(6);}}'
            'if(rx.read_exact_for(data,1,0,got)!=0 || got[0]!=0){exit_process(7);}'
            'rx.close();tx.close();listener.close();outnum(4096);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "multi-read.ir"), b"4096")
        self.compile(source)
        self.assert_run(self.run_native(), b"4096")

    def test_tcp_read_exact_retains_bytes_on_timeout_or_eof(self):
        source = self.directory / "tcp-read-exact.y"
        source.write_text(
            '#include <net.y>\n#include <process.y>\n'
            'TcpListener listener;TcpStream client;TcpStream peer;'
            'listener.init();client.init();peer.init();int address[46]="127.0.0.1";'
            'if(listener.listen(address,9,0)!=0){exit_process(3);}'
            'if(client.connect(address,9,listener.local_port())!=0){exit_process(4);}'
            'if(peer.adopt(listener.accept())!=0){exit_process(5);}'
            'listener.close();int data[5];int received[1];peer.set_read_timeout(30);'
            'data[0]=65;client.send_all(data,1);'
            'outnum(peer.read_exact(data,2,received));outnum(received[0]);out(data[0]);out(32);'
            'peer.set_read_timeout(1000);data[0]=66;data[1]=67;client.send_all(data,2);'
            'outnum(peer.read_exact(data,2,received));outnum(received[0]);'
            'out(data[0]);out(data[1]);out(32);'
            'data[0]=68;client.send_all(data,1);client.shutdown_write();'
            'outnum(peer.read_exact(data,4,received));outnum(received[0]);out(data[0]);'
            'client.close();peer.close();',
            encoding="utf-8",
        )
        expected = b"-21A 12BC 01D"
        self.assert_run(self.cli(source, "-o", self.directory / "tcp-read-exact.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_sibling_blocks_and_for_initializers_bind_their_own_declarations(self):
        source = self.directory / "blocks.y"
        source.write_text(
            'if(1==1){int previous=9;}\n'
            'int first(int data[8]){return data[0];}\n'
            'class Words{int take(int option){'
            'if(option==1){int text[8]="A";return first(text);}'
            'if(option==2){int text[8]="B";return first(text);}'
            'int number=2;if(option==3){int number=7;outnum(number);}'
            'return number;}};\n'
            'Words words;out(words.take(1));out(words.take(2));outnum(words.take(3));out(32);'
            'int total;total=0;'
            'for(int i=0;i<3;i++){total+=i;}'
            'for(int i=0;i<2;i++){total+=i*10;}'
            'outnum(total);outnum(i);out(32);'
            'int old_reference(){return previous;}'
            'outnum(old_reference());',
            encoding="utf-8",
        )
        expected = b"AB72 133 9"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_identifiers_can_start_with_class_func_and_return(self):
        source = self.directory / "names.y"
        source.write_text(
            'class Report{int function_count;int class_id;'
            'int measure(int returned){function_count=returned;class_id=7;'
            'return function_count+class_id;}};\n'
            'Report classifier;int returned;int return_value[2];'
            'return_value[1]=5;returned=classifier.measure(return_value[1]);'
            'outnum(returned);out(32);outnum(classifier.function_count);',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"12 5")
        self.compile(source)
        self.assert_run(self.run_native(), b"12 5")

    def test_return_accepts_parentheses_and_prefix_operators(self):
        source = self.directory / "return-unary.y"
        source.write_text(
            "int global_value;global_value=67;"
            "int negative(){return -7;}"
            "int return_value(){return(66);}"
            "int address(){return &global_value;}"
            "int dereference(int pointer){return *pointer;}"
            "outnum(negative());out(32);out(return_value());out(dereference(address()));",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "return-unary.ir"), b"-7 BC")
        self.compile(source)
        self.assert_run(self.run_native(), b"-7 BC")

    def test_computed_field_indices_follow_the_object_receiver(self):
        source = self.directory / "field-index.y"
        source.write_text(
            "int sentinel[4];sentinel[1]=88;"
            "class Data{int marker;int cells[4];"
            "void put(int i,int value){cells[i+1]=value;}"
            "int get(int i){return this.cells[i+1];}"
            "int cell_pointer(int i){return &cells[i+1];}"
            "};Data a;Data b;"
            "a.put(0,65);b.put(0,66);a.put(1,67);b.put(1,68);"
            "out(a.get(0));out(b.get(0));out(a.get(1));out(b.get(1));"
            "int ptr;ptr=b.cell_pointer(1);*ptr=69;out(b.get(1));out(sentinel[1]);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "field-index.ir"), b"ABCDEX")
        self.compile(source)
        self.assert_run(self.run_native(), b"ABCDEX")

    def test_json_fixed_decimals_preserve_precision_and_failed_destinations(self):
        source = self.directory / "fixed-json.y"
        source.write_text(
            '#include <json.y>\n#include <json_writer.y>\n#include <stdio.y>\n'
            'JsonWriter writer;writer.init();writer.begin_array();'
            'outnum(writer.write_fixed(-125,2));outnum(writer.write_fixed(3,19));'
            'outnum(writer.write_fixed(1,4));outnum(writer.write_i64(42));outnum(writer.end_array());out(10);'
            'int points[1024];int size;size=writer.copy_to(points,1024);'
            'print_str(points,size);out(10);'
            'JsonReader reader;reader.init(points,size);int result[1];result[0]=77;'
            'outnum(reader.next());outnum(reader.read_fixed(2,result));outnum(result[0]);out(32);'
            'outnum(reader.next());outnum(reader.read_fixed(1,result));outnum(result[0]);out(32);'
            'outnum(reader.read_fixed(2,result));outnum(result[0]);out(32);'
            'outnum(reader.next());outnum(reader.read_fixed(4,result));outnum(result[0]);out(32);'
            'outnum(reader.next());outnum(reader.read_fixed(3,result));outnum(result[0]);out(32);'
            'outnum(reader.next());outnum(reader.next());',
            encoding="utf-8",
        )
        expected = b"0-1000\n[-1.25,0.0001,42]\n3077 7077 1-125 711 7142000 40"
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_fixed_decimal_exact_scaling_and_formatting_cover_int64_bounds(self):
        minimum, maximum = -(1 << 63), (1 << 63) - 1
        cases = [
            ("  +0001.2300  ", 2, 123), ("1.2301", 2, None), ("-.5", 1, -5),
            (".005e+2", 2, 50), ("12.", 0, 12), ("1e-2", 2, 1), ("1e-2", 1, None),
            ("0e-9999999", 18, 0), ("1e-9999999", 18, None), ("1e+9999999", 0, None),
            ("-9.223372036854775808", 18, minimum), ("9.223372036854775807", 18, maximum),
            ("9.223372036854775808", 18, None), ("-9223372036854775808", 0, minimum),
            ("922337203685477580.8", 1, None), ("１", 0, None), ("", 0, None),
            ("1e+", 0, None), ("1..2", 2, None), ("+", 1, None),
        ]
        source = self.directory / "decimal.y"
        checks, expected = [], []
        for index, (number, scale, result) in enumerate(cases):
            checks.append(f'int text{index}[64]="{number}";value[0]=77;'
                          f'outnum(parse_fixed(text{index},{len(number)},{scale},value));'
                          'out(32);outnum(value[0]);out(10);')
            expected.append("0 77" if result is None else f"1 {result}")
        format_cases = [(minimum, 0, "-9223372036854775808"), (minimum, 18, "-9.223372036854775808"),
                        (maximum, 1, "922337203685477580.7"), (0, 2, "0.00"), (1, 2, "0.01"),
                        (-1, 18, "-0.000000000000000001"), (-12500, 2, "-125.00")]
        for number, scale, text in format_cases:
            checks.append(f'length=format_fixed({number},{scale},output,32);'
                          'outnum(length);out(32);print_str(output,length);outnum(output[length]);out(10);'
                          f'outnum(parse_fixed(output,length,{scale},value));out(32);outnum(value[0]);out(10);')
            expected.extend((f"{len(text)} {text}0", f"1 {number}"))
        source.write_text(
            '#include <decimal.y>\n#include <stdio.y>\nint value[1];int output[32];int length;'
            + "".join(checks) +
            'output[0]=77;outnum(format_fixed(1,2,output,4));outnum(output[0]);out(32);'
            'outnum(format_fixed(1,19,output,32));outnum(output[0]);out(10);',
            encoding="utf-8",
        )
        expected.append("-277 -177")
        data = ("\n".join(expected) + "\n").encode()
        self.assert_run(self.cli(source), data)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), data)

    def test_json_text_and_buffer_boundaries_match_vm(self):
        from tests.test_data_formats import JSON_BUFFER_CONTRACT, JSON_BUFFER_EXPECTED

        source = self.directory / "json-bounds.y"
        source.write_text(JSON_BUFFER_CONTRACT, encoding="utf-8")
        self.compile(source, "-O0")
        for result in (self.cli(source), self.run_native()):
            self.assertEqual((result.returncode, result.stderr), (0, b""), result.stderr)
            lines = result.stdout.decode("utf-8").splitlines()
            self.assertEqual(lines[:-1], JSON_BUFFER_EXPECTED)
            self.assertEqual(json.loads(lines[-1]), {"中🍐": "源\0\"\n", "": ""})

    def test_json_document_serialization_matches_vm_and_python(self):
        from tests.test_json_document import assert_serialized_document, serialization_contract

        program, original, destination = serialization_contract(self.directory)
        source = self.directory / "json-encode.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            destination.write_text('{"old": true}', encoding="utf-8")
            actual = run()
            self.assertEqual((actual.returncode, actual.stderr), (0, b""), actual.stderr)
            assert_serialized_document(self, actual.stdout.decode("utf-8"), original, destination)

    def test_json_document_queries_match_vm_including_duplicate_keys(self):
        from tests.test_json_document import document_contract

        program, expected = document_contract(self.directory)
        source = self.directory / "json-document.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.cli(source), expected.encode("utf-8"))
        self.assert_run(self.run_native(), expected.encode("utf-8"))

    def test_json_file_bom_and_diagnostics_match_vm(self):
        from tests.test_json_document import json_file_bom_contract

        program, expected = json_file_bom_contract(self.directory)
        source = self.directory / "json-bom.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.cli(source), expected.encode("utf-8"))
        self.assert_run(self.run_native(), expected.encode("utf-8"))

    def test_json_scalar_encoding_matches_vm_and_python(self):
        from tests.test_json_document import assert_scalar_encodings, scalar_serialization_contract

        program, destinations, bits, text = scalar_serialization_contract(self.directory)
        source = self.directory / "json-scalars.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            for key, path in destinations.items():
                if key != "PROTECTED":
                    path.write_bytes(b"old")
            destinations["PROTECTED"].write_bytes(b'"keep"')
            result = run()
            self.assertEqual((result.returncode, result.stderr), (0, b""), result.stderr)
            assert_scalar_encodings(self, result.stdout.decode("utf-8"), destinations, bits, text)

    def test_json_array_encoding_and_failed_file_commit_match_vm(self):
        from tests.test_json_document import array_serialization_contract, assert_array_encodings

        program, destinations = array_serialization_contract(self.directory)
        source = self.directory / "json-arrays.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            for key, path in destinations.items():
                if key != "PROTECTED":
                    path.write_bytes(b"old")
            destinations["PROTECTED"].write_bytes(b'{"keep":true}')
            result = run()
            self.assertEqual((result.returncode, result.stderr), (0, b""), result.stderr)
            assert_array_encodings(self, result.stdout.decode("utf-8"), destinations)

    def test_typed_json_api_matches_vm_from_saved_ir(self):
        from tests.test_data_formats import TYPED_JSON_EXPECTED, TYPED_JSON_VALUE, typed_json_contract

        program, destination = typed_json_contract(self.directory)
        source = self.directory / "std-json.y"
        source.write_text(program, encoding="utf-8")
        intermediate = self.directory / "std-json.ir"
        compiled = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(compiled.returncode, 0, compiled.stderr.decode("utf-8", errors="replace"))
        self.compile(intermediate, "--from-ir")
        expected = ("\n".join(TYPED_JSON_EXPECTED) + "\n").encode()
        for run in (lambda: self.cli(intermediate, "--from-ir"), self.run_native):
            destination.write_text('{"old": true}', encoding="utf-8")
            self.assert_run(run(), expected)
            self.assertEqual(json.loads(destination.read_text(encoding="utf-8")), TYPED_JSON_VALUE)
            self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_json_writer_preserves_state_after_rejected_values_and_reserves_closing_space(self):
        operations = (
            "begin_object()", "key(special,2)", "copy_to(output,1024)", "end_object()",
            "write_string(invalid,1)", "write_null()", "key(items,5)", "begin_array()",
            "write_string(message,4)", "write_boolean(2)", "write_boolean(1)",
            "write_boolean(0)", "write_i64(-9223372036854775808)", "end_array()", "end_object()",
        )
        statements = "".join(f"outnum(writer.{operation});out(32);" for operation in operations)
        source = self.directory / "json_writer.y"
        source.write_text(
            '#include <json_writer.y>\n#include <stdio.y>\n'
            'JsonWriter writer;writer.init();'
            'int special[4];special[0]=34;special[1]=10;int items[8]="items";'
            'int message[8]="雪🙂";message[3]=92;'
            'int invalid[1];invalid[0]=55296;int output[1024];int length;int i;'
            + statements + 'out(10);'
            'length=writer.copy_to(output,1024);print_str(output,length);out(10);'
            'outnum(writer.write_null());out(32);'
            'writer.init();writer.begin_array();int large[1024];'
            'for(i=0;i<1022;i++){large[i]=65;}'
            'outnum(writer.write_string(large,1022));out(32);'
            'outnum(writer.write_string(large,1019));out(32);'
            'outnum(writer.write_i64(0));out(32);outnum(writer.end_array());out(32);'
            'output[0]=77;outnum(writer.copy_to(output,1023));outnum(output[0]);out(32);'
            'length=writer.copy_to(output,1024);outnum(length);out(10);'
            'print_str(output,length);out(10);',
            encoding="utf-8",
        )
        self.compile(source, "-O0")
        for result in (self.cli(source), self.run_native()):
            self.assertEqual((result.returncode, result.stderr), (0, b""), result.stderr)
            statuses, object_text, capacity, array_text = result.stdout.decode().splitlines()
            self.assertEqual(list(map(int, statuses.split())), [0, 0, -1, -1, -1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0])
            self.assertEqual(json.loads(object_text), {'"\n': None,
                            "items": ["雪🙂\x00\\", True, False, -(1 << 63)]})
            self.assertEqual(capacity, "-1 -2 0 -2 0 -277 1023")
            self.assertEqual(json.loads(array_text), ["A" * 1019])

    def test_json_real_and_boolean_values_preserve_type_and_writer_state(self):
        source = self.directory / "json-real.y"
        source.write_text(
            '#include <json.y>\n#include <json_writer.y>\n#include <stdio.y>\n'
            'JsonWriter writer;writer.init();writer.begin_array();'
            'outnum(writer.write_real(real_from_bits(0x7ff8000000000000)));out(32);'
            'outnum(writer.write_real(0.25,0));out(32);'
            'writer.write_real(1.25);writer.write_real(-0.0);'
            'real largest=real_from_bits(0x7fefffffffffffff);writer.write_real(largest);'
            'writer.write_boolean(true);writer.write_boolean(false);writer.end_array();'
            'int text[100];int size=writer.copy_to(text,len(text));print_str(text,size);out(10);'
            'JsonReader reader;reader.init(text,size);reader.next();reader.next();'
            'bool flag=false;real value=9.5;'
            'outnum(reader.read_boolean(&flag));out(32);outnum(flag);out(32);'
            'outnum(reader.read_real(&value));out(32);outnum(value);out(32);'
            'reader.next();reader.read_real(&value);outnum(real_bits(value)==0x8000000000000000);out(32);'
            'reader.next();reader.read_real(&value);outnum(real_bits(value)==real_bits(largest));out(32);'
            'reader.next();outnum(reader.read_boolean(&flag));out(32);outnum(flag);out(32);'
            'reader.next();outnum(reader.read_boolean(&flag));out(32);outnum(flag);out(32);'
            'reader.init("1e999",5);reader.next();value=7.5;'
            'outnum(reader.read_real(&value));out(32);outnum(value);',
            encoding="utf-8",
        )
        expected = b"-1 -1 [1.25,-0,1.7976931348623157e+308,true,false]\n0 0 1 1.25 1 1 1 1 1 0 0 7.5"
        self.assert_run(self.cli(source, "-o", self.directory / "json-real.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_json_writer_commits_large_utf8_documents_and_aborts_staging(self):
        target = self.directory / "结果.json"
        source = self.directory / "json-write-file.y"
        source.write_text(
            '#include <json_writer.y>\n'
            'JsonWriter writer;File old;int path[16]="结果.json";int label[16]="雪🙂";\n'
            'outnum(writer.open_file(path,7));out(32);writer.begin_array();\n'
            'for(int i=0;i<700;i++){writer.write_i64(i);}\n'
            'outnum(writer.commit());out(32);old.open(path,7,FILE_READ);outnum(old.read_char());out(32);old.close();\n'
            'outnum(writer.abort());out(32);old.open(path,7,FILE_READ);outnum(old.read_char());out(32);old.close();\n'
            'outnum(writer.open_file(path,7));out(32);writer.begin_array();writer.write_string(label,2);\n'
            'for(int i=0;i<700;i++){writer.write_i64(i);}\n'
            'outnum(writer.write_boolean(2));out(32);outnum(writer.end_array());out(32);\n'
            'outnum(writer.commit());out(32);\n'
            'writer.write_null();int text[6];outnum(writer.copy_to(text,6));\n',
            encoding="utf-8",
        )
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            target.write_bytes(b"old")
            self.assert_run(run(), b"0 -1 111 0 111 0 -1 0 0 4")
            with target.open(encoding="utf-8") as output:
                self.assertEqual(json.load(output), ["雪🙂", *range(700)])
            self.assertEqual(list(self.directory.glob(".yc-tmp-*")), [])

    def test_json_reader_streams_utf8_files_and_preserves_input_errors(self):
        (self.directory / "数据.json").write_text(
            "[" + " " * 1020 + '"𝄞 café",' + ",".join(map(str, range(1600))) + "]\n", encoding="utf-8",
        )
        (self.directory / "invalid.json").write_bytes(b'[1,"caf\xc3"]')
        (self.directory / "overflow.json").write_text("9" * 4097, encoding="ascii")
        source = self.directory / "json-stream.y"
        source.write_text(
            '#include <json.y>\n'
            'JsonReader reader;int path[32]="数据.json";\n'
            'outnum(reader.open_file(path,7));out(32);outnum(reader.next());out(32);\n'
            'outnum(reader.open_file(path,7));out(32);\n'
            'int text[16];int event=reader.next();int size=reader.copy_text(text,16);\n'
            'outnum(event);out(32);outnum(size);out(32);outnum(text[0]);out(32);outnum(text[5]);out(32);\n'
            'int count=0;int total=0;int value[1];\n'
            'for(event=reader.next();event==JSON_NUMBER;event=reader.next()){\n'
            '    reader.read_i64(value);total+=value[0];count++;\n'
            '}\n'
            'outnum(count);out(32);outnum(total);out(32);outnum(event);out(32);outnum(reader.next());out(32);\n'
            'outnum(reader.close());out(32);\n'
            'int invalid[32]="invalid.json";reader.open_file(invalid,12);reader.next();reader.next();\n'
            'outnum(reader.next());out(32);outnum(reader.error_index());out(32);outnum(reader.input_error());out(32);\n'
            'reader.close();int overflow[32]="overflow.json";reader.open_file(overflow,13);\n'
            'outnum(reader.next());out(32);outnum(reader.error_index());out(32);outnum(reader.input_error());out(32);\n'
            'reader.close();int memory[8]="true";reader.init(memory,4);outnum(reader.next());\n',
            encoding="utf-8",
        )
        expected = b"0 3 -1 6 6 119070 233 1600 1279200 4 0 0 -1 7 -2 -1 4096 0 8"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_json_reader_matches_keys_and_skips_nested_values_with_validation(self):
        source = self.directory / "json-skip.y"
        source.write_text(
            '#include <json.y>\n'
            'JsonReader reader;auto document="{\\\"ignore\\\":[1,{\\\"x\\\":true}],\\\"count\\\":25}";\n'
            'reader.init(document,len(document)-1);reader.next();reader.next();\n'
            'outnum(reader.text_equals("ignore",6));out(32);outnum(reader.text_equals("ignore",7));out(32);\n'
            'outnum(reader.skip_value());out(32);reader.next();outnum(reader.text_equals("count",5));out(32);\n'
            'reader.next();int value[1];reader.read_i64(value);outnum(value[0]);out(32);\n'
            'outnum(reader.skip_value());out(32);outnum(reader.next());out(32);outnum(reader.next());out(32);\n'
            'auto invalid="{\\\"ignore\\\":[1,]}";reader.init(invalid,len(invalid)-1);reader.next();reader.next();\n'
            'outnum(reader.skip_value());out(32);outnum(reader.error_index());\n',
            encoding="utf-8",
        )
        expected = b"1 0 4 1 25 7 2 0 -1 13"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_json_reader_validates_structure_numbers_and_unicode_escapes(self):
        source = self.directory / "json-events.y"
        source.write_text(
            '#include <json.y>\n#include <system.y>\n'
            'JsonReader reader;int document[4097];int text[4097];int length;int event;int i;'
            'length=read_arg(0,document,4097);reader.init(document,length);event=reader.next();'
            'while(event>0){outnum(event);'
            'if(event==JSON_KEY || event==JSON_STRING || event==JSON_NUMBER){'
            'text[0]=77;out(32);outnum(reader.copy_text(text,0));outnum(text[0]);'
            'length=reader.copy_text(text,4097);'
            'out(32);outnum(length);'
            'for(i=0;i<length;i++){out(32);outnum(text[i]);}'
            'if(event==JSON_NUMBER){int value[1];value[0]=77;'
            'out(32);outnum(reader.read_i64(value));out(32);outnum(value[0]);}}'
            'out(10);event=reader.next();}'
            'outnum(event);out(32);outnum(reader.error_index());out(32);outnum(reader.next());out(10);',
            encoding="utf-8",
        )
        generated = self.directory / "json-events.ir"
        result = self.cli(source, "--target", "ir", "-o", generated)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(generated, "--from-ir", "-O0")

        def execute(document):
            return (self.cli(generated, "--from-ir", f"--arg={document}"),
                    subprocess.run([str(self.program), document], cwd=self.directory,
                                   capture_output=True, timeout=5))

        document = (r'{"雪":"见\n\uD83D\uDE42\u0000","array":[true,false,null,{},[],-0,'
                    r'1.20e-3,-9223372036854775808,9223372036854775808,""]}')
        events = [(1, None), (5, "雪"), (6, "见\n🙂\x00"), (5, "array"), (3, None),
                  (8, None), (9, None), (10, None), (1, None), (2, None), (3, None), (4, None),
                  (7, "-0"), (7, "1.20e-3"), (7, "-9223372036854775808"),
                  (7, "9223372036854775808"), (6, ""), (4, None), (2, None)]
        numbers = {"-0": (1, 0), "1.20e-3": (0, 77),
                   "-9223372036854775808": (1, -(1 << 63)), "9223372036854775808": (0, 77)}
        lines = []
        for event, text in events:
            parts = [event]
            if text is not None:
                parts += [-277, len(text), *map(ord, text)]
                if event == 7:
                    parts += numbers[text]
            lines.append(" ".join(map(str, parts)))
        expected = ("\n".join(lines) + "\n0 -1 0\n").encode()
        for execution in execute(document):
            self.assert_run(execution, expected)

        cases = ("", "[1,]", '{"x":1,}', '{"x"1}', '[1 2]', "01", "1e+", "truefalse",
                 r'"\ud800"', r'"\uD800\uD800"', r'"\x00"', '"\x01"', "null true",
                 "[" * 65 + "]" * 65, "NaN", "-.1")
        for invalid in cases:
            with self.subTest(document=invalid):
                for execution in execute(invalid):
                    self.assertEqual((execution.returncode, execution.stderr), (0, b""), execution.stderr)
                    status, position, sticky = map(int, execution.stdout.splitlines()[-1].split())
                    self.assertEqual((status, sticky), (-1, -1))
                    self.assertTrue(0 <= position <= len(invalid), (invalid, position))

    def test_owned_text_index_survives_growth_cleanup_and_parallel_workers(self):
        source = self.directory / "owned text across workers.y"
        source.write_text(r"""
            #include <thread.y>

            result::Result<int> count_texts(int number) {
                using auto words=collections::TextList();
                text sample[4]=["梨","甲🍐","甲\0乙","𐍈梨🍐山"];
                for(int index=0;index<number;index++) { words.append(sample[index%4])?; }
                using auto saved=words.get(2)?;
                int total=0;
                for(int index=0;index<number;index++) {
                    using auto item=words.get((index*7919)%number)?;
                    total+=len(item.view());
                }
                words.clear();
                if(saved.view()!="甲\0乙") { return result::err<int>(-9); }
                words.append("桃")?;
                using auto restarted=words.get(0)?;
                return result::ok(total+len(restarted.view()));
            }

            int worker(int number) {
                auto outcome=count_texts(number);
                if(outcome.is_ok()) { return outcome.value(); }
                return -1;
            }

            int main() {
                Thread first;first.init();
                Thread second;second.init();
                if(first.start(&worker,512)!=0 || second.start(&worker,1024)!=0) { return 1; }
                int local=worker(2048);
                int a[1];int b[1];
                if(first.join(a)!=0 || second.join(b)!=0) { return 2; }
                println(a[0]);println(b[0]);println(local);
                return 0;
            }
            """, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"1281\n2561\n5121\n")

    def test_dynamic_text_builders_preserve_owned_snapshots_on_native_targets(self):
        from tests.test_text_boundaries import DYNAMIC_BUILDER_CONTRACT, DYNAMIC_BUILDER_OUTPUT

        source = self.directory / "dynamic-text-builder.y"
        source.write_text(DYNAMIC_BUILDER_CONTRACT, encoding="utf-8")
        intermediate = self.directory / "dynamic-text-builder.ir"
        result = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.compile(intermediate, "--from-ir")
        expected = DYNAMIC_BUILDER_OUTPUT.encode("utf-8")
        self.assert_run(self.cli(intermediate, "--from-ir"), expected)
        self.assert_run(self.run_native(), expected)

    def test_unicode_case_conversions_match_python_from_saved_ir(self):
        from tests.test_unicode_case import UNICODE_FILTER, inputs_and_expected

        source = self.directory / "unicode-case.y"
        source.write_text(UNICODE_FILTER, encoding="utf-8")
        intermediate = self.directory / "unicode-case.ir"
        generated = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(generated.returncode, 0, generated.stderr.decode("utf-8", errors="replace"))
        self.compile(intermediate, "--from-ir")
        inputs, expected = (value.encode("utf-8") for value in inputs_and_expected())
        self.assert_run(self.cli(intermediate, "--from-ir", stdin=inputs), expected)
        self.assert_run(self.run_native(stdin=inputs), expected)

    def test_unicode_normalization_matches_all_four_python_forms_from_saved_ir(self):
        from tests.test_unicode_normalization import NORMALIZATION_FILTER, inputs_and_expected

        source = self.directory / "unicode-normalization.y"
        source.write_text(NORMALIZATION_FILTER, encoding="utf-8")
        intermediate = self.directory / "unicode-normalization.ir"
        generated = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.compile(intermediate, "--from-ir")
        inputs, expected = (value.encode("utf-8") for value in inputs_and_expected())
        self.assert_run(self.run_native(stdin=inputs), expected)

    def test_text_builder_bounds_and_overlap_match_vm(self):
        from tests.test_text_boundaries import TEXT_BUILDER_CONTRACT, TEXT_BUILDER_OUTPUT

        source = self.directory / "text-builder-bounds.y"
        source.write_text(TEXT_BUILDER_CONTRACT, encoding="utf-8")
        expected = TEXT_BUILDER_OUTPUT.encode("utf-8")
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_string_builder_keeps_text_on_short_append_and_formats_i64_min(self):
        source = self.directory / "builder.y"
        source.write_text(
            '#include <text_builder.y>\n'
            'StringBuilder text;text.init();int label[16]="雪🙂";int output[1024];'
            'outnum(text.append(label,2));outnum(text.append_char(0));'
            'outnum(text.append_int(-9223372036854775808));out(32);'
            'int size;size=text.copy_to(output,1024);outnum(size);out(32);'
            'int i;for(i=0;i<size;i++){out(output[i]);}outnum(output[size]);out(32);'
            'outnum(text.truncate(3));outnum(text.append_char(55296));outnum(text.length());out(32);'
            'outnum(text.append_char(1114111));'
            'output[0]=77;outnum(text.copy_to(output,4));outnum(output[0]);out(32);'
            'text.init();for(i=0;i<1023;i++){text.append_char(65);}'
            'outnum(text.append_char(66));outnum(text.length());',
            encoding="utf-8",
        )
        expected = "2120 23 雪🙂\x00-92233720368547758080 0-13 1-277 -21023".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_binary_buffer_utf8_and_udp_framing_match_native_output(self):
        source = ROOT / "examples" / "udp_unicode.y"
        expected = "网络🙂\n".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source = self.directory / "codec-cursor.y"
        source.write_text(
            '#include <binary.y>\n'
            'BinaryBuffer frame;frame.init();'
            'int message[8]="雪🙂";int invalid[2];invalid[0]=55296;'
            'int output[8];output[0]=77;'
            'outnum(frame.write_utf8(invalid,1));outnum(frame.size());out(32);'
            'outnum(frame.write_int(3,1,BYTE_ORDER_BIG));'
            'outnum(frame.write_utf8(message,2));'
            'outnum(frame.write_int(255,1,BYTE_ORDER_BIG));out(32);'
            'int value[1];outnum(frame.read_int(1,BYTE_ORDER_BIG,value));outnum(value[0]);out(32);'
            'outnum(frame.read_utf8(8,output,8));outnum(output[0]);outnum(frame.remaining());out(32);'
            'outnum(frame.read_utf8(7,output,1));outnum(output[0]);outnum(frame.remaining());out(32);'
            'outnum(frame.read_utf8(7,output,8));out(output[0]);out(output[1]);'
            'outnum(frame.remaining());out(32);'
            'outnum(frame.read_int(1,BYTE_ORDER_BIG,value));outnum(value[0]);',
            encoding="utf-8",
        )
        expected = "-10 171 13 -1778 -2778 2雪🙂1 1255".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_utf8_codec_checks_boundaries_and_supports_in_place_conversion(self):
        scalars = [0, 127, 128, 2047, 2048, 55295, 57344, 65535, 65536, 128578, 1114111]
        encoded = "".join(map(chr, scalars)).encode()
        malformed = (b"\x80", b"\xc0\x80", b"\xe0\x80\x80", b"\xed\xa0\x80",
                     b"\xf4\x90\x80\x80", b"\xf5\x80\x80\x80", b"\xc2", b"\xe3\x41\x80",
                     (256,))
        assignments = "".join(f"data[{index}]={point};" for index, point in enumerate(scalars))
        rejects = "".join(
            "".join(f"bad[{index}]={byte};" for index, byte in enumerate(sequence))
            + f"outnum(utf8_decode(bad,{len(sequence)},sentinel,8));outnum(sentinel[0]);out(32);"
            for sequence in malformed
        )
        source = self.directory / "utf8.y"
        source.write_text(
            '#include <utf8.y>\n'
            'int data[128];int bad[8];int sentinel[8];sentinel[0]=77;int length;int i;'
            + assignments
            + f'outnum(utf8_encoded_size(data,{len(scalars)}));out(32);'
              f'outnum(utf8_encode(data,{len(scalars)},sentinel,1));outnum(sentinel[0]);out(32);'
              f'outnum(utf8_encode(data,{len(scalars)},&data[1],127));out(32);'
              f'length=utf8_encode(data,{len(scalars)},data,128);outnum(length);out(32);'
              'for(i=0;i<length;i++){outnum(data[i]);out(32);}'
            'outnum(utf8_decode(data,length,sentinel,2));outnum(sentinel[0]);out(32);'
              'outnum(utf8_decode(data,length,&data[1],127));out(32);'
              'length=utf8_decode(data,length,data,128);outnum(length);out(32);'
              'for(i=0;i<length;i++){outnum(data[i]);out(32);}'
            + rejects
            + 'data[0]=55296;outnum(utf8_encode(data,1,sentinel,8));outnum(sentinel[0]);',
            encoding="utf-8",
        )
        expected = (f"{len(encoded)} -277 -1 {len(encoded)} "
                    + "".join(f"{byte} " for byte in encoded)
                    + f"-277 -1 {len(scalars)} " + "".join(f"{value} " for value in scalars)
                    + "-177 " * len(malformed) + "-177").encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_crc32_file_example_matches_incremental_binary_reference(self):
        source = ROOT / "examples" / "file_crc32.y"
        self.compile(source, "-O0")
        folder = self.directory / "校验 目录"
        folder.mkdir()
        cases = {"空.bin": b"", "已知.bin": b"123456789", "内容🙂.bin": bytes(range(256)) * 19}
        for name, data in cases.items():
            path = folder / name
            path.write_bytes(data)
            expected = f"{crc32(data)}\n".encode()
            with self.subTest(path=name):
                self.assert_run(self.cli(source, f"--arg={path}"), expected)
                execution = subprocess.run([str(self.program), path], cwd=self.directory,
                                           capture_output=True, timeout=5)
                self.assert_run(execution, expected)

        source = self.directory / "crc_reset.y"
        source.write_text(
            '#include <checksum.y>\n'
            'Crc32 checksum;checksum.init();int data[4]="AB";'
            'outnum(checksum.update(data,2));out(32);outnum(checksum.digest());out(32);'
            'data[1]=256;outnum(checksum.update(data,2));out(32);'
            'outnum(checksum.digest());out(32);checksum.reset();outnum(checksum.digest());',
            encoding="utf-8",
        )
        digest = crc32(b"AB")
        expected = f"2 {digest} -1 {digest} 0".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_checked_byte_copy_is_overlap_safe_and_preserves_target_on_error(self):
        source = self.directory / "checked byte move.y"
        source.write_text(
            '#include <memory.y>\n'
            'int bytes[5];bytes[0]=0;bytes[1]=255;bytes[2]=23;bytes[3]=46;bytes[4]=99;'
            'outnum(array_copy_bytes(&bytes[1],bytes,4));out(32);'
            'outnum(bytes[1]);out(32);outnum(bytes[2]);out(32);outnum(bytes[3]);out(32);outnum(bytes[4]);out(32);'
            'bytes[0]=256;outnum(array_copy_bytes(&bytes[1],bytes,4));out(32);'
            'outnum(bytes[1]);out(32);outnum(bytes[2]);out(32);'
            'bytes[0]=-1;outnum(array_copy_bytes(&bytes[1],bytes,4));out(32);outnum(bytes[3]);',
            encoding="utf-8",
        )
        expected = b"4 0 255 23 46 -1 0 255 -1 23"
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_binary_buffer_round_trips_endian_widths_and_preserves_failed_operations(self):
        cases = [(0, 1, 0), (255, 1, 1), (0x8765, 2, 0), (0xBADC, 2, 1),
                 (0xABCDEF, 3, 0), (0xFEDCBA98, 4, 1), ((1 << 56) - 1, 7, 0),
                 (-(1 << 63), 8, 1), ((1 << 63) - 1, 8, 0), (-1, 8, 1),
                 (-0x112233445566778, 8, 0)]
        encoded = b"".join(value.to_bytes(width, "little" if order else "big", signed=width == 8)
                           for value, width, order in cases)
        source = self.directory / "binary.y"
        writes = "".join(f"outnum(buf.write_int({value},{width},{order}));" for value, width, order in cases)
        reads = "".join(f"outnum(buf.read_int({width},{order},result));out(32);"
                        "outnum(result[0]);out(32);" for _, width, order in cases)
        source.write_text(
            '#include <binary.y>\n'
            'BinaryBuffer buf;buf.init();int data[1024];int result[1];int i;int count;'
            + writes + 'out(32);'
            'outnum(buf.write_int(-1,1,BYTE_ORDER_BIG));out(32);'
            'outnum(buf.write_int(65536,2,BYTE_ORDER_LITTLE));out(32);'
            'outnum(buf.write_int(7,2,3));out(32);'
            'data[0]=77;outnum(buf.copy_to(data,1));outnum(data[0]);out(32);'
            'count=buf.copy_to(data,1024);outnum(count);out(32);'
            'for(i=0;i<count;i++){outnum(data[i]);out(32);}'
            'buf.init();outnum(buf.assign(data,count));out(32);'
            + reads +
            'result[0]=77;outnum(buf.read_int(1,0,result));outnum(result[0]);out(32);'
            'outnum(buf.seek(-1));outnum(buf.remaining());out(32);'
            'data[0]=256;outnum(buf.assign(data,count));outnum(buf.size());out(32);'
            'buf.init();for(i=0;i<1024;i++){buf.write_int(0,1,0);}'
            'outnum(buf.write_int(3,1,0));outnum(buf.size());',
            encoding="utf-8",
        )
        expected = ("1" * len(cases) + " -1 -1 -1 -277 " + str(len(encoded)) + " "
                    + "".join(f"{byte} " for byte in encoded) + f"{len(encoded)} "
                    + "".join(f"1 {value} " for value, _, _ in cases)
                    + f"077 -10 -1{len(encoded)} 01024").encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_integer_map_preserves_wrapped_probe_chains_across_removals(self):
        source = self.directory / "integer-map.y"
        source.write_text(
            '#include <map.y>\n#include <stdio.y>\n'
            'IntMap table;table.init();int input[1];int operation;int key;int value;'
            'int result[1];int status;'
            'while(try_read_int(input)==1){'
            'operation=input[0];try_read_int(input);key=input[0];'
            'try_read_int(input);value=input[0];result[0]=77;'
            'if(operation==0){status=table.put(key,value);}'
            'if(operation==1){status=table.get(key,result);}'
            'if(operation==2){status=table.remove(key);}'
            'if(operation==3){status=table.contains(key);}'
            'if(operation==4){table.init();status=0;}'
            'outnum(status);out(32);outnum(result[0]);out(32);outnum(table.size());out(10);}',
            encoding="utf-8",
        )
        operations = [(0, 255 + i * 257, i) for i in range(256)]
        operations.extend(((0, 1, 999), (0, 255, 112), (2, 255 + 97 * 257, 0)))
        operations.extend((1, 255 + i * 257, 0) for i in range(256))
        operations.extend(((0, -(1 << 63), 8), (2, 255, 0), (0, (1 << 63) - 1, 9),
                           (1, -(1 << 63), 0), (1, (1 << 63) - 1, 0), (4, 0, 0)))
        random = Random(721)
        available_keys = [255 + i * 257 for i in range(90)] + list(range(-80, 81))
        operations.extend((random.randrange(4), random.choice(available_keys), i) for i in range(1200))
        stored = {}
        expected = []
        for command, key, value in operations:
            result = 77
            if command == 0:
                status = 0 if key in stored else 1 if len(stored) < 256 else -1
                if status >= 0:
                    stored[key] = value
            elif command == 1:
                status = int(key in stored)
                result = stored.get(key, result)
            elif command == 2:
                status = int(key in stored)
                stored.pop(key, None)
            elif command == 3:
                status = int(key in stored)
            else:
                stored.clear()
                status = 0
            expected.append(f"{status} {result} {len(stored)}\n")
        data = "".join(f"{command} {key} {value}\n" for command, key, value in operations).encode()
        expected_output = "".join(expected).encode()
        self.assert_run(self.cli(source, stdin=data), expected_output)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(stdin=data), expected_output)

    def test_vector_indexed_updates_preserve_order_and_capacity(self):
        source = self.directory / "vector-edit.y"
        source.write_text(
            '#include <algorithm.y>\n'
            'int sentinel;sentinel=33;IntVector v;v.init();int item[1];item[0]=77;'
            'outnum(v.remove_at(0,item));outnum(item[0]);out(32);'
            'outnum(v.insert(0,5));v.insert(0,3);v.insert(2,7);'
            'outnum(v.set(1,-4));out(32);'
            'v.at(0,item);outnum(item[0]);out(32);v.at(1,item);outnum(item[0]);out(32);'
            'outnum(v.remove_at(1,item));out(32);outnum(item[0]);out(32);'
            'v.at(1,item);outnum(item[0]);out(32);'
            'outnum(v.insert(3,9));outnum(v.set(-1,9));'
            'outnum(v.remove_at(2,item));outnum(item[0]);out(32);'
            'int i;for(i=2;i<256;i++){v.push(i);}'
            'outnum(v.insert(2,9));out(32);outnum(v.length());out(32);'
            'v.remove_at(255,item);outnum(item[0]);out(32);outnum(v.length());out(sentinel);',
            encoding="utf-8",
        )
        expected = b"077 11 3 -4 1 -4 7 0007 0 256 255 255!"
        self.assert_run(self.cli(source, "-o", self.directory / "vector-edit.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_bitwise_not_reads_literals_and_variables_instead_of_stale_eax(self):
        source = self.directory / "bitwise-not.y"
        source.write_text(
            'int value;value=5;int index;index=1;int numbers[2];numbers[index]=3;'
            'outnum(7);out(32);outnum(!0);out(32);outnum(!value);out(32);'
            'outnum(!(value+2));out(32);outnum(!numbers[index]);out(32);'
            'outnum(!(-9223372036854775808));\n',
            encoding="utf-8",
        )
        expected = b"7 -1 -6 -8 -4 9223372036854775807"
        exported = self.directory / "bitwise-not.ir"
        self.assert_run(self.cli(source, "-o", exported), expected)
        self.compile(exported, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_unary_minus_precedence_and_checked_negation(self):
        source = self.directory / "unary-minus.y"
        source.write_text(
            "int n;n=3;outnum(-n*2+10);out(32);outnum(-(n+2)*2);out(32);"
            "outnum(2*-n);out(32);outnum(-(-n));out(32);"
            "outnum(-9223372036854775808);",
            encoding="utf-8",
        )
        expected = b"4 -10 -6 3 -9223372036854775808"
        self.assert_run(self.cli(source, "-o", self.directory / "unary-minus.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        source.write_text("int n;n=-9223372036854775808;outnum(-n);", encoding="utf-8")
        vm = self.cli(source, "-o", self.directory / "unary-minus.ir")
        self.compile(source, "--native-debug")
        native = self.run_native()
        self.assertEqual((vm.returncode, vm.stdout), (1, b""))
        self.assertEqual((native.returncode, native.stdout), (1, b""))
        message, _, _ = vm.stderr.partition(b" (")
        self.assertEqual(message, native.stderr.splitlines()[0])
        self.assertIn(b"integer overflow", message)
        for result in (vm, native):
            self.assertIn(b"unary-minus.y:1", result.stderr)

    def test_source_and_ir_resolve_global_index_cells_across_frames(self):
        source = self.directory / "global-index.y"
        source.write_text(
            "int index;index=1;int a[3];a[0]=65;a[1]=66;a[2]=67;"
            "int global_lookup(){int local;local=2;return a[index];}"
            "int pointer_lookup(int data[3]){return data[index];}"
            "class Box{int values[3];int get(){return values[index];}"
            "void put(int value){values[1]=value;}};Box box;box.put(68);"
            "out(global_lookup());out(pointer_lookup(a));out(box.get());",
            encoding="utf-8",
        )
        expected = b"BBD"
        ir = self.directory / "global-index.ir"
        self.assert_run(self.cli(source, "-o", ir), expected)
        self.assertIn(b":%0", ir.read_bytes())
        self.assert_run(self.cli(ir, "--from-ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_nested_array_fields_accept_simple_indices_and_pointers(self):
        source = self.directory / "qualified-array.y"
        source.write_text(
            "int global_index;global_index=2;int sentinel;sentinel=88;"
            "class Inner{int pad;int values[4];};"
            "class Outer{int current;Inner inner;"
            "void put(int index,int value){this.inner.values[index]=value;}"
            "int get(){return this.inner.values[global_index];}"
            "int current_value(){return this.inner.values[current];}};"
            "Outer first;Outer second;first.current=1;second.current=2;"
            "first.put(1,65);first.inner.values[2]=66;"
            "second.inner.values[global_index]=67;second.put(1,68);"
            "out(first.current_value());out(first.get());out(second.get());"
            "int p;p=&second.inner.values[1];out(*p);*p=69;out(second.inner.values[1]);"
            "out(first.inner.values[1+1]);out(sentinel);",
            encoding="utf-8",
        )
        expected = b"ABCDEBX"
        self.assert_run(self.cli(source, "-o", self.directory / "qualified-array.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_file_search_walks_nested_directories_and_matches_unicode(self):
        directory = self.directory / "tree"
        nested = directory / "nested"
        nested.mkdir(parents=True)
        matching = [directory / "雪.txt", nested / "新雪🙂.log", nested / "深层" / "雪.dat",
                    nested / "深层" / ("雪🙂" + "x" * 118 + ".log")]
        matching[-1].parent.mkdir()
        for entry in (*matching, directory / "unrelated.txt", nested / "plain.txt"):
            entry.touch()
        if self.target in LINUX_TARGETS:
            (nested / "雪链接").symlink_to(directory, target_is_directory=True)
        expected = sorted(str(path.relative_to(self.directory)) for path in matching)
        source = ROOT / "examples" / "find_files.y"
        interpreted = self.cli(source, "--arg=tree", "--arg=雪")
        self.compile(source)
        executed = subprocess.run([str(self.program), "tree", "雪"], cwd=self.directory,
                                  capture_output=True, timeout=5)
        for result in (interpreted, executed):
            self.assertEqual((result.returncode, result.stderr), (0, b""), result.stderr.decode())
            self.assertEqual(sorted(result.stdout.decode().splitlines()), expected)

        self.assert_run(self.cli(source, "--arg=missing", "--arg=雪"), b"", status=1)
        missing = subprocess.run([str(self.program), "missing", "雪"], cwd=self.directory,
                                 capture_output=True, timeout=5)
        self.assert_run(missing, b"", status=1)

    def test_file_search_retains_short_results_and_cancels_blocked_workers(self):
        directory = self.directory / "tree"
        directory.mkdir()
        for index in range(12):
            (directory / (f"{index:02d}" + "-" + "x" * 80)).touch()
        source = self.directory / "cancel.y"
        source.write_text(
            '#include <file_search.y>\n'
            'FileSearch search;search.init();int root[1024]="tree";int pattern[256];'
            'int run(int unused){return search.scan(root,4,pattern,0);}'
            'Thread worker;worker.init();outnum(search.open());outnum(worker.start(&run,0));out(32);'
            'int short[2];short[0]=91;short[1]=92;int status;'
            'status=search.try_next(short,2);'
            'while(status==FILE_SEARCH_WAIT){sleep_millis(1);status=search.try_next(short,2);}'
            'outnum(status);out(32);outnum(short[0]);outnum(short[1]);out(32);'
            'int result[1024];status=search.try_next(result,1024);'
            'outnum(status);out(32);outnum(result[status]);out(32);'
            'outnum(search.cancel());int done[1];outnum(worker.join(done));'
            'outnum(done[0]);outnum(search.close());',
            encoding="utf-8",
        )
        expected = b"00 -3 9192 88 0 0010"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_path_append_preserves_roots_and_rejects_bad_components(self):
        source = self.directory / "path.y"
        source.write_text(
            '#include <path.y>\n'
            'int root[12]="/";int item[8]="雪🙂";int size;int i;'
            'size=path_append_component(root,1,12,item,2);'
            'outnum(size);out(32);for(i=0;i<size;i++){out(root[i]);}outnum(root[size]);out(32);'
            'int relative[12]="C:";size=path_append_component(relative,2,12,item,2);'
            'outnum(size);out(32);for(i=0;i<size;i++){out(relative[i]);}out(32);'
            'int keep[9]="base";int dot[2]="..";int slash[3]="a/b";int bad[1];bad[0]=55296;'
            'outnum(path_append_component(keep,4,8,dot,2));out(32);'
            'outnum(path_append_component(keep,4,9,slash,3));out(32);'
            'outnum(path_append_component(keep,4,8,bad,1));out(32);'
            'outnum(path_append_component(keep,4,7,item,2));out(32);'
            'for(i=0;i<4;i++){out(keep[i]);}outnum(keep[4]);out(32);'
            'int direct[8]="x";int backslash[3];backslash[0]=97;backslash[1]=92;backslash[2]=98;'
            'outnum(path_append_component(direct,1,8,backslash,3));out(32);'
            'int empty[8];outnum(path_append_component(empty,0,8,item,2));out(32);'
            'out(empty[0]);out(empty[1]);',
            encoding="utf-8",
        )
        drive = "4 C:雪🙂" if self.target == WINDOWS else "5 C:/雪🙂"
        backslash = "-1" if self.target == WINDOWS else "5"
        expected = f"3 /雪🙂0 {drive} -1 -1 -1 -2 base0 {backslash} 2 雪🙂".encode()
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_file_line_lists_match_vm_and_python(self):
        from tests.test_library_reliability import assert_file_lines_outputs, file_lines_contract

        program, expected, outputs, names = file_lines_contract(self.directory)
        source = self.directory / "file-lines.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            for path in outputs:
                path.write_bytes(b"before")
            self.assert_run(run(), expected.encode())
            assert_file_lines_outputs(self, outputs, names)

    def test_same_open_reader_sees_appended_data_after_eof(self):
        from tests.test_library_reliability import file_after_eof_contract

        program, expected, destination = file_after_eof_contract(self.directory)
        source = self.directory / "file-after-eof.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        for run in (lambda: self.cli(source), self.run_native):
            self.assert_run(run(), expected.encode())
            self.assertEqual(destination.read_bytes(), "first\n后🍐\r\nA\0Btail".encode())

    def test_path_object_metadata_and_names_match_vm(self):
        from tests.test_library_reliability import path_method_contract

        program, expected = path_method_contract(self.directory)
        source = self.directory / "path-methods.y"
        source.write_text(program, encoding="utf-8")
        self.assert_run(self.cli(source), expected.encode("utf-8"))
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode("utf-8"))
        self.assertEqual((self.directory / "原稿.旧版.json").read_bytes(), "中\0🍐".encode())
        self.assertFalse((self.directory / "新🍐.txt").exists())

    def test_working_directory_preserves_unicode_and_small_buffer(self):
        self.directory = self.directory / "子目录 🙂"
        self.directory.mkdir()
        source = self.directory / "cwd.y"
        source.write_text(
            '#include <system.y>\n#include <stdio.y>\n'
            'int text[1024];text[0]=65;outnum(working_directory(text,1));out(text[0]);out(10);'
            'int n;n=working_directory(text,1024);outnum(n);out(10);'
            'print_str(text,1024);out(10);',
            encoding="utf-8",
        )
        self.compile(source)
        for execution in (self.cli(source, "-o", self.directory / "cwd.ir"), self.run_native()):
            self.assertEqual((execution.returncode, execution.stderr), (0, b""))
            small, length, path = execution.stdout.decode("utf-8").splitlines()
            self.assertEqual((small, int(length)), ("-2A", len(path)))
            self.assertEqual(os.path.normcase(path), os.path.normcase(str(self.directory)))
            self.assertEqual(Path(path).name, self.directory.name)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process-group signaling")
    def test_cli_timeout_stops_the_test_driver_and_its_child(self):
        import fcntl

        child = (
            'from pathlib import Path\n'
            'import fcntl, time\n'
            'with open("child-running", "w") as lock:\n'
            '    fcntl.flock(lock, fcntl.LOCK_EX)\n'
            '    Path("child-ready").touch()\n'
            '    time.sleep(20)\n'
        )
        (self.directory / "main.py").write_text(
            'import fcntl, subprocess, sys, time\n'
            'with open("driver-running", "w") as lock:\n'
            '    fcntl.flock(lock, fcntl.LOCK_EX)\n'
            f'    subprocess.Popen([sys.executable, "-c", {child!r}])\n'
            '    time.sleep(20)\n',
            encoding="ascii",
        )
        self.command_timeout = 4
        with patch.object(sys.modules[__name__], "ROOT", self.directory), self.assertRaises(subprocess.TimeoutExpired):
            self.cli()
        self.assertTrue((self.directory / "child-ready").exists(), "the fixture child never started")

        for name in ("driver-running", "child-running"):
            with self.subTest(process=name), (self.directory / name).open("r+b") as lock:
                deadline = time.monotonic() + 2
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            self.fail(f"{name} still holds its lock after the CLI timeout")
                        time.sleep(0.02)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process-group signaling")
    def test_compiler_timeout_stops_the_toolchains_child_processes(self):
        ready = self.directory / "child-spawned"
        late_write = self.directory / "late-write"
        wrapper = self.directory / "compiler.py"
        wrapper.write_text(
            "from pathlib import Path\n"
            "import subprocess, sys, time\n"
            "child = 'from pathlib import Path; import sys, time; time.sleep(1.0); Path(sys.argv[1]).touch()'\n"
            "subprocess.Popen([sys.executable, '-c', child, sys.argv[2]])\n"
            "Path(sys.argv[1]).touch()\n"
            "time.sleep(20)\n",
            encoding="ascii",
        )
        command = [sys.executable, wrapper, ready, late_write]
        with self.assertRaisesRegex(NativeError, "C toolchain timed out"):
            run_compiler(command, timeout=0.5)
        self.assertTrue(ready.exists(), "the test compiler never started its child")
        time.sleep(0.9)
        self.assertFalse(late_write.exists(), "a compiler child survived the timeout")

    @unittest.skipUnless(os.name == "posix", "requires POSIX process-group signaling")
    def test_interrupted_toolchain_cleans_up_its_private_process_group(self):
        with (patch("src.native.subprocess.Popen") as execute,
              patch("src.native._communicate_toolchain", side_effect=KeyboardInterrupt),
              patch("src.native.os.killpg") as terminate):
            child = execute.return_value.__enter__.return_value
            child.pid = 67890
            child.returncode = None
            with self.assertRaises(KeyboardInterrupt):
                run_compiler(["cc"], timeout=15)
        self.assertTrue(execute.call_args.kwargs["start_new_session"])
        terminate.assert_called_once_with(child.pid, signal.SIGKILL)

    def test_toolchain_diagnostics_keep_utf8_and_legacy_native_encodings(self):
        emit = "import sys; getattr(sys, sys.argv[1]).buffer.write(bytes.fromhex(sys.argv[2])); sys.exit(2)"
        samples = (("stderr", "编译失败：源文件.y", "utf-8"),
                   ("stdout", "Café non disponible", "cp1252"))
        with patch("src.native.locale.getpreferredencoding", return_value="cp1252"):
            for stream, message, encoding in samples:
                with self.subTest(encoding=encoding):
                    command = [sys.executable, "-c", emit, stream, message.encode(encoding).hex()]
                    with self.assertRaises(NativeError) as failure:
                        run_compiler(command)
                    self.assertEqual(str(failure.exception), f"C toolchain failed (2)\n{message}")

    def test_compiler_timeout_reports_error_and_preserves_output(self):
        self.program.write_bytes(b"previous binary")
        failure = subprocess.TimeoutExpired("cc", 0.25)
        with patch("src.native._run_toolchain", side_effect=failure) as compiler:
            with self.assertRaisesRegex(NativeError, r"C toolchain timed out after 0\.25 seconds"):
                build("OUT 65\n", self.target, self.program, sys.executable, compiler_timeout=0.25)
        self.assertEqual(compiler.call_args.kwargs["timeout"], 0.25)
        self.assertEqual(self.program.read_bytes(), b"previous binary")
        self.assertFalse(list(self.directory.glob(".y-build-*")))

    def test_decimal_parser_checks_signed_range_and_leaves_output_on_failure(self):
        source = self.directory / "parse-integer.y"
        source.write_text(
            '#include <string.y>\n'
            'int n[1];int good[24]="+9223372036854775807";'
            'int minimum[24]="-9223372036854775808";'
            'int too_big[24]="9223372036854775808";'
            'int too_small[24]="-9223372036854775809";'
            'int zero[8]="-000";int text[8]="12x";int only_sign[2]="+";'
            'outnum(parse_int(good,20,n));out(32);outnum(n[0]);out(10);'
            'outnum(parse_int(minimum,20,n));out(32);outnum(n[0]);out(10);'
            'outnum(parse_int(too_big,19,n));outnum(parse_int(too_small,20,n));'
            'outnum(parse_int(text,3,n));outnum(parse_int(only_sign,1,n));'
            'outnum(parse_int(text,0,n));out(32);outnum(n[0]);out(10);'
            'outnum(parse_int(zero,4,n));out(32);outnum(n[0]);',
            encoding="utf-8",
        )
        expected = b"1 9223372036854775807\n1 -9223372036854775808\n00000 -9223372036854775808\n1 0"
        self.assert_run(self.cli(source, "-o", self.directory / "parse-integer.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_auto_infers_scalar_array_and_object_types_for_vm_and_native(self):
        source = self.directory / "type-inference.y"
        source.write_text(
            'class Item { auto initial=5; int values[2]; auto sum(){return this.initial+this.values[1];} };\n'
            'int global=10;\n'
            'int shadow(){auto global=global;return global;}\n'
            'auto factorial(int value){if(value<=1){return 1;}return value*factorial(value-1);}\n'
            'Item items[2];items[1].values[1]=16;int offset=0;'
            'auto copy=items[offset+1];auto values=copy.values;auto text="测试";'
            'auto result=copy.sum();auto status=(result>0)?1:2;'
            'auto address=&items[1].values[1];auto cell=*address;'
            'auto forward=later(5);items[1].values[1]=0;'
            'outnum(result);out(32);outnum(values[1]);out(32);'
            'outnum(cell);out(32);outnum(forward);out(32);outnum(status);out(32);'
            'outnum(shadow());out(32);out(text[1]);outnum(text[2]);out(32);'
            'auto recursive=factorial(4);outnum(recursive);'
            'double later(int value){return value+4;}',
            encoding="utf-8",
        )
        expected = "21 16 16 9 1 10 试0 24".encode("utf-8")
        self.assert_run(self.cli(source, "-o", self.directory / "inference.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_auto_reports_missing_initializers_incompatible_values_and_void_results(self):
        source = self.directory / "invalid-auto.y"
        for code, message in (
            ("auto value;", b"auto requires an initializer"),
            ("auto use(auto value=missing){return value;}int caller(){int missing=4;return use();}outnum(caller());",
             b"cannot infer type arguments"),
            ('auto values[3]="x";', b"initializer dimensions"),
            ("auto missing=noop();void noop(){}", b"void function 'noop' does not produce a value"),
            ("auto noop(){} auto missing=noop();", b"void function 'noop' does not produce a value"),
            ("auto missing=noop();auto noop(){return;}", b"void function 'noop' does not produce a value"),
            ("void noop(){} auto invalid=(noop()==0)?1:2;", b"void function 'noop' does not produce a value"),
            ("int use(int n){return n;} auto invalid=use(noop());auto noop(){}",
             b"void function 'noop' does not produce a value"),
            ("auto mixed(int x){if(x){return 1;}return;}", b"returns both int and void"),
            ("auto mismatch(int n){double value=2;if(n){return 1;}return value;}",
             b"returns both int and double"),
            ("auto unusable(){return unusable();}", b"cannot infer the return type"),
            ("auto forward(){return later();} auto later(){return forward();}",
             b"cannot infer the return type of 'forward'"),
            ("int a(int n){return n;}real b(real n){return n;}auto choose(int n){if(n){return &a;}return &b;}",
             b"returns both function value &a and function value &b"),
            ("int apply(int n){return n;}auto choose(int n){if(n){return &apply;}}",
             b"must return a function value on every path"),
            ("int apply(int n){return n;}auto choose(){return &apply;}auto fn=choose();outnum(fn());",
             b"function value 'fn' expects 1 arguments, got 0"),
            ("int a(int n){return n;}real b(real n){return n;}class Ops{auto fn=&a;};Ops item;item.fn=&b;",
             b"assigned function does not match the function value's signature"),
            ("double value=1;auto result=(1==1)?1:value;", b"must produce the same scalar type"),
            ("int copy(int values[4]){auto result=values;return result[0];}",
             b"cannot infer the length of a borrowed array"),
            ("auto values=[];", b"cannot infer the type of an empty array"),
            ("auto values=[[1,2],[3]];", b"array literal elements must have the same dimensions"),
            ("auto values=[[1,2],[3,4]];auto row=values[2];", b"array index 2 out of range"),
            ("double extra=2;auto values=[1,extra];", b"array literal elements must have the same type"),
            ("auto target=[1,2]; auto source=[1];target=source;", b"assignment requires dimensions"),
            ("int target[2];target=[1,2,3];", b"assignment requires dimensions"),
            ("int target=0;target=[1];", b"an array literal requires an array destination"),
            ("auto value=len(1);", b"len requires an array"),
            ("auto value=len();", b"len expects one array argument"),
            ("int get(int values[2]){return len(values);}", b"len requires an array with a known length"),
            ("auto matrix=[[1,2],[3,4]];outnum(len(matrix[2]));", b"array index 2 out of range"),
            ("for(auto item in 1){outnum(item);}", b"array loop requires an array with a known length"),
            ("int copy(int cells[3]){for(auto item in cells){outnum(item);}return 0;}",
             b"array loop requires an array with a known length"),
            ("auto values=[1];for(auto entry in values){}outnum(entry);", b"undefined variable 'entry'"),
            ("auto values=[noop()];auto noop(){}for(auto entry in values){}",
             b"void function 'noop' does not produce a value"),
            ("class First {int cell;};class Second {int cell;};First item;Second other;auto target=item;target=other;",
             b"assignment requires the same value type"),
            ("class First {int cell;};First item;auto target=item;target=find();auto find(){return find();}",
             b"cannot infer the return type of 'find'"),
        ):
            with self.subTest(code=code):
                source.write_text(code, encoding="utf-8")
                result = self.cli(source, "--check")
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

    def test_auto_solves_forward_function_and_method_return_types(self):
        source = self.directory / "forward-types.y"
        source.write_text(
            'auto initial=choose(4);'
            'auto choose(int x){return convert(x);}'
            'auto convert(int x){double value=x*2;return value;}'
            'double fallback=9;auto selected=(initial>0)?initial:fallback;'
            'class Deferred {'
            'auto first(){auto result=this.second();return result;}'
            'auto second(){double field=12;return field;}'
            '};'
            'Deferred instance;auto other=instance.first();'
            'auto finalValue=(other<0)?selected:other;'
            'int firstCell(int values[2]){return values[0];}'
            'auto forwardArray(int values[2]){return firstCell(values);}'
            'auto numbers=[7,8];auto fromArray=forwardArray(numbers);'
            'auto nestedCall(){auto value=localFunction();auto localFunction(){return 30;}return value;}'
            'outnum(selected);out(32);outnum(finalValue);out(32);outnum(fromArray);out(32);outnum(nestedCall());',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "forward.ir"), b"8 12 7 30")
        self.compile(source)
        self.assert_run(self.run_native(), b"8 12 7 30")

    def test_auto_infers_forward_foreign_results_with_headers_in_source(self):
        source = self.directory / "auto-foreign.y"
        source.write_text(
            '#include c <stdlib.h>\n'
            'auto magnitude(int x){auto result=absolute(x);return result;}'
            'auto result=magnitude(-7);'
            'extern c i32 absolute(i32 value) as abs;'
            'outnum(result);',
            encoding="utf-8",
        )
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), b"7")

    def test_real_calls_foreign_double_functions_and_composes_with_arithmetic(self):
        (self.directory / "weighted.h").write_text(
            "#include <stddef.h>\n"
            "static double weighted(const char *text, size_t size, double scale) {\n"
            "    return (size ? text[0] - '0' : 0) + scale;\n"
            "}\n", encoding="utf-8",
        )
        source = self.directory / "real-foreign.y"
        source.write_text(
            '#include c <math.h>\n#include cpp <cmath>\n#include c "weighted.h"\n'
            'auto value=power(absolute(-2),3)+1;outnum(value);out(32);\n'
            'int text[2]="4";outnum(measure(&text,1,2));out(32);\n'
            'extern c real absolute(real value) as fabs;\n'
            'extern cpp real power(real base,real exponent) as std::pow;\n'
            'extern c real measure(utf8 text,real scale) as weighted;\n'
            'extern c f64 rawAbsolute(f64 value) as fabs;\n'
            'outnum(rawAbsolute(real_bits(-2.0))==f64bits(2.0));',
            encoding="utf-8",
        )
        expected = b"9 6 1"
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), expected)
        intermediate = self.directory / "real-foreign.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual((exported.returncode, exported.stdout), (0, b""), exported.stderr)
        self.assertIn("FCALL cpp std::pow f64,f64,f64", intermediate.read_text(encoding="utf-8"))
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        source.write_text('extern c f64 rawAbsolute(f64 value) as fabs;rawAbsolute(-2.0);', encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
        self.assertIn(b"use to_int or real_bits", rejected.stderr)

    def test_real32_foreign_bindings_round_at_call_boundaries(self):
        source = self.directory / "real32-foreign.y"
        source.write_text(
            '#include c <math.h>\n#include cpp <cmath>\n'
            'auto result=root(4)+magnitude(-3);outnum(result);\n'
            'extern c real32 root(real32 value) as sqrtf;\n'
            'extern cpp real32 magnitude(real32 value) as std::abs;\n', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"5")
        intermediate = self.directory / "real32-foreign.ir"
        exported = self.cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        text = intermediate.read_text(encoding="utf-8")
        self.assertIn("FCALL c sqrtf f32,f32", text)
        self.assertIn("F64TOF32 $0 $0", text)
        self.assertIn("F32TOF64 EAX EAX", text)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), b"5")

    def test_binary32_bit_conversions_match_at_rounding_and_overflow_boundaries(self):
        source = self.directory / "real32-bits.y"
        source.write_text(
            '#include <real.y>\n'
            'outnum(real_to_f32_bits(1.000000059604644775390625)==f32bits(1.0));'
            'outnum(real_to_f32_bits(1.0000000596046449)==0x3f80_0001);'
            'outnum(real_to_f32_bits(real_from_bits(0x47ef_ffff_e800_0000))==0x7f7f_ffff);'
            'outnum(real_to_f32_bits(real_from_bits(0x47ef_ffff_f000_0000))==0x7f80_0000);'
            'outnum(real_to_f32_bits(-1e-50)==0x8000_0000);'
            'outnum(real_to_f32_bits(0.0/0)==0x7fc0_0000);'
            'outnum(real_bits(real_from_f32_bits(0x8000_0000))==f64bits(-0.0));'
            'outnum(real_bits(real_from_f32_bits(0x7f80_0001))==0x7ff8_0000_0000_0000);',
            encoding="utf-8",
        )
        expected = b"11111111"
        self.assert_run(self.cli(source, "-o", self.directory / "real32-bits.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_binary64_math_matches_vm_and_native_including_signed_zero_and_nan(self):
        source = self.directory / "float64.y"
        source.write_text(
            '#include <system.y>\n#include <float64.y>\n'
            'int zero=f64bits(0.0);int negative=f64_negate(zero);'
            'int infinity=f64_div(f64bits(1.0),zero);int nan=f64_div(zero,zero);'
            'if(args_count()>0){f64_to_int(infinity);}'
            'print_f64(f64_add(f64bits(1.25),f64bits(2.5)));out(32);'
            'print_f64(f64_mul(f64_sub(f64bits(1.5),f64bits(3.0)),f64bits(2.0)));out(32);'
            'outnum(f64_to_int(f64bits(-4.75)));out(32);'
            'outnum(f64_to_int(f64_from_int(-9223372036854775808)));out(32);'
            'outnum(f64_from_int(9007199254740993)==f64bits(9007199254740992.0));out(32);'
            'print_f64(negative);out(32);print_f64(infinity);out(32);'
            'print_f64(f64_div(f64bits(1.0),negative));out(32);print_f64(nan);out(32);'
            'outnum(nan==9221120237041090560);out(32);outnum(f64_equal(nan,nan));out(32);'
            'outnum(f64_equal(negative,zero));out(32);outnum(f64_less(negative,zero));out(32);'
            'outnum(f64_mul(f64bits(-5e-324),f64bits(0.5))==negative);',
            encoding="utf-8",
        )
        expected = b"3.75 -3 -4 -9223372036854775808 1 -0 inf -inf nan 1 0 1 0 1"
        self.assert_run(self.cli(source, "-o", self.directory / "float64.ir"), expected)
        self.compile(source, "--strict-includes")
        self.assert_run(self.run_native(), expected)
        failures = [
            self.cli(source, "--arg", "overflow", "-o", self.directory / "error.ir"),
            subprocess.run([str(self.program), "overflow"], capture_output=True, timeout=5),
        ]
        for result in failures:
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn(b"outside the signed 64-bit integer range", result.stderr)

    def test_real_values_support_literals_operators_conversions_and_forward_calls(self):
        source = self.directory / "real-types.y"
        source.write_text(
            'real value=1;value+=.25;value++;\n'
            'auto total=scale(value)+1;\n'
            'auto other=scale(3);\n'
            'auto scale(real input){return input*2.5_0;}\n'
            'real integerReturn(){return 2;}\n'
            'real negative=-0.0;\n'
            'outnum(total);out(32);outnum(other);out(32);'
            'if(negative){out(88);}if(!negative){out(89);}out(32);'
            'if(total>=6.625 && other!=8.0){out(89);}out(32);'
            'outnum(to_int(-4.75));out(32);outnum(to_real(3)/integerReturn());out(32);'
            'outnum(real_bits(negative)==f64bits(-0.0));out(32);'
            'auto values=[1.25,2.5];for(ref fraction in values){fraction*=2;}'
            'real sum(real items[2]){return items[0]+items[1];}'
            'outnum(sum(values));out(32);'
            'real sample=real_from_bits(f64bits(2.5e-0_1));outnum(sample);',
            encoding="utf-8",
        )
        expected = b"6.625 7.5 Y Y -4 1.5 1 7.5 0.25"
        self.assert_run(self.cli(source, "-o", self.directory / "real.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        for text, message in (
            ("int value=0.5;", b"use to_int or real_bits"),
            ("real value=1e400;", b"real literal overflows"),
            ("real value=1.5;outnum(value%2);", b"requires integer operands"),
            ("out(0.5);", b"out requires an integer character"),
            ("int value=0;int get(int offset){return offset;}outnum(get(1.0));", b"use to_int or real_bits"),
            ("real get(real values[2]){return values[0];}int values[2];outnum(get(values));",
             b"requires an array of real values"),
        ):
            with self.subTest(text=text):
                source.write_text(text, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(message, rejected.stderr)

    def test_real_references_keep_addresses_and_indices_require_integers(self):
        source = self.directory / "real-addresses.y"
        source.write_text(
            'real value=1;real values[2]=[1.25,2.5];'
            'change(&value);change(&values[to_int(value)]);'
            'void change(ref real input){input+=.5;}'
            'outnum(value);out(32);outnum(values[1]);', encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "real-addresses.ir"), b"1.5 3")
        self.compile(source)
        self.assert_run(self.run_native(), b"1.5 3")
        for text, message in (
            ("void f(ref real x){}int x=3;f(&x);", b"address of a value of type real"),
            ("void f(ref real x){}f(1.0);", b"address of a value of type real"),
            ("void f(ref int x){}real x=3;f(&x);", b"address of a value of type int"),
            ("int values[2];real index=0;outnum(values[index]);", b"array indices require integers"),
            ("int values[2];auto index=0.0;outnum(values[index+1]);", b"array indices require integers"),
            ("int values[2];values[0.0]=1;", b"array indices require integers"),
            ("real index=0;outnum(*index);", b"dereference requires an integer address"),
        ):
            with self.subTest(text=text):
                source.write_text(text, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(message, rejected.stderr)

    def test_conditional_expression_promotes_only_the_selected_branch(self):
        source = self.directory / "real-conditional.y"
        source.write_text(
            'int hits=0;auto chosen(int flag){return (flag>0)?later():2;}\n'
            'auto other(int flag){return (flag>0)?3:later();}\n'
            'auto later(){hits++;return .5;}\n'
            'outnum(chosen(0));out(32);outnum(hits);out(32);'
            'outnum(chosen(1));out(32);outnum(hits);out(32);'
            'outnum(other(1));out(32);outnum(hits);out(32);'
            'outnum(other(0));out(32);outnum(hits);', encoding="utf-8",
        )
        expected = b"2 0 0.5 1 3 1 0.5 2"
        self.assert_run(self.cli(source, "-o", self.directory / "real-conditional.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_auto_return_statements_promote_integers_when_a_branch_returns_real(self):
        source = self.directory / "real-return-branches.y"
        source.write_text(
            'auto score(int active){if(active){return later();}return 2;}\n'
            'auto later(){return .25;}\n'
            'auto accumulated(int n){if(n==0){return 0;}return accumulated(n-1)+.5;}\n'
            'class Estimate{auto choose(int enabled){if(enabled){return .75;}return 3;}};\n'
            'Estimate sample;outnum(score(0)+score(1));out(32);'
            'outnum(accumulated(3));out(32);outnum(sample.choose(0)+sample.choose(1));',
            encoding="utf-8",
        )
        expected = b"2.25 1.5 3.75"
        self.assert_run(self.cli(source, "-o", self.directory / "real-return-branches.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        source.write_text('auto broken(int flag){if(flag){return;}return .5;}', encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
        self.assertIn(b"returns both void and real", rejected.stderr)

    def test_real_array_literals_promote_scalars_and_preserve_copy_types(self):
        source = self.directory / "real-array-literal.y"
        source.write_text(
            'int calls=0;auto mixed=[2,later(),4];'
            'auto later(){calls++;return 3.5;}'
            'real whole[2][2]=[[1,2],[3,4]];'
            'auto matrix=[[2,3.5],[6,7]];'
            'whole[1]=[5,whole[0][1]];'
            'auto joined=[whole[1],[8,9]];'
            'outnum(mixed[0]+mixed[1]+mixed[2]);out(32);'
            'outnum(whole[1][0]+whole[1][1]);out(32);'
            'outnum(matrix[0][0]+matrix[0][1]+matrix[1][1]);out(32);'
            'outnum(joined[0][0]+joined[1][1]);out(32);outnum(calls);', encoding="utf-8",
        )
        expected = b"9.5 7 12.5 14 1"
        self.assert_run(self.cli(source, "-o", self.directory / "real-array-literal.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        source.write_text('int ints[2]=[1,2];auto wrong=[ints,[1.5,2.5]];', encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
        self.assertIn(b"array literal copies require the same element type", rejected.stderr)

    def test_real_decimal_parser_is_exact_and_preserves_result_on_failure(self):
        source = self.directory / "real-parse.y"
        source.write_text(
            '#include <real.y>\n'
            'void show(int text[256],int count,ref real value){'
            'outnum(parse_real(text,count,&value));out(32);outnum(real_bits(value));out(10);}'
            'real value=0;'
            'auto fraction="  -3.125e+1 ";show(fraction,len(fraction)-1,&value);'
            'auto zero="-1e-99999";show(zero,len(zero)-1,&value);'
            'auto subnormal="5e-324";show(subnormal,len(subnormal)-1,&value);'
            'auto even="9007199254740993";show(even,len(even)-1,&value);'
            'auto overflow="1e309";show(overflow,len(overflow)-1,&value);'
            'auto suffix="2.5kg";show(suffix,len(suffix)-1,&value);'
            'auto empty=" . ";show(empty,len(empty)-1,&value);'
            'auto hex="0x12";show(hex,len(hex)-1,&value);'
            'auto unicode="２.５";show(unicode,len(unicode)-1,&value);'
            'show(fraction,len(fraction),&value);'
            f'auto long="{" " * 140}+1.5";show(long,len(long)-1,&value);',
            encoding="utf-8",
        )
        def bits(number):
            return int.from_bytes(pack("<d", number), "little", signed=True)

        expected = (
            f"1 {bits(-31.25)}\n1 {bits(-0.0)}\n1 1\n1 {bits(9007199254740992.0)}\n"
            + f"0 {bits(9007199254740992.0)}\n" * 6
            + f"1 {bits(1.5)}\n"
        ).encode()
        self.assert_run(self.cli(source, "-o", self.directory / "real-parse.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_array_range_views_match_python_and_write_through_after_linking(self):
        from tests.test_collection_contracts import array_range_program

        code, expected = array_range_program()
        source = self.directory / "array-range-views.y"
        source.write_text(code, encoding="utf-8")
        ir = self.directory / "array-range-views.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_typed_path_replace_and_unlink_have_the_same_vm_and_native_results(self):
        from tests.test_library_reliability import path_updates_contract

        vm, native = self.directory / "vm", self.directory / "native"
        vm.mkdir()
        native.mkdir()
        vm_code, expected = path_updates_contract(vm)
        native_code, _ = path_updates_contract(native)
        vm_source, native_source = self.directory / "path-vm.y", self.directory / "path-native.y"
        vm_source.write_text(vm_code, encoding="utf-8")
        native_source.write_text(native_code, encoding="utf-8")
        self.assert_run(self.cli(vm_source, "--target", "vm"), expected.encode())
        self.compile(native_source)
        self.assert_run(self.run_native(), expected.encode())
        for folder in (vm, native):
            self.assertEqual([entry.name for entry in folder.iterdir()], ["目录"])

    def test_native_typed_path_byte_methods_handle_binary_values_and_read_limits(self):
        from tests.test_library_reliability import path_bytes_contract

        destination = self.directory / "采样🍐.bin"
        code, expected = path_bytes_contract(destination)
        source = self.directory / "path-bytes.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode())
        self.assertEqual(destination.read_bytes(), b"")

    def test_typed_path_mutations_link_without_other_filesystem_calls(self):
        source = self.directory / "mutation-only.y"
        removed = self.directory / "待删🍐.txt"
        removed.write_bytes(b"discard")
        source.write_text(
            'result::Status main(){ fs::unlink("待删🍐.txt")?; return result::success(); }',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"")
        self.assertFalse(removed.exists())

        old = self.directory / "原位🍐.txt"
        new = self.directory / "新址🧪.txt"
        old.write_bytes(b"moved")
        new.write_bytes(b"previous")
        source.write_text(
            'result::Status main(){ fs::replace("原位🍐.txt","新址🧪.txt")?; return result::success(); }',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"")
        self.assertFalse(old.exists())
        self.assertEqual(new.read_bytes(), b"moved")

    def test_typed_working_directory_links_on_its_own_and_preserves_the_full_path(self):
        directory = self.directory / "工作🍐"
        directory.mkdir()
        source = self.directory / "working-path.y"
        source.write_text(
            'result::Status main(){ using auto current=fs::cwd()?; '
            'println(current.view()); return result::success(); }',
            encoding="utf-8",
        )
        paths = [directory]
        if self.target in LINUX_TARGETS:
            long_name = directory.joinpath(*("工作目录" + "细" * 19 for _ in range(14)))
            long_name.mkdir(parents=True)
            self.assertGreater(len(str(long_name)), 256)
            paths.append(long_name)
        self.compile(source)
        for path in paths:
            with self.subTest(path=path):
                expected = str(path).encode() + b"\n"
                vm = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(source), "--target", "vm"],
                                    cwd=path, capture_output=True, timeout=self.command_timeout)
                self.assert_run(vm, expected)
                native = subprocess.run([str(self.program)], cwd=path, capture_output=True, timeout=5)
                self.assert_run(native, expected)

    @unittest.skipUnless(sys.platform == "linux", "requires a Linux linker with --wrap")
    def test_native_directory_retry_keeps_the_entry_after_copy_allocation_fails(self):
        from shlex import quote as shell_quote

        from tests.test_library_reliability import directory_copy_retry_contract

        gcc = shutil.which("gcc")
        if gcc is None:
            self.skipTest("requires GCC")
        fixture = self.directory / "entries"
        fixture.mkdir()
        code, expected = directory_copy_retry_contract(fixture)
        source = self.directory / "directory-retry.y"
        source.write_text(code, encoding="utf-8")
        injection = self.directory / "fail-directory-copy.c"
        injection.write_text(
            '#include "native_text.h"\n'
            "extern int64_t __real_y_copy_host_text(const YHostChar *value);\n"
            "int64_t __wrap_y_copy_host_text(const YHostChar *value) {\n"
            "    static int copies;\n"
            "    if (++copies == 1) return -3;\n"
            "    return __real_y_copy_host_text(value);\n"
            "}\n",
            encoding="utf-8",
        )
        compiler = self.directory / "gcc"
        command = shell_quote(gcc)
        compiler.write_text(
            "#!/bin/sh\n"
            'for arg do\n'
            f'    case "$arg" in -c|-E|--version) exec {command} "$@";; esac\n'
            "done\n"
            f'exec {command} "$@" -Wl,--wrap=y_copy_host_text\n',
            encoding="utf-8",
        )
        compiler.chmod(0o755)
        self.compile(source, "--native-debug", "--cc", compiler, "--native-source", injection,
                     "--native-include-dir", ROOT / "src" / "runtime")
        self.assert_run(self.run_native(), expected.encode())

    def test_text_collection_sort_matches_python_after_linking(self):
        from tests.test_collection_contracts import text_sort_program

        code, expected = text_sort_program()
        source = self.directory / "sorted-text-lists.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode())

    def test_text_order_from_source_and_ir_matches_unicode_reference(self):
        from tests.test_text_boundaries import text_order_program

        code, expected = text_order_program()
        source = self.directory / "ordered-text.y"
        source.write_text(code, encoding="utf-8")
        ir = self.directory / "ordered-text.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TCMP ", ir.read_text(encoding="utf-8"))
        self.assert_run(self.cli("--from-ir", ir, "--target", "vm"), expected.encode())
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_text_count_matches_python_and_links_the_search_runtime(self):
        from tests.test_text_boundaries import text_count_program

        code, expected = text_count_program()
        source = self.directory / "counted-text.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode())

    def test_text_partitions_match_python_in_vm_and_native_from_saved_ir(self):
        from tests.test_text_boundaries import text_partition_program

        code, expected = text_partition_program()
        source = self.directory / "partitioned-text.y"
        source.write_text(code, encoding="utf-8")
        ir = self.directory / "partitioned-text.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        find_arities = {len(line.split()) - 1 for line in ir.read_text(encoding="utf-8").splitlines()
                        if line.startswith("TFIND ")}
        self.assertEqual(find_arities, {2, 3})
        self.assert_run(self.cli("--from-ir", ir, "--target", "vm"), expected.encode())
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_direct_text_join_matches_python_and_owns_the_result(self):
        from tests.test_text_boundaries import text_join_program

        code, expected = text_join_program()
        source = self.directory / "joined-array-text.y"
        source.write_text(code, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), expected.encode())

    def test_reverse_find_alone_links_the_text_search_runtime(self):
        source = self.directory / "reverse-find-only.y"
        source.write_text('println(text::rfind("甲ababa","aba").value_or(-1));', encoding="utf-8")
        self.compile(source)
        self.assert_run(self.run_native(), b"3\n")

    def test_parse_real_text_matches_reference_from_saved_ir(self):
        from tests.test_text_boundaries import decimal_text_program

        code, expected = decimal_text_program()
        source = self.directory / "decimal-text.y"
        source.write_text(code, encoding="utf-8")
        ir = self.directory / "decimal-text.ir"
        result = self.cli(source, "--target", "ir", "-o", ir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HOST parse_real_text", ir.read_text(encoding="utf-8"))
        self.assert_run(self.cli("--from-ir", ir, "--target", "vm"), expected.encode())
        self.compile(ir, "--from-ir")
        self.assert_run(self.run_native(), expected.encode())

    def test_real_formatter_matches_precision_and_preserves_short_buffers(self):
        source = self.directory / "real-format.y"
        source.write_text(
            '#include <real.y>\n#include <stdio.y>\n'
            'void show(real value,int digits){int buffer[32];'
            'int size=format_real(value,digits,buffer,len(buffer));'
            'outnum(size);out(32);print_str(buffer,len(buffer));out(10);}'
            'show(1.125,3);show(12345,3);show(-0.0,17);'
            'show(1.0/0,17);show(-1.0/0,17);show(0.0/0,17);'
            'auto keep="keep";outnum(format_real(1.25,3,keep,4));out(32);'
            'outnum(format_real(1.25,18,keep,len(keep)));out(32);print_str(keep,len(keep));out(10);'
            'real before=1.2345678901234565;real after=0;int buffer[32];'
            'int size=format_real(before,17,buffer,len(buffer));'
            'outnum(parse_real(buffer,size,&after));out(32);outnum(real_bits(before)==real_bits(after));',
            encoding="utf-8",
        )
        expected = b"4 1.12\n8 1.23e+04\n2 -0\n3 inf\n4 -inf\n3 nan\n-2 -1 keep\n1 1"
        self.assert_run(self.cli(source, "-o", self.directory / "real-format.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_random64_deterministic_integer_and_real_outputs_match_reference(self):
        from tests.test_numeric_contracts import random64_contract

        program, expected = random64_contract()
        source = self.directory / "random64.y"
        source.write_text(program, encoding="utf-8")
        self.compile(source)
        self.assert_run(self.cli(source), expected.encode())
        self.assert_run(self.run_native(), expected.encode())

    def test_real_formatter_matches_python_for_binary64_limits_and_halfway_rounding(self):
        patterns = [0, 1, 2, (1 << 52) - 1, 1 << 52, 0x7FEFFFFFFFFFFFFF, 0x7FF0000000000000,
                    0x8000000000000000, 0xFFF0000000000000, 0x7FF8000000000007,
                    0xFFFFFFFFFFFFFFFF]
        patterns.extend(int.from_bytes(pack(">d", value), "big") for value in
                        (1.125, -1.125, 1.375, 1.00000762939453125, 0.0001, 0.00001, 9.5, 9999.5))
        cases = [(bits, precision) for bits in patterns for precision in (1, 3, 6, 16, 17)]
        random = Random(42891)
        cases.extend((random.getrandbits(64), random.randint(1, 17)) for _ in range(112))
        checks, expected = [], []
        for bits, precision in cases:
            raw = bits.to_bytes(8, "big")
            value = unpack(">d", raw)[0]
            cell = int.from_bytes(raw, "big", signed=True)
            checks.append(f"show({cell},{precision});")
            expected.append(format(value, f".{precision}g"))
        source = self.directory / "decimal-format-parity.y"
        source.write_text('''
            #include <real.y>
            #include <stdio.y>
            void show(int cell,int precision) {
                int buffer[32];
                auto written=format_real(real_from_bits(cell),precision,buffer,32);
                if(written<0) { out(u8"format failed\n"); }
                else { print_str(buffer,written); out(10); }
            }
            int main() {
            ''' + "\n".join(checks) + "\nreturn 0;\n}\n", encoding="utf-8")
        output = ("\n".join(expected) + "\n").encode("ascii")
        self.assert_run(self.cli("run", "--vm", source), output)
        self.compile(source)
        self.assert_run(self.run_native(), output)

    def test_real_math_library_handles_special_values_and_signed_zero(self):
        source = self.directory / "real-math.y"
        source.write_text(
            '#include <real.y>\n'
            'outnum(sqrt_real(9));out(32);outnum(sqrt_real(.25));out(32);'
            'outnum(floor_real(-2.75));out(32);outnum(ceil_real(-2.75));out(32);'
            'outnum(floor_real(-5e-324));out(32);outnum(ceil_real(5e-324));out(32);'
            'outnum(real_bits(sqrt_real(-0.0))==f64bits(-0.0));'
            'outnum(real_bits(ceil_real(-.5))==f64bits(-0.0));'
            'outnum(real_bits(abs_real(-0.0))==f64bits(0.0));'
            'outnum(is_nan_real(sqrt_real(-4)));outnum(is_infinite_real(sqrt_real(1.0/0)));'
            'outnum(is_finite_real(floor_real(9.5)));outnum(is_finite_real(floor_real(-1.0/0)));'
            'outnum(floor_real(9_007_199_254_740_992.0)==ceil_real(9_007_199_254_740_992.0));',
            encoding="utf-8",
        )
        expected = b"3 0.5 -3 -2 -1 1 11111101"
        self.assert_run(self.cli(source, "-o", self.directory / "real-math.ir"), expected)
        self.compile(source, "-O0")
        self.assert_run(self.run_native(), expected)

    def test_fixed_array_references_preserve_length_bounds_and_forwarding(self):
        source = self.directory / "fixed-array-reference.y"
        source.write_text(
            'auto matrix=[[1,2,3],[4,5,6]];int calls=0;'
            'int selectRow(){calls++;return 1;}'
            'int result=forward(&matrix[selectRow()]);'
            'int forward(ref int values[3]){return twice(&values);}'
            'int twice(ref int values[3]){auto original=values;'
            'for(ref item in values){item*=2;}'
            'return len(values)*100+original[0];}'
            'class Meter {int total(ref int values[3]){return values[0]+values[1]+values[2];}};'
            'Meter m;outnum(result);out(32);outnum(m.total(&matrix[1]));out(32);'
            'outnum(matrix[0][0]);out(32);outnum(calls);', encoding="utf-8",
        )
        expected = b"304 30 1 1"
        self.assert_run(self.cli(source, "-o", self.directory / "fixed-array-reference.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_real_transcendentals_handle_domain_overflow_and_signed_zero(self):
        source = self.directory / "real-transcendentals.y"
        source.write_text(
            '#include <real.y>\n'
            'real inf=1.0/0;real nan=0.0/0;'
            'outnum(abs_real(sin_real(REAL_PI/6)-.5)<1e-14);'
            'outnum(abs_real(cos_real(REAL_TAU)-1)<1e-14);'
            'outnum(abs_real(tan_real(REAL_PI/4)-1)<1e-14);'
            'outnum(abs_real(asin_real(.5)-REAL_PI/6)<1e-14);'
            'outnum(abs_real(acos_real(.5)-REAL_PI/3)<1e-14);'
            'outnum(abs_real(atan_real(1)-REAL_PI/4)<1e-14);'
            'outnum(abs_real(atan2_real(-0.0,-1)+REAL_PI)<1e-14);'
            'outnum(abs_real(exp_real(1)-REAL_E)<1e-14);'
            'outnum(expm1_real(1e-16)>0&&log1p_real(1e-16)>0);'
            'outnum(log2_real(16)==4&&log10_real(1000)==3);'
            'outnum(log_real(-0.0)==-inf&&log1p_real(-1)==-inf);'
            'outnum(is_nan_real(sin_real(inf))&&is_nan_real(log_real(-1)));'
            'outnum(pow_real(-0.0,-3)==-inf);outnum(pow_real(-1e308,3)==-inf);'
            'outnum(abs_real(hypot_real(3e200,4e200)/1e200-5)<1e-14);'
            'outnum(hypot_real(inf,nan)==inf);'
            'outnum(real_bits(fmod_real(-0.0,2))==f64bits(-0.0));',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"1" * 17)
        self.compile(source)
        self.assert_run(self.run_native(), b"1" * 17)

    def test_statistics_accept_slices_and_preserve_large_finite_results(self):
        source = self.directory / "statistics.y"
        source.write_text(
            '#include <statistics.y>\n'
            'auto cancellation=[1e16,1.0,-1e16];auto overflow=[1e308,1e308,-1e308];'
            'auto large=[1e308,1e308,1e308,-1e308];auto regular=[1.0,2.0,3.0,4.0];'
            'outnum(sum_real(cancellation)==1);outnum(sum_real(overflow)==1e308);'
            'outnum(mean_real(slice(regular,1,2))==2.5);'
            'outnum(abs_real(variance_real(regular)-1.25)<1e-14);'
            'outnum(abs_real(variance_real(regular,1)-5.0/3)<1e-14);'
            'outnum(abs_real(stddev_real(large)/1e308-sqrt_real(.75))<1e-14);'
            'outnum(abs_real(norm_real([3e200,4e200])/1e200-5)<1e-14);'
            'outnum(is_nan_real(mean_real(slice(regular,len(regular),0))));'
            'outnum(is_nan_real(variance_real(slice(regular,0,1),1)));'
            'outnum(variance_real([7,7,7])==0);',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"1" * 10)
        self.compile(source)
        self.assert_run(self.run_native(), b"1" * 10)

        source.write_text(
            'int check(ref int values[2][2],int column){return values[1][column];}\n'
            'int matrix[2][2];outnum(check(&matrix,2));\n', encoding="utf-8",
        )
        vm = self.cli(source, "-o", self.directory / "fixed-array-bounds.ir")
        self.compile(source)
        for result in (vm, self.run_native()):
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn(b"array index out of bounds (index 2, size 2)", result.stderr)

        for text, message in (
            ('int row[2];void use(ref int values[3]){}use(&row);', b"requires dimensions (3,), got (2,)"),
            ('int row[3];void use(ref int values[3]){}use(row);', b"pass a fixed-length array reference with &"),
            ('real row[3];void use(ref int values[3]){}use(&row);', b"requires the same element type"),
            ('void use(ref int values[3]){}void load(int row[3]){use(&row);}', b"array with a known length"),
        ):
            with self.subTest(text=text):
                source.write_text(text, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(message, rejected.stderr)

    def test_slice_parameters_read_and_modify_runtime_length_arrays(self):
        source = self.directory / "slice-parameters.y"
        source.write_text(
            'int sum(int values[],int factor=1){int total=0;'
            'for(auto value in values){total+=value;}return total*factor;}'
            'int get(int values[],int index){return values[index];}'
            'int forward(int values[],int factor=2){return sum(values,factor);}'
            'void change(int values[]){for(ref value in values){value+=1;}}'
            'class Meter{int take(int values[],int factor=3){return sum(values,factor);}};'
            'int length(int values[]){return len(values);}'
            'class Point{real x;int y;};'
            'real grow(Point values[]){values[1].x+=1;return values[1].x;}'
            'auto nums=[1,2,3];outnum(sum(nums));out(32);outnum(forward(nums));out(32);'
            'change(nums);outnum(get(nums,2));out(32);outnum(length("你好"));out(32);'
            'auto table=[[2,3],[4,5]];outnum(sum(table[1]));out(32);'
            'Meter meter;outnum(meter.take(table[0]));out(32);'
            'Point points[2];points[1].x=.25;outnum(grow(points));out(32);outnum(points[1].x);',
            encoding="utf-8",
        )
        expected = b"6 12 4 3 9 15 1.25 1.25"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source.write_text(
            "int read(int data[]){return data[2];}int data[2];outnum(read(data));",
            encoding="utf-8",
        )
        interpreted = self.cli(source)
        self.assertEqual(interpreted.returncode, 1)
        self.assertIn(b"array index out of bounds (index 2, size 2)", interpreted.stderr)
        self.compile(source)
        native = self.run_native()
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"array index out of bounds (index 2, size 2)", native.stderr)

    def test_slice_ranges_evaluate_bounds_once_and_share_storage(self):
        source = self.directory / "slice-ranges.y"
        source.write_text(
            'int calls=0;int counted(int digit,int value){calls=calls*10+digit;return value;}'
            'int sum(int values[]){int result=0;for(auto value in values){result+=value;}return result;}'
            'auto nums=[1,2,3,4,5];'
            'auto middle=slice(nums,counted(1,1),counted(2,3));auto alias=middle;alias[1]+=7;'
            'outnum(len(middle));out(32);outnum(sum(middle));out(32);'
            'outnum(slice(nums,counted(3,1),counted(4,3))[counted(5,1)]);out(32);'
            'for(ref value in slice(middle,0,2)){value+=1;}'
            'outnum(nums[2]);out(32);outnum(len(slice(nums,len(nums),0)));out(32);'
            'outnum(sum(slice(nums,len(nums),0)));out(32);outnum(calls);out(32);outnum(last());'
            'auto last(){auto tail=slice(make(),0,2);return tail[1];}'
            'auto make(){return [9,13,17];}',
            encoding="utf-8",
        )
        expected = b"3 16 10 11 0 0 12345 13"
        intermediate = self.directory / "slice-ranges.ir"
        self.assert_run(self.cli(source, "-o", intermediate), expected)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        source.write_text("int values[2];auto wrong=slice(values,1,2);", encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        message = b"array slice (start 1, length 2) exceeds source length 2"
        self.assertIn(message, rejected.stderr)
        source.write_text("int values[2];int start=1;auto wrong=slice(values,start,2);", encoding="utf-8")
        interpreted = self.cli(source)
        self.assertEqual(interpreted.returncode, 1)
        self.assertIn(message, interpreted.stderr)
        self.compile(source)
        native = self.run_native()
        self.assertEqual(native.returncode, 1)
        self.assertIn(message, native.stderr)

    def test_slice_ranges_forward_runtime_lengths_to_native_bindings(self):
        (self.directory / "slice.h").write_text(
            "#include <stddef.h>\n#include <stdint.h>\n"
            "static inline size_t bump(int32_t *values, size_t count) {\n"
            "    for (size_t index=0; index<count; ++index) values[index]++;\n"
            "    return count;\n}\n"
            "static inline int64_t sum(const int32_t *values, size_t count) {\n"
            "    int64_t total = 0;\n"
            "    for (size_t index=0; index<count; ++index) total += values[index];\n"
            "    return total;\n}\n",
            encoding="utf-8",
        )
        source = self.directory / "native-slice.y"
        source.write_text(
            '#include c "slice.h"\n'
            'extern c u64 bump(array_inout_i32 values);'
            'extern c i64 sum(array_in_i32 values);'
            'int update(int values[]){return bump(slice(values,1,len(values)-1));}'
            'int read(const int values[]){return sum(slice(values,1,len(values)-1));}'
            'auto values=[11,21,31,41];auto view=slice(values,0,3);'
            'outnum(update(view));out(32);'
            'outnum(values[0]);out(32);outnum(values[1]);out(32);'
            'outnum(values[2]);out(32);outnum(values[3]);out(32);outnum(read(view));',
            encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"2 11 22 32 41 54")
        source.write_text(
            'extern c u64 bump(array_inout_i32 values);'
            'int update(const int values[]){return bump(slice(values,1,len(values)-1));}',
            encoding="utf-8",
        )
        result = self.cli(source, "--check")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"cannot pass a read-only view to a writable parameter", result.stderr)

    def test_integer_literal_bases_and_separators_work_in_values_dimensions_and_cases(self):
        source = self.directory / "integer-bases.y"
        source.write_text(
            '#define SIZE 0b100\n'
            'enum Kind {First=0x10, Second};\n'
            'int cells[SIZE]=[0x1,0b11,0o17,1_000];\n'
            'int Upper=0O3;outnum(cells[Upper]);out(32);'
            'switch(cells[0x02]){case 0O17:outnum(Second);break;default:out(88);}\n'
            'out(32);outnum(cells[0B1]-0o1);out(32);'
            'outnum(0xFFFF_FFFF_FFFF_FFFF);out(32);'
            'outnum(-0x8000_0000_0000_0000);out(32);outnum(0x8000_0000_0000_0000);',
            encoding="utf-8",
        )
        expected = b"1000 17 2 -1 -9223372036854775808 -9223372036854775808"
        self.assert_run(self.cli(source, "-o", self.directory / "integer-bases.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        for literal in ("0b102", "0x", "123__45", "0x10000_0000_0000_0000", "-0x8000_0000_0000_0001"):
            with self.subTest(literal=literal):
                source.write_text(f'outnum({literal});', encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(b"error:", rejected.stderr)
                self.assertNotIn(b"Traceback", rejected.stderr)

    def test_object_results_copy_complete_values_across_calls_and_defers(self):
        source = self.directory / "object-results.y"
        source.write_text(
            'class Point{int x;Point snapshot(){return this;}int y;};\n'
            'void change(ref Point point){point.x=99;point.y=98;}\n'
            'Point forward(int choice){'
            'switch(choice){case 0:return make(2,3);default:return make(5,7);}}\n'
            'Point make(int x,int y=23){Point value;value.x=x;value.y=y;defer change(&value);return value;}\n'
            'auto original=forward(0);Point copy=original.snapshot();change(&original);'
            'Point replacement;replacement=forward(1);'
            'auto points=[make(11,13),make(17,19)];'
            'outnum(copy.x);out(32);outnum(copy.y);out(32);'
            'outnum(replacement.x);out(32);outnum(replacement.y);out(32);'
            'outnum(points[0].y+points[1].x);out(32);outnum(original.y);out(32);'
            'auto optional=make(21);outnum(optional.y);', encoding="utf-8",
        )
        expected = b"2 3 5 7 30 98 23"
        intermediate = self.directory / "object-results.ir"
        self.assert_run(self.cli(source, "-o", intermediate), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        declaration = 'class Point{int x;int y;};'
        for body, message in (
            ('Point wrong(){return 1;}', b"return requires an object of type Point"),
            ('Point wrong(int x){if(x){Point p;return p;}}', b"must return its object on every path"),
            ('Point make(){Point p;return p;}outnum(make());', b"use an object-returning call"),
            ('Point make(){Point p;return p;}int n=0;n=make();', b"assignment requires an object destination"),
            ('Point make(){Point p;return p;}int address=&make;', b"needs a caller-provided result"),
        ):
            with self.subTest(body=body):
                source.write_text(declaration + body, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(message, rejected.stderr)

    def test_methods_use_complete_class_layout_and_can_create_their_own_type(self):
        source = self.directory / "class-layout.y"
        source.write_text(
            'class Box{'
            'Box copy(){return this.snapshot();}'
            'int total(int bonus=this.extra){return later+bonus;}'
            'int later=5;'
            'Box snapshot(){return this;}'
            'int extra=7;'
            'Box initialized(){Box result;return result;}'
            '};'
            'Box box;box.later=11;'
            'auto copy=box.copy();auto defaults=box.initialized();'
            'outnum(copy.total());out(32);outnum(defaults.total());',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"18 12")
        self.compile(source)
        self.assert_run(self.run_native(), b"18 12")

    def test_object_parameters_copy_before_evaluating_the_next_argument(self):
        source = self.directory / "object-arguments.y"
        source.write_text(
            'class Point{int x;real y;'
            'real compare(Point other){other.x+=this.x;return to_real(other.x)+other.y;}};'
            'Point original;original.x=1;original.y=.5;'
            'outnum(sum(original,change(&original)));out(32);'
            'outnum(original.x);out(32);'
            'outnum(sum(make(7)));out(32);'
            'outnum(original.compare(make(2)));'
            'int change(ref Point item){item.x=99;return 2;}'
            'Point make(int x){Point item;item.x=x;item.y=.25;return item;}'
            'real sum(Point point,int delta=point.x){'
            'point.x+=delta;return to_real(point.x)+point.y;}',
            encoding="utf-8",
        )
        expected = b"3.5 99 14.25 101.25"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source.write_text(
            'class Point{int x;};class Other{int x;};'
            'int read(Point value){return value.x;}Other item;read(item);',
            encoding="utf-8",
        )
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"argument requires an object of type Point", rejected.stderr)

    def test_aggregate_conditionals_select_a_complete_value_and_skip_the_other_branch(self):
        source = self.directory / "aggregate-choice.y"
        source.write_text(
            'class Point{int code;real value;};'
            'Point build(int code){Point point;point.code=code;'
            'point.value=to_real(code)+.25;return point;}'
            'int calls=0;Point traced(int code){calls=calls*10+code;return build(code);}'
            'Point choose(int flag){return (flag)?traced(4):traced(5);}'
            'Point left=build(1);Point right=build(2);'
            'Point copy=left;left.value=99.0;Point selected=(0)?left:right;'
            'selected=(1)?choose(0):traced(9);'
            'real use(Point value){return value.value;}'
            'outnum(copy.value);out(32);outnum(use((0)?traced(8):selected));out(32);outnum(calls);out(32);'
            'int a[2]=[7,8];int b[2]=[9,10];int c[2]=(1)?a:b;'
            'int d[2];d=(0)?a:b;b[1]=0;'
            'int count=0;int once(){count++;return 1;}'
            'outnum(c[1]);out(32);outnum(d[1]);out(32);'
            'outnum(len((once())?c:d));out(32);outnum(count);',
            encoding="utf-8",
        )
        expected = b"1.25 5.25 5 8 10 2 1"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source.write_text("int a[2];int b[3];auto wrong=(1)?a:b;", encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"aggregate conditional branches require the same dimensions and type", rejected.stderr)

    def test_fixed_array_results_preserve_shape_values_and_deferred_copy_order(self):
        source = self.directory / "array-return.y"
        source.write_text(
            'class Point{int x;int y;'
            'Point[2] twice(){return [this,this];}};'
            'real[3] values(int start=2){return [start,start+1,4];}'
            'real[3] choose(int flag){return (flag)?values(5):values();}'
            'int[3] word(){return "中A";}'
            'int[2] saved(ref int cells[2]){defer reset(&cells);return cells;}'
            'void reset(ref int cells[2]){cells[1]=0;}'
            'Point original;original.x=3;original.y=9;auto points=original.twice();original.y=0;'
            'outnum(points[1].y);out(32);'
            'real chosen[3];chosen=choose(1);outnum(chosen[1]);out(32);'
            'outnum(len(word()));out(32);auto text=word();out(text[0]);out(32);'
            'int cells[2]=[4,8];auto copied=saved(&cells);outnum(copied[1]);out(32);outnum(cells[1]);',
            encoding="utf-8",
        )
        expected = "9 6 3 中 8 0".encode("utf-8")
        intermediate = self.directory / "array-return.ir"
        self.assert_run(self.cli(source, "-o", intermediate), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        self.compile(intermediate, "--from-ir")
        self.assert_run(self.run_native(), expected)

        for body, message in (
            ("int[2] wrong(){return [1];}", b"return requires an array of type int[2]"),
            ("int[2] wrong(int cells[2]){return cells;}", b"return requires an array with a known length"),
            ("int[2] wrong(int x){if(x){return [1,2];}}", b"must return its array on every path"),
            ("int[0] wrong(){return [];}", b"return array dimensions must be positive integers"),
            ("int[0x2] wrong(){return [1,2];}outnum(wrong());", b"use an array-returning call"),
            ("int wrong(){return [1,2];}", b"function with an array return type"),
        ):
            with self.subTest(body=body):
                source.write_text(body, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual(rejected.returncode, 1)
                self.assertIn(message, rejected.stderr)

    def test_auto_functions_infer_objects_array_shapes_and_strings(self):
        source = self.directory / "auto-aggregate-return.y"
        source.write_text(
            'class Point{auto copy(){return this;}int x;real y;};'
            'auto forward(int code){return point(code);}'
            'auto point(int code){Point p;p.x=code;p.y=to_real(code)+.5;return p;}'
            'auto measure(int flag){if(flag){return [1,2.5];}return [3.0,4];}'
            'auto text(){return "中文";}'
            'auto p=forward(3);auto q=p.copy();p.x=9;'
            'auto counts=measure(1);auto name=text();'
            'outnum(q.x);out(32);outnum(q.y);out(32);outnum(counts[1]);out(32);outnum(len(name));',
            encoding="utf-8",
        )
        expected = b"3 3.5 2.5 3"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        for body, message in (
            ("auto wrong(int x){if(x){return [1,2];}return [3];}", b"returns both int[2] and int[1]"),
            ("auto wrong(){return [];}", b"cannot infer the type of an empty array"),
            ("auto wrong(int x){if(x){return [1,2];}}", b"must return its array on every path"),
            ("auto wrong(int cells[2]){return cells;}", b"return requires an array with a known length"),
        ):
            with self.subTest(body=body):
                source.write_text(body, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual(rejected.returncode, 1)
                self.assertIn(message, rejected.stderr)

    def test_forward_auto_results_resolve_fields_methods_lengths_and_nested_shapes(self):
        source = self.directory / "forward-layouts.y"
        source.write_text(
            'class Box{auto get(){return this.value;}real value;};'
            'auto box=make();auto field=box.value;auto method=box.get();'
            'auto count=len(numbers());auto entries=numbers();auto indexed=entries[1];'
            'auto table=[numbers(),numbers()];'
            'int total=0;for(auto item in numbers()){total+=item;}'
            'auto estimate=measure();auto selected=choose(0);'
            'outnum(field);out(32);outnum(method);out(32);outnum(count);out(32);'
            'outnum(indexed);out(32);outnum(table[1][2]);out(32);outnum(total);out(32);'
            'outnum(estimate);out(32);outnum(selected[1]);'
            'auto measure(){auto result=make();return result.value+.5;}'
            'auto choose(int flag){return (flag)?numbers():other();}'
            'auto make(){Box result;result.value=3.25;return result;}'
            'auto numbers(){return [7,8,9];}'
            'auto other(){return [1,2,3];}',
            encoding="utf-8",
        )
        expected = b"3.25 3.25 3 8 9 24 3.75 2"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_deferred_layout_keeps_the_bindings_visible_at_the_original_expression(self):
        source = self.directory / "deferred-layout-scope.y"
        source.write_text(
            'class Box{int item;};int count=2;'
            'auto chosen=pair();outnum(chosen[1]);'
            'auto pair(){auto box=make();auto values=[box.item,count];'
            'real count=.5;return values;}'
            'auto make(){Box box;box.item=11;return box;}',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source), b"2")
        self.compile(source)
        self.assert_run(self.run_native(), b"2")

    def test_return_value_access_reads_fields_and_checks_array_indices(self):
        source = self.directory / "return-value-access.y"
        source.write_text(
            'class Point{int x;real y;};class Pair{Point items[2];};'
            'auto row=matrix()[1];auto part=make(3).y;'
            'int calls=0;int rowIndex(){calls=calls*10+1;return 1;}'
            'int colIndex(){calls=calls*10+2;return 1;}'
            'auto value=matrix()[rowIndex()][colIndex()];'
            'auto named=bundle().items[1].x;int length=len(matrix()[0]);'
            'outnum(row[0]);out(32);outnum(part);out(32);outnum(value);out(32);'
            'outnum(named);out(32);outnum(length);out(32);outnum(calls);'
            'auto make(int x){Point p;p.x=x;p.y=to_real(x)+.5;return p;}'
            'auto matrix(){return [[1,2],[3,4]];}'
            'auto bundle(){Pair pair;pair.items[0]=make(7);pair.items[1]=make(9);return pair;}',
            encoding="utf-8",
        )
        expected = b"3 3.5 4 9 2 12"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source.write_text("auto values(){return [1,2];}outnum(values()[2]);", encoding="utf-8")
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"array index 2 out of range", rejected.stderr)
        source.write_text("auto values(){return [1,2];}int i=2;outnum(values()[i]);", encoding="utf-8")
        interpreted = self.cli(source)
        self.assertEqual(interpreted.returncode, 1)
        self.assertIn(b"array index out of bounds (index 2, size 2)", interpreted.stderr)
        self.compile(source)
        native = self.run_native()
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"array index out of bounds (index 2, size 2)", native.stderr)

    def test_returned_objects_support_chained_methods_and_default_arguments(self):
        source = self.directory / "return-methods.y"
        source.write_text(
            'int calls=0;class Point{int x;real y;'
            'auto moved(int delta=2){Point copy=this;copy.x+=delta;return copy;}'
            'auto record(Point other,int extra=1){return to_real(this.x+other.x+extra)+this.y;}'
            'int[2] coordinates(){return [this.x,to_int(this.y)];}'
            'void count(){calls+=this.x;}};'
            'outnum(make(4).moved().moved(3).x);out(32);'
            'outnum(make(4).record(make(2),1));out(32);'
            'make(2).moved().count();outnum(calls);out(32);'
            'outnum(points()[1].moved(4).coordinates()[0]);'
            'auto make(int x){Point p;p.x=x;p.y=.25;return p;}'
            'auto points(){return [make(3),make(5)];}',
            encoding="utf-8",
        )
        expected = b"9 7.25 4 9"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source.write_text(
            'class Point{int x;void clear(){this.x=0;}};'
            'Point make(){Point result;return result;}auto wrong=make().clear();',
            encoding="utf-8",
        )
        rejected = self.cli(source, "--check")
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b"void function 'Point.clear' does not produce a value", rejected.stderr)

    def test_default_parameters_evaluate_only_missing_values_in_the_callee_scope(self):
        source = self.directory / "default-arguments.y"
        source.write_text(
            '#include <thread.y>\nint evaluations=0;int base=12;'
            'int next(){evaluations++;return base+evaluations;}'
            'outnum(add(2));out(32);outnum(add(2,0));out(32);outnum(evaluations);out(32);'
            'int add(int first,int second=next(),int third=first+second){return first+second+third;}'
            'class Counter{real current;real get(real value=this.current,real scale=2){return value*scale;}};'
            'Counter counter;counter.current=1.25;outnum(counter.get());out(32);outnum(counter.get(1.5,3));'
            'int shadow(){int base=99;return add(1);}out(32);outnum(shadow());out(32);outnum(evaluations);'
            'Thread worker;worker.init();worker.start(&bump,4);int result[1];worker.join(result);'
            'int bump(int value=100){return value+5;}out(32);outnum(result[0]);',
            encoding="utf-8",
        )
        expected = b"30 4 1 2.5 4.5 30 2 9"
        self.assert_run(self.cli(source, "-o", self.directory / "default-arguments.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        for text, message in (
            ('int f(int optional=1,int required){return required;}', b"must come after required parameters"),
            ('int f(int required,int optional=1){return required+optional;}outnum(f());', b"expects 1 to 2 arguments"),
            ('int f(int optional=1){return optional;}outnum(f(2,3));', b"expects 0 to 1 arguments"),
        ):
            with self.subTest(text=text):
                source.write_text(text, encoding="utf-8")
                rejected = self.cli(source, "--check")
                self.assertEqual((rejected.returncode, rejected.stdout), (1, b""))
                self.assertIn(message, rejected.stderr)

    def test_string_argument_temporaries_survive_nested_calls_and_default_values(self):
        source = self.directory / "string-arguments.y"
        source.write_text(
            '#include <stdio.y>\n#include <real.y>\n'
            'int first(int text[256]){return text[0];}'
            'int score(int left=first("A"),int right=left+2){return left+right;}'
            'void show(int prefix,int word[256],int width){out(prefix);print_str(word,width);}'
            'show(first("X"),"中🙂",len("中🙂"));out(32);'
            'outnum(score());out(32);outnum(score(3,4));out(32);outnum(len(""));out(32);'
            'real value;outnum(parse_real("-1.25",5,&value));out(32);outnum(value);',
            encoding="utf-8",
        )
        expected = "X中🙂 132 7 1 1 -1.25".encode("utf-8")
        self.assert_run(self.cli(source, "-o", self.directory / "string-arguments.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

        source.write_text(
            '#include c <string.h>\nextern c u64 byteLength(cstr text) as strlen;'
            'outnum(byteLength("中🙂",len("中🙂")-1));', encoding="utf-8",
        )
        self.compile(source)
        self.assert_run(self.run_native(), b"7")

    def test_auto_aggregate_assignment_copies_all_cells_and_evaluates_each_index_once(self):
        source = self.directory / "aggregate-assignment.y"
        source.write_text(
            'class Pair {int x;int y;};Pair first;Pair second;second.x=7;second.y=9;'
            'auto object=first;object=second;second.y=0;first=object;'
            'auto cells=[1,2,3];auto replacement=[4,5,6];cells=replacement;replacement[2]=0;'
            'auto matrix=[[1,2],[10,20]];int calls=0;'
            'int destination(){calls=calls*10+1;return 0;}'
            'int origin(){calls=calls*10+2;return 1;}'
            'matrix[destination()]=matrix[origin()];matrix[1][1]=0;cells=cells;'
            'outnum(object.x);out(32);outnum(object.y);out(32);outnum(cells[2]);out(32);'
            'outnum(matrix[0][0]);out(32);outnum(matrix[0][1]);out(32);outnum(calls);'
            'cells=[cells[2],cells[1],cells[0],];matrix[1]=[matrix[0][1],matrix[0][0]];'
            'int annotated[2];annotated=[cells[0],cells[2]];'
            'out(32);outnum(annotated[0]);out(32);outnum(annotated[1]);'
            'out(32);outnum(matrix[1][0]);out(32);outnum(matrix[1][1]);out(32);outnum(first.y);',
            encoding="utf-8",
        )
        expected = b"7 9 6 10 20 21 6 4 20 10 9"
        self.assert_run(self.cli(source, "-o", self.directory / "assignment.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_auto_array_literals_infer_dimensions_and_evaluate_elements_in_order(self):
        source = self.directory / "array-inference.y"
        source.write_text(
            'int calls=0;auto nextValue(){calls++;return calls;}'
            'auto table=[[nextValue(),nextValue(),],[nextValue(),nextValue()],];'
            'auto row=table[nextValue()-4];auto pairs=[table[0],table[1]];table[1][0]=0;'
            'auto words=["甲","乙"];'
            'int explicit[2]=[8,9];'
            'class Entry { auto caption="蓝"; auto scores=[5,6]; int len(){return this.scores[0];} };'
            'Entry entry;auto copied=[entry,entry];entry.scores[1]=1;'
            'int sum=0;for(auto index=0;index<len(explicit);index++){sum+=explicit[index];}'
            'outnum(table[0][1]);out(32);outnum(table[1][1]);out(32);'
            'outnum(explicit[1]);out(32);out(words[1][0]);out(32);'
            'out(copied[1].caption[0]);out(32);outnum(copied[1].scores[1]);out(32);outnum(sum);out(32);'
            'outnum(row[0]);out(32);outnum(pairs[1][0]);out(32);outnum(calls);out(32);'
            'auto width=len(table[nextValue()-5]);outnum(width);out(32);outnum(calls);out(32);'
            'auto method=entry.len();outnum(method);',
            encoding="utf-8",
        )
        expected = "2 4 9 乙 蓝 6 17 3 3 5 2 6 5".encode("utf-8")
        self.assert_run(self.cli(source, "-o", self.directory / "array.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        entries = ",".join(map(str, range(2048)))
        source.write_text(f"auto values=[{entries}];outnum(values[len(values)-1]);", encoding="utf-8")
        self.assert_run(self.cli(source, "-o", self.directory / "large-array.ir"), b"2047")

    def test_array_loop_copy_and_reference_bindings(self):
        source = self.directory / "array-loop.y"
        source.write_text(
            'auto matrix=[[1,2,3],[4,5,6]];int sum=0;'
            'for(auto row in matrix){'
            'for(auto item in row){if(item==2){continue;}if(item==5){break;}sum+=item;}'
            'row[0]=0;}'
            'int calls=0;int nextRow(){calls++;return 1;}int others=0;'
            'for(auto item in matrix[nextRow()]){others+=item;}'
            'auto readings=[7,8];int shadow=0;'
            'for(auto readings in readings){shadow+=readings;}'
            'class Point {int x;int y;void raiseY(){this.y+=3;}};Point point;point.x=10;point.y=20;'
            'auto points=[point,point];int pairs=0;'
            'for(auto item in points){pairs+=item.y;item.y=0;}'
            'outnum(sum);out(32);outnum(matrix[0][0]);out(32);outnum(others);out(32);'
            'outnum(calls);out(32);outnum(shadow);out(32);outnum(pairs);out(32);outnum(points[0].y);'
            'for(ref row in (matrix)){row[0]+=10;for(ref cell in row){cell++;}}'
            'for(ref item in points){item.raiseY();}'
            'int first(int data[3]){return data[0];}'
            'int total=0;for(ref row in matrix){total+=first(row);}'
            'out(32);outnum(matrix[0][0]);out(32);outnum(matrix[1][2]);out(32);'
            'outnum(points[1].y);out(32);outnum(total);',
            encoding="utf-8",
        )
        expected = b"8 1 15 1 15 40 20 12 7 23 27"
        self.assert_run(self.cli(source, "-o", self.directory / "loop.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        debug_ir = self.directory / "loop-debug.ir"
        exported = self.cli(source, "--target", "ir", "--debug-symbols", "-o", debug_ir)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertRegex(debug_ir.read_bytes(), rb"// y-block \d+ \d+ \d+ row \d+ ref 3")

    def test_multidimensional_arrays_use_row_major_constant_addresses(self):
        source = self.directory / "matrix.y"
        source.write_text(
            "int matrix[2][3];matrix[0][2]=65;matrix[1][0]=66;matrix[1][2]=67;"
            "int read_matrix(int rows[2][3]){return rows[1][0];}"
            "class Tile{int marker;int cells[2][3];"
            "void set(int n){this.cells[1][2]=n;}"
            "int get(){return this.cells[1][2];}};"
            "Tile tile;tile.set(68);tile.cells[0][1]=69;"
            "int p;p=&matrix[0][2];out(*p);out(read_matrix(matrix));out(matrix[1][2]);"
            "out(tile.get());out(tile.cells[0][1]);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "matrix.ir"), b"ABCDE")
        self.compile(source)
        self.assert_run(self.run_native(), b"ABCDE")

    def test_method_fields_index_parameter_local_global_and_member_arrays(self):
        source = self.directory / "indexed_field.y"
        source.write_text(
            'int global_values[12];\n'
            'class Writer{int padding[3];int index;int owned[12];'
            'int apply(int values[12],int at){'
            'int decoy;decoy=2;int local[12];'
            'index=at;values[index]=90;values[this.index+1]=91;'
            'local[index]=31;global_values[index]=51;owned[index]=41;'
            'return values[index]+local[index]+global_values[this.index]+owned[index];'
            '}};\n'
            'Writer writer;int values[12];'
            'outnum(writer.apply(values,6));out(32);outnum(values[2]);out(32);'
            'outnum(values[6]);out(32);outnum(values[7]);out(32);'
            'outnum(global_values[6]);out(32);outnum(writer.owned[6]);',
            encoding="utf-8",
        )
        expected = b"213 0 90 91 51 41"
        self.assert_run(self.cli(source), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_ir_explicit_object_field_can_index_multiple_address_modes(self):
        source = self.directory / "field-base.ir"
        source.write_text(
            "MOV EBP 10\nMOV $0 30\nMOV $1 70\nMOV %33 4\n"
            "MOV ~1:@0.3 42\nOUTNUM %74\nOUT 32\n"
            "MOV %13:@0.3 7\nOUTNUM %17\nOUT 32\n"
            "MOV @0:4:@0.3 8\nOUTNUM @0:4:@3\n",
            encoding="utf-8",
        )
        expected = b"42 7 8"
        self.assert_run(self.cli(source, "--from-ir"), expected)
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(), expected)

    def test_multidimensional_arrays_accept_variable_indices_and_addresses(self):
        source = self.directory / "dynamic-matrix.y"
        source.write_text(
            "int row;row=1;int col;col=2;int matrix[2][3];matrix[row][col]=65;"
            "int update(int data[2][3],int r,int c){data[r][c]=data[r][c]+1;return data[r][c];}"
            "class Tile{int pad;int cells[2][3];"
            "void put(int r,int c,int n){this.cells[r][c]=n;}"
            "int get(int c){return this.cells[row][c];}};"
            "Tile a;Tile b;a.put(1,2,67);b.put(1,2,68);"
            "out(matrix[row][col]);out(update(matrix,row,col));out(a.get(2));out(b.get(2));"
            "int p;p=&b.cells[row][col];*p=69;out(b.cells[row][col]);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "matrix.ir"), b"ABCDE")
        self.compile(source)
        self.assert_run(self.run_native(), b"ABCDE")

    def test_multidimensional_array_expressions_evaluate_each_index_once(self):
        source = self.directory / "matrix-expressions.y"
        source.write_text(
            "int trace;trace=0;int step(int x){trace=trace*10+x;return x;}"
            "int row;row=1;int grid[3][4];grid[step(1)][step(2)+1]=65;"
            "out(grid[row][1+2]);"
            "int add(int grid[3][4],int r){grid[r][2+1]+=1;return grid[r-0][3];}"
            "out(add(grid,1));"
            "class Layer{int data[2][3][4];void setup(int r){this.data[r][1+1][2*1]=67;}};"
            "Layer layer;layer.setup(1);out(layer.data[1][1+1][1+1]);"
            "int address;address=&layer.data[row][row+1][1+1];*address=68;"
            "layer.data[row][row+1][1+1]++;out(layer.data[1][2][2]);"
            "outnum(trace);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "matrix-expressions.ir"), b"ABCE12")
        self.compile(source)
        self.assert_run(self.run_native(), b"ABCE12")

    def test_computed_array_updates_use_the_correct_cell_once(self):
        source = self.directory / "array-updates.y"
        source.write_text(
            "int calls;calls=0;int idx(){calls++;return 1;}"
            "int data[3];data[1]=50;data[idx()]+=15;data[idx()]++;data[idx()]--;"
            "int I;I=1;data[I]+=2;data[I]--;data[I]--;"
            "int row;row=1;int col;col=2;int matrix[2][3];matrix[row][col]=130;"
            "matrix[row][col]/=2;matrix[row][col]*=2;matrix[row][col]%=67;"
            "matrix[row][col]+=3;matrix[row][col]-=1;matrix[row][col]++;matrix[row][col]--;"
            "class Table{int cell[2][3];int run(int r,int c){"
            "this.cell[r][c]=62;this.cell[r][c]+=2+3;return this.cell[r][c];}};"
            "Table a;Table b;a.cell[1][2]=88;out(b.run(row,col));"
            "out(a.cell[1][2]);out(data[1]);out(matrix[row][col]);outnum(calls);",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "updates.ir"), b"CXAA3")
        self.compile(source)
        self.assert_run(self.run_native(), b"CXAA3")

    def test_update_file_mode_switches_between_reads_and_writes(self):
        source = self.directory / "file-update.y"
        path = self.directory / "数据.bin"
        missing = self.directory / "未建.bin"
        original = b"ABCDEFGH"
        path.write_bytes(original)
        source.write_text(
            '#include <file.y>\n'
            'File file;file.init();int name[8]="数据.bin";int absent[9]="未建.bin";'
            'int text[10];int size[1];int bytes[2];bytes[0]=88;bytes[1]=89;'
            'outnum(file.open(absent,6,FILE_UPDATE));out(32);'
            'outnum(file.open(name,6,FILE_UPDATE));out(file.read_char());'
            'outnum(file.write(bytes,2));out(file.read_char());'
            'outnum(file.try_read_line(text,10,size));outnum(size[0]);out(text[0]);out(32);'
            'outnum(file.tell());outnum(file.close());out(32);'
            'outnum(file.open(absent,6,FILE_REPLACE));outnum(file.write_text(bytes,2));'
            'outnum(file.seek(1,SEEK_START));out(file.read_char());outnum(file.close());',
            encoding="utf-8",
        )
        expected = b"-1 0A2D14E 80 021Y0"
        self.assert_run(self.cli(source, "-o", self.directory / "file-update.ir"), expected)
        self.assertEqual(path.read_bytes(), b"AXYDEFGH")
        self.assertEqual(missing.read_bytes(), b"XY")
        path.write_bytes(original)
        missing.unlink()
        self.compile(source)
        self.assert_run(self.run_native(), expected)
        self.assertEqual(path.read_bytes(), b"AXYDEFGH")
        self.assertEqual(missing.read_bytes(), b"XY")

    def test_file_text_line_truncation_preserves_binary_file_position(self):
        (self.directory / "data").write_bytes(b"ABC\r\nD\x00\nZ")
        source = self.directory / "line-position.y"
        source.write_text(
            '#include <file.y>\n'
            'File file;file.init();int name[5]="data";'
            'outnum(file.open(name,4,FILE_READ));out(32);'
            'int data[2];int count[1];outnum(file.try_read_line(data,2,count));'
            'out(data[0]);outnum(count[0]);outnum(file.tell());out(32);'
            'outnum(file.try_read_line(data,1,count));outnum(count[0]);outnum(file.tell());'
            'out(file.read_char());outnum(file.read_char());file.close();',
            encoding="utf-8",
        )
        expected = b"0 0A15 008Z-1"
        self.assert_run(self.cli(source, "-o", self.directory / "lines.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_checked_text_helpers_preserve_boundaries(self):
        source = self.directory / "checked-text.y"
        source.write_text(
            '#include <stdio.y>\n#include <string.y>\n'
            'int number[21];outnum(int_to_str(-9223372036854775808,number));out(32);'
            'print_str(number,21);out(10);\n'
            'int small[4]="AB";int sentinel;sentinel=77;int extra[6]="CDEF";'
            'strcat(small,extra,4,6);print_str(small,4);out(32);outnum(sentinel);out(10);\n'
            'outnum(int_to_str_checked(1000,small,4));out(32);print_str(small,4);out(10);\n'
            'int indexed[4];int positions[2];positions[1]=2;'
            'indexed[positions[0+1]]=88;out(indexed[2]);out(10);\n'
            'int buf[3];int size[1];int status;int i;\n'
            'for(i=0;i<4;i++){status=try_read_line(buf,3,size);outnum(status);out(32);'
            'outnum(size[0]);out(32);print_str(buf,3);out(10);}\n',
            encoding="utf-8",
        )
        expected = (
            "20 -9223372036854775808\nABC 77\n-1 ABC\nX\n0 2 \u4e2d\U0001f642\n"
            "1 0 \n1 1 Z\n-1 1 \n"
        ).encode()
        data = "\u4e2d\U0001f642x\r\n\nZ".encode()
        self.assert_run(self.cli(source, "-o", self.directory / "text.ir", stdin=data), expected)
        self.compile(source)
        self.assert_run(self.run_native(data), expected)

    def test_string_end_does_not_overlap_the_next_variable(self):
        source = self.directory / "string-storage.y"
        source.write_text(
            '#include <stdio.y>\nint text[3]="ABC";int next;next=68;'
            'print_str(text,4);out(32);out(next);\n',
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "storage.ir"), b"ABC D")
        self.compile(source)
        self.assert_run(self.run_native(), b"ABC D")

    def test_source_addresses_and_dereference(self):
        source = self.directory / "pointers.y"
        source.write_text(
            "int value;value=65;int pointer;pointer=&value;*pointer=66;out(*pointer);\n"
            "int data[2];data[0]=67;data[1]=68;pointer=&data[0];"
            "out(*(pointer+1));*(pointer+1)=69;out(data[1]);\n"
            "void set_item(int items[2], int i){int p;p=&items[i+1];*p=70;}\n"
            "int item_index;item_index=0;pointer=&data[item_index];*pointer=71;"
            "set_item(data,item_index);out(data[0]);out(data[1]);\n",
            encoding="utf-8",
        )
        self.assert_run(self.cli(source, "-o", self.directory / "pointers.ir"), b"BDEGF")
        self.compile(source)
        self.assert_run(self.run_native(), b"BDEGF")

    def test_nested_receivers_and_forward_calls(self):
        source = self.directory / "receivers.y"
        source.write_text(
            'int first(int n){return later(n);}\n'
            'int later(int n){return n+1;}\n'
            'class Counter{int value;void put(int n){this.put_raw(n);}'
            'void put_raw(int n){this.value=n;}int get(){return this.value;}};\n'
            'class Box{int prefix;Counter counter;void put(int n){this.counter.put(n);}'
            'int get(){return counter.get();}};\n'
            'Box a;Box b;a.put(42);b.counter.put(7);'
            'outnum(a.get());out(32);outnum(b.get());out(32);outnum(first(3));\n',
            encoding="utf-8",
        )
        expected = b"42 7 4"
        self.assert_run(self.cli(source, "-o", self.directory / "receivers.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_program_counter_reads_through_all_address_modes(self):
        ir = self.directory / "pc.ir"
        ir.write_text(
            "MOV EAX -5\nOUTNUM EIP\nOUTNUM %-5\nOUTNUM $-5\n"
            "LEA EBX EAX\nOUTNUM EBX\n"
            "MOV %0 -5\nOUTNUM ~0\nOUTNUM @0:0\nOUTNUM %0:$-5\n",
            encoding="utf-8",
        )
        self.compile(ir, "--from-ir", "-O0")
        expected = b"1234780"
        self.assert_run(self.run_native(), expected)
        self.assert_run(self.cli(ir, "--from-ir"), expected)

    def test_native_worker_entry_accepts_trailing_nops_and_preserves_status(self):
        source = self.directory / "thread-trailing-nops.ir"
        source.write_text(
            "MOV ESP 8\nMOV %0 11\nMOV %1 5\nSYS 64\n"
            "MOV %0 EAX\nMOV %1 4\nSYS 65\nOUTNUM EAX\nOUT 32\nOUTNUM %4\n"
            "EXIT 0\nNOP\nNOP\n",
            encoding="ascii",
        )
        self.assert_run(self.cli(source, "--from-ir"), b"0 0")
        self.compile(source, "--from-ir")
        self.assert_run(self.run_native(), b"0 0")

    def test_jumps_into_elided_nops(self):
        ir = self.directory / "nop-entries.ir"
        ir.write_text(
            "JMP 2\nEXIT 90\nNOP\nNOP\n"
            "OUTNUM EIP\nIN EAX\nSUB EAX 40\nMOV EIP EAX\n"
            "NOP\nNOP\nOUTNUM EIP\nMOV EAX 13\nMOV EIP EAX\nNOP\n",
            encoding="utf-8",
        )
        self.compile(ir, "--from-ir", "-O0")
        for value, expected in ((8, b"410"), (9, b"410"), (10, b"410"),
                                (13, b"4"), (255, b"4")):
            with self.subTest(target=value):
                payload = chr(value + 40).encode()
                self.assert_run(self.run_native(payload), expected)
                self.assert_run(self.cli(ir, "--from-ir", stdin=payload), expected)

    def test_validates_ir_and_preserves_output_on_failure(self):
        for text, message in [
            ("\nMOVE EAX 1", "IR line 2: unsupported instruction"),
            ("OUT", "expects 1 operand"),
            ("MOV 1 2", "writable destination"),
            ("MOV EAX %0:@2", "invalid integer"),
            ("OUTNUM 9223372036854775808", "signed 64-bit range"),
        ]:
            with self.subTest(ir=text):
                with self.assertRaisesRegex(NativeError, message):
                    emit_c(text)

        ir = self.directory / "invalid.ir"
        ir.write_text("OUT EAX\n", encoding="utf-8")
        self.program.write_bytes(b"previous output")
        result = self.cli(ir, "--from-ir", "--target", "native", "-o", self.program,
                          "--cc", self.directory / "missing-compiler")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"could not start C toolchain", result.stderr)
        self.assertEqual(self.program.read_bytes(), b"previous output")

    def test_rejects_object_and_dll_headers(self):
        elf = bytearray(64)
        elf[:7] = b"\x7fELF\x02\x01\x01"
        elf[16:24] = b"\x01\x00\x3e\x00\x01\x00\x00\x00"
        self.program.write_bytes(elf)
        with self.assertRaisesRegex(NativeError, "did not produce"):
            check_executable(self.program, LINUX)

        pe = bytearray(64 + 94)
        pe[:2] = b"MZ"
        pe[60] = 64
        pe[64:70] = b"PE\0\0\x64\x86"
        pe[84:90] = b"\xf0\x00\x02\x20\x0b\x02"
        pe[156] = 3
        self.program.write_bytes(pe)
        with self.assertRaisesRegex(NativeError, "did not produce"):
            check_executable(self.program, WINDOWS)

    def test_arm64_linux_toolchain_flags_and_elf_machine(self):
        self.assertEqual(compiler_command(LINUX_ARM64, "zig"), ["zig", "cc", "-target", "aarch64-linux-musl", "-static"])
        self.assertEqual(compiler_command(LINUX_ARM64, "aarch64-linux-gnu-gcc"), ["aarch64-linux-gnu-gcc"])
        self.assertEqual(compiler_command(LINUX_ARM64, "zig", linux_libc="glibc"),
                         ["zig", "cc", "-target", "aarch64-linux-gnu"])
        self.assertEqual(compiler_command(LINUX_ARM64, "zig", dynamic_linux=True, linux_libc="musl"),
                         ["zig", "cc", "-target", "aarch64-linux-musl", "-static"])
        with self.assertRaisesRegex(NativeError, "requires a Zig toolchain"):
            compiler_command(LINUX_ARM64, "aarch64-linux-gnu-gcc", linux_libc="musl")
        with self.assertRaisesRegex(NativeError, "Linux executable target"):
            compiler_command(WINDOWS, "zig", linux_libc="glibc")
        with patch("src.native.sys.platform", "linux"), patch("src.native.platform.machine", return_value="aarch64"):
            self.assertEqual(host_target(), LINUX_ARM64)
        elf = bytearray(121)
        elf[:7] = b"\x7fELF\x02\x01\x01"
        pack_into("<HHIQQQIHHH", elf, 16, 2, 183, 1, 4096, 64, 0, 0, 64, 56, 1)
        pack_into("<IIQQQQQQ", elf, 64, 1, 5, 120, 4096, 4096, 1, 1, 1)
        self.program.write_bytes(elf)
        check_executable(self.program, LINUX_ARM64)
        with self.assertRaisesRegex(NativeError, "did not produce"):
            check_executable(self.program, LINUX)

    def test_truncated_executables_never_replace_previous_output(self):
        elf = bytearray(64)
        elf[:7] = b"\x7fELF\x02\x01\x01"
        pack_into("<HHIQQQIHHH", elf, 16, 2, 62, 1, 4096, 64, 0, 0, 64, 56, 1)
        pe = bytearray(64 + 94)
        pe[:2] = b"MZ"
        pack_into("<I", pe, 60, 64)
        pe[64:70] = b"PE\0\0\x64\x86"
        pack_into("<H", pe, 70, 1)  # section count
        pack_into("<HHH", pe, 84, 112, 2, 0x20B)
        pack_into("<I", pe, 104, 4096)  # RVA of entry point
        pack_into("<H", pe, 156, 3)  # console subsystem

        for target, truncated in ((WINDOWS, pe), (LINUX, elf)):
            with self.subTest(target=target):
                self.program.write_bytes(b"previous output")

                def emit_truncated(args, **kwargs):
                    Path(args[-1]).write_bytes(truncated)

                with patch("src.native.run_compiler", side_effect=emit_truncated):
                    with self.assertRaisesRegex(NativeError, "did not produce"):
                        build("EXIT 0\n", target, self.program, compiler="test-toolchain")
                self.assertEqual(self.program.read_bytes(), b"previous output")
                self.assertEqual(list(self.directory.glob(".y-build-*")), [])

    def test_fault_order_matches_vm(self):
        ir = self.directory / "two-faults.ir"
        examples = (
            ("MOV ESP -1\nPUSH %100000\n", b"stack address out of range"),
            ("MOV EBP 9223372036854775807\nLESS $1 %100000\n", b"integer overflow"),
            ("MOV %0 9223372036854775807\nOUTNUM @0:1:@0\n", b"integer overflow"),
        )
        for source, message in examples:
            ir.write_text(source, encoding="utf-8")
            vm = self.cli(ir, "--from-ir")
            expected = (1, b"", b"y runtime: IR instruction 1: " + message + b"\n")
            self.assertEqual((vm.returncode, vm.stdout, vm.stderr), expected)
            for level in ("-O0", "-O2"):
                with self.subTest(source=source, level=level):
                    self.compile(ir, "--from-ir", level)
                    native = self.run_native()
                    self.assertEqual((native.returncode, native.stdout, native.stderr), expected)

    def test_nested_expressions_keep_both_operands(self):
        source = self.directory / "nested-operands.y"
        source.write_text(
            "outnum((20-(3+2))+(6+4));out(10);\n"
            "outnum((24/(2+2))*(3+5));out(10);\n"
            "if((20-(3+2))==(6+4)){out(90);}else{out(67);}\n",
            encoding="utf-8",
        )
        expected = b"25\n48\nC"
        self.assert_run(self.cli(source, "-o", self.directory / "expression.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_binary_precedence_and_left_associativity(self):
        source = self.directory / "precedence.y"
        source.write_text(
            "int x; x=2+36/3/3;outnum(x);out(10);\n"
            "outnum(20-3-2);out(10);outnum(36/3/3);out(10);\n"
            "outnum(5*10%3);out(10);outnum(11%4*3);out(10);outnum(30/5*2);out(10);\n"
            "outnum(40-(12-5));out(10);outnum(2+3^1);\n",
            encoding="utf-8",
        )
        expected = b"6\n15\n4\n2\n9\n12\n33\n4"
        self.assert_run(self.cli(source, "-o", self.directory / "precedence.ir"), expected)
        self.compile(source)
        self.assert_run(self.run_native(), expected)

    def test_frame_optimization_preserves_register_aliases(self):
        ir = self.directory / "frame-aliases.ir"
        cases = (
            ("MOV $0 61\nADD $0 4\nOUT $0\n", b"A"),
            ("MOV $0:-3 -5\nMOV $0 3\nOUT 66\nOUT 65\n", b"A"),
            ("MOV %3 -3\nMOV $0:$3 -5\nMOV $0 4\nOUT 66\nOUT 65\n", b"A"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                ir.write_text(code, encoding="utf-8")
                self.assert_run(self.cli(ir, "--from-ir"), expected)
                self.compile(ir, "--from-ir", "-O0")
                self.assert_run(self.run_native(), expected)

    def test_native_output_retries_transient_windows_lock(self):
        self.program.write_bytes(b"previous output")
        locked = PermissionError("output locked")
        locked.winerror = 5
        replace = os.replace

        def fail_once(source, destination):
            if retry.call_count == 1:
                self.assertEqual(self.program.read_bytes(), b"previous output")
                raise locked
            replace(source, destination)

        with patch("src.artifacts.os.replace", side_effect=fail_once) as retry:
            self.assertEqual(build("OUT 65\n", self.target, self.program), self.program.resolve())
        self.assertEqual(retry.call_count, 2)
        self.assertEqual(list(self.directory.glob(".y-build-*")), [])
        self.assert_run(self.run_native(), b"A")


if __name__ == "__main__":
    unittest.main()
