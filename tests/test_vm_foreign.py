"""Check the VM C ABI against locally compiled shared libraries."""

from io import StringIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from src.artifacts import work_directory
from src.debug_adapter import DebugAdapter
from src.msvc import discover_msvc
from src.native import NativeError, compiler_command, host_target
from src.vm import foreign
from src.vm.runner import ExecutionError, Runner


ROOT = Path(__file__).resolve().parents[1]
_TIMEOUT_SCALE = int(os.environ.get("Y_FFI_TEST_TIMEOUT_SCALE", "1"))
if _TIMEOUT_SCALE < 1:
    raise ValueError("Y_FFI_TEST_TIMEOUT_SCALE must be a positive integer")
_PROJECT_TIMEOUT = 60 * _TIMEOUT_SCALE

C_FIXTURE = """
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#define PUBLIC __declspec(dllexport)
#else
#define PUBLIC __attribute__((visibility("default")))
#endif

static int32_t counter;
PUBLIC int32_t vmffi_counter(void) { return ++counter; }
PUBLIC int32_t vmffi_bias(int32_t value) { return value + 37; }
PUBLIC int64_t vmffi_mixed(int8_t first, uint16_t second, double scale, float term,
                          int64_t large, bool enabled, long extra) {
    return first + second + (int64_t)(scale * term) + large + (enabled ? 128 : 0) + extra;
}
PUBLIC float vmffi_float(float value) { return value; }
PUBLIC double vmffi_double(double value) { return value; }
PUBLIC uint64_t vmffi_u64(uint64_t value) { return value; }
PUBLIC uint8_t vmffi_byte(uint8_t value) { return value; }
PUBLIC bool vmffi_flip(bool value) { return !value; }
PUBLIC void vmffi_reset(void) { counter = 0; }
PUBLIC size_t vmffi_cstr_bytes(const char *text) {
    size_t length = 0;
    while (text[length]) ++length;
    return length;
}
PUBLIC size_t vmffi_utf8_score(const char *text, size_t length, uint8_t extra) {
    size_t score = extra;
    for (size_t index = 0; index < length; ++index)
        score += (index + 1) * (unsigned char)text[index];
    return score;
}
PUBLIC int32_t vmffi_scalar_refs(int32_t *written, const int32_t *source, int32_t *sum,
                                 float *fraction, bool *flag) {
    *written = *source + 10;
    *sum += *source;
    *fraction += 1.5f;
    *flag = !*flag;
    return written == source && written == sum ? 1 : -7;
}
PUBLIC void vmffi_unsigned(uint64_t *bits) { *bits = UINT64_MAX; }
PUBLIC int32_t vmffi_spans(int32_t *output, uint8_t count, const int32_t *input, uint8_t available) {
    if (!count && !available) return 17;
    if (count != available) return -4;
    for (uint8_t index = 0; index < count; ++index)
        output[index] = input[index] + 3 + index;
    return output == input ? 9 : -7;
}
PUBLIC void vmffi_fraction(float *values, size_t count) {
    for (size_t index = 0; index < count; ++index) values[index] *= 2.0f;
}
PUBLIC int32_t vmffi_packed(uint8_t *whole, size_t whole_size, const uint8_t *tail, size_t tail_size) {
    if (whole_size != 3 || tail_size != 2 || whole + 1 != tail) return -1;
    whole[1] = 201;
    return tail[0];
}
PUBLIC int32_t vmffi_literal(const uint8_t *whole, size_t whole_size, const uint8_t *tail, size_t tail_size) {
    return whole_size == 3 && tail_size == 2 && whole + 1 == tail ? tail[0] : -1;
}
PUBLIC int32_t vmffi_packed_edges(uint8_t *whole, size_t whole_size, const uint8_t *tail, uint8_t tail_size) {
    if (tail_size) return -1;
    if (!whole_size) return 11;
    return whole + whole_size == tail ? 19 : -2;
}
"""

Y_FIXTURE = """
extern c i32 add_bias(i32 value) as vmffi_bias;
extern c i64 vmffi_mixed(i8 first, u16 second, real scale, real32 term,
                        i64 large, bool enabled, long extra);
extern c real32 round32(real32 value) as vmffi_float;
extern c f32 bits32(f32 value) as vmffi_float;
extern c real real64(real value) as vmffi_double;
extern c f64 bits64(f64 value) as vmffi_double;
extern c u64 vmffi_u64(u64 value);
extern c bool vmffi_flip(bool value);
extern c i32 vmffi_counter();
extern c void vmffi_reset();

int main() {
    outnum(add_bias(5));
    out(32);
    outnum(vmffi_mixed(enabled=true, term=1.5, first=-3, second=1000,
                      scale=4.0, large=10000000000, extra=-2));
    out(32);
    outnum(round32(1.25) == 1.25);
    out(32);
    outnum(real64(-3.5) == -3.5);
    out(32);
    outnum(bits32(0x7fc00042) == 0x7fc00042);
    out(32);
    outnum(bits64(f64bits(-0.0)) == f64bits(-0.0));
    out(32);
    outnum(bits64(0x7ff8000000000042) == 0x7ff8000000000042);
    out(32);
    outnum(vmffi_u64(-1));
    out(32);
    outnum(vmffi_flip(false));
    out(32);
    outnum(vmffi_flip(true));
    out(32);
    outnum(vmffi_counter());
    vmffi_reset();
    outnum(vmffi_counter());
    return 0;
}
"""


class ForeignVMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = cls.enterClassContext(work_directory("yc vm foreign "))
        source = cls.directory / "fixtures.c"
        source.write_text(C_FIXTURE, encoding="ascii")
        env = None
        try:
            compiler = compiler_command(host_target(), None, dynamic_linux=True)
        except NativeError as error:
            found = discover_msvc() if sys.platform == "win32" else None
            if found is None:
                raise unittest.SkipTest(str(error)) from error
            binary, env = found
            compiler = [binary]
        if Path(compiler[0]).stem.lower() == "cl" and env is None:
            found = discover_msvc()
            if found is not None:
                _, env = found
        cls.compiler, cls.compiler_env = compiler, env
        library_dir = cls.directory / "子目录 空格"
        library_dir.mkdir()
        cls.library = library_dir / ("y_fixture.dll" if sys.platform == "win32" else "liby_fixture.so")
        cls.compile_fixture(source, cls.library)

    @classmethod
    def compile_fixture(cls, source, library):
        if Path(cls.compiler[0]).stem.lower() == "cl":
            command = [*cls.compiler, "/nologo", "/LD", "/O2", str(source), "/link", f"/OUT:{library}"]
        else:
            command = [*cls.compiler, "-shared", "-fPIC", "-O2", str(source), "-o", str(library)]
        compiled = subprocess.run(command, cwd=cls.directory, env=cls.compiler_env, capture_output=True,
                                  timeout=180 * _TIMEOUT_SCALE)
        if compiled.returncode:
            raise AssertionError(compiled.stdout + compiled.stderr)

    def run_cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "main.py"), *map(str, args)],
                                cwd=self.directory, capture_output=True, timeout=90 * _TIMEOUT_SCALE)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result

    def test_call_from_y_and_saved_ir(self):
        source = self.directory / "calls.y"
        source.write_text(Y_FIXTURE, encoding="utf-8")
        artifact = self.directory / "calls.ir"
        expected = b"42 10000001129 1 1 1 1 1 -1 1 0 11"
        vm = self.run_cli("run", "--vm", source, "--vm-library", self.library.relative_to(self.directory))
        self.assertEqual((vm.stdout, vm.stderr), (expected, b""))
        self.run_cli(source, "--target", "ir", "-o", artifact)
        vm = self.run_cli(artifact, "--from-ir", "--vm-library", self.library, "--vm-library", self.library)
        self.assertEqual((vm.stdout, vm.stderr), (expected, b""))
        denied = self.run_cli(artifact, "--from-ir", expected=1)
        self.assertIn(b"requires a native target", denied.stderr)

    def test_debug_adapter_loads_explicit_libraries_and_records_c_calls(self):
        source = self.directory / "debug-foreign.y"
        source.write_text("extern c i32 vmffi_bias(i32 value);\nprintln(vmffi_bias(5));\n", encoding="utf-8")

        class Capture:
            def __init__(self):
                self.messages = []

            def send(self, message):
                self.messages.append(message)

        for external in (False, True):
            with self.subTest(external=external):
                sink = Capture()
                adapter = DebugAdapter(sink)
                adapter.break_on_error = False
                adapter.launch({"program": source.name, "cwd": str(self.directory),
                                "vmLibraries": [str(self.library.relative_to(self.directory))]})
                adapter.runtime_trace({"enabled": True, "external": external})
                saved = Path.cwd()
                try:
                    adapter.execute()
                finally:
                    os.chdir(saved)
                output = "".join(message["body"]["output"] for message in sink.messages
                                 if message.get("event") == "output" and message["body"]["category"] == "stdout")
                self.assertEqual(output, "42\n")
                trace, = [message["body"] for message in sink.messages if message.get("event") == "y/traceFinished"]
                calls = [event for event in trace["events"] if event["kind"] == "foreignCall"]
                self.assertEqual([event["detail"] for event in calls], ["vmffi_bias"] if external else [])
                if external:
                    self.assertGreaterEqual(calls[0]["durationUs"], 0)
                    self.assertNotIn("failed", calls[0])

    @unittest.skipUnless(sys.platform.startswith("linux"), "uses the Linux shared-library dependency search")
    def test_linked_shared_libraries_resolve_one_dependency_symbol_without_ambiguity(self):
        source = self.directory / "linked dependency.c"
        source.write_text(
            '#include <stdint.h>\n'
            'extern int32_t vmffi_bias(int32_t value);\n'
            'int32_t vmffi_dependency_bias(int32_t value) { return vmffi_bias(value); }\n',
            encoding="ascii",
        )
        wrapper = self.library.parent / "libwrapper.so"
        compiled = subprocess.run(
            [*self.compiler, "-shared", "-fPIC", str(source), "-L", str(self.library.parent), "-ly_fixture",
             "-Wl,-rpath,$ORIGIN", "-o", str(wrapper)],
            cwd=self.directory, env=self.compiler_env, capture_output=True, timeout=180 * _TIMEOUT_SCALE,
        )
        self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
        program = self.directory / "linked dependency.ir"
        program.write_text(
            "MOV $0 5\nFCALL c vmffi_bias i32,i32\nOUTNUM EAX\nOUT 32\n"
            "MOV $0 6\nFCALL c vmffi_dependency_bias i32,i32\nOUTNUM EAX\n",
            encoding="ascii",
        )
        for first, second in ((wrapper, self.library), (self.library, wrapper)):
            with self.subTest(first=first):
                result = self.run_cli(program, "--from-ir", "--vm-library", first, "--vm-library", second)
                self.assertEqual((result.stdout, result.stderr), (b"42 43", b""))

    def test_missing_and_ambiguous_libraries_are_reported(self):
        ir = self.directory / "missing.ir"
        ir.write_text("FCALL c vmffi_bias i32,i32\n", encoding="ascii")
        result = self.run_cli(ir, "--from-ir", "--vm-library", self.directory / "missing.dll", expected=1)
        self.assertIn(b"invalid VM library file", result.stderr)
        invalid = self.directory / "invalid.dll"
        invalid.write_bytes(b"invalid shared library contents")
        result = self.run_cli(ir, "--from-ir", "--vm-library", invalid, expected=1)
        self.assertIn(b"could not load VM library", result.stderr)
        second = self.directory / self.library.name
        second.write_bytes(self.library.read_bytes())
        result = self.run_cli(ir, "--from-ir", "--vm-library", self.library, "--vm-library", second, expected=1)
        self.assertIn(b"found in multiple configured libraries", result.stderr)
        ir.write_text("FCALL c vmffi_absent i32\n", encoding="ascii")
        result = self.run_cli(ir, "--from-ir", "--vm-library", self.library, expected=1)
        self.assertIn(b"VM foreign symbol 'vmffi_absent' not found", result.stderr)

    def test_utf8_inputs_preserve_lengths_and_respect_c_string_termination(self):
        source = self.directory / "texts.y"
        source.write_text(
            'extern c size_t zbytes(auto_cstr value) as vmffi_cstr_bytes;\n'
            'extern c size_t counted(auto_utf8 value,u8 extra) as vmffi_utf8_score;\n'
            'extern c size_t explicit(utf8 value,u8 extra) as vmffi_utf8_score;\n'
            'int main() {\n'
            '    text embedded=u8"梨\\0x";\n'
            '    int points[3]=[26792,0,120];\n'
            '    outnum(zbytes(u8"梨🙂")); out(32);\n'
            '    outnum(zbytes("\\u68a8🙂")); out(32);\n'
            '    outnum(zbytes(u8"")); out(32);\n'
            '    outnum(counted(embedded,7)); out(32);\n'
            '    outnum(counted("梨\\0x",7)); out(32);\n'
            '    outnum(explicit(points,3,7));\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8")
        expected = 7 + sum(index * value for index, value in enumerate("梨\0x".encode(), 1))
        vm = self.run_cli("run", "--vm", source, "--vm-library", self.library)
        self.assertEqual((vm.stdout, vm.stderr), (f"7 7 0 {expected} {expected} {expected}".encode(), b""))

        for prefix in ("", "u8"):
            with self.subTest(prefix=prefix):
                source.write_text('extern c size_t zbytes(auto_cstr value) as vmffi_cstr_bytes;\n'
                                  f'outnum(zbytes({prefix}"梨\\0x"));\n', encoding="utf-8")
                rejected = self.run_cli("run", "--vm", source, "--vm-library", self.library, expected=1)
                self.assertIn(b"contains a NUL byte in a C string", rejected.stderr)

    def test_rejects_unsupported_abi_and_invalid_cells(self):
        for ir, diagnostic in (
            ("FCALL cpp vmffi_bias i32,i32\n", "requires a fixed-arity extern c function"),
            ("FCALL c vmffi_bias i32,i32,...,i32\n", "requires a fixed-arity extern c function"),
            ("FCALL c vmffi_bias ptr\n", "unsupported VM ABI type ptr"),
            ("FCALL c vmffi_bias cstr\n", "unsupported VM ABI type cstr"),
            ("MOV $0 256\nFCALL c vmffi_byte u8,u8\n", "argument 1 is outside the range of u8"),
            ("MOV $0 -1\nFCALL c vmffi_flip bool,bool\n", "argument 1 is outside the range of bool"),
            ("MOV $0 4294967296\nFCALL c vmffi_float f32,f32\n", "argument 1 is outside the range of f32 bits"),
            ("MOV EBP 100000\nFCALL c vmffi_bias i32,i32\n", "arguments are outside the Y stack frame"),
            ("MOV $0 100000\nMOV $1 1\nFCALL c vmffi_cstr_bytes size_t,cstr\n",
             "text slice is outside Y memory"),
            ("MOV $0 5\nMOV $1 1\nMOV $5 55296\nFCALL c vmffi_cstr_bytes size_t,cstr\n",
             "is not valid Unicode text"),
            ("MOV $0 12345\nMOV $1 -1\nFCALL c vmffi_cstr_bytes size_t,literal_cstr\n",
             "has an invalid text handle"),
            ("FCALL c vmffi_bias i32,i32\nFCALL c vmffi_bias f64,f64\n", "conflicting C signatures"),
        ):
            with self.subTest(ir=ir), self.assertRaisesRegex(ExecutionError, diagnostic):
                Runner(verbose=False, foreign_libraries=(self.library,)).RUN(ir)

    def test_scalar_references_copy_back_preserve_aliases_and_match_from_saved_ir(self):
        source = self.directory / "scalar references.y"
        source.write_text(
            'extern c i32 feedback(out_i32 written,in_i32 source,inout_i32 sum,'
            'inout_real32 fraction,inout_boolean flag) as vmffi_scalar_refs;\n'
            'extern c void write_bits(out_u64 value) as vmffi_unsigned;\n'
            'int main() {\n'
            '    int written=-100; int given=4; int running=7;\n'
            '    real fraction=0.25; bool flag=false;\n'
            '    println(feedback(&written,&given,&running,&fraction,&flag));\n'
            '    println(written); println(given); println(running); println(fraction); println(flag);\n'
            '    int shared=4;\n'
            '    println(feedback(&shared,&shared,&shared,&fraction,&flag));\n'
            '    println(shared); println(fraction); println(flag);\n'
            '    int bits=0; write_bits(&bits); println(bits);\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8")
        expected = b"-7\n14\n4\n11\n1.75\ntrue\n1\n28\n3.25\nfalse\n-1\n"
        self.assertEqual(self.run_cli("run", "--vm", source, "--vm-library", self.library).stdout, expected)
        intermediate = self.directory / "scalar references.ir"
        self.run_cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(self.run_cli(intermediate, "--from-ir", "--vm-library", self.library).stdout, expected)

    def test_scalar_references_validate_every_operand_before_calling_a_library(self):
        cases = (
            ("MOV $0 100000\nFCALL c vmffi_bias i32,out_i32\n", "reference is outside Y memory"),
            ("MOV $0 12\nMOV $12 256\nFCALL c vmffi_bias i32,inout_u8\n", "argument 1 is outside the range of u8"),
            ("MOV $0 12\nMOV $1 12\nFCALL c vmffi_bias i32,out_i32,in_i64\n", "must have the same scalar type"),
            ("FCALL c vmffi_bias i32,out_ptr\n", "unsupported VM reference type out_ptr"),
        )
        for ir, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic), patch.object(foreign.ForeignBindings, "_resolve") as resolve:
                with self.assertRaisesRegex(ExecutionError, diagnostic):
                    Runner(verbose=False, foreign_libraries=(self.library,)).RUN(ir)
                resolve.assert_not_called()

    def test_c_spans_preserve_slice_bounds_exact_aliases_and_native_element_widths(self):
        source = self.directory / "typed slices.y"
        source.write_text(
            'extern c i32 spans(array_out_i32_count_u8 result,array_in_i32_count_u8 input) as vmffi_spans;\n'
            'extern c void double_values(array_inout_real32 input) as vmffi_fraction;\n'
            'int main() {\n'
            '    int input[6]=[99,4,7,10,12,88];\n'
            '    int output[6]=[91,92,93,94,95,96];\n'
            '    println(spans(output[1:4],input[2:5]));\n'
            '    for(auto value in output) { println(value); }\n'
            '    println(spans(output[1:4],output[1:4]));\n'
            '    for(auto value in output) { println(value); }\n'
            '    println(spans(output[2:2],input[2:2]));\n'
            '    for(auto value in input) { println(value); }\n'
            '    real fractions[4]=[1.25,-0.0,0.5,99.0];\n'
            '    double_values(fractions[:3]);\n'
            '    println(fractions[0]); println(fractions[2]); println(fractions[3]);\n'
            '    bool signed_zero=real_bits(fractions[1])==0x8000000000000000;\n'
            '    println(signed_zero);\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8")
        expected = b"-7\n91\n10\n14\n17\n95\n96\n9\n91\n13\n18\n22\n95\n96\n17\n99\n4\n7\n10\n12\n88\n2.5\n1\n99\ntrue\n"
        self.assertEqual(self.run_cli("run", "--vm", source, "--vm-library", self.library).stdout, expected)
        intermediate = self.directory / "typed slices.ir"
        self.run_cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(self.run_cli(intermediate, "--from-ir", "--vm-library", self.library).stdout, expected)

    def test_c_spans_reject_partial_overlap_invalid_counts_and_bad_cells_before_invocation(self):
        checks = (
            (
                "MOV $0 10\nMOV $1 4\nMOV $2 12\nMOV $3 4\nFCALL c vmffi_spans i32,span_out_i32,span_in_i32\n",
                "overlapping foreign buffers",
            ),
            (
                "MOV $0 10\nMOV $1 1\nMOV $2 10\nFCALL c vmffi_spans i32,span_out_i32,in_i32\n",
                "overlapping foreign buffers",
            ),
            ("MOV $0 99999\nMOV $1 2\nFCALL c vmffi_spans i32,span_in_i32\n", "buffer is outside Y memory"),
            (
                "MOV $0 12\nMOV $1 256\nFCALL c vmffi_spans i32,span_out_i32_count_u8\n",
                "argument 1 length is outside the range of u8",
            ),
            (
                "MOV $0 12\nMOV $1 256\nMOV $12 256\nFCALL c vmffi_spans i32,span_in_u8_count_u8\n",
                "argument 1 length is outside the range of u8",
            ),
            (
                "MOV $0 12\nMOV $1 2\nMOV $13 256\nFCALL c vmffi_spans i32,span_in_u8\n",
                "argument 1 element 1 is outside the range of u8",
            ),
        )
        for ir, diagnostic in checks:
            with self.subTest(diagnostic=diagnostic), patch.object(foreign.ForeignBindings, "_resolve") as resolve:
                with self.assertRaisesRegex(ExecutionError, diagnostic):
                    Runner(verbose=False, foreign_libraries=(self.library,)).RUN(ir)
                resolve.assert_not_called()

    def test_packed_spans_share_overlapping_memory_and_preserve_static_utf8_bytes(self):
        source = self.directory / "packed spans.y"
        source.write_text(
            'extern c i32 mutate(packed_span_inout_u8 whole,packed_span_in_u8 tail) as vmffi_packed;\n'
            'extern c i32 read_literal(packed_span_in_u8 whole,packed_span_in_u8 tail) as vmffi_literal;\n'
            'result::Status main() {\n'
            '    using auto buffer=bytes::with_capacity(6)?;\n'
            '    buffer.append([88,20,0,30,99])?;\n'
            '    let middle=buffer.view().slice(1,3)?;\n'
            '    let tail=middle.slice(1,2)?;\n'
            '    println(mutate(middle,tail));\n'
            '    println(buffer.view().get(0)?); println(buffer.view().get(1)?);\n'
            '    println(buffer.view().get(2)?); println(buffer.view().get(3)?); println(buffer.view().get(4)?);\n'
            '    buffer.append_text("🍐")?;\n'
            '    println(buffer.size());\n'
            '    let literal=b"\\0\\xffX";\n'
            '    println(read_literal(literal,literal.slice(1,2)?));\n'
            '    return result::success();\n'
            '}\n',
            encoding="utf-8")
        expected = b"201\n88\n20\n201\n30\n99\n9\n255\n"
        self.assertEqual(self.run_cli("run", "--vm", source, "--vm-library", self.library).stdout, expected)
        intermediate = self.directory / "packed spans.ir"
        self.run_cli(source, "--target", "ir", "-o", intermediate)
        self.assertEqual(self.run_cli(intermediate, "--from-ir", "--vm-library", self.library).stdout, expected)

    def test_packed_span_errors_release_pins_before_buffer_cleanup(self):
        source = self.directory / "packed errors.y"
        declarations = (
            'extern c i32 mutate(packed_span_inout_u8 whole,packed_span_in_u8 tail) as vmffi_packed;\n'
            'result::Status main() {\n'
        )
        source.write_text(
            declarations + '    let literal=b"ABC";\n    println(mutate(literal,literal.slice(1,2)?));\n'
            '    return result::success();\n}\n',
            encoding="utf-8")
        readonly = self.run_cli("run", "--vm", source, "--vm-library", self.library, expected=1)
        self.assertIn(b"packed byte span is read-only", readonly.stderr)

        source.write_text(
            declarations
            + '    using auto owner=bytes::allocate(3)?;\n'
            '    auto stale=bytes::allocate(2)?; let prior=stale.view(); stale.close();\n'
            '    println(mutate(owner.view(),prior));\n    return result::success();\n}\n',
            encoding="utf-8")
        missing = self.run_cli("run", "--vm", source, "--vm-library", self.library, expected=1)
        self.assertIn(b"packed byte span is unavailable", missing.stderr)
        self.assertNotIn(b"BufferError", missing.stderr)
        self.assertNotIn(b"Traceback", missing.stderr)

    def test_packed_span_empty_views_and_end_offsets_preserve_count_and_aliases(self):
        source = self.directory / "packed edges.y"
        source.write_text(
            'extern c i32 check(packed_span_inout_u8 whole,packed_span_in_u8_count_u8 tail) as vmffi_packed_edges;\n'
            'result::Status main() {\n'
            '    using auto bytes=bytes::with_capacity(0)?;\n'
            '    println(check(bytes.view(),b""));\n'
            '    bytes.append([3,4,5])?;\n'
            '    let span=bytes.view();\n'
            '    println(check(span,span.slice(3,0)?));\n'
            '    return result::success();\n'
            '}\n', encoding="utf-8")
        self.assertEqual(self.run_cli("run", "--vm", source, "--vm-library", self.library).stdout, b"11\n19\n")

        source.write_text(
            'extern c i32 check(packed_span_inout_u8 whole,packed_span_in_u8_count_u8 tail) as vmffi_packed_edges;\n'
            'result::Status main() {\n'
            '    using auto owner=bytes::with_capacity(0)?;\n'
            f'    println(check(owner.view(),b"{"X" * 256}"));\n'
            '    return result::success();\n'
            '}\n', encoding="utf-8")
        failed = self.run_cli("run", "--vm", source, "--vm-library", self.library, expected=1)
        self.assertIn(b"argument 2 length is outside the range of u8", failed.stderr)
        self.assertNotIn(b"BufferError", failed.stderr)

    def test_library_state_survives_calls_and_is_released_between_executions(self):
        output = StringIO()
        runner = Runner(verbose=False, stdout=output, foreign_libraries=(self.library,))
        ir = "FCALL c vmffi_counter i32\nOUTNUM EAX\n" * 2
        with patch.object(foreign, "_release", wraps=foreign._release) as release:
            runner.RUN(ir)
            self.assertEqual(output.getvalue(), "12")
            runner.RUN(ir)
            self.assertEqual(release.call_count, 2)
        if sys.platform == "win32":
            self.assertEqual(output.getvalue(), "1212")

    def test_using_a_shared_library_from_a_y_module_and_worker(self):
        project = self.directory / "wrapper"
        project.mkdir()
        (project / "yproject.toml").write_text(
            '[project]\nname="vmffi"\nsource="main.y"\n[modules]\nnumbers="numbers.y"\n',
            encoding="utf-8")
        (project / "numbers.y").write_text('extern c i32 vmffi_bias(i32 value);\n'
                                           'export int bias(int value) { return vmffi_bias(value); }\n',
                                           encoding="utf-8")
        source = project / "main.y"
        source.write_text(
            '#include <thread.y>\n'
            'import numbers as nums;\n'
            'int worker(int value) { return nums::bias(value); }\n'
            'int main() {\n'
            '    int result[1];\n'
            '    int handle=thread_start(&worker,5);\n'
            '    if(thread_join(handle,result)!=0) { return 1; }\n'
            '    outnum(result[0]);\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8")
        vm = self.run_cli("run", "--vm", source, "--vm-library", self.library)
        self.assertEqual((vm.stdout, vm.stderr), (b"42", b""))

    def test_vm_library_is_an_execution_only_option(self):
        source = self.directory / "check.y"
        source.write_text("out(65);\n", encoding="ascii")
        for option in ("--check", "--target=native", "--target=ir"):
            with self.subTest(option=option):
                result = self.run_cli(source, option, "--vm-library", self.library, expected=2)
                self.assertIn(b"--vm-library requires VM execution", result.stderr)

    def test_artifacts_cannot_replace_a_selected_library(self):
        source = self.directory / "artifacts.y"
        source.write_text("out(65);\n", encoding="ascii")
        original = self.library.read_bytes()
        for option in ("-o", "--coverage", "--profile-source"):
            with self.subTest(option=option):
                result = self.run_cli("run", "--vm", source, "--vm-library", self.library,
                                      option, self.library, expected=1)
                self.assertIn(b"output path would overwrite the input", result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(self.library.read_bytes(), original)

    def test_coverage_records_the_failed_foreign_call_without_later_statements(self):
        source = self.directory / "unavailable symbol.y"
        source.write_text(
            'extern c i32 not_exported() as vmffi_no_such_export;\n'
            'int main() {\n'
            '    println(17);\n'
            '    println(not_exported());\n'
            '    println(29);\n'
            '    return 0;\n'
            '}\n', encoding="utf-8",
        )
        report = self.directory / "unavailable symbol.info"
        result = self.run_cli("run", "--vm", source, "--vm-library", self.library, "--coverage", report, expected=1)
        self.assertEqual(result.stdout, b"17\n")
        self.assertIn(b"symbol 'vmffi_no_such_export' not found", result.stderr)
        self.assertIn("DA:3,1\nDA:4,1\nDA:5,0\nDA:6,0\n", report.read_text(encoding="utf-8"))

    def test_project_tests_forward_relative_library_and_merge_coverage(self):
        project = self.directory / "with tests"
        project.mkdir()
        source = project / "main.y"
        source.write_text('extern c i32 vmffi_bias(i32 value);\n'
                          'extern c i32 vmffi_counter();\n'
                          'int main() {\n'
                          '    outnum(vmffi_bias(5));\n'
                          '    out(32);\n'
                          '    outnum(vmffi_counter());\n'
                          '    outnum(vmffi_counter());\n'
                          '    return 0;\n'
                          '}\n', encoding="utf-8")
        (project / "yproject.toml").write_text(
            '[project]\nname="vmffi_tests"\nsource="main.y"\n'
            f'[tests.first]\nsource="main.y"\ntarget="vm"\nstdout="42 12"\ntimeout={_PROJECT_TIMEOUT}\n'
            f'[tests.second]\nsource="main.y"\ntarget="vm"\nstdout="42 12"\ntimeout={_PROJECT_TIMEOUT}\n',
            encoding="utf-8")
        report = project / "coverage.info"
        junit = project / "junit.xml"
        args = ("test", "--project", project, "--jobs", "2", "--json",
                "--vm-library", self.library.relative_to(self.directory))
        result = self.run_cli(*args, "--coverage", report, "--junit", junit)
        statuses = [(entry["name"], entry["passed"]) for entry in json.loads(result.stdout)]
        self.assertEqual(statuses, [("first", True), ("second", True)])
        self.assertIn(f"SF:{source}\n", report.read_text(encoding="utf-8"))
        self.assertIn("DA:6,2\nDA:7,2\n", report.read_text(encoding="utf-8"))
        self.assertIn('tests="2"', junit.read_text(encoding="utf-8"))
        original = self.library.read_bytes()
        for option in ("--coverage", "--junit"):
            with self.subTest(option=option):
                result = self.run_cli(*args, option, self.library, expected=1)
                self.assertIn(b"report would overwrite a project input", result.stderr)
                self.assertEqual(self.library.read_bytes(), original)

    def test_project_watch_reruns_when_selected_library_appears_is_replaced_or_disappears(self):
        project = self.directory / "watch project"
        project.mkdir()
        (project / "main.y").write_text('extern c i32 vmffi_bias(i32 value);\noutnum(vmffi_bias(5));\n',
                                        encoding="utf-8")
        (project / "yproject.toml").write_text(
            f'[tests.watch]\nsource="main.y"\nstdout="42"\ntimeout={_PROJECT_TIMEOUT}\n', encoding="utf-8",
        )

        caller = self.directory / "caller"
        caller.mkdir()
        libraries = caller / "binary inputs"
        libraries.mkdir()
        selected = libraries / self.library.name
        changed_source = caller / "replacement.c"
        changed_source.write_text(C_FIXTURE.replace("return value + 37;", "return value + 44;"), encoding="ascii")
        replacement = libraries / f"replacement{self.library.suffix}"
        self.compile_fixture(changed_source, replacement)
        original = libraries / f"original{self.library.suffix}"
        original.write_bytes(self.library.read_bytes())

        command = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), "test", "--project", str(project),
                   "--watch", "--json", "--vm-library", str(selected.relative_to(caller))]
        process = subprocess.Popen(command, cwd=caller, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8")
        updates = Queue()

        def receive():
            for line in process.stdout:
                updates.put(json.loads(line)[0])
            updates.put(None)

        def next_result(phase):
            try:
                result = updates.get(timeout=20 * _TIMEOUT_SCALE)
            except Empty:
                self.fail(f"test watcher did not report a result {phase}")
            if result is None:
                self.fail(f"test watcher exited: {process.stderr.read()}")
            return result

        reader = Thread(target=receive, daemon=True)
        reader.start()
        try:
            self.assertIn("invalid VM library file", "\n".join(next_result("before creating the library")["failures"]))
            original.replace(selected)
            self.assertTrue(next_result("after creating the library")["passed"])
            replacement.replace(selected)
            self.assertIn("got '49'", "\n".join(next_result("after replacing the library")["failures"]))
            selected.unlink()
            self.assertIn("invalid VM library file", "\n".join(next_result("after removing the library")["failures"]))
        finally:
            process.terminate()
            process.wait(timeout=10 * _TIMEOUT_SCALE)
            reader.join(timeout=5)
            process.stdout.close()
            process.stderr.close()
