"""Browser-facing compiler protocol and VM suspension, independent of a browser install."""

import json
from pathlib import Path
import re
import unittest
from zipfile import ZipFile

from browser_lab.session import Lab
from src.learn import build_lesson
from src.vm.runner import Runner


ROOT = Path(__file__).resolve().parents[1]


class BrowserLabTests(unittest.TestCase):
    def setUp(self):
        self.lab = Lab()
        self.addCleanup(lambda: self.lab.vm and self.lab.vm.close())

    def ask(self, action, **args):
        return json.loads(self.lab.handle(json.dumps({"action": action, **args})))

    def test_compilation_does_not_run_and_source_is_data(self):
        source = 'text s="🍐</script>";\nint c;\nc=in();\nout(c);'
        lesson = self.ask("compile", source=source)["lesson"]
        self.assertNotIn("vm", lesson)
        self.assertIn("native_runtime.h", lesson["c"])
        self.assertTrue(lesson["tree"]["nodes"])
        self.assertEqual(lesson["source"], source)
        self.assertIsNone(self.lab.vm)
        self.assertEqual(self.ask("run", source=source, stdin="梨")["lesson"]["vm"]["output"], "梨")

    def test_breakpoint_before_first_instruction_and_repeated_input(self):
        source = "int c;\nc=in();\nout(c);\nc=in();\nout(c);"
        vm = self.ask("debug", source=source, stdin="甲乙")["lesson"]["vm"]
        self.assertEqual((vm["steps"], vm["paused"]), ([], 0))
        machine = self.lab.vm.machine
        first = self.ask("continue", breaks=[4])["update"]
        self.assertIs(machine, self.lab.vm.machine)
        self.assertEqual(first["output"], "甲")
        self.assertEqual(first["steps"][-1]["next"], first["paused"])
        last = self.ask("continue")["update"]
        self.assertEqual(last["output"], "甲乙")
        self.assertEqual(last["start"], len(first["steps"]))
        self.assertEqual(last["exit"], 0)
        self.assertIsNone(self.lab.vm.machine)
        with self.assertRaises(ValueError):
            self.ask("step")

    def test_breakpoints_and_steps_match_uninterrupted_execution(self):
        path = ROOT / "examples/lesson_loop.y"
        expected = build_lesson(path, run=True)["vm"]
        vm = self.ask("run", source=path.read_text(encoding="utf8"), breaks=[1, 5])["lesson"]["vm"]
        self.assertEqual(vm["missing"], [1])
        self.assertEqual(vm["reason"], "breakpoint")
        events = vm["steps"]
        self.assertEqual(len(events), 6)
        for action, count in [("step", 7), ("line", 9), ("continue", 15), ("continue", 24), ("continue", 34)]:
            update = self.ask(action, breaks=[5])["update"]
            self.assertEqual(update["start"], len(events))
            events.extend(update["steps"])
            self.assertEqual(len(events), count)
        self.assertEqual(update["output"], "6")
        self.assertEqual(events, expected["steps"])

    def test_tree_export_preserves_unicode_and_distinguishes_incomplete_syntax(self):
        from src.parse_tree_html import render, viewer_template
        template, style_hash, script_hash, _ = viewer_template()
        self.assertEqual(template.count("__Y_TREE_DATA__"), 1)
        grammar = json.loads(re.search(r"const grammarText = (.*);", template)[1])
        self.assertEqual(grammar, (ROOT / "src/frontend/grammar.txt").read_text(encoding="utf8"))
        page = (ROOT / "docs/learn.html").read_text(encoding="utf8")
        self.assertIn("sha256-" + style_hash, page)
        self.assertIn("sha256-" + script_hash, page)
        for source, parsed in [('text s="🍐</script><img>"; int a=1+2*3;', True),
                               ("int a=1;\nint broken=;", False), ("missing=1;", True)]:
            with self.subTest(source=source):
                lesson = self.ask("compile", source=source)["lesson"]
                self.assertEqual(lesson["parsed"], parsed)
                self.assertNotIn("vm", lesson)
                report = dict(lesson["tree"], parsed=parsed, diagnostic=lesson.get("error"))
                html = render("main.y", report)
                saved = json.loads(re.search(r'id="report-data" type="application/json">(.*?)</script>', html, re.S)[1])
                self.assertEqual(saved, dict(report, sourceName="main.y"))
                self.assertEqual(html.count("</script>"), 2)
                self.assertNotIn("<img>", html)
                self.assertNotIn("<script src=", html)

    def test_run_limit_is_cumulative_and_new_program_releases_old_frame(self):
        source = "int i=1;\nwhile(i){i=1;}"
        vm = self.ask("debug", source=source, limit=3)["lesson"]["vm"]
        self.assertIn("paused", vm)
        self.ask("step")
        last = self.ask("continue")["update"]
        self.assertEqual(last["start"] + len(last["steps"]), 3)
        self.assertIn("上限", last["stopped"])
        self.ask("debug", source=source)
        previous = self.lab.vm
        self.assertIn("error", self.ask("compile", source="int x=;")["lesson"])
        self.assertIsNone(previous.machine)
        self.assertIsNone(self.lab.vm)
        self.assertEqual(self.ask("run", source="outnum(42);")["lesson"]["vm"]["output"], "42")

    def test_pause_then_runtime_fault(self):
        self.ask("debug", source="int zero=0;\noutnum(9/zero);")
        update = self.ask("continue")["update"]
        self.assertIn("division by zero", update["error"])
        self.assertNotIn("paused", update)
        self.assertIsNone(self.lab.vm.machine)

    def test_hundred_thousand_step_limit_and_invalid_bounds(self):
        result = self.ask("run", source="int i=0; while(1){i++;}", limit=100000)["lesson"]["vm"]
        self.assertEqual(len(result["steps"]), 100000)
        self.assertIn("100000", result["stopped"])
        for limit in (0, 100001, True, 3.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.ask("run", source="outnum(1);", limit=limit)

    def test_memory_changes_are_bounded_and_checkpoints_restore_values(self):
        vm = self.ask("run", source="int a[2000]; int i=0; while(i<100){a[1999]=i; i++;}",
                      limit=5000)["lesson"]["vm"]
        self.assertIsNone(vm.get("stopped"))
        self.assertGreater(len(vm["steps"]), 256)
        cells = {}
        for index, event in enumerate(vm["steps"]):
            change = event["cells"]
            self.assertLessEqual(change["size"], 1000)
            self.assertEqual(change["reset"], index % 256 == 0)
            if change["reset"]:
                cells.clear()
            cells.update(change["changes"])
            base, end = change["base"], change["base"] + change["size"]
            cells = {k: v for k, v in cells.items() if base <= k < end}
            self.assertEqual(len(cells), change["size"])
            for offset, value in enumerate(event["memory"]):
                self.assertEqual(cells[event["base"] + offset], value)
        self.assertEqual(cells[1999], "99")

    def test_recursive_frames_keep_callers_and_distinguish_reused_storage(self):
        source = ("int sum(int n){int local=n*10;if(n<=1){return local;}"
                  "int part=sum(n-1);return local+part;}"
                  "int total=sum(3);total=total+sum(2);outnum(total);")
        vm = self.ask("run", source=source, limit=3000)["lesson"]["vm"]
        self.assertEqual(vm["output"], "90")
        event = max(vm["steps"], key=lambda item: len(item["frames"]))
        frames = [vm["frameStates"][i] for i in event["frames"]]
        self.assertEqual([frame["name"] for frame in frames], ["sum", "sum", "sum", "全局"])
        self.assertEqual([next(v["value"] for v in frame["variables"] if v["name"] == "n")
                          for frame in frames[:-1]], ["1", "2", "3"])
        self.assertEqual(len({frame["id"] for frame in frames}), 4)
        for child, parent in zip(frames, frames[1:]):
            self.assertEqual(parent["end"], child["base"] - 7)
        by_base = {}
        for frame in vm["frameStates"]:
            if frame["name"] == "sum":
                by_base.setdefault(frame["base"], set()).add(frame["id"])
        self.assertTrue(any(len(ids) > 1 for ids in by_base.values()))
        final = [vm["frameStates"][i] for i in vm["steps"][-1]["frames"]]
        self.assertEqual([frame["id"] for frame in final], [0])

    def test_frame_previews_follow_borrowed_arrays_and_object_fields(self):
        source = ("struct Point{int x;int y;};Point p;p.x=7;p.y=9;"
                  "int probe(int input[3],int scale){int local[2];local[0]=scale;"
                  "local[1]=input[1];return local[0]+local[1];}"
                  "auto data=[2,5,8];auto result=probe(data,7);outnum(result);")
        vm = self.ask("run", source=source, limit=3000)["lesson"]["vm"]
        self.assertEqual(vm["output"], "12")
        roots = [frame for frame in vm["frameStates"] if frame["id"] == 0]
        obj = next(v for v in roots[-1]["variables"] if v["name"] == "p")
        self.assertEqual([v["value"] for v in obj["children"]], ["7", "9"])
        callee = next(frame for frame in reversed(vm["frameStates"]) if frame["name"] == "probe")
        array = next(v for v in callee["variables"] if v["name"] == "input")
        self.assertEqual([v["value"] for v in array["children"]], ["2", "5", "8"])
        self.assertTrue(all(v["type"] == "int" for v in array["children"]))
        self.assertNotEqual(array["slot"], array["storage"])

    def test_paused_debugger_appends_frame_states_with_stable_offsets(self):
        source = "int twice(int n){int value=n*2;return value;}int result=twice(4);outnum(result);"
        vm = self.ask("debug", source=source, limit=3000)["lesson"]["vm"]
        states, events = vm["frameStates"], vm["steps"]
        for action in ["line", "step", "continue"]:
            update = self.ask(action)["update"]
            self.assertEqual(update["frameStart"], len(states))
            states.extend(update["frameStates"])
            events.extend(update["steps"])
            if "paused" not in update:
                break
        for event in events:
            self.assertTrue(all(0 <= index < len(states) for index in event["frames"]))
        expected = self.ask("run", source=source, limit=3000)["lesson"]["vm"]
        self.assertEqual(events, expected["steps"])
        self.assertEqual(states, expected["frameStates"])

    def test_deep_recursion_limits_visible_frames_without_changing_execution(self):
        source = "int recur(int n){if(n==0){return 0;}return recur(n-1);}int result=recur(66);outnum(result);"
        vm = self.ask("run", source=source, limit=5000)["lesson"]["vm"]
        self.assertEqual(vm["output"], "0")
        self.assertTrue(any(event.get("framesTruncated") for event in vm["steps"]))
        self.assertTrue(all(len(event["frames"]) <= 64 for event in vm["steps"]))
        for event in vm["steps"]:
            expected = len(event["frames"]) == 64 and vm["frameStates"][event["frames"][-1]]["base"] != 0
            self.assertEqual(event.get("framesTruncated", False), expected)

    def test_browser_disallows_system_and_external_calls(self):
        from browser_lab.session import BrowserVM
        for opcode, argument in [("HOST", 138), ("HOST", 127), ("NCALL", "fn"), ("FCALL", "fn")]:
            with self.subTest(opcode=opcode, argument=argument):
                vm = BrowserVM(10, "", [], "run")
                result = vm.replay("NOP\n", [("NOP", ()), (opcode, (argument,))], {}, {}, {}, [])
                self.assertIn(opcode, result["stopped"])
                self.assertEqual(len(result["steps"]), 1)
                self.assertIsNone(result["exit"])
        self.assertEqual(Runner(verbose=False).RUN("EXIT 12"), 12)

    def test_published_lessons_recompile_with_browser_restrictions(self):
        page = (ROOT / "docs/learn.html").read_text(encoding="utf8")
        lessons = json.loads(re.search(r'id="lesson-data">(.*?)</script>', page, re.S)[1])
        from src.lessons import COURSE

        self.assertEqual([item["key"] for item in lessons], [spec.key for _, group in COURSE for spec in group])
        for item in lessons:
            source = (ROOT / "examples" / item["file"]).read_text(encoding="utf8")
            self.assertEqual(source, item["source"])
            for record in (item, item["variant"]):
                with self.subTest(file=item["file"], variant=record is not item):
                    result = self.ask("run", source=record["source"], stdin=item["stdin"])["lesson"]
                    if record.get("expectedError") == "compile":
                        self.assertIn("error", result)
                        self.assertNotIn("vm", result)
                        continue
                    expected, actual = record["vm"], result["vm"]
                    self.assertFalse(actual.get("stopped"))
                    self.assertEqual(bool(actual.get("error")), record.get("expectedError") == "runtime")
                    self.assertEqual(actual.get("exit"), expected.get("exit"))
                    self.assertEqual(actual["output"], expected["output"])
                    self.assertEqual([s["pc"] for s in actual["steps"]], [s["pc"] for s in expected["steps"]])
                    if "algorithm" in record:
                        for a, b in zip(actual["steps"], expected["steps"], strict=True):
                            self.assertEqual(a.get("arrays"), b.get("arrays"))

    def test_array_snapshots_are_bounded_and_preserve_64_bit_values(self):
        source = "auto small = [9007199254740993, 3]; int big[13]; small[1] = 8; outnum(small[0]);"
        steps = self.ask("run", source=source)["lesson"]["vm"]["steps"]
        self.assertEqual(steps[-1]["arrays"], {"small": ["9007199254740993", "8"]})
        self.assertTrue(any(s.get("arrays", {}).get("small") == ["9007199254740993", "3"] for s in steps))
        self.assertFalse(any("big" in s.get("arrays", {}) for s in steps))

    def test_published_assets_are_complete(self):
        folder = ROOT / "docs/lab"
        with ZipFile(folder / "compiler.zip") as package:
            self.assertIsNone(package.testzip())
            self.assertTrue({"src/frontend/grammar.txt", "lib/stdio.y", "browser_lab/session.py",
                             "src/vm/runner.py", "src/vm/handles.py", "src/learn.py"}.issubset(package.namelist()))
            self.assertNotIn("src/vm/system.py", package.namelist())
        self.assertEqual((folder / "pyodide/pyodide.asm.wasm").read_bytes()[:4], b"\0asm")
        page = (ROOT / "docs/learn.html").read_text(encoding="utf8")
        self.assertIn("worker-src 'self'", page)
        self.assertIn("lab/worker.mjs?v=", page)
        self.assertNotIn("__LAB_VERSION__", page)

    def test_online_writer_is_linked_and_included_only_in_the_website(self):
        from src.learn import render

        homepage = (ROOT / "docs/index.html").read_text(encoding="utf8")
        self.assertIn('href="learn.html?write=1"', homepage)
        self.assertIn('href="learn.html#algorithms"', homepage)
        page = (ROOT / "docs/learn.html").read_text(encoding="utf8")
        writer = (ROOT / "browser_lab/writer.js").read_text(encoding="utf8")
        self.assertIn(writer, page)
        offline = render([build_lesson(ROOT / "examples/lesson_expression.y")])
        self.assertNotIn("sessionStorage", offline)
        self.assertNotIn("new Worker(", offline)
