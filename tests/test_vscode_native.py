"""Opt-in integration test with the installed VS Code and Windows C/C++ debugger."""

from json import dumps
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep
import unittest

from src.artifacts import work_directory


ROOT = Path(__file__).resolve().parents[1]
PASS = "PASS: Y Native breakpoint, source step, and Y Locals"


class VSCodeNativeTests(unittest.TestCase):
    def test_real_windows_breakpoint_step_and_y_locals(self):
        executable = os.environ.get("YC_TEST_VSCODE")
        adapter = os.environ.get("YC_TEST_CPPTOOLS")
        if sys.platform != "win32" or not (executable and adapter):
            self.skipTest("set YC_TEST_VSCODE to Code.exe and YC_TEST_CPPTOOLS to the C/C++ extension")
        code = Path(executable).resolve(strict=True)
        cpptools = Path(adapter).resolve(strict=True)
        self.assertTrue(code.is_file(), code)
        self.assertTrue((cpptools / "package.json").is_file(), cpptools)
        with work_directory("yc vscode ", ignore_cleanup_errors=True) as base:
            self.check_native_session(base, code, cpptools)

    def check_native_session(self, base, code, cpptools):
        workspace = base / "project"
        settings = workspace / ".vscode"
        extensions = base / "extensions"
        profile = base / "profile"
        temporary = base / "tmp"
        log = base / "debugger.log"
        for directory in (settings, extensions, profile / "User", temporary):
            directory.mkdir(parents=True)
        shutil.copytree(cpptools, extensions / cpptools.name)
        self.write_fixture(workspace, settings, profile)
        environment = dict(os.environ, TEMP=str(temporary), TMP=str(temporary), Y_CC="cl",
                           _NT_SYMBOL_PATH=str(base), YC_VSCODE_TEST_LOG=str(log))
        command = [
            code, f"--user-data-dir={profile}", f"--extensions-dir={extensions}", "--disable-gpu",
            "--skip-add-to-recently-opened", "--disable-workspace-trust",
            f"--extensionDevelopmentPath={ROOT / 'editors' / 'vscode'}",
            f"--extensionTestsPath={Path(__file__).with_name('vscode_native_integration.cjs')}", workspace,
        ]
        console_path = base / "vscode.log"
        with console_path.open("wb") as console:
            process = subprocess.Popen(command, cwd=workspace, env=environment, stdout=console,
                                       stderr=subprocess.STDOUT)
            try:
                result = self.wait_for_result(log, process)
                self.assertIn(PASS, result, result + console_path.read_text(encoding="utf-8", errors="replace"))
            finally:
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=10)

    @staticmethod
    def wait_for_result(log, process):
        deadline = monotonic() + 230
        result = ""
        while monotonic() < deadline:
            if log.is_file():
                result = log.read_text(encoding="utf-8", errors="replace")
                if PASS in result or "FAIL: " in result:
                    break
            if process.poll() not in {None, 0}:
                break
            sleep(0.25)
        return result

    @staticmethod
    def write_fixture(workspace, settings, profile):
        (workspace / "计数 器.y").write_text(
            "int twice(int base) {\n"
            "    int adjustment=7; let locked=10;\n"
            "    int value=base+adjustment;\n"
            "    int samples[3]=[2,4,8];\n"
            '    text prefix="甲"; text word=prefix+"🍐";\n'
            "    real ratio=1.25;\n"
            "    bool ready=true;\n"
            "    value=value*2;\n"
            "    return value;\n"
            "}\n", encoding="utf-8",
        )
        (workspace / "main.y").write_text(
            '#include "计数 器.y"\n\nint main() {\n    int total=twice(14);\n    outnum(total);\n    return 0;\n}\n',
            encoding="utf-8",
        )
        (workspace / "workers.y").write_text(
            '#include <thread.y>\n'
            'Semaphore gate; gate.init(0);\n'
            'int worker(int input) {\n'
            '    gate.acquire();\n'
            '    int result = input + 7;\n'
            '    return result;\n'
            '}\n'
            'int a = thread_start(&worker, 42);\n'
            'int b = thread_start(&worker, 70);\n'
            'gate.release(); gate.release();\n'
            'int left[1]; int right[1];\n'
            'thread_join(a, left);\n'
            'thread_join(b, right);\n'
            'println(left[0]);\n'
            'println(right[0]);\n',
            encoding="utf-8",
        )
        (workspace / "yproject.toml").write_text(
            '[project]\nsource="main.y"\nentry="main"\n[native]\ncompiler="cl"\n', encoding="utf-8",
        )
        (workspace / "large_scope.y").write_text(
            "int count() {\n" + "".join(f"    int variable{i:03} = {i};\n" for i in range(70))
            + "    return variable069;\n}\nprintln(count());\n", encoding="utf-8",
        )
        (settings / "settings.json").write_text(dumps({
            "y.compiler.command": sys.executable, "y.compiler.arguments": ["-X", "utf8", str(ROOT / "main.py")],
            "debug.internalConsoleOptions": "neverOpen",
        }), encoding="utf-8")
        (profile / "User" / "settings.json").write_text(dumps({
            "telemetry.telemetryLevel": "off", "update.mode": "none", "extensions.autoUpdate": False,
            "extensions.autoCheckUpdates": False, "workbench.startupEditor": "none",
            "workbench.enableExperiments": False,
        }), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
