"""Check source locations from the public compiler command."""

from contextlib import redirect_stderr, redirect_stdout
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Barrier
import unittest
from unittest.mock import patch

from src.artifacts import work_directory
from src.cli import compile_source, main as cli_main, save_ir
from src.frontend import codegen
from src.frontend.parser import Compiler
from src.vm.runner import Runner


ROOT = Path(__file__).resolve().parents[1]


class ParseTreeCommandTests(unittest.TestCase):
    def parse_tree(self, directory, *arguments):
        return subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "main.py"), "parse-tree", *map(str, arguments)],
                              cwd=directory, capture_output=True, text=True, encoding="utf-8", timeout=30)

    def report(self, path):
        html = path.read_text(encoding="utf-8")
        script = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(script)
        return html, json.loads(script[1])

    def test_raw_matches_expression_nodes_and_content_escaping(self):
        with work_directory("yc-parse-tree-") as directory:
            source = directory / "程序 树.y"
            included = directory / "辅助.y"
            included.write_text("int helper(int input){return input+1;}\n", encoding="utf-8")
            literal = "中文🍐</script><img/src=x/onerror=alert(1)>"
            source.write_text('#include "辅助.y"\nint result = 1 + 2 * 3;\ndemo::obj.compute();\n'
                              f'out("{literal}");\nauto cut = ("abcd")[::2];\n', encoding="utf-8-sig")
            result = self.parse_tree(directory, source)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = directory / "output" / "程序 树.parse.html"
            self.assertEqual(result.stdout.rstrip(), str(output))
            html, report = self.report(output)
            self.assertNotIn(literal, html)
            self.assertEqual(html.count("</script>"), 2)
            self.assertIn('<canvas id="edges"', html)
            self.assertIn('<aside id="inspector"', html)
            self.assertIn('<button id="expand-all" type="button">Expand all</button>', html)
            self.assertNotIn("<script src=", html)
            nodes = report["nodes"]
            matches = report["matches"]
            dim = next(node for node in nodes if node["name"] == "DIM" and node["start"][1:] == [2, 1])
            branch = matches[dim["match"]]
            grammar = (ROOT / "src" / "frontend" / "grammar.txt").read_text(encoding="utf-8").splitlines()
            self.assertTrue(grammar[branch["line"] - 1].startswith("DIM:"))
            self.assertEqual(branch["rule"], "$TYPE$$EMPTY$$TOKEN$=$VALUE$")
            self.assertEqual(branch["alternative"], 7)
            self.assertEqual([nodes[group[0]]["name"] for group in dim["groups"]], ["TYPE", "EMPTY", "TOKEN", "VALUE"])
            add = next(node for node in nodes if node["name"] == "ADD" and node["start"][1:] == [2, 14])
            multiply = nodes[add["groups"][1][0]]
            self.assertEqual(multiply["name"], "MUL")
            self.assertEqual(matches[multiply["match"]]["kind"], "expression")
            self.assertIn("precedence 5", matches[multiply["match"]]["rule"])
            call = next(node for node in nodes if "normalizedRule" in node)
            self.assertEqual(matches[call["match"]]["rule"], "$SCOPED_TOKEN$.$CALL$")
            self.assertEqual(call["normalizedRule"], "$TOKEN$.$CALL$")
            self.assertIn(literal, [node["captures"][0] for node in nodes if node["name"] == "STRING"])
            unit = report["units"][0]
            self.assertEqual(unit["astral"], [unit["text"].index("🍐")])
            stride = next(node for node in nodes if node["name"] == "TEXT_STRIDE")
            self.assertEqual(matches[stride["match"]]["kind"], "selector")
            implicit = [node for node in nodes if matches[node["match"]]["kind"] == "implicit"]
            self.assertEqual(len(implicit), 3)
            self.assertTrue(all("span" not in node and "start" not in node for node in implicit))
            self.assertIn(str(included), report["files"])
            self.assertIsNone(report["diagnostic"])

    def test_partial_report_and_input_protection(self):
        with work_directory("yc-parse-tree-error-") as directory:
            source = directory / "main.y"
            code = "int completed = 42;\nint broken = ;\n"
            source.write_text(code, encoding="utf-8")
            output = directory / "tree.html"
            result = self.parse_tree(directory, source, "-o", output)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(f"{source}:2:", result.stderr)
            html, report = self.report(output)
            self.assertIn("Incomplete parse", html)
            unit = report["units"][0]
            accepted = [unit["text"][slice(*report["nodes"][node]["span"])] for node in unit["roots"]]
            self.assertEqual(accepted, ["int completed=42;", "int broken"])
            self.assertIn("invalid syntax", report["diagnostic"])
            blocked = directory / "input-alias.html"
            os.link(source, blocked)
            result = self.parse_tree(directory, source, "-o", blocked)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("overwrite the input", result.stderr)
            self.assertEqual(source.read_text(encoding="utf-8"), code)

    def test_project_imports_keep_unlowered_rule_metadata(self):
        with work_directory("yc-parse-tree-project-") as directory:
            (directory / "yproject.toml").write_text(
                '[project]\nsource="main.y"\n[modules]\nprovider="provider.y"\n', encoding="utf-8")
            (directory / "provider.y").write_text("export int value(){return 42;}", encoding="utf-8")
            (directory / "main.y").write_text("import provider as p;\noutnum(p::value());", encoding="utf-8")
            output = directory / "project.html"
            result = self.parse_tree(directory, "--project", ".", "--with-imports", "-o", output)
            self.assertEqual(result.returncode, 0, result.stderr)
            _, report = self.report(output)
            self.assertEqual([unit["name"] for unit in report["units"]], ["main.y", "provider"])
            nodes = report["nodes"]
            imported = next(node for node in nodes if node["name"] == "MODULE_IMPORT")
            exported = next(node for node in nodes if node["name"] == "MODULE_EXPORT")
            self.assertEqual(imported["unit"], 0)
            self.assertEqual(exported["unit"], 1)
            self.assertEqual(report["matches"][exported["match"]]["component"], "MODULE_EXPORT")


class CompilerLessonTests(unittest.TestCase):
    def export(self, directory, *args, status=0):
        output = directory / "课堂.html"
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli_main(["learn", *map(str, args), "-o", str(output)])
        self.assertEqual(code, status, stderr.getvalue())
        html = output.read_text(encoding="utf-8")
        self.assertEqual(html.count("</script>"), 2)
        self.assertNotIn("<script src=", html)
        data = re.search(r'<script type="application/json" id="lesson-data">(.*?)</script>', html, re.S)
        return json.loads(data[1])

    def test_lessons_connect_real_trees_instructions_and_vm_steps(self):
        with work_directory("yc-learn-") as directory:
            expression, loop, function = self.export(directory)[:3]
        self.assertEqual([example["vm"]["output"] for example in (expression, loop, function)], ["7", "6", "8"])
        self.assertEqual([example["variant"]["vm"]["output"] for example in (expression, loop, function)],
                         ["9", "15", "14"])
        self.assertIn("auto score=1+seed*3;", [line["text"] for line in expression["normalized"]])
        self.assertEqual(expression["types"], [{"name": "score", "line": 5, "kinds": ["int"]}])
        tree = expression["tree"]
        mul = next(node for node in tree["nodes"] if node["name"] == "MUL")
        self.assertEqual(tree["nodes"][mul["parent"]]["name"], "ADD")
        self.assertIn("precedence", tree["matches"][mul["match"]]["rule"])
        step = next(event for event in expression["vm"]["steps"] if expression["ir"][event["pc"]]["code"].startswith("MUL "))
        row = expression["ir"][step["pc"]]
        self.assertEqual((row["line"], step["registers"]["EAX"]), (5, "6"))
        self.assertTrue(row["c"])
        self.assertTrue(all(line in expression["c"] for line in row["c"]))
        tests = [event for event in loop["vm"]["steps"] if loop["ir"][event["pc"]]["code"].startswith("LE ")]
        self.assertEqual([event["registers"]["EFG"] for event in tests], ["0", "0", "0", "1"])
        frames = function["vm"]["steps"]
        call = next(event for event in frames if function["ir"][event["pc"]]["code"].startswith("CALL "))
        self.assertEqual(call["frame"], "twice")
        self.assertEqual(int(call["memory"][int(call["registers"]["EBP"]) - 1]), call["pc"] + 1)
        self.assertEqual(frames[-1]["frame"], "")
        self.assertEqual(frames[-1]["written"], 1)
        self.assertIsNone(frames[-1]["next"])

    def test_classroom_catalog_and_contrasting_examples(self):
        expected = {
            "expression": ("7", "9"),
            "loop": ("6", "15"),
            "function": ("8", "14"),
            "input": ("A", "65"),
            "division": ("3", "3.5"),
            "branch": ("1", "0"),
            "short_circuit": ("0", "1"),
            "skip": ("8", "4"),
            "nested": ("6", "9"),
            "guard": ("0", "15"),
            "array": ("9", "29"),
            "slice": ("11", "5"),
            "matrix": ("3", "2"),
            "join": ("你好，小梨", "小梨你好，"),
            "unicode": ("梨🍐", "🍐Z"),
            "reference": ("8", "4"),
            "overload": ("1", "2"),
            "generic": ("3", "3.5"),
            "variadic": ("9", "2"),
            "recursion": ("24", "120"),
            "method": ("7", "10"),
            "copy": ("5 7", "5 5"),
            "swap": ("8 3", "8 8"),
            "search": ("2", "-1"),
            "binary": ("1", "-1"),
            "pairs": ("0 3", "-1"),
            "bubble": ("1 2 4 5", "5 4 2 1"),
            "insertion": ("4", "0"),
            "merge": ("LRLRRL", "LRRLRL"),
            "prefix": ("8", "0"),
            "window": ("11", "9"),
            "stairs": ("13", "5"),
            "gcd": ("4", "5"),
            "power": ("32", "64"),
            "bfs": ("3", "1"),
            "defer": ("321", "231"),
            "catch": ("4", "-2"),
            "syntax": ("9", None),
            "readonly": ("7", None),
            "bounds": ("7", None),
        }
        errors = {
            "syntax": ("compile", "invalid syntax"),
            "readonly": ("compile", "cannot assign to a read-only value"),
            "bounds": ("runtime", "array index out of bounds"),
        }
        with work_directory("yc-learn-") as directory:
            lessons = self.export(directory)
        self.assertEqual([lesson["key"] for lesson in lessons], list(expected))
        self.assertEqual(len({lesson["title"] for lesson in lessons}), len(expected))
        self.assertEqual(len({lesson["topic"] for lesson in lessons}), 7)
        hits = {
            "search": (3, 4), "binary": (2, 3), "pairs": (2, 4),
            "bubble": (6, 6), "insertion": (3, 3), "merge": (6, 6),
            "prefix": (5, 5), "window": (4, 5), "stairs": (5, 3),
            "gcd": (3, 2), "power": (4, 4), "bfs": (5, 5),
        }
        self.assertEqual({entry["key"] for entry in lessons if entry["topic"] == "算法"}, hits.keys())
        for lesson in lessons:
            key = lesson["key"]
            self.assertIn(lesson["stage"], range(6))
            self.assertTrue(all(lesson[k] for k in ("hint", "question", "answer", "experiment")))
            self.assertEqual(lesson["source"].count(lesson["before"]), 1)
            self.assertEqual(lesson["variant"]["source"], lesson["source"].replace(lesson["before"], lesson["after"]))
            for i, case in enumerate((lesson, lesson["variant"])):
                with self.subTest(lesson=key, variant=i):
                    output = expected[key][i]
                    if output is None:
                        phase, message = errors[key]
                        self.assertEqual(case["expectedError"], phase)
                        self.assertIn(message, (case if phase == "compile" else case["vm"])["error"])
                        self.assertEqual("vm" in case, phase == "runtime")
                        continue
                    self.assertNotIn("expectedError", case)
                    self.assertTrue(case["tree"]["nodes"] and case["ir"] and case["c"])
                    self.assertEqual(case["vm"]["exit"], 0)
                    self.assertEqual(case["vm"]["output"], output)
                    if key in hits:
                        trace = case["algorithm"]
                        self.assertEqual(trace["key"], key)
                        self.assertTrue(trace["time"] and trace["space"] and trace["group"])
                        frames = [s for s in case["vm"]["steps"] if s["pc"] == trace["pc"]]
                        self.assertEqual(len(frames), hits[key][i])
                        for event in frames:
                            names = {name for name, _, _ in event["values"]}
                            self.assertLessEqual(set(trace["watch"].split()), names)
                            self.assertLessEqual(trace["pointers"].keys(), event.get("arrays", {}).keys())

    def test_algorithm_frames_preserve_state_before_and_after_writes(self):
        from src.learn import bundled_lessons

        items = {item["key"]: item for item in bundled_lessons(1000, set()) if "algorithm" in item}

        def frames(case):
            return [s for s in case["vm"]["steps"] if s["pc"] == case["algorithm"]["pc"]]

        binary = frames(items["binary"]["variant"])
        self.assertEqual([next(v for n, _, v in s["values"] if n == "mid") for s in binary], ["3", "5", "4"])
        bubble = frames(items["bubble"])
        self.assertEqual(bubble[0]["arrays"]["items"], ["5", "1", "4", "2"])
        self.assertEqual(bubble[1]["arrays"]["items"], ["1", "5", "4", "2"])
        self.assertEqual(frames(items["stairs"])[-1]["arrays"]["ways"], list("112358") + ["13"])
        self.assertEqual([s["registers"]["EAX"] for s in frames(items["gcd"])], ["8", "4", "0"])
        for case in (items["merge"], items["merge"]["variant"]):
            self.assertEqual(case["vm"]["steps"][-1]["arrays"]["merged"], list("124456"))
        self.assertEqual(frames(items["bfs"])[-1]["arrays"]["dist"], list("01123"))
        self.assertEqual(frames(items["bfs"]["variant"])[-1]["arrays"]["dist"], list("01121"))

    def test_custom_source_does_not_execute_by_default_and_escapes_html(self):
        with work_directory("yc-learn-") as directory:
            source = directory / "学习 示例.y"
            source.write_text('text word="梨🍐</script><img>";\nauto n=9007199254740993;\noutnum(n);', encoding="utf-8")
            with patch.object(Runner, "RUN", side_effect=AssertionError("unexpected execution")):
                report, = self.export(directory, source)
            self.assertNotIn("vm", report)
            self.assertIn("梨🍐</script><img>", report["source"])
            recorded, = self.export(directory, source, "--run")
            self.assertEqual(recorded["vm"]["output"], "9007199254740993")
            self.assertIn("9007199254740993", recorded["vm"]["steps"][-1]["memory"])

    def test_partial_results_and_limits_keep_completed_steps(self):
        with work_directory("yc-learn-") as directory:
            source = directory / "partial.y"
            source.write_text("int good=7;\nint broken=;", encoding="utf-8")
            report, = self.export(directory, source, status=1)
            self.assertIn("invalid syntax", report["error"])
            self.assertTrue(report["tree"]["nodes"])
            self.assertEqual(report["focus"], 2)
            source.write_text("int i=1; while(i){i=1;}", encoding="utf-8")
            report, = self.export(directory, source, "--run", "--max-steps", "7", status=1)
            self.assertEqual(len(report["vm"]["steps"]), 7)
            self.assertTrue(report["vm"]["stopped"])
            source.write_text("int zero=0; outnum(3/zero);", encoding="utf-8")
            report, = self.export(directory, source, "--run", status=1)
            self.assertIn("division by zero", report["vm"]["error"])
            self.assertEqual(report["vm"]["steps"][-1]["next"], report["vm"]["pc"])

    def test_replay_stops_before_input_and_accepts_exact_step_budget(self):
        with work_directory("yc-learn-") as directory:
            source = directory / "interactive.y"
            source.write_text("outnum(7); int ch; ch=in(); outnum(ch);", encoding="utf-8")
            report, = self.export(directory, source, "--run", status=1)
            vm = report["vm"]
            self.assertEqual(vm["output"], "7")
            self.assertIsNone(vm["exit"])
            self.assertIn("输入", vm["stopped"])
            self.assertTrue(report["ir"][vm["steps"][-1]["next"]]["code"].startswith("IN "))
            source.write_text("outnum(4);", encoding="utf-8")
            report, = self.export(directory, source, "--run", "--max-steps", "1")
            self.assertEqual(report["vm"]["exit"], 0)
            self.assertEqual(report["vm"]["output"], "4")

    def test_project_sources_and_include_protection(self):
        with work_directory("yc-learn-") as directory:
            (directory / "yproject.toml").write_text(
                '[project]\nsource="main.y"\n[modules]\nprovider="helper.y"\n', encoding="utf-8")
            helper = directory / "helper.y"
            helper.write_text("export int value(){return 42;}", encoding="utf-8")
            (directory / "main.y").write_text("import provider as p;\noutnum(p::value());", encoding="utf-8")
            report, = self.export(directory, "--project", directory, "--run")
            self.assertEqual(report["vm"]["output"], "42")
            self.assertTrue(any(not row.get("entry") and row.get("file") == "helper.y" for row in report["ir"]))
            alias = directory / "alias.html"
            os.link(helper, alias)
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                self.assertEqual(cli_main(["learn", "--project", str(directory), "-o", str(alias)]), 1)
            self.assertIn("overwrite the input", stderr.getvalue())
            self.assertEqual(helper.read_text(encoding="utf-8"), "export int value(){return 42;}")


class ParseIsolationTests(unittest.TestCase):
    def test_assertion_uses_the_normalized_condition_when_message_is_omitted(self):
        from src.source_format import format_source
        from src.vm.runner import ExecutionError

        source = """int assert(int n){return n+1;}
int main(){
int count=assert(2);
assert (count==3);
assert /* explanation */ !false;
assert (count==4) || false;
return 0;
}
"""
        formatted = format_source(source)
        self.assertIn("    int count=assert(2);", formatted)
        self.assertIn("    assert (count==3);", formatted)
        self.assertEqual(format_source(formatted), formatted)
        path = ROOT / "断言.y"
        for program in (source, formatted):
            locations = {}
            ir = compile_source(path, source_text=program, locations=locations)
            runner = Runner(verbose=False, stdout=io.StringIO())
            runner.set_debug(enabled=False, locations=locations)
            with self.subTest(program=program), self.assertRaises(ExecutionError) as failure:
                runner.RUN(ir)
            self.assertIn("assertion failed: (count==4) || false", str(failure.exception))
            self.assertIn(f"{path}:6", str(failure.exception))

    def test_assertion_reports_non_text_messages_during_compilation(self):
        from src.frontend.preprocessor import SourceError

        sources = ("int main(){assert true, 5;return 0;}",
                   "int main(){int message[2];assert false, message;return 0;}")
        for source in sources:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, "assert message requires text"):
                compile_source(ROOT / "assert-message-type.y", source_text=source)

    def test_grammar_alternatives_preserve_adjacent_less_than_operators(self):
        choice = "$<OP|STRING>$"
        for symbol in ("<", "<=", ">", ">=", "==", "!="):
            with self.subTest(symbol=symbol):
                self.assertEqual(
                    Compiler.revise_config(choice + symbol + choice),
                    [f"${left}${symbol}${right}$" for left in ("OP", "STRING") for right in ("OP", "STRING")],
                )
        self.assertEqual(Compiler.revise_config("$IF$<;|>"), ["$IF$;", "$IF$"])
        self.assertEqual(Compiler.revise_config(r"<\w|\s>"), [r"\w", r"\s"])

    def test_computed_text_cannot_be_used_after_its_scope(self):
        from src.frontend.preprocessor import SourceError

        cases = (
            ('text make(text source){return source+"!";}', "cannot return a view"),
            ('int main(){text saved=""; {text value="梨"; saved=value[:];} println(saved);return 0;}',
             "has left its owner's scope"),
            ('int main(){text value="梨";value[0]="桃";return 0;}', "text characters cannot be assigned"),
        )
        for source, diagnostic in cases:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, diagnostic):
                compile_source(ROOT / "computed-text-borrow.y", source_text=source)

    def test_text_operators_report_invalid_indices_and_strides(self):
        from src.vm.runner import ExecutionError

        for access, diagnostic in (("value[-3]", "text index is out of bounds"),
                                   ("value[::step]", "text slice step cannot be zero")):
            source = ('int main(){text value="梨🐈";int step=0;println(' + access + ');return 0;}')
            ir = compile_source(ROOT / "computed-text-index.y", source_text=source)
            with self.subTest(access=access), self.assertRaisesRegex(ExecutionError, diagnostic):
                Runner(verbose=False, stdout=io.StringIO()).RUN(ir)

    def test_text_operator_temporaries_are_released_in_conditions_and_loop_bodies(self):
        source = '''
        int repetitions(text word) {
            int count=0;
            while(count<200 && len(word+"!")>0) {
                auto pair=(word+"子")[0:1];
                count++;
                if(count%2==0) { continue; }
                if(len(pair)==0) { return -1; }
            }
            return count;
        }
        int main() { println(repetitions(u8"梨🐈")); return 0; }
        '''
        ir = compile_source(ROOT / "computed-text-loop.y", source_text=source)
        output = io.StringIO()
        runner = Runner(verbose=False, stdout=output)
        own = runner._own_text
        peak = 0
        observed_owners = None

        def track(text, owners):
            nonlocal peak, observed_owners
            observed_owners = owners
            peak = max(peak, len(owners) + 1)
            return own(text, owners)

        with patch.object(runner, "_own_text", side_effect=track):
            runner.RUN(ir)
        self.assertEqual(output.getvalue(), "200\n")
        self.assertLessEqual(peak, 2)
        self.assertEqual(observed_owners, {})

    def test_dictionary_loop_keys_and_values_remain_local_to_the_iteration(self):
        from src.frontend.preprocessor import SourceError

        before = 'result::Status main() { auto labels={"甲":"乙"}; text saved=""; '
        after = 'println(saved); return result::success(); }'
        samples = (
            ('for(auto key, value in labels) { saved=key; }', "has left its owner's scope"),
            ('for(auto key, value in labels) { saved=value; }', "has left its owner's scope"),
            ('for(ref key in labels) {}', "requires by-value loop variables"),
            ('for(auto key, key in labels) {}', "must be distinct names"),
        )
        for body, diagnostic in samples:
            with self.subTest(body=body), self.assertRaisesRegex(SourceError, diagnostic):
                compile_source(ROOT / "dictionary-loop-binding.y", source_text=before + body + after)

    def test_dictionary_loop_cleans_a_partial_snapshot_and_leaves_the_source_intact(self):
        source = '''
        result::Status main() {
            auto counts=dict();
            counts["梨"]=2;
            counts["桃"]=1;
            try {
                for(auto key, count in counts) { println("unexpected entry"); }
            } catch(result::Error error) {
                println(error.message);
            }
            println(len(counts));
            println(counts["梨"]);
            return result::success();
        }
        '''
        ir = compile_source(ROOT / "dictionary-snapshot-failure.y", source_text=source)
        output = io.StringIO()
        runner = Runner(verbose=False, stdout=output)
        own = runner._own_text
        allocations = []

        def fail_second_snapshot_key(text, owners):
            allocations.append(owners)
            if len(allocations) == 4:
                raise MemoryError
            return own(text, owners)

        with patch.object(runner, "_own_text", side_effect=fail_second_snapshot_key):
            runner.RUN(ir)
        self.assertEqual(output.getvalue(), "could not copy the record text\n2\n2\n")
        self.assertEqual(len(allocations), 4)
        self.assertTrue(all(not owners for owners in allocations))

    def test_dictionary_loop_borrows_keys_from_its_private_snapshot(self):
        source = '''
        result::Status main() {
            auto counts={"甲":2,"乙":3};
            int total=0;
            for(auto key, count in counts) {
                counts.clear();
                total+=count;
            }
            println(total);
            return result::success();
        }
        '''
        ir = compile_source(ROOT / "dictionary-snapshot-allocation.y", source_text=source)
        output = io.StringIO()
        runner = Runner(verbose=False, stdout=output)
        own = runner._own_text
        allocations = []

        def track(text, owners):
            allocations.append(owners)
            return own(text, owners)

        with patch.object(runner, "_own_text", side_effect=track):
            runner.RUN(ir)
        self.assertEqual(output.getvalue(), "5\n")
        self.assertEqual(len(allocations), 4)
        self.assertTrue(all(not owners for owners in allocations))

    def test_record_list_owns_text_until_the_snapshot_scope_ends(self):
        from src.frontend.preprocessor import SourceError

        declarations = 'data class User { text name; };'
        body = 'using auto people=list([User("林")])?;'
        samples = (
            ('text saved=""; {auto user=people[0]; saved=user.name;} println(saved);',
             r"borrowed view from 'user' has left its owner's scope"),
            ('for(auto user in people) { user.name="周"; }', "cannot assign to a read-only value"),
        )
        for statements, diagnostic in samples:
            source = declarations + "result::Status main() {" + body + statements + "return result::success();}"
            with self.subTest(statements=statements), self.assertRaisesRegex(SourceError, diagnostic):
                compile_source(ROOT / "record-list-lifetime.y", source_text=source)

    def test_record_list_rolls_back_a_partially_copied_row(self):
        source = '''
        data class User { text name; text group; };
        result::Status main() {
            using auto people=list([User("旧成员","旧组")])?;
            using auto name=f"成员{8}";
            using auto group=f"第{2}组";
            try {
                people[0]=User(name.view(),group.view());
                println("unexpected success");
            } catch(result::Error error) {
                println(error.message);
            }
            auto user=people[0];
            println(user);
            return result::success();
        }
        '''
        ir = compile_source(ROOT / "record-list-copy-failure.y", source_text=source)

        class FailingRunner(Runner):
            allocations = 0

            def _own_text(self, text, owners):
                self.owners = owners
                self.allocations += 1
                if self.allocations == 4:
                    raise MemoryError
                return super()._own_text(text, owners)

        output = io.StringIO()
        runner = FailingRunner(verbose=False, stdout=output)
        runner.RUN(ir)
        self.assertEqual(runner.allocations, 4)
        self.assertEqual(output.getvalue(), "could not copy the record text\nUser(name=旧成员, group=旧组)\n")
        self.assertFalse(runner.owners)

    def test_record_loop_frees_row_snapshots_on_each_exit(self):
        source = '''
        data class User { text name; };
        result::Status leave(int mode) {
            auto people=list<User>();
            auto name=f"成员{mode}";
            people.append(User(name.view()))?;
            for(auto user in people) {
                println(user.name);
                if(mode==0) { continue; }
                if(mode==1) { break; }
                if(mode==2) { return result::success(); }
                result::failure(-3)?;
            }
            return result::success();
        }
        result::Status main() {
            leave(0)?;
            leave(1)?;
            leave(2)?;
            try { leave(3)?; } catch(result::Error error) { println(error.code); }
            return result::success();
        }
        '''
        ir = compile_source(ROOT / "record-loop-exits.y", source_text=source)
        output = io.StringIO()
        runner = Runner(verbose=False, stdout=output)
        owner_maps = []
        own = runner._own_text

        def track(text, owners):
            owner_maps.append(owners)
            return own(text, owners)

        with patch.object(runner, "_own_text", side_effect=track):
            runner.RUN(ir)
        self.assertEqual(output.getvalue(), "成员0\n成员1\n成员2\n成员3\n-3\n")
        self.assertEqual(len(owner_maps), 12)
        self.assertTrue(all(not owners for owners in owner_maps))

    def test_text_loop_items_cannot_escape_iteration(self):
        from src.frontend.preprocessor import SourceError

        samples = (
            ('text leak() { using auto fields=collections::TextList(); '
             'for(auto item in fields) { return item; } return ""; }',
             "cannot return a view"),
            ('result::Status main() { text saved=""; for(auto item in split("a", ",")?) { saved=item; } '
             'println(saved); return result::success(); }', "has left its owner's scope"),
            ('result::Status main() { for(auto item in split("a", ",")?) { result::failure_with(-1,item)?; } '
             'return result::success(); }', "cannot propagate a result that borrows a text loop item"),
            ('int main() { using auto fields=collections::TextList(); '
             'for(ref item in fields) {} return 0; }', "by-value loop variable"),
        )
        for source, diagnostic in samples:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, diagnostic):
                compile_source(ROOT / "text-loop-escape.y", source_text=source)

    def test_standard_defaults_leave_unused_modules_unloaded(self):
        included = set()
        compile_source(
            ROOT / "standard-defaults-unused.y",
            source_text=(
                'namespace math { int checked_add(int n, int m){return n-m;} }\n'
                'void println(int x){outnum(x);}\n'
                'println(math::checked_add(8, 3));out("range(3) io::println(0)");'
            ),
            included_files=included,
        )
        self.assertFalse({Path(path).name for path in included} & {"std_io.y", "std_iter.y", "std_math.y"})

    def test_help_and_version_do_not_load_the_compiler(self):
        script = (
            "import runpy, sys\n"
            "sys.modules['src.cli'] = None\n"
            "runpy.run_path('main.py', run_name='__main__')\n"
        )
        for arguments, expected in ((["--version"], "y_compiler "), (["run", "--help"], "usage: yc run")):
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, "-X", "utf8", "-c", script, *arguments], cwd=ROOT,
                                        capture_output=True, text=True, encoding="utf-8", timeout=15)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertTrue(result.stdout.startswith(expected), result.stdout)

    def test_cancelled_analysis_stops_before_sending_an_incomplete_parse(self):
        from src.frontend.parser import CompilationCancelled

        checks = 0
        syntax = []

        def cancelled():
            nonlocal checks
            checks += 1
            return checks >= 20

        with self.assertRaises(CompilationCancelled):
            compile_source(ROOT / "stale-editor-buffer.y", source_text="out(65);\n" * 200,
                           cancelled=cancelled, syntax_handler=lambda *snapshot: syntax.append(snapshot))
        self.assertEqual(checks, 20)
        self.assertEqual(syntax, [])

    def test_unsupported_operator_declarations_are_reported_in_source(self):
        from src.frontend.preprocessor import SourceError

        source = ROOT / "operator-declaration.y"
        for operation in ("+", "*", "|", "^"):
            with self.subTest(operation=operation), self.assertRaisesRegex(
                    SourceError, "operator declarations are unsupported") as caught:
                compile_source(source, source_text=f"int--{operation}--probe(int n){{return n;}}")
            self.assertEqual((caught.exception.path, caught.exception.line, caught.exception.column), (source, 1, 1))

    def test_grammar_edits_keep_existing_parsers_isolated(self):
        with work_directory("yc grammar ") as temporary:
            grammar = Path(temporary) / "grammar.txt"
            grammar.write_text("ENTRY:a:\n", encoding="utf-8")
            first = Compiler(trace=None)
            first.construct_componets(grammar)
            self.assertTrue(first.ana2("a")[0])
            grammar.write_text("ENTRY:b:\n", encoding="utf-8")
            second = Compiler(trace=None)
            second.construct_componets(grammar)
            self.assertTrue(second.ana2("b")[0])
            self.assertFalse(second.ana2("a")[0])
            self.assertTrue(first.ana2("a")[0])

    def test_vm_runs_if_only_the_default_ir_output_cannot_be_written(self):
        with work_directory("yc default output ") as temporary:
            directory = Path(temporary)
            source = directory / "program.y"
            source.write_text("out(65);", encoding="utf-8")
            with patch("src.cli.save_ir", side_effect=PermissionError("IR file is locked")):
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    status = cli_main([str(source)], default_output=directory)
                self.assertEqual((status, stdout.getvalue(), stderr.getvalue()), (0, "A", ""))
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    status = cli_main([str(source), "-o", str(directory / "explicit.ir")],
                                      default_output=directory)
                self.assertEqual((status, stdout.getvalue()), (1, ""))
                self.assertIn("IR file is locked", stderr.getvalue())

            default_ir = directory / "IR.txt"
            default_ir.write_text("out(66);", encoding="utf-8")
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                status = cli_main([str(default_ir)], default_output=directory)
            self.assertEqual((status, stdout.getvalue()), (0, "B"))
            self.assertEqual(default_ir.read_text(encoding="utf-8"), "out(66);")


    def test_scope_index_preserves_lookup_order(self):
        from src.frontend.tokens import varea, y_token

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
            compiler.construct_componets(ROOT / "src" / "frontend" / "grammar.txt")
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
            compiler.construct_componets(ROOT / "src" / "frontend" / "grammar.txt")
            with self.assertRaisesRegex(ValueError, "undefined type 'Missing'"):
                compiler.Complie_file("class Bad{int n;void broken(Missing m){n=1;}};")
            self.assertFalse(codegen._in_method())
            self.assertFalse(codegen.in_parameters())
            ok, ir = compiler.Complie_file("int data[2];data[0]=65;out(data[0]);")
        self.assertTrue(ok)
        output = io.StringIO()
        with redirect_stdout(output):
            Runner(verbose=False).RUN(ir)
        self.assertEqual(output.getvalue(), "A")

    def test_concurrent_compilations_keep_call_and_parameter_state_separate(self):
        with work_directory("yc concurrent ") as temporary:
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
            lower = codegen.Complie

            def wait_in_method(name, rule, operands, children, area, **options):
                result = lower(name, rule, operands, children, area, **options)
                if name == "FUNCNAME" and operands == ["put"]:
                    both_in_method.wait(timeout=10)
                return result

            with patch("src.frontend.codegen.Complie", side_effect=wait_in_method), ThreadPoolExecutor(2) as pool:
                programs = list(pool.map(compile_source, sources))
        output = io.StringIO()
        with redirect_stdout(output):
            for program in programs:
                Runner(verbose=False).RUN(program)
        self.assertEqual(output.getvalue(), "AB")


class DebuggerTests(unittest.TestCase):
    def test_watches_can_read_qualified_global_scalars_and_slices(self):
        source = ROOT / "tests/cases/t151_namespace_variables.y"
        with work_directory("yc namespace watches ") as temporary:
            directory = Path(temporary)
            ir = directory / "debug.ir"
            commands = directory / "commands.txt"
            commands.write_text("print amount\nprint counts::view[1]\nc\n", encoding="utf-8")
            flags = [sys.executable, str(ROOT / "main.py")]
            subprocess.run([*flags, str(source), "--target", "ir", "--debug-symbols", "-o", str(ir)],
                           check=True, capture_output=True, timeout=10)
            result = subprocess.run(
                [*flags, str(ir), "--from-ir", "--debug-commands", str(commands),
                 "--breakpoint", "counts::bump if counts::amount == 3"],
                capture_output=True, timeout=10,
            )
        self.assertEqual((result.returncode, result.stdout), (0, b"5 6 80 100 3 3 42"), result.stderr)
        self.assertRegex(result.stderr, rb"amount \[\d+\] = 3")
        self.assertRegex(result.stderr, rb"counts::view\[1\] \[\d+\] = 6")

    def test_vm_profile_reports_program_counters_without_mixing_stdout(self):
        with work_directory("yc profile mode ") as temporary:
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
            report = folder / "reports" / "hotspots.json"
            profiled = [*driver, "--profile-source", str(report)]
            complete = subprocess.run(profiled, cwd=folder, capture_output=True, timeout=15)
            self.assertEqual((complete.returncode, complete.stdout, complete.stderr), (7, b"C", b""))
            counts = json.loads(report.read_bytes())
            self.assertEqual(counts["unmapped_instructions"], 0)
            self.assertEqual(counts["source_lines"], [
                {"path": str(script), "line": line, "instructions": 1} for line in range(1, 5)
            ])
            partial = subprocess.run([*profiled, "--max-steps", "2"], cwd=folder, capture_output=True, timeout=15)
            self.assertEqual(partial.returncode, 1)
            self.assertIn(b"instruction limit (2) reached", partial.stderr)
            self.assertEqual(json.loads(report.read_bytes())["total_instructions"], 2)

            included = folder / "included code.y"
            included.write_text("int count(int n){\nint total=0;\nfor(int i=0;i<n;i++){total+=i;}\nreturn total;\n}",
                                encoding="utf-8")
            program = folder / "program.y"
            program.write_text('#include "included code.y"\noutnum(count(7));\n', encoding="utf-8")
            sourced = subprocess.run([*driver[:4], str(program), "--profile-source", str(report)], cwd=folder,
                                    capture_output=True, timeout=15)
            self.assertEqual((sourced.returncode, sourced.stdout), (0, b"21"), sourced.stderr)
            counts = json.loads(report.read_bytes())
            hottest = counts["source_lines"][0]
            self.assertEqual((Path(hottest["path"]).name, hottest["line"]), (included.name, 3))
            self.assertGreater(hottest["instructions"], 7)
            self.assertEqual(sum(item["instructions"] for item in counts["source_lines"]) + counts["unmapped_instructions"],
                             counts["total_instructions"])

    def test_debugger_until_breaks_once_and_leaves_persistent_breakpoints(self):
        with work_directory("yc until ") as temporary:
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
        with work_directory("yc debugger ") as temporary:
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
        with work_directory("yc skip hits ") as temporary:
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
        with work_directory("yc conditional break ") as temporary:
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
        with work_directory("yc debugger ") as temporary:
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
        with work_directory("yc debugger ") as temporary:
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
        with work_directory("yc fault ") as temporary:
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
        with work_directory("yc trace locations ") as temporary:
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

    def test_default_vm_runtime_error_names_the_included_source_statement(self):
        with work_directory("yc runtime location ") as temporary:
            directory = Path(temporary)
            included = directory / "math.y"
            source = directory / "entry.y"
            included.write_text("auto divide(int input){\n    int divisor=input;\n    return 4/divisor;\n}\n",
                                encoding="utf-8")
            source.write_text('#include "math.y"\noutnum(divide(0));\n', encoding="utf-8")
            exported = directory / "debug.ir"
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            options = dict(capture_output=True, text=True, encoding="utf-8", timeout=15)
            export = subprocess.run([*driver, str(source), "--target", "ir", "--debug-symbols",
                                     "-o", str(exported)], **options)
            self.assertEqual(export.returncode, 0, export.stderr)
            for arguments in ([str(source), "-o", str(directory / "run.ir")], [str(exported), "--from-ir"]):
                with self.subTest(arguments=arguments):
                    result = subprocess.run([*driver, *arguments], **options)
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertRegex(result.stderr, r"^y runtime: IR instruction \d+: division by zero")
                    self.assertTrue(result.stderr.rstrip().endswith(f"({included}:3)"), result.stderr)
                    self.assertEqual(len(result.stderr.splitlines()), 1)

    def test_worker_fault_backtrace_shows_source_without_synthetic_caller(self):
        with work_directory("yc thread trace ") as temporary:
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
        with work_directory("yc debug locals ") as temporary:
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

    def test_debugger_displays_real_values_and_reference_loops_in_saved_ir(self):
        with work_directory("yc debug real ") as temporary:
            directory = Path(temporary)
            source = directory / "real.y"
            source.write_text(
                'real threshold=1.25;\n'
                'void observe(ref real increment){\n'
                ' auto matrix=[[2.5,4.0]];\n'
                ' for(ref row in matrix){\n'
                '  for(ref cell in row){\n'
                '   cell+=increment;\n'
                '   increment+=1;\n'
                '  }\n'
                ' }\n'
                ' outnum(matrix[0][0]);\n'
                '}\n'
                'observe(&threshold);\n', encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            intermediate = directory / "real.ir"
            exported = subprocess.run(
                [*driver, str(source), "--target", "ir", "--debug-symbols", "-o", str(intermediate)],
                capture_output=True, timeout=15,
            )
            self.assertEqual(exported.returncode, 0, exported.stderr)
            annotations = intermediate.read_text(encoding="utf-8")
            self.assertRegex(annotations, r"y-variable observe increment \d+ ref real")
            self.assertRegex(annotations, r"y-block \d+ \d+ \d+ row \d+ ref 2 real")
            commands = directory / "commands.txt"
            commands.write_text(
                "print threshold\nprint increment\nprint row[0]\nprint cell\n"
                "set increment = 2.0\nset increment = nan\nwatch cell\ncontinue\n"
                "print cell\ncontinue\n", encoding="utf-8",
            )
            options = ["--breakpoint", "real.y:6 if cell == 2.5", "--debug-commands", str(commands)]
            for inputs in ([str(source), "-o", str(directory / "live.ir")], [str(intermediate), "--from-ir"]):
                with self.subTest(inputs=inputs):
                    result = subprocess.run([*driver, *inputs, *options], capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"4.5"), result.stderr)
                    self.assertRegex(result.stderr, rb"threshold \[\d+\] = 1\.25")
                    self.assertRegex(result.stderr, rb"increment \[\d+\] = 1\.25")
                    self.assertRegex(result.stderr, rb"row\[0\] \[\d+\] = 2\.5")
                    self.assertIn(b"increment = 2.0", result.stderr)
                    self.assertIn(b"Expected a finite Y real literal.", result.stderr)
                    self.assertRegex(result.stderr, rb"Watch cell \[\d+\] changed from 2\.5 to 4\.5")
                    self.assertRegex(result.stderr, rb"cell \[\d+\] = 4\.5")

    def test_debugger_resolves_nested_object_fields_and_implicit_receivers(self):
        with work_directory("yc debug objects ") as temporary:
            directory = Path(temporary)
            source = directory / "objects.y"
            source.write_text(
                'class Point{\n real x;\n int bins[2];\n void shift(){\n  this.x+=1;\n }\n};\n'
                'class Frame{Point points[2];};\n'
                'Frame frame;frame.points[1].x=2.5;frame.points[1].bins[1]=7;\n'
                'frame.points[1].shift();\n'
                'outnum(frame.points[1].x);\n'
                'if(1){\n int frame=9;\n outnum(frame);\n}\n', encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            intermediate = directory / "objects.ir"
            exported = subprocess.run(
                [*driver, str(source), "--target", "ir", "--debug-symbols", "-o", str(intermediate)],
                capture_output=True, timeout=15,
            )
            self.assertEqual(exported.returncode, 0, exported.stderr)
            annotations = intermediate.read_text(encoding="utf-8")
            self.assertIn("y-object - frame ", annotations)
            self.assertIn("y-object Point.shift this ", annotations)
            commands = directory / "commands.txt"
            commands.write_text(
                "locals\nprint this.x\nprint frame.points[1].bins[1]\nwatch this.x\ncontinue\n"
                "print this.x\nunwatch this.x\ncontinue\n"
                "print frame.points[1].x\nprint frame.points[2].x\ncontinue\n"
                "print frame.points[1].x\ncontinue\n", encoding="utf-8",
            )
            options = ["--breakpoint", "Point.shift", "--breakpoint", "objects.y:11 if frame.points[1].x == 3.5",
                       "--breakpoint", "objects.y:14", "--debug-commands", str(commands)]
            for inputs in ([str(source), "-o", str(directory / "live.ir")], [str(intermediate), "--from-ir"]):
                with self.subTest(inputs=inputs):
                    result = subprocess.run([*driver, *inputs, *options], capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"3.59"), result.stderr)
                    self.assertIn(b"this (Point)", result.stderr)
                    self.assertRegex(result.stderr, rb"this\.x \[\d+\] = 2\.5")
                    self.assertRegex(result.stderr, rb"frame\.points\[1\]\.bins\[1\] \[\d+\] = 7")
                    self.assertRegex(result.stderr, rb"Watch this\.x \[\d+\] changed from 2\.5 to 3\.5")
                    self.assertRegex(result.stderr, rb"frame\.points\[1\]\.x \[\d+\] = 3\.5")
                    self.assertIn(b"Array index 2 is outside 0..1 for 'points'.", result.stderr)
                    self.assertIn(b"Debug variable 'frame' has no object fields.", result.stderr)

    def test_debugger_reads_slice_dimensions_and_nested_foreign_fields(self):
        with work_directory("yc debug slices ") as temporary:
            directory = Path(temporary)
            source = directory / "slices.y"
            source.write_text(
                "extern record rawPart(real32 _weight) as Inner;\n"
                "extern record value Item(rawPart inner,real score) as Outer;\n"
                "real read(Item records[],real values[]){\n"
                " return records[1].inner._weight+values[2];\n"
                "}\n"
                "Item records[2];records[1].inner._weight=2.5;\n"
                "real values[3]=[0,0,1.25];auto selected=slice(values,1,2);\n"
                "outnum(read(records,values));\n",
                encoding="utf-8",
            )
            driver = [sys.executable, "-X", "utf8", str(ROOT / "main.py")]
            ir = directory / "slices.ir"
            exported = subprocess.run(
                [*driver, str(source), "--target", "ir", "--debug-symbols", "-o", str(ir)],
                capture_output=True, timeout=15,
            )
            self.assertEqual(exported.returncode, 0, exported.stderr)
            self.assertIn("values 2 ref length=3 real", ir.read_text(encoding="utf-8"))
            commands = directory / "commands.txt"
            commands.write_text(
                "locals\nprint records[1].inner._weight\nprint values[2]\nprint selected[1]\n"
                "print records[2].inner._weight\ncontinue\n",
                encoding="utf-8",
            )
            options = ["--breakpoint", "read", "--debug-commands", str(commands)]
            for inputs in ([str(source), "-o", str(directory / "live.ir")], [str(ir), "--from-ir"]):
                with self.subTest(inputs=inputs):
                    result = subprocess.run([*driver, *inputs, *options], capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (0, b"3.75"), result.stderr)
                    self.assertIn(b"records[2] (Item)", result.stderr)
                    self.assertIn(b"values[3]", result.stderr)
                    self.assertRegex(result.stderr, rb"records\[1\]\.inner\._weight \[\d+\] = 2\.5")
                    self.assertRegex(result.stderr, rb"values\[2\] \[\d+\] = 1\.25")
                    self.assertRegex(result.stderr, rb"selected\[1\] \[\d+\] = 1\.25")
                    self.assertIn(b"Array index 2 is outside 0..1 for 'records'.", result.stderr)

    def test_debugger_resolves_shadowed_block_values_in_source_and_saved_ir(self):
        with work_directory("yc debug block ") as temporary:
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

    def test_debugger_summarizes_option_and_result_without_reading_inactive_payloads(self):
        with work_directory("yc debug option ") as temporary:
            directory = Path(temporary)
            program = directory / "option.y"
            program.write_text(
                'import std.option as o;\nimport std.result as r;\n'
                'int main(){\n'
                'auto zero=o::some(0);\n'
                'auto absent=o::none<int>();\n'
                'auto good=o::some(r::ok(u8"数值 🍎"));\n'
                'auto bad=r::err_with<int>(-7,u8"读取失败");\n'
                'auto status=r::success();\n'
                'auto captured=bad.error();\n'
                'out("ok");return 0;\n}',
                encoding="utf-8",
            )
            commands = directory / "commands.txt"
            commands.write_text("locals\nprint bad.failure.code\ncontinue\n", encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(program), "--breakpoint", "option.y:10",
                 "--debug-commands", str(commands)], cwd=directory, capture_output=True, timeout=25,
            )
            self.assertEqual((run.returncode, run.stdout), (0, b"ok"), run.stderr)
            diagnostics = run.stderr.decode("utf-8")
            for name, text in (("zero", "Some(0)"), ("absent", "None"), ("good", 'Some(Ok("数值 🍎"))'),
                               ("bad", 'Err(-7, "读取失败")'), ("status", "Ok()"),
                               ("captured", 'Error(-7, "读取失败")')):
                self.assertRegex(diagnostics, rf"{name} \[\d+\] = {re.escape(text)}")
            self.assertRegex(diagnostics, r"bad\.failure\.code \[\d+\] = -7")

    def test_debugger_locals_shows_accessible_bindings_and_array_shapes(self):
        with work_directory("yc debug locals ") as temporary:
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
        with work_directory("yc debug array ") as temporary:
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
        with work_directory("yc debug bounds ") as temporary:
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
        with work_directory("yc source map ") as temporary:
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
        with work_directory("yc saved source map ") as temporary:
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
        with work_directory("yc debug lines ") as temporary:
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
        with work_directory("yc macro lines ") as temporary:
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
        with work_directory("yc step-line ") as temporary:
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
        with work_directory("yc next-line ") as temporary:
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
        with work_directory("yc typedef locations ") as temporary:
            program = Path(temporary) / "alias.y"
            program.write_text("typedef int Number;\nNumber count;count=65;\nout(count);\n",
                               encoding="utf-8")
            locations = {}
            plain = compile_source(program)
            self.assertEqual(compile_source(program, locations=locations), plain)
            self.assertIn((str(program), 2), locations.values())
            self.assertIn((str(program), 3), locations.values())

    def test_source_lines_survive_constant_declarations_with_adjacent_code(self):
        with work_directory("yc const locations ") as temporary:
            program = Path(temporary) / "const.y"
            program.write_text("const int FIRST=65;const int SECOND=66;out(FIRST);\nout(SECOND);\n",
                               encoding="utf-8")
            locations = {}
            ordinary = compile_source(program)
            self.assertEqual(compile_source(program, locations=locations), ordinary)
            self.assertEqual(ordinary, "OUT 65\nOUT 66\n")
            self.assertEqual(locations, {0: (str(program), 1), 1: (str(program), 2)})

    def test_source_locations_survive_multiline_and_included_enums(self):
        with work_directory("yc enum locations ") as temporary:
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
        with work_directory("yc named watch ") as temporary:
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
        with work_directory("yc debugger ") as temporary:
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
        with work_directory("yc debugger ") as temporary:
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
        self.directory = self.enterContext(work_directory("yc source "))
        self.main = self.directory / "main.y"
        self.ir = self.directory / "main.ir"

    def compile(self, *flags, timeout=15):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.main),
             "--target", "ir", "-o", str(self.ir), *flags],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
        )

    def test_collection_observers_keep_the_resource_binding_and_by_value_loop(self):
        prefix = "import std.collections as c;\n"
        samples = (
            ("auto count=len(c::List<int>());", "bind the collection to a variable"),
            ("int main(){using auto values=c::List<int>();for(ref item in values){}return 0;}",
             "list iteration requires a by-value loop variable"),
            ("int main(){using auto values=c::List<int>();auto alias=values;return 0;}",
             "managed resource 'values' can only be used through its methods"),
            ("int main(){using auto values=c::Dict<int>();for(auto item in values){}return 0;}",
             "dictionary iteration requires a try block or an explicit Result return type"),
        )
        for program, diagnostic in samples:
            with self.subTest(program=program):
                self.main.write_text(prefix + program, encoding="utf-8")
                rejected = self.compile(timeout=60)
                self.assertEqual(rejected.returncode, 1)
                self.assertIn(diagnostic, rejected.stderr)
                self.assertFalse(self.ir.exists())

    def test_tuple_with_a_view_cannot_outlive_its_owner(self):
        self.main.write_text(
            'import std.collections as c;\nimport std.text as strings;\nimport std.result as r;\n'
            'r::Result<c::Pair<text,int>> dangling() {\n'
            '    using auto name=strings::concat("a","b")?;\n'
            '    return r::ok(c::pair(name.view(),1));\n'
            '}\n',
            encoding="utf-8",
        )
        rejected = self.compile(timeout=60)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("cannot return a view borrowed from the local resource 'name'", rejected.stderr)

    def test_catch_rejects_a_message_borrowed_from_a_resource_it_closes(self):
        head = (
            'import std.result as r;\nimport std.text as t;\n'
            'r::Status main(){\n'
        )
        resource = 'using auto detail=t::concat("详情"," 🍎")?;'
        failure = 'r::failure_with(4,detail.view())?;'
        handler = '}catch(r::Error error){out(error.message);}return r::success();}\n'
        self.main.write_text(head + "try{" + resource + failure + handler, encoding="utf-8")
        rejected = self.compile()
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("borrowed view from 'detail' has left its owner's scope", rejected.stderr)
        self.assertFalse(self.ir.exists())

        self.main.write_text(head + resource + "try{" + failure + handler, encoding="utf-8")
        compiled = self.compile()
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), "--from-ir", str(self.ir)],
            capture_output=True, timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "详情 🍎".encode(), b""))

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
        with work_directory("yc check mode ") as temporary:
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

    def test_auto_diagnostics_locate_conflicting_expressions_in_an_include(self):
        included = self.directory / "auto-diagnostics.y"
        self.main.write_text(f'#include "{included.name}"\n', encoding="utf-8")
        for source, line, column, detail in (
            ("auto result =\n    2 + unknown();\n", 2, 9, "return type of 'unknown'"),
            ("auto result = (1 == 1) ? 1 :\n    noop();\nauto noop() {}\n", 2, 5,
             "void function 'noop' does not produce a value"),
            ("auto values = [\n    1,\n    later()\n];\nauto later() { double result = 2; return result; }\n",
             3, 5, "element 2, got int and double"),
            ("auto values = [\n    [1,2],\n    [3]\n];\n", 3, 5,
             "element 2 has (1,), expected (2,)"),
            ("auto mixed(int value) {\n    if(value){return 1;}\n    double other = 2;\n    return other;\n}\n",
             4, 12, "returns both int and double"),
        ):
            with self.subTest(detail=detail):
                included.write_text(source, encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, "-X", "utf8", str(ROOT / "main.py"), self.main,
                     "--check", "--diagnostic-format", "json"],
                    cwd=self.directory, capture_output=True, timeout=15,
                )
                self.assertEqual((result.returncode, result.stdout), (1, b""))
                error = json.loads(result.stderr)
                self.assertEqual((error["path"], error["line"], error["column"]), (str(included), line, column))
                self.assertIn(detail, error["message"])

    def test_user_function_can_use_the_array_length_builtin_name(self):
        self.main.write_text("auto value=len(5);outnum(value);\nint len(int input){return input+7;}\n",
                             encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), self.main,
             "-o", str(self.directory / "custom-len.ir")],
            cwd=self.directory, capture_output=True, timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"12", b""))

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
        with work_directory("yc include directories ") as temporary:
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

    def test_if_elif_use_active_macro_values_and_short_circuit_in_includes(self):
        header = self.directory / "features.y"
        header.write_text(
            '#define FLAG\n#define BASE 0x1 \\\n + 0b10\n'
            '#if 0 && 1 / 0\n#include "missing.y"\n'
            '#elif defined(FLAG) && BASE * 2 == 5\n#define MODE 65\n'
            '#elif 1 / 0\n#error skipped\n#else\n#error wrong branch\n#endif\n',
            encoding="utf-8",
        )
        self.main.write_text(
            '#include "features.y"\n'
            '#define SUM(a,b) ((a)+(b))\n#define CALC SUM\n'
            '#if MODE == 65 && (8 >> 1) == 4 && -3 / 2 == -1 && CALC(SUM(1,2),4) == 7\nout(MODE);\n'
            '#else\n#error mode was lost\n#endif\n'
            '#undef MODE\n#if defined MODE || MODE\n#error stale macro\n'
            '#elif !defined(MODE) && (1 || 1 / 0)\nout(66);\n#endif\n',
            encoding="utf-8",
        )
        exported = self.compile()
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertNotIn("missing.y", exported.stderr)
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
            ('#if 1\n#else\n  #elif 0\n#endif\n', 3, 3, "#elif after #else"),
            ('#if defined()\n#endif\n', 1, 1, "defined expects a macro name"),
            ('#if 1 && 4 / 0\n#endif\n', 1, 1, "division by zero in conditional expression"),
            ('#if (1 << 64) > 0\n#endif\n', 1, 1, "conditional shift count must be between 0 and 63"),
            ("#if (1 + 2\n#endif\n", 1, 1, "missing ')' in conditional expression"),
            ('#define ADD(a,b) ((a)+(b))\n#if ADD(1)\n#endif\n', 2, 1, "expects 2 arguments, got 1"),
            ('#define LOOP(a) LOOP(a)\n#if LOOP(1)\n#endif\n', 2, 1, "recursive function macro"),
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

    def test_constant_errors_point_to_the_declaration_in_an_include(self):
        included = self.directory / "values.y"
        self.main.write_text('#include "values.y"\n', encoding="utf-8")
        for text, line, name, detail in (
            ("const int SIZE=7/0;\n", 1, "SIZE", "division by zero in constant expression"),
            ("enum Codes{\n OK=2,\n Bad=MISSING+1\n};\n", 3, "Bad", "unknown constant 'MISSING'"),
            ("const int LIMIT=9223372036854775807+1;\n", 1, "LIMIT", "outside the signed 64-bit range"),
        ):
            with self.subTest(name=name):
                included.write_text(text, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(result.stderr.startswith(f"{included}:{line}:"), result.stderr)
                self.assertIn(f"constant '{name}'", result.stderr)
                self.assertIn(detail, result.stderr)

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

    def test_normalization_keeps_multiline_tokens_and_columns_after_rewrites(self):
        source = (
            'int\tvalue=65;\n'
            'int\nchoose(int\tinput){return\ninput;}\n'
            'if(0){out(88);}else\n\tif(1 && 1){out(choose(value));}\n'
        )
        self.main.write_text(source, encoding="utf-8")
        exported = self.compile()
        self.assertEqual(exported.returncode, 0, exported.stderr)
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(self.ir), "--from-ir"],
            cwd=self.directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "A", ""))

        header = self.directory / "columns.y"
        self.main.write_text('#include "columns.y"\n', encoding="utf-8")
        literal = "9223372036854775808"
        for line in (f"\tif(1 && 1){{outnum({literal});}}", f"out('中'); \toutnum({literal});"):
            with self.subTest(line=line):
                header.write_text(line + "\n", encoding="utf-8")
                rejected = self.compile()
                self.assertEqual(rejected.returncode, 1, rejected.stderr)
                self.assertIn(f"{header}:1:{line.index(literal) + 1}: error: integer literal", rejected.stderr)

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

    def test_generic_type_diagnostics_preserve_the_previous_artifact(self):
        self.ir.write_bytes(b"previous artifact")
        samples = (
            ("class Box<T,T>{T value;};", "distinct type identifiers"),
            ("class Box<T:shape>{T value;};", "unknown generic constraint 'shape'"),
            ("class Box<T>{T value;};Box<int,real> item;", "expects 1 type arguments, got 2"),
            ("class Box<T>{T value;};Box<Missing> item;", "unknown type argument 'Missing'"),
            ("class Item{};class Box<T:numeric>{T value;};Box<Item> item;", "must be numeric"),
            ("class Box<T>{Box<Box<T>> child;};Box<int> item;", "expands recursively"),
            ("namespace module{out(65);}", "may contain variables, functions, types, and nested namespaces"),
            ("namespace data{int value=2;}namespace data{int value=3;}", "duplicate namespace variable 'data::value'"),
            ("int method(){namespace nested{}return 1;}", "namespace declarations must appear at file scope"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)
                self.assertEqual(self.ir.read_bytes(), b"previous artifact")

    def test_generic_call_diagnostics_for_missing_and_conflicting_types(self):
        samples = (
            ("T f<T>(T a,T b){return a;}outnum(f(1,2.5));", "inferred as both 'int' and 'real'"),
            ("T f<T,U>(T a){return a;}outnum(f(1));", "cannot infer type arguments U"),
            ("T f<T,U>(T a){return a;}outnum(f<int>(1));", "cannot infer type arguments U"),
            ("T f<T,U>(){T value;return value;}real target=f();", "cannot infer type arguments U"),
            ("T f<T>(){T value;return value;}auto item=(true)?f():f();", "cannot infer type arguments T"),
            ("T f<T,U>(){T value;return value;}auto item=(true)?f():1;", "cannot infer type arguments U"),
            ("T f<T>(){T value;return value;}auto items=[f(),f()];", "cannot infer type arguments T"),
            ("T f<T>(){T value;return value;}auto items=[[1],f(),[2,3]];",
             "array literal elements must have the same dimensions, element 3"),
            ("class Box<T,U>{T first;U second;}; Box<int> item;", "expects 2 type arguments, got 1"),
            ("T f<T,U>(T value,U unused){return value;}int address=&f<int>;", "expects 2 type arguments, got 1"),
            ("int f<N:int>(){return N;}outnum(f<(4/0)>());", "division by zero in constant expression"),
            ("int f<N:int>(){return N;}outnum(f<(9223372036854775807+1)>());", "outside the signed 64-bit range"),
            ("T f<T>(ref T a){return a;}int value=4;int address=&value;outnum(f(address));",
             "requires an address or explicit type arguments"),
            ("T f<T>(T a[]){return a[0];}outnum(f(1));", "argument shape does not match"),
            ("T f<T>(T a){return a+offset;}int value=3;outnum(f(value));int offset=10;outnum(f(5));",
             "undefined variable 'offset'"),
            ("T read<T>(T value){return value+offset;}int earlier(){return read(1);}"
             "int offset=10;outnum(read<int>(2));", "undefined variable 'offset'"),
            ("class Box<T>{T value;};auto box=Box();", "cannot infer type arguments T for 'Box'"),
            ("class Box<T>{void init(T a,T b){}};auto box=Box(1,2.5);",
             "type argument T was inferred as both 'int' and 'real'"),
            ("class Box<T:numeric>{void init(T a){}};auto box=Box(true);", "must be numeric, got 'bool'"),
            ("class Box<T>{private void init(T a){}};auto box=Box(7);", "method 'Box<int>.init' is private"),
            ("class Box{private auto read(auto a) const {return a;}};Box box;outnum(box.read(7));",
             "method 'Box.read<int>' is private"),
            ("class Box{void set(auto a){} };void use(const ref Box box){box.set(1);}",
             "method 'Box.set<int>' requires a writable receiver"),
            ("class Box{private T read<T>(T a) const {return a;}};Box box;outnum(box.read<int>(7));",
             "method 'Box.read<int>' is private"),
            ("class Box{void set<T>(T a){}};void use(const ref Box box){box.set<int>(1);}",
             "method 'Box.set<int>' requires a writable receiver"),
            ("class Box{T read<T:numeric>(T a) const {return a;}};Box box;outnum(box.read<bool>(true));",
             "type argument T for 'Box.read' must be numeric, got 'bool'"),
            ("class Box{T read<T>(T a) const {return a;}};outnum(Box().read<int,int>(7));",
             "generic method 'Box.read' expects 1 type arguments, got 2"),
            ("class Box<T>{T read<T>(T a) const {return a;}};Box<int> box;",
             "method template parameter shadows a class template parameter"),
            ("class Box{int read<N:int>() const {return N+offset;}};Box box;"
             "int earlier(){return box.read<3>();}int offset=10;outnum(box.read<3>());",
             "undefined variable 'offset'"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_overload_reports_conflicting_context_for_a_generic_argument(self):
        self.main.write_text(
            "T seed<T>() { T value=1; return value; }\n"
            "int pick(int value) { return value; }\n"
            "real pick(real value) { return value; }\n"
            "outnum(pick(seed()));\n",
            encoding="utf-8",
        )
        rejected = self.compile()
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("ambiguous overload for 'pick'; supply explicit type arguments", rejected.stderr)
        self.assertIn("Candidates: pick(int), pick(real)", rejected.stderr)
        self.assertFalse(self.ir.exists())

    def test_named_argument_typo_suggests_only_one_unused_candidate(self):
        cases = (
            ("int total(int count){return count;}outnum(total(coutn=4));", "coutn", "count"),
            ("T total<T>(T count){return count;}outnum(total(coutn=4));", "coutn", "count"),
            ("int total(int count){return count;}real total(real amount){return amount;}"
             "outnum(total(amout=1.5));", "amout", "amount"),
            ("int total(int score){return score;}real total(real scorn){return scorn;}"
             "outnum(total(scor=1));", "scor", None),
            ("int total(int count){return count;}outnum(total(coutn=4,count=5));", "coutn", None),
        )
        for program, misspelled, suggestion in cases:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"unknown parameter {misspelled!r}", result.stderr)
                if suggestion is None:
                    self.assertNotIn("Did you mean", result.stderr)
                else:
                    self.assertIn(f"Did you mean {suggestion!r}?", result.stderr)

    def test_type_alias_reports_unknown_targets_cycles_and_collisions(self):
        for program, diagnostic in (
            ("using Measure=Missing;", "unknown type 'Missing' in alias 'Measure'"),
            ("using First=Second; using Second=First;", "type alias 'First' expands recursively"),
            ("using Score=int; using Score=real;", "duplicate type alias 'Score'"),
            ("class Score {int value;}; using Score=int;", "type alias 'Score' conflicts with a declaration"),
            ("using First<T>=Second<T>;using Second<T>=First<T>;First<int> value;",
             "type alias 'First<int>' expands recursively"),
            ("class Box<T>{T value;};using Wrap<T,U>=Box<T>;auto item=Wrap<int>();",
             "expects 2 type arguments, got 1"),
            ("class Box<T>{T value;};using Wrap<T>=Box<T>;auto item=Wrap();",
             "generic type alias 'Wrap' requires explicit type arguments"),
            ("int score(){using T=int;return 1;}", "type aliases must appear at file or namespace scope"),
        ):
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)

    def test_destructuring_rejects_mismatched_counts_and_unknown_layouts(self):
        for program, diagnostic in (
            ("auto [a,b,c]=[1,2];", "destructuring needs 2 variables, got 3"),
            ("auto [_,_,_]=[1,2];", "destructuring needs 2 variables, got 3"),
            ("auto [a,a]=[1,2];", "destructuring requires distinct variable names"),
            ("auto [a]=7;", "destructuring requires an array or a value with fields"),
            ("int xs[2];auto [a,b]=slice(xs,0,2);", "destructuring requires an array with a fixed length"),
            ("class Secret{private int key;};Secret id;auto [key]=id;", "field 'Secret.key' is private"),
        ):
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)

    def test_text_repetition_rejects_noninteger_operands(self):
        for expression in ('"梨"*1.5', '1.5*"桃"', '"梨"*"桃"', '"梨"*counts'):
            with self.subTest(expression=expression):
                self.main.write_text(f"auto counts=[1,2];text value={expression};", encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("text repetition requires one text value and one integer count", result.stderr)

    def test_set_diagnostics_for_indexing_references_and_unsupported_elements(self):
        for statement, expected in (
            ("auto item=values[0];", "sets do not have indices or slices"),
            ("auto items=values[:];", "sets do not have indices or slices"),
            ("for(auto index,item in values){}", "set iteration takes one variable"),
            ("for(ref item in values){}", "set iteration requires by-value loop variables"),
            ("using auto invalid=set([1.25,2.5])?;", "no matching overload"),
        ):
            source = f"result::Status main(){{using auto values=set([1,2])?;{statement}return result::success();}}"
            with self.subTest(statement=statement):
                self.main.write_text(source, encoding="utf-8")
                result = self.compile(timeout=60)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(expected, result.stderr)

    def test_c_complex_layout_rejects_incorrect_cells_and_cpp_linkage(self):
        for program, expected in (
            ("extern record value Broken(i32 re, i32 im) as double _Complex;",
             "double _Complex requires two real fields"),
            ("extern record value Complex(real re, real im) as double _Complex; "
             "extern cpp Complex transform(Complex value);", "C complex bindings require C linkage"),
        ):
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(expected, result.stderr)

    def test_loop_destructuring_rejects_invalid_bindings_and_escapes(self):
        for program, diagnostic in (
            ("for(auto [a,b,c] in [[1,2]]){}", "destructuring needs 2 variables, got 3"),
            ("for(auto [_,_,_] in [[1,2]]){}", "destructuring needs 2 variables, got 3"),
            ("for(auto [a,a] in [[1,2]]){}", "destructuring requires distinct variable names"),
            ("for(auto [a] in [7]){}", "destructuring requires an array or a value with fields"),
            ("class Secret{private int key;}; Secret items[1]; for(auto [key] in items){}",
             "field 'Secret.key' is private"),
            ("for(auto [hidden,_] in [[1,2]]){} outnum(hidden);", "hidden"),
        ):
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)

    def test_generic_default_type_diagnostics(self):
        for program, diagnostic in (
            ("class Block<T=real,U>{T field;};", "generic parameters with defaults must come last"),
            ("T value<T:numeric=bool>(){T result;return result;}auto x=value();", "must be numeric"),
            ("int value<N:int=real>(){return N;}auto x=value();", "expected a generic integer argument"),
            ("T value<T=Unknown>(){T result;return result;}auto x=value();", "unknown type argument 'Unknown'"),
            ("auto cycle(auto value=cycle()){return value;}auto x=cycle();",
             "cannot infer a recursive generic default argument"),
            ("T choose<T>(T x=1.5,int y=2){return x;}outnum(choose<int>(3));outnum(choose<int>());",
             "use to_int or real_bits to convert a real value to an integer"),
            ("T choose<T>(T x,int y=2){return x;}outnum(choose<int>());", "expects 1 to 2 arguments, got 0"),
            ("class A<T,U=B<T>>{T a;};class B<T,U=A<T>>{T b;};A<real> x;",
             "generic default for 'U' expands recursively"),
        ):
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(diagnostic, result.stderr)

    def test_plain_function_keeps_precedence_over_a_generic_of_the_same_name(self):
        self.main.write_text("T f<T>(T a){return a.missing;}int f(int a){return a+1;}outnum(f(5));",
                             encoding="utf-8")
        result = subprocess.run([sys.executable, str(ROOT / "main.py"), str(self.main)], cwd=self.directory,
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "6", ""))

    def test_inferred_function_values_check_signatures_and_required_arguments(self):
        declarations = "int filter(int a=2){return a;} real scale(int a){return a+0.5;}auto run=&filter;"
        for expression, message in (
            ("run();", "function value 'run' expects 1 arguments, got 0"),
            ("run(1.25);", "use to_int or real_bits to convert a real value to an integer"),
            ("run=&scale;", "assigned function does not match the function value's signature"),
            ("run=0;", "assigned function does not match the function value's signature"),
            ("run++;", "function values require assignment from a matching function"),
            ("auto invoke(auto callback){return callback();}invoke(&filter);",
             "function value 'callback' expects 1 arguments, got 0"),
            ("auto invoke(auto callback){callback=&scale;return callback(4);}invoke(&filter);",
             "assigned function does not match the function value's signature"),
            ("auto maker(){return &filter;}maker()();", "function value 'filter' expects 1 arguments, got 0"),
            ("filter(1)();", "calling a result requires a value with an inferred function signature"),
            ("int empty(){return 0;} F select<F>(F a,F b){return a;}select(&filter,&empty);",
             "argument requires a function value with a matching signature"),
            ("F identity<F>(F value){return 1;}identity(run);",
             "return requires a function value with a matching signature"),
            ("F numeric<F:numeric>(F value){return value;}numeric(run);",
             "must be numeric, got a function value"),
            ("F missing<F>(F value){if(0){return value;}}missing(run);",
             "must return a function value on every path"),
            ("F stored<F>(F value){F storage[2];return value;}stored(run);",
             "function value declaration requires scalar storage"),
            ("void change(ref auto callback){callback=&scale;}change(&run);",
             "assigned function does not match the function value's signature"),
            ("void reset(ref int address){address=0;}reset(&run);",
             "reference requires a function value with a matching signature"),
        ):
            with self.subTest(expression=expression):
                self.main.write_text(declarations + expression, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)

    def test_integer_template_parameters_report_value_and_shape_errors(self):
        samples = (
            ("class Block<N:int>{int data[N];};Block<real> items;", "expected a generic integer argument"),
            ("int f<N:int>(){return N;}outnum(f<9223372036854775808>());", "outside the signed 64-bit range"),
            ("int f<N:int>(){N=7;return N;}outnum(f<3>());", "cannot assign to an integer template parameter"),
            ("int f<N:int>(){int N=7;return N;}outnum(f<3>());", "shadows integer template parameter"),
            ("int f<N:int>(){return &N;}outnum(f<3>());", "cannot take the address of an integer template parameter"),
            ("int f<N:int>(const ref int a[N],const ref int b[N]){return N;}int a[2];int b[3];outnum(f(a,b));",
             "integer argument N was inferred as both '2' and '3'"),
            ("int f<N:int>(const ref int a[N]){return N;}int a[2];outnum(f(slice(a,0,2)));",
             "requires a fixed array of matching rank"),
            ("int value=2;switch(value){case value:outnum(1);}",
             "case label requires an integer or boolean constant"),
        )
        for program, detail in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(detail, result.stderr)

    def test_readonly_slices_reject_mutable_aliases_and_writes(self):
        samples = (
            ("void f(const int v[]){v[0]=1;}", "cannot assign to a read-only value"),
            ("void f(const int v[]){auto part=slice(v,1,2);part[0]++;}", "cannot assign to a read-only value"),
            ("void f(const int v[]){ref auto item=v[0];}", "cannot make a writable reference"),
            ("void f(const int v[]){for(ref item in v){item=1;}}", "require a by-value loop variable"),
            ("void f(const int v[]){for(auto k,ref item in v){item=1;}}", "require a by-value loop variable"),
            ("int v[2];for(auto k,auto item in v){k++;}", "cannot assign to a read-only value"),
            ("int v[2];for(auto k,auto k in v){}", "array loop index and element require distinct names"),
            ("void f(const int v[]){int address=&v[0];}", "cannot take a writable address"),
            ("void f(const int v[]){int address=v;}", "instead of converting a read-only view to a scalar"),
            ("void f(const int v[]){*v=1;}", "cannot write through a read-only view"),
            ("void change(int v[]){}void f(const int v[]){change(v);}", "to a writable parameter"),
            ("void change(int v[5]){}void f(const int v[]){change(v);}", "to a writable array parameter"),
            ("class Item{void change(){} };void f(const Item v[]){v[0].change();}",
             "method 'Item.change' requires a writable receiver"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_const_methods_protect_the_receiver_and_its_fields(self):
        samples = (
            ("class Item{int n;void bad() const {n=1;}};", "cannot assign to a read-only"),
            ("class Item{int n;void bad() const {this.n++;}};", "cannot assign to a read-only"),
            ("class Item{int n;void bad() const {ref int alias=this.n;}};",
             "cannot make a writable reference"),
            ("class Item{void change(){}void bad() const {defer this.change();}};",
             "method 'Item.change' requires a writable receiver"),
            ("int bad() const {return 1;}", "const methods require a class receiver"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_const_references_reject_writes_and_require_existing_values(self):
        samples = (
            ("void f(const ref int value){value++;}", "cannot assign to a read-only value"),
            ("void f(const ref int value){ref auto alias=value;}", "cannot make a writable reference"),
            ("void set(ref int value){}void f(const ref int v){set(&v);}",
             "cannot pass a read-only value as a writable reference"),
            ("void set(ref int values[2]){}void f(const ref int v[2]){set(&v);}",
             "cannot pass a read-only view as a writable array reference"),
            ("void f(const ref int v){}f(2+3);", "requires an existing value of type int"),
            ("void f(const ref int v[2]){}int values[3];f(values);", "requires dimensions (2,), got (3,)"),
            ("class Item{void update(){}};void f(const ref Item value){value.update();}",
             "method 'Item.update' requires a writable receiver"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_constructors_report_wrong_arity_and_init_result(self):
        samples = (
            ("class Box{int value;};auto b=Box(1);", "has no init method accepting arguments"),
            ("class Box{void init(int n){}};auto b=Box();", "function 'Box.init' expects 1 arguments, got 0"),
            ("class Box{int init(){return 0;}};auto b=Box();", "constructor 'Box.init' must return void"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_bool_diagnostics_require_scalar_values_and_typed_references(self):
        samples = (
            ("bool flag=true;flag++;", "arithmetic assignment requires an int or real destination"),
            ("bool flags[2];flags[0]+=1;", "arithmetic assignment requires an int or real destination"),
            ("bool read(){return;}", "a bool return requires a value"),
            ("bool read(int n){if(n){return true;}}", "must return a bool on every path"),
            ("void update(ref bool value){}int value=0;update(&value);", "address of a value of type bool"),
            ("void update(ref bool value){}bool value=false;int addr=&value;update(addr);",
             "address of a value of type bool"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_explicit_reference_arguments_check_type_and_shape(self):
        samples = (
            ("class A{int n;};class B{int n;};void f(ref A a){}B b;f(&b);", "address of a value of type A"),
            ("int values[2];void f(ref int n){}f(&values);", "address of a value of type int"),
            ("class A{int n;};void f(ref int n){}A a;f(&a);", "address of a value of type int"),
            ("void f(ref real n){}double value=3;f(&value);", "address of a value of type real"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_local_reference_aliases_require_storage_with_matching_type(self):
        samples = (
            ("int n=3;ref int alias=n;", "reference aliases must be local"),
            ("void f(){ref auto alias=3+4;}", "reference alias needs an existing variable"),
            ("void f(){real n=3.5;ref int alias=n;}", "reference must match the declared type"),
            ("void f(){int n[2];ref int alias[3]=n;}", "declared dimensions (3,)"),
            ("void f(int n[]){ref auto alias=n;}", "select an element before making a reference"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_private_members_are_checked_on_fields_methods_and_result_chains(self):
        declaration = (
            "class Box{private int value=3;private int points[2];"
            "private int read(){return value;}};Box box;"
        )
        samples = (
            (declaration + "outnum(box.value);", "field 'Box.value' is private"),
            (declaration + "box.points[1]=2;", "field 'Box.points' is private"),
            (declaration + "box.read();", "method 'Box.read' is private"),
            (declaration + "auto copy(){return box;}outnum(copy().value);", "field 'Box.value' is private"),
            (declaration + "auto copy(){return box;}outnum(copy().read());", "method 'Box.read' is private"),
            ("class Box{private void init(){}};auto box=Box();", "method 'Box.init' is private"),
            ("private int value=3;", "member visibility requires a class"),
        )
        for program, lookup in samples:
            with self.subTest(program=program):
                self.main.write_text(program, encoding="utf-8")
                result = self.compile()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(lookup, result.stderr)

    def test_typed_foreign_declarations_validate_names_signatures_and_calls(self):
        samples = (
            ("extern c f16 f();", "unsupported foreign return type 'f16'"),
            ("extern c void f(void);", "unsupported foreign parameter type 'void'"),
            ("extern c i32 f() as math::f;", "invalid c foreign symbol"),
            ("extern cpp i32 f(i32 value,i64 value);", "duplicate foreign parameter 'value'"),
            ("extern c i32 f(i32 value[2]);", "expected a foreign parameter type and optional name"),
            ("int work(){extern cpp i32 f();return 0;}", "extern declarations must appear at file scope"),
            ("outnum(f(1));extern cpp i32 f();", "function 'f' expects 0 arguments, got 1"),
            ("extern cpp i32 make() as new vendor::Counter;", "C++ new bindings must return ptr"),
            ("extern cpp i32 f(i32 self) as method vendor::Counter::get;",
             "C++ method bindings need a ptr receiver as the first parameter"),
            ("extern cpp void drop() as delete vendor::Counter;",
             "C++ delete bindings need a single ptr parameter"),
            ("extern c void f() as delete object;", "unsupported foreign linkage 'c.delete'"),
            ("extern c void f() as get value;", "variable getters take no arguments and return a value"),
            ("extern cpp i32 f(i32 value) as set demo::value;", "variable setters take one value and return void"),
            ("extern cpp std_vector_i32 f() as get demo::value;", "variable bindings require a scalar, pointer, record"),
            ("extern cpp unique_ptr_Missing f();", "std::unique_ptr results require a declared foreign pointer alias"),
            ("extern pointer Handle as Item;extern c unique_ptr_Handle f();", "std::unique_ptr results require C++ linkage"),
            ("extern cpp ptr f() as new demo::operator+;", "C++ new bindings require a class type"),
            ("extern c i32 f(i32 a,i32 b) as operator+;", "invalid c foreign symbol 'operator+'"),
            ("extern c std_string f();", "C++ string types require C++ linkage"),
            ("extern optional Maybe(i32);extern c Maybe f();", "std::optional bindings require C++ linkage"),
            ("extern optional Maybe(Unknown);", "unsupported std::optional element type 'Unknown'"),
            ("extern tuple Values(i32 count,real score);extern c Values f();",
             "std::tuple and std::pair bindings require C++ linkage"),
            ("extern record value Pair(i32 only) as std::pair<int32_t,int32_t>;",
             "std::pair requires two fields"),
            ("extern record value Wave(real x,real32 y) as std::complex<double>;",
             "std::complex requires two fields of the same floating-point type"),
            ("extern record value Wave(real x,real y) as std::complex<double>;extern c Wave read();",
             "std::complex bindings require C++ linkage"),
            ("extern variant Values(i32 count,real score);extern c Values f();",
             "std::variant bindings require C++ linkage"),
            ("extern variant Values(i32 index,real score);", "duplicate foreign record field 'index'"),
            ("extern c cstr f();outnum(f());", "function 'f' expects 2 arguments, got 0"),
            ("extern c i32 f(...,i32 value);", "variadic bindings require one ellipsis"),
            ("extern c i32 f(i32 value,...,i32 other,...);", "variadic bindings require one ellipsis"),
            ("extern record point(i32 x,i16 x) as Point;", "duplicate foreign record field 'x'"),
            ("int inner(){extern record point(i32 x) as Point;return 0;}",
             "extern record declarations must appear at file scope"),
            ("extern c void f(ref_i32 value);", "ref and constref foreign parameters require C++ linkage"),
            ("extern cpp out_i32 f();", "foreign reference results require cpp linkage and ref or constref"),
            ("extern pointer p as const Widget;extern cpp void f(p self) as method Widget::reset;",
             "typed C++ method receiver must match the class and const qualification"),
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
