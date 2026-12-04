"""Check source locations from the public compiler command."""

from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from src.cli import compile_source, save_ir
from src import Compile_tree
from src.Construct_tree import Compiler
from src.runner import Runner


ROOT = Path(__file__).resolve().parents[1]


class ParseIsolationTests(unittest.TestCase):

    def test_scope_index_preserves_lookup_order(self):
        from src.token_ana import varea, y_token

        root = varea(None)
        child = root.new_area(False)
        sibling = root.new_area(False)
        outer = y_token(name="value")
        inner = y_token(name="value")
        child.append_var(inner)
        child.append_var(y_token(name="value"))
        root.append_var(outer)
        self.assertIs(root.find_token("value"), outer)
        self.assertIs(child.find_token("value"), inner)
        self.assertIs(sibling.find_token("value"), outer)
        self.assertIsNone(child.find_token("missing"))

    def test_reused_grammar_keeps_matches_local_to_each_source(self):
        compiler = Compiler()
        with redirect_stdout(None):
            compiler.construct_componets(ROOT / "src" / "Config.txt")
            first_ok, first = compiler.Complie_file("out(65);")
            second_ok, second = compiler.Complie_file("out(66);")
        self.assertTrue(first_ok and second_ok)
        output = io.StringIO()
        with redirect_stdout(output):
            runner = Runner(verbose=False)
            runner.RUN(first)
            runner.RUN(second)
        self.assertEqual(output.getvalue(), "AB")

    def test_failed_lowering_does_not_leak_method_or_parameter_state(self):
        compiler = Compiler()
        with redirect_stdout(None):
            compiler.construct_componets(ROOT / "src" / "Config.txt")
            with self.assertRaisesRegex(ValueError, "undefined type 'Missing'"):
                compiler.Complie_file("class Bad{int n;void broken(Missing m){n=1;}};")
            self.assertFalse(Compile_tree._in_method())
            self.assertFalse(Compile_tree.in_parameters())
            ok, ir = compiler.Complie_file("int data[2];data[0]=65;out(data[0]);")
        self.assertTrue(ok)
        output = io.StringIO()
        with redirect_stdout(output):
            Runner(verbose=False).RUN(ir)
        self.assertEqual(output.getvalue(), "A")

    def test_concurrent_compilations_keep_call_and_parameter_state_separate(self):
        with tempfile.TemporaryDirectory(prefix="yc concurrent ") as temporary:
            directory = Path(temporary)
            sources = []
            for name, number in (("Alpha", 65), ("Beta", 66)):
                source = directory / f"{name}.y"
                source.write_text(
                    f"class {name}{{int value;void put(int n){{this.store(n);}}"
                    "void store(int n){this.value=n;}};"
                    f"{name} obj;obj.put({number});out(obj.value);",
                    encoding="utf-8",
                )
                sources.append(source)
            both_in_method = Barrier(2)
            lower = Compile_tree.Complie

            def wait_in_method(name, rule, operands, children, area, **options):
                result = lower(name, rule, operands, children, area, **options)
                if name == "FUNCNAME" and operands == ["put"]:
                    both_in_method.wait(timeout=10)
                return result

            with patch("src.Compile_tree.Complie", side_effect=wait_in_method), ThreadPoolExecutor(2) as pool:
                programs = list(pool.map(compile_source, sources))
        output = io.StringIO()
        with redirect_stdout(output):
            for program in programs:
                Runner(verbose=False).RUN(program)
        self.assertEqual(output.getvalue(), "AB")


class DebuggerTests(unittest.TestCase):
    def test_vm_profile_reports_program_counters_without_mixing_stdout(self):
        with tempfile.TemporaryDirectory(prefix="yc profile mode ") as temporary:
            folder = Path(temporary)
            script = folder / "test.ir"
            script.write_text("ALLOC 8\nMOV %4 67\nOUT %4\nEXIT 7\n", encoding="utf-8")
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(script), "--from-ir"]
            result = subprocess.run([*driver, "--profile"], cwd=folder,
                                    capture_output=True, timeout=15)
            self.assertEqual((result.returncode, result.stdout), (7, b"C"), result.stderr)
            self.assertEqual(json.loads(result.stderr), {
                "total_instructions": 4,
                "instruction_counts": {"ALLOC": 1, "MOV": 1, "OUT": 1, "EXIT": 1},
                "max_stack_depth": 9,
            })
            rejected = subprocess.run([*driver, "--profile", "--check"], cwd=folder,
                                      capture_output=True, timeout=15)
            self.assertEqual(rejected.returncode, 2)
            unprofiled = subprocess.run(driver, cwd=folder, capture_output=True, timeout=15)
            self.assertEqual((unprofiled.returncode, unprofiled.stdout, unprofiled.stderr),
                             (7, b"C", b""))

    def test_debugger_until_breaks_once_and_leaves_persistent_breakpoints(self):
        with tempfile.TemporaryDirectory(prefix="yc until ") as temporary:
            folder = Path(temporary)
            program = folder / "loop.ir"
            program.write_text(
                "MOV %8 3\nOUT 65\nSUB %8 1\nGREATER %8 0\nJPNIF -3\nEXIT 0\n",
                encoding="ascii",
            )
            script = folder / "debug.txt"
            script.write_text("until 7\nbreak 5\nuntil 1\ncontinue\ncontinue\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"),
                 program, "--from-ir", "--debug", "--debug-commands", script],
                cwd=folder, capture_output=True, timeout=15)
            self.assertEqual((result.returncode, result.stdout), (0, b"AAA"), result.stderr)
            self.assertIn(b"breakpoint 7 is outside the IR", result.stderr)
            self.assertEqual(re.findall(rb"Break at instruction (\d+)", result.stderr), [b"0", b"1", b"5"])

    def test_debugger_script_leaves_program_input_and_output_separate(self):
        with tempfile.TemporaryDirectory(prefix="yc debugger ") as temporary:
            directory = Path(temporary)
            program = directory / "test.ir"
            commands = directory / "debug.txt"
            program.write_text("// comment\nIN EAX\nMOV %12 EAX\nOUT EAX\nEXIT 7\n", encoding="utf-8")
            commands.write_text("mem wrong\nbreak 3\nlist\nbreakpoints\nnext\nmem 12 1\nperf\ncontinue\ncontinue\n",
                                encoding="utf-8-sig")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                 "--from-ir", "--breakpoint", "1", "--debug-commands", str(commands)],
                input="Q", text=True, encoding="utf-8", capture_output=True, timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (7, "Q"), result.stderr)
        self.assertIn("Break at instruction 1: MOV", result.stderr)
        self.assertIn("Break at instruction 2: OUT", result.stderr)
        self.assertIn("Break at instruction 3: EXIT", result.stderr)
        self.assertIn("[12] = 81", result.stderr)
        self.assertIn("'total_instructions': 2", result.stderr)
        self.assertIn("Usage: mem [address] [count]", result.stderr)
        self.assertIn(">      1  MOV %12 EAX", result.stderr)
        self.assertIn("Breakpoints: 1 3", result.stderr)

    def test_debugger_ignores_selected_number_of_function_breakpoint_hits(self):
        with tempfile.TemporaryDirectory(prefix="yc skip hits ") as temporary:
            directory = Path(temporary)
            source = directory / "count.y"
            commands = directory / "commands.txt"
            source.write_text(
                "int tick(int value){return value+1;}\n"
                "int i;int total;total=0;for(i=0;i<4;i++){total=total+tick(i);}outnum(total);\n",
                encoding="utf-8",
            )
            commands.write_text(
                "print value\nignore tick 2\ncontinue\nprint value\ncontinue\n", encoding="utf-8")
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            result = subprocess.run(
                [*driver, str(source), "--breakpoint", "tick", "--debug-commands", str(commands),
                 "-o", str(directory / "count.ir")],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (0, "10"), result.stderr)
        self.assertEqual(result.stderr.count("Break at instruction"), 2)
        self.assertRegex(result.stderr, r"value \[\d+\] = 0")
        self.assertRegex(result.stderr, r"value \[\d+\] = 3")

    def test_conditional_breakpoints_check_block_variables_and_ignore_only_true_hits(self):
        with tempfile.TemporaryDirectory(prefix="yc conditional break ") as temporary:
            directory = Path(temporary)
            source = directory / "name if local.y"
            ir = directory / "debug.ir"
            commands = directory / "commands.txt"
            source.write_text(
                "int threshold[1];threshold[0]=3;\n"
                "int tick(int n){\n"
                "  int score;score=50;\n"
                "  if(n>=0){\n"
                "    int score;score=n+1;\n"
                "    outnum(score);\n"
                "  }\n"
                "  return score;\n"
                "}\n"
                "int i;for(i=0;i<5;i++){tick(i);}\n",
                encoding="utf-8",
            )
            target = f"{source.name}:6"
            commands.write_text(
                f"break {target}\n"
                f"break {target} if score ~~ 3\n"
                f"break {target} if score>=threshold[0]\n"
                "breakpoints\n"
                f"ignore {target} 1\n"
                "continue\nprint score\n"
                f"break {target} if missing != 0\n"
                "continue\nprint score\n"
                f"delete {target}\ncontinue\n",
                encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            generated = subprocess.run(
                [*driver, source, "--target", "ir", "--debug-symbols", "-o", ir],
                capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(generated.returncode, 0, generated.stderr)
            for program, options in ((source, ("-o", directory / "from-source.ir")),
                                      (ir, ("--from-ir",))):
                with self.subTest(program=program):
                    result = subprocess.run(
                        [*driver, program, *options, "--debug", "--debug-commands", commands],
                        capture_output=True, text=True, encoding="utf-8", timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, "12345"), result.stderr)
                    self.assertEqual(result.stderr.count("Break at instruction"), 3)
                    self.assertIn("Expected a breakpoint condition", result.stderr)
                    self.assertIn("if score >= threshold[0]", result.stderr)
                    self.assertRegex(result.stderr, r"score \[\d+\] = 4")
                    self.assertRegex(result.stderr, r"score \[\d+\] = 5")
                    self.assertIn("Breakpoint condition could not be evaluated: Unknown debug variable 'missing'.",
                                  result.stderr)

    def test_debugger_can_show_nested_function_return_positions(self):
        with tempfile.TemporaryDirectory(prefix="yc debugger ") as temporary:
            directory = Path(temporary)
            source = directory / "test.y"
            ir = directory / "test.ir"
            commands = directory / "debug.txt"
            source.write_text('int inner(int n){out(n);return n;}\n'
                              'int outer(int n){return inner(n);}\nouter(65);\n', encoding="utf-8")
            yc = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            result = subprocess.run([*yc, str(source), "--target", "ir", "-o", str(ir)],
                                    capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            instruction = next(i for i, line in enumerate(ir.read_text(encoding="utf-8").splitlines())
                               if line.startswith("OUT "))
            commands.write_text("backtrace\ncontinue\n", encoding="utf-8")
            result = subprocess.run([*yc, str(ir), "--from-ir", "--breakpoint", str(instruction),
                                     "--debug-commands", str(commands)],
                                    capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual((result.returncode, result.stdout), (0, "A"), result.stderr)
        self.assertIn(f"#0 IR instruction {instruction}", result.stderr)
        self.assertIn("#1 return to IR instruction", result.stderr)
        self.assertIn("#2 return to IR instruction", result.stderr)

    def test_debugger_breaks_on_qualified_method_and_resolves_callers(self):
        with tempfile.TemporaryDirectory(prefix="yc debugger ") as temporary:
            directory = Path(temporary)
            source = directory / "test.y"
            commands = directory / "debug.txt"
            source.write_text('class Counter{int value;void put(int n){value=n;}};\n'
                              'Counter m;m.put(65);out(m.value);\n', encoding="utf-8")
            commands.write_text("backtrace\ncontinue\n", encoding="utf-8")
            yc = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            result = subprocess.run(
                [*yc, str(source), "-o", str(directory / "test.ir"), "--breakpoint", "Counter.put",
                 "--debug-commands", str(commands)],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual((result.returncode, result.stdout), (0, "A"), result.stderr)
            self.assertIn("[Counter.put]", result.stderr)
            self.assertRegex(result.stderr, r"#0 IR instruction \d+ \[Counter\.put\]")
            rejected = subprocess.run(
                [*yc, str(source), "--breakpoint", "Counter.missing"],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("unknown debug function 'Counter.missing'", rejected.stderr)

    def test_runtime_fault_backtrace_preserves_program_streams(self):
        with tempfile.TemporaryDirectory(prefix="yc fault ") as temporary:
            directory = Path(temporary)
            source = directory / "fault.y"
            source.write_text(
                "class Calculator{int divide(int n){return 4/n;}};"
                "int from_user(int n){Calculator calc;return calc.divide(n);}"
                "out(65);from_user(0);",
                encoding="utf-8",
            )
            command = [sys.executable, "-X", "utf8", str(ROOT / "main.py"),
                       str(source), "-o", str(directory / "fault.ir")]
            result = subprocess.run([*command, "--backtrace-on-error"], input="unused",
                                    capture_output=True, text=True, encoding="utf-8", timeout=15)
            baseline = subprocess.run(command, input="unused", capture_output=True,
                                      text=True, encoding="utf-8", timeout=15)
        self.assertEqual((result.returncode, result.stdout), (1, "A"), result.stderr)
        self.assertEqual((baseline.returncode, baseline.stdout), (1, "A"), baseline.stderr)
        self.assertEqual(result.stderr.splitlines()[0], baseline.stderr.strip())
        self.assertIn("division by zero", result.stderr)
        self.assertRegex(result.stderr, r"#0 IR instruction \d+ \[Calculator\.divide\]")
        self.assertRegex(result.stderr, r"#1 return to IR instruction \d+ \[from_user\]")
        self.assertNotIn("debug>", result.stderr)

    def test_runtime_backtrace_reports_source_and_exported_ir_locations(self):
        with tempfile.TemporaryDirectory(prefix="yc trace locations ") as temporary:
            directory = Path(temporary)
            included = directory / "math.y"
            source = directory / "failure.y"
            exported = directory / "symbols.ir"
            included.write_text(
                "int divide(int n){\n    int divisor;divisor=n;\n    return 4/divisor;\n}\n",
                encoding="utf-8",
            )
            source.write_text(
                '#include "math.y"\nint parent(int n){\n    return divide(n);\n}\n'
                'out(65);\nparent(0);\n',
                encoding="utf-8",
            )
            command = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            export = subprocess.run(
                [*command, str(source), "--target", "ir", "--debug-symbols", "-o", str(exported)],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(export.returncode, 0, export.stderr)
            for args in ([str(source), "-o", str(directory / "direct.ir")],
                         [str(exported), "--from-ir"]):
                result = subprocess.run(
                    [*command, *args, "--backtrace-on-error"],
                    capture_output=True, text=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual((result.returncode, result.stdout), (1, "A"), result.stderr)
                frames = result.stderr.splitlines()
                self.assertIn(f"[divide] ({included}:3)", frames[1])
                self.assertIn(f"[parent] ({source}:3)", frames[2])
                self.assertTrue(frames[3].endswith(f"({source}:6)"), result.stderr)

    def test_worker_fault_backtrace_shows_source_without_synthetic_caller(self):
        with tempfile.TemporaryDirectory(prefix="yc thread trace ") as temporary:
            directory = Path(temporary)
            source = directory / "thread-trace.y"
            exported = directory / "thread-trace.ir"
            source.write_text(
                '#include <thread.y>\n'
                'int divide(int n){\n    return 4/n;\n}\n'
                'int worker(int n){\n    return divide(n);\n}\n'
                'Thread task;task.init();task.start(&worker,0);int result[1];'
                'outnum(task.join(result));\n', encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            export = subprocess.run(
                [*driver, str(source), "--target", "ir", "--debug-symbols", "-o", str(exported)],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(export.returncode, 0, export.stderr)
            for args in ([str(source), "-o", str(directory / "workspace.ir")],
                         [str(exported), "--from-ir"]):
                result = subprocess.run(
                    [*driver, *args, "--backtrace-on-error"],
                    capture_output=True, text=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual((result.returncode, result.stdout), (0, "-2"), result.stderr)
                self.assertIn("division by zero", result.stderr)
                self.assertIn(f"[divide] ({source}:3)", result.stderr)
                self.assertIn(f"[worker] ({source}:6)", result.stderr)
                self.assertNotIn("#2", result.stderr)

    def test_debugger_prints_named_scalar_values_in_source_and_ir(self):
        with tempfile.TemporaryDirectory(prefix="yc debug locals ") as temporary:
            directory = Path(temporary)
            program = directory / "data.y"
            program.write_text(
                "int value;value=12;int outside;outside=9;"
                "class Expert{int add(int value){return value+outside;}};"
                "Expert obj;outnum(obj.add(4));", encoding="utf-8",
            )
            cmd = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            ir = directory / "data.ir"
            saved = subprocess.run([*cmd, str(program), "--target", "ir", "--debug-symbols",
                                    "-o", str(ir)], capture_output=True, timeout=15)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            commands = directory / "debug.txt"
            commands.write_text("print value\nprint outside\nprint missing\ncontinue\n", encoding="utf-8")
            options = ["--breakpoint", "Expert.add", "--debug-commands", str(commands)]
            for input_args in ([str(program), "-o", str(directory / "live.ir")],
                               [str(ir), "--from-ir"]):
                result = subprocess.run([*cmd, *input_args, *options],
                                        capture_output=True, timeout=15)
                self.assertEqual((result.returncode, result.stdout), (0, b"13"), result.stderr)
                self.assertRegex(result.stderr, rb"\bvalue \[\d+\] = 4\b")
                self.assertRegex(result.stderr, rb"\boutside \[\d+\] = 9\b")
                self.assertIn(b"Unknown debug variable 'missing'.", result.stderr)

    def test_debugger_resolves_shadowed_block_values_in_source_and_saved_ir(self):
        with tempfile.TemporaryDirectory(prefix="yc debug block ") as temporary:
            directory = Path(temporary)
            program = directory / "blocks.y"
            program.write_text(
                "int value=9;\nvoid probe(){\n int value=2;\n if(1==1){\n"
                "  int value=11;\n  int row[2];\n  row[1]=12;\n  outnum(value);\n"
                "  if(1==1){\n   int value=22;\n   outnum(value);\n  }\n"
                "  outnum(value);\n }\n outnum(value);\n}\nprobe();\noutnum(value);",
                encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            ir = directory / "blocks.ir"
            saved = subprocess.run([*driver, str(program), "--target", "ir", "--debug-symbols",
                                    "-o", str(ir)], capture_output=True, timeout=15)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            annotated = ir.read_text(encoding="utf-8")
            self.assertIn("// y-block ", annotated)
            self.assertEqual("".join(line for line in annotated.splitlines(keepends=True)
                                     if not line.startswith("//")), compile_source(program))
            commands = directory / "debug.txt"
            commands.write_text("print value\nprint row[1]\ncontinue\n" +
                                "print value\ncontinue\n" * 4, encoding="utf-8")
            options = ["--debug-commands", str(commands)]
            for line in (8, 11, 13, 15, 18):
                options.extend(("--breakpoint", f"blocks.y:{line}"))
            for input_args in ([str(program), "-o", str(directory / "live.ir")],
                               [str(ir), "--from-ir"]):
                with self.subTest(source=input_args[0]):
                    result = subprocess.run([*driver, *input_args, *options], capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"11221129"), result.stderr)
                    self.assertEqual(re.findall(rb" value \[\d+\] = (\d+)", result.stderr),
                                     [b"11", b"22", b"11", b"2", b"9"], result.stderr)
                    self.assertRegex(result.stderr, rb"row\[1\] \[\d+\] = 12")

    def test_debugger_locals_shows_accessible_bindings_and_array_shapes(self):
        with tempfile.TemporaryDirectory(prefix="yc debug locals ") as temporary:
            directory = Path(temporary)
            program = directory / "locals.y"
            program.write_text(
                "int global_value=9;\nint probe(int value){\n"
                " if(value==4){\n  int value=11;\n  int row[2][3];\n  row[1][2]=65;\n"
                "  out(row[1][2]);\n }\n return value;\n}\noutnum(probe(4));\n",
                encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            ir = directory / "locals.ir"
            saved = subprocess.run([*driver, str(program), "--target", "ir", "--debug-symbols",
                                    "-o", str(ir)], capture_output=True, timeout=15)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            commands = directory / "debug.txt"
            commands.write_text("locals\ncontinue\nlocals\ncontinue\n", encoding="utf-8")
            options = ["--debug-commands", str(commands), "--breakpoint", "locals.y:7",
                       "--breakpoint", "locals.y:9"]
            for input_args in ([str(program), "-o", str(directory / "live.ir")],
                               [str(ir), "--from-ir"]):
                with self.subTest(source=input_args[0]):
                    result = subprocess.run([*driver, *input_args, *options], capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"A4"), result.stderr)
                    self.assertEqual(re.findall(rb" value \[\d+\] = (\d+)", result.stderr),
                                     [b"11", b"4"], result.stderr)
                    # Like print, locals exposes the earlier block binding after leaving its scope.
                    self.assertEqual(result.stderr.count(b"row[2][3]"), 2)
                    self.assertNotIn(b"global_value [", result.stderr)

    def test_debugger_inspects_and_watches_named_arrays_in_source_and_ir(self):
        with tempfile.TemporaryDirectory(prefix="yc debug array ") as temporary:
            directory = Path(temporary)
            program = directory / "arrays.y"
            program.write_text(
                "int shared[3];\nint update(int input[3]){\n int matrix[2][3];\n"
                " matrix[1][2]=30;\n shared[2]=41;\n input[1]=9;\n input[1]=10;\n"
                " return matrix[1][2]+shared[2]+input[1];\n}\nint raw[3];\noutnum(update(raw));",
                encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            ir = directory / "arrays.ir"
            saved = subprocess.run([*driver, str(program), "--target", "ir", "--debug-symbols",
                                    "-o", str(ir)], capture_output=True, timeout=15)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            self.assertIn("// y-array update input 0 ref 3", ir.read_text(encoding="utf-8"))
            commands = directory / "debug.txt"
            commands.write_text(
                "print matrix[1][2]\nprint shared[2]\nprint input[1]\nprint matrix[2][0]\n"
                "print matrix\nwatch input[1]\ncontinue\nprint input[1]\ncontinue\n",
                encoding="utf-8",
            )
            options = ["--breakpoint", "arrays.y:7", "--debug-commands", str(commands)]
            for input_args in ([str(program), "-o", str(directory / "live.ir")],
                               [str(ir), "--from-ir"]):
                with self.subTest(source=input_args[0]):
                    result = subprocess.run([*driver, *input_args, *options], capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"81"), result.stderr)
                    self.assertRegex(result.stderr, rb"matrix\[1\]\[2\] \[\d+\] = 30")
                    self.assertRegex(result.stderr, rb"shared\[2\] \[\d+\] = 41")
                    self.assertRegex(result.stderr, rb"input\[1\] \[\d+\] = 9")
                    self.assertRegex(result.stderr, rb"Watch input\[1\] \[\d+\] changed from 9 to 10")
                    self.assertRegex(result.stderr, rb"input\[1\] \[\d+\] = 10")
                    self.assertIn(b"Array index 2 is outside 0..1 for 'matrix'.", result.stderr)
                    self.assertIn(b"Array 'matrix' requires 2 index(es).", result.stderr)

    def test_debugger_rejects_breakpoints_past_the_end(self):
        with tempfile.TemporaryDirectory(prefix="yc debug bounds ") as temporary:
            directory = Path(temporary)
            ir = directory / "short.ir"
            ir.write_text("// Heading\n\nOUT 65\nEXIT 0\n", encoding="utf-8")
            cmd = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(ir), "--from-ir"]
            invalid = subprocess.run([*cmd, "--breakpoint", "2"], capture_output=True, timeout=15)
            commands = directory / "debug.txt"
            commands.write_text("break 2\nbreak 1\ncontinue\ncontinue\n", encoding="utf-8")
            valid = subprocess.run([*cmd, "--debug-commands", str(commands)],
                                   capture_output=True, timeout=15)
        error = b"breakpoint 2 is outside the IR (2 instructions)"
        self.assertEqual((invalid.returncode, invalid.stdout), (2, b""))
        self.assertIn(error, invalid.stderr)
        self.assertEqual((valid.returncode, valid.stdout), (0, b"A"), valid.stderr)
        self.assertIn(error, valid.stderr)
        self.assertIn(b"Break at instruction 1: EXIT", valid.stderr)

    def test_source_steps_report_locations_without_changing_ir(self):
        with tempfile.TemporaryDirectory(prefix="yc source map ") as temporary:
            directory = Path(temporary)
            include = directory / "nested header.y"
            program = directory / "source.y"
            include.write_text("// comment\nout(65);\n", encoding="utf-8")
            program.write_text(
                '#include "nested header.y"\nint n;n=0;\n'
                'while(n<3){\n n++;\n if(n==1){continue;}\n out(66);\n break;\n}\n',
                encoding="utf-8",
            )
            locations = {}
            self.assertEqual(compile_source(program, locations=locations), compile_source(program))
            self.assertEqual(locations[0], (str(include), 2))
            self.assertIn((str(program), 7), locations.values())
            commands = directory / "debug.txt"
            commands.write_text("continue\n", encoding="utf-8")
            cmd = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                   "-o", str(directory / "source.ir"), "--debug-commands", str(commands)]
            result = subprocess.run(cmd, capture_output=True, timeout=15)
        self.assertEqual((result.returncode, result.stdout), (0, b"AB"), result.stderr)
        self.assertIn(f"({include}:2)".encode(), result.stderr)

    def test_source_locations_are_saved_and_reloaded_with_debug_ir(self):
        with tempfile.TemporaryDirectory(prefix="yc saved source map ") as temporary:
            directory = Path(temporary)
            include = directory / "nested header.y"
            program, ir = directory / "source.y", directory / "source.ir"
            include.write_text("\nout(65);\n", encoding="utf-8")
            program.write_text('#include "nested header.y"\nout(66);', encoding="utf-8")
            command = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            saved = subprocess.run([*command, str(program), "--target", "ir", "--debug-symbols",
                                    "-o", str(ir)], capture_output=True, timeout=15)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            text = ir.read_text(encoding="utf-8")
            self.assertIn("// y-location 0 2 ", text)
            commands = directory / "debug.txt"
            commands.write_text("continue\n", encoding="utf-8")
            debug = [*command, str(ir), "--from-ir", "--debug-commands", str(commands)]
            result = subprocess.run(debug, capture_output=True, timeout=15)
            self.assertEqual((result.returncode, result.stdout), (0, b"AB"), result.stderr)
            self.assertIn(f"({include}:2)".encode(), result.stderr)
            ir.write_text('// y-location 99 1 "invalid"\n' + text, encoding="utf-8")
            invalid = subprocess.run(debug, capture_output=True, timeout=15)
            self.assertEqual(invalid.returncode, 1, invalid.stderr)
            self.assertIn(b":1:1: error: invalid debug source location", invalid.stderr)

    def test_debugger_supports_source_line_breakpoints_in_reloaded_ir(self):
        with tempfile.TemporaryDirectory(prefix="yc debug lines ") as temporary:
            directory = Path(temporary)
            header = directory / "nested header.y"
            program, ir = directory / "source.y", directory / "source.ir"
            header.write_text("\nout(65);\n", encoding="utf-8")
            program.write_text('#include "nested header.y"\n\nout(66);\nout(67);', encoding="utf-8")
            command = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            saved = subprocess.run([*command, str(program), "--target", "ir", "--debug-symbols",
                                    "-o", str(ir)], capture_output=True, timeout=15)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            commands = directory / "debug.txt"
            commands.write_text("break source.y:4\ncontinue\ncontinue\n", encoding="utf-8")
            replay = [*command, str(ir), "--from-ir", "--debug-commands", str(commands)]
            result = subprocess.run([*replay, "--breakpoint", "nested header.y:2"],
                                    capture_output=True, timeout=15)
            invalid = subprocess.run([*replay, "--breakpoint", "source.y:99"],
                                     capture_output=True, timeout=15)
        self.assertEqual((result.returncode, result.stdout), (0, b"ABC"), result.stderr)
        self.assertEqual(result.stderr.count(b"Break at instruction"), 2)
        self.assertIn(f"({header}:2)".encode(), result.stderr)
        self.assertIn(f"({program}:4)".encode(), result.stderr)
        self.assertEqual((invalid.returncode, invalid.stdout), (2, b""))
        self.assertIn(b"no executable statement at 'source.y:99'", invalid.stderr)

    def test_debugger_maps_expanded_statements_to_macro_invocation_lines(self):
        with tempfile.TemporaryDirectory(prefix="yc macro lines ") as temporary:
            directory = Path(temporary)
            program = directory / "macros.y"
            program.write_text("#define LETTER 65\n#define SAY(n) out(n)\nSAY(LETTER);\nout(66);\n",
                               encoding="utf-8")
            locations = {}
            ir = compile_source(program, locations=locations)
            self.assertEqual(locations[0], (str(program), 3))
            self.assertIn("OUT 65", ir)
            commands = directory / "debug.txt"
            commands.write_text("continue\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                 "--breakpoint", "macros.y:3", "--debug-commands", str(commands),
                 "-o", str(directory / "output.ir")],
                capture_output=True, timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (0, b"AB"), result.stderr)
        self.assertIn(f"({program}:3)".encode(), result.stderr)

    def test_step_line_skips_instructions_and_statements_on_the_same_line(self):
        with tempfile.TemporaryDirectory(prefix="yc step-line ") as temporary:
            directory = Path(temporary)
            program = directory / "source.y"
            program.write_text("// comment\nint x;x=2;\nx=x+3;\noutnum(x);\n", encoding="utf-8")
            commands = directory / "debug.txt"
            commands.write_text("step-line\nsl\ncontinue\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                 "--debug-commands", str(commands), "-o", str(directory / "step.ir")],
                capture_output=True, timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (0, b"5"), result.stderr)
        pauses = [line for line in result.stderr.splitlines() if b"Break at instruction" in line]
        self.assertEqual(len(pauses), 3, pauses)
        for pause, number in zip(pauses, (2, 3, 4)):
            self.assertIn(f"({program}:{number})".encode(), pause)

    def test_next_line_steps_over_calls_and_step_line_enters_them(self):
        with tempfile.TemporaryDirectory(prefix="yc next-line ") as temporary:
            directory = Path(temporary)
            program = directory / "source.y"
            program.write_text("int f(){\n out(65);\n return 3;\n}\nint x;\nx=f();\nout(66);\n",
                               encoding="utf-8")
            commands = directory / "debug.txt"
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                      "--debug-commands", str(commands), "--breakpoint", "source.y:6",
                      "-o", str(directory / "step.ir")]
            for command, number in (("next-line", 7), ("step-line", 2)):
                with self.subTest(command=command):
                    commands.write_text(command + "\ncontinue\n", encoding="utf-8")
                    result = subprocess.run(driver, capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"AB"), result.stderr)
                    pauses = [line for line in result.stderr.splitlines() if b"Break at instruction" in line]
                    self.assertEqual(len(pauses), 2, pauses)
                    self.assertIn(f"({program}:{number})".encode(), pauses[-1])

    def test_source_lines_survive_type_alias_expansion(self):
        with tempfile.TemporaryDirectory(prefix="yc typedef locations ") as temporary:
            program = Path(temporary) / "alias.y"
            program.write_text("typedef int Number;\nNumber count;count=65;\nout(count);\n",
                               encoding="utf-8")
            locations = {}
            plain = compile_source(program)
            self.assertEqual(compile_source(program, locations=locations), plain)
            self.assertIn((str(program), 2), locations.values())
            self.assertIn((str(program), 3), locations.values())

    def test_source_lines_survive_constant_declarations_with_adjacent_code(self):
        with tempfile.TemporaryDirectory(prefix="yc const locations ") as temporary:
            program = Path(temporary) / "const.y"
            program.write_text("const int FIRST=65;const int SECOND=66;out(FIRST);\nout(SECOND);\n",
                               encoding="utf-8")
            locations = {}
            ordinary = compile_source(program)
            self.assertEqual(compile_source(program, locations=locations), ordinary)
            self.assertEqual(ordinary, "OUT 65\nOUT 66\n")
            self.assertEqual(locations, {0: (str(program), 1), 1: (str(program), 2)})

    def test_source_locations_survive_multiline_and_included_enums(self):
        with tempfile.TemporaryDirectory(prefix="yc enum locations ") as temporary:
            directory = Path(temporary)
            included, program = directory / "enums.y", directory / "main.y"
            included.write_text("enum Items {\n A=65,\n B\n};out(A);\n", encoding="utf-8")
            program.write_text('#include "enums.y"\nout(B);\nenum More{C=67};out(C);\n', encoding="utf-8")
            locations = {}
            plain = compile_source(program)
            self.assertEqual(compile_source(program, locations=locations), plain)
            self.assertEqual(plain, "OUT 65\nOUT 66\nOUT 67\n")
            self.assertEqual(locations, {0: (str(included), 4), 1: (str(program), 2),
                                         2: (str(program), 3)})

    def test_named_local_watch_expires_on_return_while_global_watch_continues(self):
        with tempfile.TemporaryDirectory(prefix="yc named watch ") as temporary:
            directory = Path(temporary)
            program = directory / "watch.y"
            program.write_text(
                "int shared;shared=1;\nvoid advance(int n){\n int tally;\n tally=10;\n"
                " tally=tally+n;\n shared=shared+1;\n}\nadvance(2);advance(3);outnum(shared);",
                encoding="utf-8",
            )
            commands = directory / "debug.txt"
            commands.write_text("watch tally\nwatch shared\ndelete watch.y:5\n" + "continue\n"*4,
                                encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                 "--debug-commands", str(commands), "--breakpoint", "watch.y:5",
                 "-o", str(directory / "watch.ir")],
                capture_output=True, timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (0, b"3"), result.stderr)
        self.assertEqual(result.stderr.count(b"Watch tally ["), 1, result.stderr)
        self.assertEqual(result.stderr.count(b"Watch shared ["), 2, result.stderr)
        self.assertIn(b"changed from 10 to 12", result.stderr)

    def test_debugger_finish_stops_in_the_calling_frame(self):
        with tempfile.TemporaryDirectory(prefix="yc debugger ") as temporary:
            directory = Path(temporary)
            source = directory / "calls.y"
            commands = directory / "debug.txt"
            source.write_text('int inner(int n){return n;}\n'
                              'int outer(int n){int value;value=inner(n);out(value);return value;}\n'
                              'outer(65);\n', encoding="utf-8")
            commands.write_text("finish\nbacktrace\ncontinue\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(source),
                 "-o", str(directory / "test.ir"), "--breakpoint", "inner",
                 "--debug-commands", str(commands)],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (0, "A"), result.stderr)
        self.assertRegex(result.stderr, r"Break at instruction \d+: .*\[inner\]")
        self.assertRegex(result.stderr, r"Break at instruction \d+: .*\[outer\]")
        self.assertRegex(result.stderr, r"#0 IR instruction \d+ \[outer\]")

    def test_debugger_watches_memory_and_registers_for_value_changes(self):
        with tempfile.TemporaryDirectory(prefix="yc debugger ") as temporary:
            directory = Path(temporary)
            program = directory / "watch.ir"
            commands = directory / "debug.txt"
            program.write_text("MOV %12 65\nMOV EAX %12\nOUT EAX\nMOV %12 66\nOUT %12\n",
                               encoding="utf-8")
            commands.write_text(
                "watch -8\nwatch 12\nwatch EAX\nwatchpoints\ncontinue\n"
                "unwatch 12\ncontinue\nwatchpoints\ncontinue\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                 "--from-ir", "--debug-commands", str(commands)],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
        self.assertEqual((result.returncode, result.stdout), (0, "AB"), result.stderr)
        self.assertIn("Usage: watch ADDRESS_OR_REGISTER", result.stderr)
        self.assertIn("Watchpoints: -1 12", result.stderr)
        self.assertIn("Watch [12] changed from 0 to 65", result.stderr)
        self.assertIn("Watch [-1] changed from 0 to 65", result.stderr)
        self.assertEqual(result.stderr.count("Watch [12] changed"), 1)


class IncludeDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="yc source ")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.main = self.directory / "main.y"
        self.ir = self.directory / "main.ir"

    def compile(self, *flags):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.main),
             "--target", "ir", "-o", str(self.ir), *flags],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )

    def test_macro_prescan_preserves_cascades_literals_and_unusual_names(self):
        self.main.write_text(
            '#define LONG_NAME SHORT\n#define SHORT 65\n#define DOT.NAME 66\n'
            '#define QUOTED "SHORT"\n#define APPLY(x) x\n'
            'out(APPLY(LONG_NAME));out(DOT.NAME);int label[8]=QUOTED;out(label[0]);\n'
            '#undef SHORT\n#define SHORT 67\nout(LONG_NAME);\n',
            encoding="utf-8",
        )
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir), "--from-ir"],
            cwd=self.directory, capture_output=True, timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"ABSC", b""))

    def test_missing_includes_point_to_the_declaring_files(self):
        self.main.write_text('#include "missing root.y"\n#include "nested.y"\nout(65);\n',
                             encoding="utf-8")
        nested = self.directory / "nested.y"
        nested.write_text('\n    #include "missing nested.y"\n', encoding="utf-8-sig")
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.ir.is_file())
        self.assertIn(f'{self.main}:1:1: warning: include file not found: "missing root.y"',
                      result.stderr)
        self.assertIn(f'{nested}:2:5: warning: include file not found: "missing nested.y"',
                      result.stderr)

    def test_check_validates_source_and_ir_without_running_or_writing_an_artifact(self):
        with tempfile.TemporaryDirectory(prefix="yc check mode ") as temporary:
            directory = Path(temporary)
            source = directory / "主 文件.y"
            source.write_text('out(65);asm("EXIT 9\\n");\n', encoding="utf-8")
            ir = directory / "case.ir"
            ir.write_text("OUT 66\nEXIT 9\n", encoding="utf-8")
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]

            def check(*arguments):
                return subprocess.run([*driver, *map(str, arguments), "--check"], cwd=directory,
                                      capture_output=True, timeout=15)

            for arguments in ((source,), (ir, "--from-ir")):
                result = check(*arguments)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
            output = directory / "leave.ir"
            output.write_bytes(b"previous")
            invalid_option = check(source, "-o", output)
            self.assertEqual(invalid_option.returncode, 2)
            self.assertEqual(output.read_bytes(), b"previous")
            source.write_text("\nmissing_call();\n", encoding="utf-8")
            result = check(source)
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"{source}:2:1".encode(), result.stderr)
            ir.write_text("OUT 66\nSYS 0\n", encoding="utf-8")
            result = check(ir, "--from-ir")
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"{ir}:2:5".encode(), result.stderr)
            self.assertFalse((directory / "output").exists())

    def test_check_locates_frame_capacity_and_zero_dimension_errors(self):
        header = self.directory / "头文件.y"
        self.main.write_text(f'#include "{header.name}"\n', encoding="utf-8")
        driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]

        def run():
            return subprocess.run(
                [*driver, self.main, "--check", "--diagnostic-format", "json"],
                cwd=self.directory, capture_output=True, timeout=15)

        for declaration, message in (
            ("int items[0];", "requires positive dimensions"),
            ("int items[400][251];", "exceeds the VM frame capacity"),
            ("int items[99999];", "exceeds the VM frame capacity"),
            ("int first[99998]; int items;", "exceeds the VM frame capacity"),
        ):
            with self.subTest(declaration=declaration):
                header.write_text("\n  " + declaration + "\n", encoding="utf-8")
                result = run()
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                diagnostic = json.loads(result.stderr)
                self.assertIn(message, diagnostic["message"])
                self.assertIn("items", diagnostic["message"])
                self.assertEqual((diagnostic["path"], diagnostic["line"]), (str(header), 2))

        header.write_text(
            'int one[99998];\nint returns_first(int cells[100000]){return cells[0];}\n',
            encoding="utf-8")
        result = run()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

    def test_check_json_diagnostics_preserve_nested_source_and_ir_positions(self):
        nested = self.directory / "头 文件🙂.y"
        bad_utf8 = self.directory / "坏字节.y"
        self.main.write_text(f'#include "missing.y"\n#include "{nested.name}"\n',
                             encoding="utf-8")
        nested.write_text("\n  missing_call();\n", encoding="utf-8")
        driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]

        def check(path, *flags):
            result = subprocess.run(
                [*driver, path, "--check", "--diagnostic-format", "json", *flags],
                cwd=self.directory, capture_output=True, timeout=15)
            self.assertEqual(result.stdout, b"")
            return result.returncode, [json.loads(line) for line in result.stderr.splitlines()]

        status, messages = check(self.main)
        self.assertEqual(status, 1)
        warning, error = messages
        self.assertEqual(warning, {"severity": "warning", "path": str(self.main), "line": 1,
                                  "column": 1, "message": 'include file not found: "missing.y"'})
        self.assertEqual((error["severity"], error["path"], error["line"], error["column"]),
                         ("error", str(nested), 2, 3))
        self.assertIn("missing_call", error["message"])

        self.assertEqual(check(self.main, "--strict-includes"),
                         (1, [dict(warning, severity="error")]))
        nested.write_text("out(65);\n", encoding="utf-8")
        self.assertEqual(check(self.main), (0, [warning]))
        nested.write_text(f'#include "{bad_utf8.name}"\n', encoding="utf-8")
        bad_utf8.write_bytes(b"\n   \xff")
        self.assertEqual(check(self.main), (1, [warning, {
            "severity": "error", "path": str(bad_utf8), "line": 2, "column": 4, "message": "invalid UTF-8",
        }]))

        self.ir.write_text("OUT 65\nSYS 0\n", encoding="utf-8")
        status, messages = check(self.ir, "--from-ir")
        self.assertEqual(status, 1)
        error, = messages
        self.assertEqual((error["path"], error["line"], error["column"]), (str(self.ir), 2, 5))
        self.assertIn("supported immediate service number", error["message"])
        self.assertFalse((self.directory / "output").exists())

    def test_user_include_directories_respect_order_and_report_the_nested_source(self):
        with tempfile.TemporaryDirectory(prefix="yc include directories ") as temporary:
            directory = Path(temporary)
            one, two, app = (directory / name for name in ("库 一", "库 二", "源码"))
            for folder in (one, two, app):
                folder.mkdir()
            source = app / "main.y"
            source.write_text('#include <api.y>\n#include "fallback.y"\n', encoding="utf-8")
            for folder, char in ((one, "A"), (two, "B")):
                (folder / "api.y").write_text('#include "sibling.y"\n', encoding="utf-8")
                (folder / "sibling.y").write_text(f"out({ord(char)});\n", encoding="utf-8")
                (folder / "fallback.y").write_text("out(70);\n", encoding="utf-8")
            command = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(source),
                       "--strict-includes", "-o", str(directory / "case.ir")]
            for first, second, expected in ((one, two, b"AF"), (two, one, b"BF")):
                result = subprocess.run([*command, "-I", first.name, "--include-dir", second.name],
                                        cwd=directory, capture_output=True, timeout=15)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, b""))

            broken = one / "sibling.y"
            broken.write_text("\nmissing_call();\n", encoding="utf-8")
            result = subprocess.run([*command, "-I", one.name], cwd=directory,
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"{broken}:2:1".encode(), result.stderr)
            self.assertIn(b"missing_call", result.stderr)

    def test_strict_includes_fail_without_replacing_previous_ir(self):
        header = self.directory / "nested.y"
        header.write_text('\n  #include "missing.y"\n', encoding="utf-8")
        self.main.write_text(
            '#ifdef SKIP\n#include "inactive.y"\n#endif\n#include "nested.y"\nout(65);\n',
            encoding="utf-8",
        )
        valid = self.compile()
        self.assertEqual(valid.returncode, 0, valid.stderr)
        snapshot = self.ir.read_bytes()
        invalid = self.compile("--strict-includes")
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stderr.strip(),
                         f'{header}:2:3: error: include file not found: "missing.y"')
        self.assertEqual(self.ir.read_bytes(), snapshot)
        (self.directory / "missing.y").write_text("// present\n", encoding="utf-8")
        repaired = self.compile("--strict-includes")
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertEqual(self.ir.read_bytes(), snapshot)

    def test_unreadable_include_reports_the_directive_location(self):
        directory = self.directory / "directory.y"
        directory.mkdir()
        self.main.write_text('\n  #include <directory.y>\nout(65);\n', encoding="utf-8")
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{self.main}:2:3: warning: could not read include file {directory}",
                      result.stderr)
        self.assertTrue(self.ir.is_file())

    def test_invalid_input_encoding_reports_unicode_column_and_keeps_output(self):
        self.main.write_bytes("\ufeff// first\r\n  // 甲".encode("utf-8") + b"\xff")
        self.ir.write_bytes(b"previous result\n")
        for flags in ((), ("--from-ir",)):
            with self.subTest(flags=flags):
                result = self.compile(*flags)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stderr.strip(), f"{self.main}:2:7: error: invalid UTF-8")
                self.assertEqual(self.ir.read_bytes(), b"previous result\n")

    def test_invalid_include_encoding_keeps_existing_output(self):
        nested = self.directory / "nested.y"
        bad = self.directory / "bad.y"
        self.main.write_text('#include "nested.y"\n', encoding="utf-8")
        nested.write_text('// comment\n #include "bad.y"\n', encoding="utf-8")
        bad.write_bytes(b"\xff")
        self.ir.write_bytes(b"previous result\n")
        result = self.compile()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{nested}:2:2: include file is not UTF-8: {bad}", result.stderr)
        self.assertIn(f"{bad}:1:1: error: invalid UTF-8", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.ir.read_bytes(), b"previous result\n")

    def test_inactive_includes_are_skipped_and_active_macros_reach_the_parent(self):
        header = self.directory / "header.y"
        header.write_text('#define FROM_HEADER 65\nout(FROM_HEADER);\n', encoding="utf-8")
        (self.directory / "bad.y").write_bytes(b"\xff")
        self.main.write_text(
            '#ifdef UNDEFINED\n#include "missing.y"\n#include "bad.y"\n#include "header.y"\n'
            '#else\n#include "header.y"\n#endif\n'
            '#ifdef FROM_HEADER\nout(FROM_HEADER+1);\n#endif\n',
            encoding="utf-8",
        )
        result = self.compile()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        self.assertNotIn("missing", result.stderr)
        self.assertNotIn("bad.y", result.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir), "--from-ir"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "AB", ""))

    def test_error_directive_uses_active_include_location(self):
        header = self.directory / "header.y"
        header.write_text("#ifdef ENABLE_FAILURE\n  #error Unsupported build mode\n#endif\n",
                          encoding="utf-8")
        self.main.write_text(
            '#ifdef MISSING\n#error ignored\n#endif\n#include "header.y"\nout(65);\n',
            encoding="utf-8",
        )
        valid = self.compile()
        self.assertEqual(valid.returncode, 0, valid.stderr)
        previous = self.ir.read_bytes()
        self.main.write_text(
            '#define ENABLE_FAILURE\n#include "header.y"\nout(66);\n', encoding="utf-8"
        )
        invalid = self.compile()
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stderr.strip(), f"{header}:2:3: error: Unsupported build mode")
        self.assertEqual(self.ir.read_bytes(), previous)

    def test_macro_continuation_does_not_run_directives(self):
        self.main.write_text(
            "#define UNUSED \\\n#include \"not-a-header.y\"\nout(65);\n",
            encoding="utf-8",
        )
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("not-a-header.y", result.stderr)

    def test_unterminated_comment_points_to_its_opening(self):
        header = self.directory / "broken.y"
        header.write_text('out(65);\n  /* unclosed\n', encoding="utf-8")
        self.main.write_text('#include "broken.y"\nout(66);\n', encoding="utf-8")
        self.ir.write_bytes(b"previous output\n")
        result = self.compile()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, f"{header}:2:3: error: unterminated block comment\n")
        self.assertEqual(self.ir.read_bytes(), b"previous output\n")

    def test_conditional_directive_errors_show_the_original_locations(self):
        header = self.directory / "broken.y"
        cases = (
            (' \t#ifdef FLAG\n', 1, 3, "conditional directive has no matching #endif"),
            ('#ifndef FLAG\n#else\n  #else\n#endif\n', 3, 3, "duplicate #else"),
            ('  #endif\n', 1, 3, "no matching #ifdef or #ifndef"),
            ('#ifdef\n', 1, 1, "#ifdef expects a macro name"),
        )
        self.main.write_text('#ifndef FLAG\n#include "broken.y"\n#endif\n', encoding="utf-8")
        for code, line, column, detail in cases:
            with self.subTest(code=code):
                header.write_text(code, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(result.stderr.startswith(f"{header}:{line}:{column}: error: "))
                self.assertIn(detail, result.stderr)
                self.assertFalse(self.ir.exists())

    def test_raw_ir_locations_match_for_vm_and_native_targets(self):
        program = self.directory / "invalid input.ir"
        cases = (
            ("  MOVE EAX 1", 3, "unsupported instruction"),
            ("  OUT  // note", 6, "expects 1 operand"),
            ("  NOP  EAX", 8, "expects 0 operand"),
            ("  MOV 1 99", 7, "requires a writable destination"),
            ("  MOV EAX %0:@2", 11, "invalid integer"),
            ("  ADD EAX 9223372036854775808", 11, "signed 64-bit range"),
        )
        for statement, column, message in cases:
            program.write_bytes(("\ufeff// first\r\n\r\n" + statement + "\r\n").encode("utf-8"))
            for target in ("vm", "native", "c"):
                with self.subTest(statement=statement, target=target):
                    result = subprocess.run(
                        [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
                         "--from-ir", "--target", target],
                        cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertTrue(result.stderr.startswith(f"{program}:3:{column}: error: "))
                    self.assertIn(message, result.stderr)

    def test_c_export_accepts_source_and_ir_without_running_the_toolchain(self):
        self.main.write_text("out(65);\n", encoding="utf-8")
        native_c = self.directory / "emitted.c"
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        source_c = self.compile("--target", "c", "-o", str(native_c))
        self.assertEqual((source_c.returncode, source_c.stdout), (0, ""), source_c.stderr)
        expected = native_c.read_bytes()
        self.assertIn(b'y_write(INT64_C(65), y_pc);', expected)
        command = [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir),
                   "--from-ir", "--target", "c", "-o", str(native_c)]
        translated = subprocess.run(command, cwd=self.directory, capture_output=True, timeout=15)
        self.assertEqual((translated.returncode, translated.stdout), (0, b""), translated.stderr)
        self.assertEqual(native_c.read_bytes(), expected)
        self.ir.write_text("OUT\n", encoding="utf-8")
        failed = subprocess.run(command, cwd=self.directory, capture_output=True, timeout=15)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertEqual(native_c.read_bytes(), expected)

    def test_comments_do_not_hide_literals_or_activate_directives(self):
        nested = self.directory / "nested.y"
        nested.write_text('/*\n#include "missing block.y"\n#define BAD 9\n*/\n'
                          'int label[16]="A//B/*C*/";\n'
                          '#define LETTER 68 // after macro\n'
                          '#ifdef LETTER // after conditional\n'
                          'out(LETTER);\n#endif // after end\n', encoding="utf-8")
        self.main.write_text('#include "nested.y" // after include\n'
                             'out(label[1]);out(label[4]);out(label[7]);\n'
                             'int/* separator */last=69;\nout(last);\n', encoding="utf-8")
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("missing", result.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir), "--from-ir"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "D//*E", ""))

    def test_block_comment_preserves_include_location(self):
        self.main.write_text('/* block\n comment */\n    #include "missing.y"\nout(65);\n',
                             encoding="utf-8")
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{self.main}:3:5: warning: include file not found", result.stderr)

    def test_macros_preserve_literals_and_balance_nested_arguments(self):
        self.main.write_text(
            '#define NAME 67\n#define INC(x) ((x)+1)\n#define PICK(a,b) b\n'
            '#define LETTER(x) \'x\'\n'
            'int s[12]="NAME";out(s[0]);out(NAME);\n'
            'out(INC(INC(63)));out(PICK("),", s[1]));out(LETTER(1));\n',
            encoding="utf-8",
        )
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir), "--from-ir"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "NCAAx", ""))

    def test_recursive_macro_fails_at_invocation_without_overwriting_ir(self):
        included = self.directory / "重复宏.y"
        self.main.write_text('#define AGAIN(x) AGAIN(x)\n#include "重复宏.y"\n', encoding="utf-8")
        included.write_text('// invocation\nout(AGAIN(65));\n', encoding="utf-8")
        self.ir.write_bytes(b"previous output\n")
        result = self.compile()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, f"{included}:2: error: recursive function macro: AGAIN\n")
        self.assertEqual(self.ir.read_bytes(), b"previous output\n")
        encoded = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.main),
             "--check", "--diagnostic-format", "json"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((encoded.returncode, encoded.stdout), (1, ""))
        self.assertEqual(json.loads(encoded.stderr), {
            "severity": "error", "path": str(included), "line": 2, "column": None,
            "message": "recursive function macro: AGAIN",
        })

    def test_declarations_preserve_literals_and_following_statements(self):
        self.main.write_text(
            "enum { FIRST=65 };out(FIRST);\n"
            "int enumCount=65;\nenumCount++;\nout(enumCount);\n"
            'typedef int Cap;\ntypedef Cap Count;Count n=67;\n'
            'int label[8]="Cap";out(label[0]);out(n);\n'
            "const int LETTER=68;out(LETTER);\n"
            "const int SEMICOLON=';';out(SEMICOLON);\n",
            encoding="utf-8",
        )
        result = self.compile()
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir), "--from-ir"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "ABCCD;", ""))

    def test_invalid_raw_ir_does_not_overwrite_exports(self):
        invalid = self.directory / "invalid.ir"
        invalid.write_text("OUT\n", encoding="utf-8")
        self.ir.write_bytes(b"previous output\n")
        for target in ("vm", "ir"):
            with self.subTest(target=target):
                result = subprocess.run(
                    [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(invalid),
                     "--from-ir", "--target", target, "-o", str(self.ir)],
                    cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(result.stderr.startswith(f"{invalid}:1:4: error: "))
                self.assertEqual(self.ir.read_bytes(), b"previous output\n")

    def test_raw_ir_export_executes_the_validated_instructions(self):
        program = self.directory / "program.ir"
        code = "// header\nOUT 65\nEXIT 7\n"
        program.write_text(code, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program),
             "--from-ir", "--target", "vm", "-o", str(self.ir)],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (7, "A", ""))
        self.assertEqual(self.ir.read_text(encoding="utf-8"), code)

    def test_failed_ir_replace_keeps_output_and_cleans_staging(self):
        self.ir.write_bytes(b"previous output\n")
        with patch("src.artifacts.os.replace", side_effect=PermissionError("locked output")):
            with self.assertRaisesRegex(PermissionError, "locked output"):
                save_ir(self.ir, "OUT 65\n")
        self.assertEqual(self.ir.read_bytes(), b"previous output\n")
        self.assertEqual(list(self.directory.glob(".y-ir-*")), [])
        save_ir(self.ir, "OUT 65\n")
        self.assertEqual(self.ir.read_text(encoding="utf-8"), "OUT 65\n")

    def test_ir_replace_retries_a_transient_windows_lock(self):
        replace = os.replace
        lock_error = PermissionError("locked output")
        lock_error.winerror = 5
        self.ir.write_bytes(b"previous output\n")

        def fail_once(source, destination):
            if retry.call_count == 1:
                raise lock_error
            replace(source, destination)

        with patch("src.artifacts.os.replace", side_effect=fail_once) as retry:
            save_ir(self.ir, "OUT 65\n")
        self.assertEqual(retry.call_count, 2)
        self.assertEqual(self.ir.read_text(encoding="utf-8"), "OUT 65\n")

    def test_syntax_location_resolves_nested_includes_after_macro_expansion(self):
        parent = self.directory / "outer.y"
        child = self.directory / "inner.y"
        self.main.write_text('#include "outer.y"\nout(66);\n', encoding="utf-8")
        parent.write_text('#define N 65\nif(N>0 && N<128){out(N);}\n#include "inner.y"\n',
                          encoding="utf-8")
        child.write_text('// 中文说明\n  out(;\n', encoding="utf-8")
        self.ir.write_bytes(b"existing artifact\n")
        result = self.compile()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{child}:2:7: error: invalid syntax", result.stderr)
        self.assertEqual(self.ir.read_bytes(), b"existing artifact\n")

    def test_syntax_error_in_expanded_line_reports_included_source_without_guessing_column(self):
        header = self.directory / "macro header.y"
        self.main.write_text('#include "macro header.y"\n', encoding="utf-8")
        header.write_text('#define BROKEN out(\n// 注释\n  BROKEN;\n', encoding="utf-8")
        self.ir.write_bytes(b"existing IR")
        result = self.compile()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertTrue(result.stderr.startswith(f"{header}:3: error: invalid syntax"), result.stderr)
        self.assertEqual(self.ir.read_bytes(), b"existing IR")
        encoded = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.main),
             "--check", "--diagnostic-format", "json"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((encoded.returncode, encoded.stdout), (1, ""))
        diagnostic = json.loads(encoded.stderr)
        self.assertEqual((diagnostic["path"], diagnostic["line"], diagnostic["column"]),
                         (str(header), 3, None))
        self.assertEqual(diagnostic["message"], "invalid syntax")

    def test_syntax_diagnostics_survive_quiet_trace_suppression(self):
        self.main.write_text("// 中文说明\nout(65);\n  out(;\n", encoding="utf-8")
        quiet = self.compile()
        verbose = self.compile("--verbose")
        self.assertEqual((quiet.returncode, verbose.returncode), (1, 1))
        self.assertEqual((quiet.stdout, verbose.stdout), ("", ""))
        self.assertFalse(self.ir.exists())
        self.assertIn(f"{self.main}:3:7: error: invalid syntax", quiet.stderr)
        self.assertIn(f"{self.main}:3:7: error: invalid syntax", verbose.stderr)
        self.assertIn("当前待解析: out(;", quiet.stderr)
        self.assertEqual(verbose.stderr.count("当前待解析: out(;"), 1)
        self.assertGreater(len(verbose.stderr), len(quiet.stderr))

    def test_illegal_control_statements_explain_the_required_scope(self):
        samples = (
            ("break;", "break requires a loop or switch"),
            ("switch(1){default:continue;}", "continue requires a loop"),
            ("return 3;", "return requires a function or method"),
        )
        self.ir.write_bytes(b"existing artifact\n")
        for program, diagnostic in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"existing artifact\n")

    def test_illegal_control_statements_point_to_included_source(self):
        inner = self.main.with_name("control.y")
        self.main.write_text('#include "control.y"\nout(65);\n', encoding="utf-8")
        self.ir.write_bytes(b"existing")
        programs = (
            ('int x;\n  break;\n', ":2:3", "break requires a loop or switch"),
            ('switch(1){\n  default:continue;\n}\n', ":2:11", "continue requires a loop"),
            ('int x;\n  return 2;\n', ":2:3", "return requires a function or method"),
            ('while(1==1){int f(){\n    break;\n  }\n}', ":2:5", "break requires a loop or switch"),
        )
        for source, location, diagnostic in programs:
            with self.subTest(source=source):
                inner.write_text(source, encoding="utf-8")
                result = self.compile()
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(f"{inner}{location}: error: {diagnostic}", result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"existing")

    def test_call_arity_is_checked_for_forward_functions_and_methods(self):
        self.ir.write_bytes(b"previous artifact\n")
        samples = (
            ("outnum(next());int next(int value){return value;}", "next", 1, 0),
            ("class A{int put(int value){return value;}};A a;a.put(1,2);", "A.put", 1, 2),
            ("class A{void put(){}void test(){this.put(99);}};A a;a.test();", "A.put", 0, 1),
            ("int add(int a,int b){return a+b;}int f(){return add(2);}", "add", 2, 1),
            ("outnum(host());extern int host(int value);", "host", 1, 0),
        )
        for program, name, expected, actual in samples:
            with self.subTest(name=name):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"function {name!r} expects {expected} arguments, got {actual}", result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"previous artifact\n")

    def test_external_declarations_validate_the_native_integer_interface(self):
        samples = (
            ("extern double host();", "extern return type must be int"),
            ("extern int host(double value);", "extern parameters must be scalar int without initializers"),
            ("extern int host(int bytes[4]);", "extern parameters must be scalar int without initializers"),
            ("extern int host(int value=0);", "extern parameters must be scalar int without initializers"),
            ("int inner(){extern int host();return 0;}", "extern declarations must appear at file scope"),
        )
        for program, message in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)

    def test_unresolved_calls_and_duplicate_functions_report_source_locations(self):
        routines = self.main.with_name("routines.y")
        self.main.write_text('#include "routines.y"\nout(65);\n', encoding="utf-8")
        self.ir.write_bytes(b"existing output")
        samples = (
            ('int f(){\n   return missing(2);\n}\n', ":2:11", "unknown function marker @missing"),
            ('class A{};\nA a;\n  a.no_method();\n', ":3:3", "unknown function marker @A.no_method"),
            ('int twice(){return 2;}\n  int twice(){return 4;}\n', ":2:3", "duplicate function marker @twice"),
        )
        for source, location, message in samples:
            with self.subTest(source=source):
                routines.write_text(source, encoding="utf-8")
                result = self.compile()
                self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr)
                self.assertIn(f"{routines}{location}: error: {message}", result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"existing output")

    def test_semantic_errors_report_nested_include_and_macro_locations(self):
        outer = self.main.with_name("outer.y")
        inner = self.main.with_name("inner.y")
        self.main.write_text('#include "outer.y"\nout(65);\n', encoding="utf-8")
        outer.write_text('#include "inner.y"\n', encoding="utf-8")
        cases = (
            ('int result;\n  result=missing+1;\n', ":2:10", "undefined variable 'missing'"),
            ('int read(int n){return n;}\n  outnum(read());\n', ":2:10", "function 'read' expects 1 arguments, got 0"),
            ('#define BAD missing+1\nint result;\n  result=BAD;\n', ":3", "undefined variable 'missing'"),
        )
        self.ir.write_bytes(b"existing IR")
        for source, location, message in cases:
            with self.subTest(source=source):
                inner.write_text(source, encoding="utf-8")
                result = self.compile()
                self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr)
                self.assertIn(f"{inner}{location}: error: {message}", result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"existing IR")

    def test_semantic_errors_name_the_invalid_variable_or_index(self):
        cases = (
            ("int result;result=missing+1;", "undefined variable 'missing'"),
            ("int data[2];out(data[2]);", "array index 2 out of range for 'data' (dimension size 2)"),
            ("int data[2];out(data[i]);", "undefined array index 'i'"),
        )
        self.ir.write_bytes(b"previous output\n")
        for code, expected in cases:
            with self.subTest(code=code):
                self.main.write_text(code, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(expected, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"previous output\n")
