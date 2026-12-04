"""Build and execute Y programs on Windows and Linux x86-64."""

import base64
from bisect import bisect_left, bisect_right
import csv
import errno
from heapq import heappop, heappush
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
from random import Random
from struct import pack, pack_into
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote, unquote
from zlib import compress, crc32

from src.ir import MEMORY_SIZE
from src.native import LINUX, WINDOWS, NativeError, build, check_executable, emit_c, host_target, run_compiler
from src.system import SystemServices
from tests.test_e2e import TEST_CASES


ROOT = Path(__file__).resolve().parents[1]
class NativeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="yc tests ")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.target = host_target()
        self.program = self.directory / ("program.exe" if self.target == WINDOWS else "program")

    def cli(self, *args, stdin=b""):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), *map(str, args)],
            cwd=self.directory, input=stdin, capture_output=True, timeout=180,
        )

    def compile(self, source, *options):
        result = self.cli(source, "--target", "native", "-o", self.program, *options)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(result.stdout, b"")
        check_executable(self.program, self.target)
        if self.target == LINUX:
            self.assertTrue(self.program.stat().st_mode & 0o111)

    def run_native(self, stdin=b""):
        return subprocess.run([str(self.program)], cwd=self.directory, input=stdin,
                              capture_output=True, timeout=5)

    def assert_run(self, result, output, status=0):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (status, output, b""))

    def test_source_corpus(self):
        for filename, expected, skip in TEST_CASES:
            if skip:
                continue
            with self.subTest(filename=filename):
                self.compile(ROOT / "tests" / "cases" / filename)
                self.assert_run(self.run_native(), expected.encode())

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
        readelf = shutil.which("readelf") if self.target == LINUX else None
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

        readelf = shutil.which("readelf") if self.target == LINUX else None
        cache = self.directory / "cache"
        for input_file, options, output in ((source, (), b"2"),
                                             (exported, ("--from-ir",), b"2"),
                                             (raw_ir, ("--from-ir",), b"A")):
            with self.subTest(input=str(input_file)):
                self.compile(input_file, *options, "--native-debug", "--cache-dir", cache)
                self.assert_run(self.run_native(), output)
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

    def test_native_size_mode_strips_symbols_and_keeps_requested_line_tables(self):
        source = self.directory / "size.y"
        source.write_text("\n\nout(65);\n", encoding="utf-8")
        self.compile(source, "-Os", "--native-debug")
        self.assert_run(self.run_native(), b"A")
        debug_size = self.program.stat().st_size
        readelf = shutil.which("readelf") if self.target == LINUX else None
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
        compiler = os.environ.get("Y_CC") or shutil.which("zig")
        if not compiler:
            self.skipTest("requires a Windows C toolchain")
        source = self.directory / "exit.y"
        source.write_text("out(65);\n", encoding="utf-8")
        program = self.directory / "desktop.exe"
        result = self.cli(source, "--target", WINDOWS, "--windows-gui", "--cc", compiler, "-o", program)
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
        from src.gui import GuiServices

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
            'if(base64_encode(bytes,3,&bytes[1],5)!=BASE64_INVALID || bytes[1]!=255){exit_process(8);}'
            'bytes[0]=81;bytes[1]=81;bytes[2]=61;bytes[3]=61;'
            'if(base64_decode(bytes,4,&bytes[1],1)!=BASE64_INVALID || bytes[1]!=81){exit_process(9);}'
            'if(base64_decode(bytes,4,original,0)!=BASE64_SHORT || original[0]!=512){exit_process(10);}'
            '\n',
            encoding="utf-8",
        )
        stdin = ("\n".join(inputs) + "\n").encode()
        output = ("\n".join(expected) + "\n").encode("ascii")
        self.assert_run(self.cli(source, "-o", self.directory / "base64.ir", stdin=stdin), output)
        self.compile(source)
        self.assert_run(self.run_native(stdin=stdin), output)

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
            'if(hex_encode(buffer,3,&buffer[1],7)!=HEX_BAD || buffer[1]!=160){exit_process(7);}'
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
        with patch("src.system.sys", SimpleNamespace(platform="win32")):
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
        if self.target == LINUX:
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
        link = " 130" if self.target == LINUX else ""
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
            'int echo(int n){return n;}outnum(echo(4>=3 && 0==0));',
            encoding="utf-8",
        )
        expected = b"0110015-11"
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
            + f"outnum(utf8_decode(bad,{len(sequence)},guard,8));outnum(guard[0]);out(32);"
            for sequence in malformed
        )
        source = self.directory / "utf8.y"
        source.write_text(
            '#include <utf8.y>\n'
            'int data[128];int bad[8];int guard[8];guard[0]=77;int length;int i;'
            + assignments
            + f'outnum(utf8_encoded_size(data,{len(scalars)}));out(32);'
              f'outnum(utf8_encode(data,{len(scalars)},guard,1));outnum(guard[0]);out(32);'
              f'outnum(utf8_encode(data,{len(scalars)},&data[1],127));out(32);'
              f'length=utf8_encode(data,{len(scalars)},data,128);outnum(length);out(32);'
              'for(i=0;i<length;i++){outnum(data[i]);out(32);}'
              'outnum(utf8_decode(data,length,guard,2));outnum(guard[0]);out(32);'
              'outnum(utf8_decode(data,length,&data[1],127));out(32);'
              'length=utf8_decode(data,length,data,128);outnum(length);out(32);'
              'for(i=0;i<length;i++){outnum(data[i]);out(32);}'
            + rejects
            + 'data[0]=55296;outnum(utf8_encode(data,1,guard,8));outnum(guard[0]);',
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
        self.compile(source)
        native = self.run_native()
        self.assertEqual((vm.returncode, vm.stdout, vm.stderr),
                         (native.returncode, native.stdout, native.stderr))
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"integer overflow", native.stderr)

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
        if self.target == LINUX:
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
              patch("src.native.os.killpg") as terminate):
            child = execute.return_value.__enter__.return_value
            child.pid = 67890
            child.communicate.side_effect = KeyboardInterrupt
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

                def emit_truncated(args):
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
