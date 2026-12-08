"""Check that Windows project tests own the entire command and its streams."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from threading import get_ident
from time import monotonic, sleep
import unittest

from src.artifacts import work_directory
from src.test_runner import _run_test_step


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "requires Windows Job Objects")
class WindowsTestJobTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(work_directory("yc windows test job "))
        self.fixture = self.root / "worker.py"
        self.fixture.write_text(
            '''from pathlib import Path
import msvcrt
import subprocess
import sys
import time

name, *mode = sys.argv[1:]
if mode == ["sibling"]:
    Path(f"{name}-ready").touch()
    while not Path(f"{name}-release").exists():
        time.sleep(0.01)
    sys.stdout.buffer.write(b"still running")
elif mode == ["child"]:
    with Path(f"{name}.lock").open("w+b") as lock:
        lock.write(b"1")
        lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        sys.stdout.buffer.write(b"ready\\x00")
        sys.stdout.buffer.flush()
        sys.stderr.buffer.write(b"\\xff")
        sys.stderr.buffer.flush()
        Path(f"{name}-ready").touch()
        time.sleep(90)
        Path(f"{name}-finished").touch()
else:
    subprocess.Popen([sys.executable, __file__, name, "child"], close_fds=False)
    if not mode:
        time.sleep(90)
''', encoding="utf-8",
        )

    def assert_worker_stopped(self, name):
        import msvcrt

        self.assertTrue((self.root / f"{name}-ready").exists(), "the test child never started")
        self.assertFalse((self.root / f"{name}-finished").exists())
        with (self.root / f"{name}.lock").open("r+b") as lock:
            deadline = monotonic() + 2
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    return
                except OSError:
                    if monotonic() >= deadline:
                        self.fail("the child still holds its file lock")
                    sleep(0.02)

    def test_timeout_stops_inherited_pipes_even_without_reading_large_stdin(self):
        from unittest.mock import patch

        from src import windows_job

        arguments = [sys.executable, str(self.fixture), "timeout", "exit-parent"]
        ready = self.root / "timeout-ready"
        sibling_ready = self.root / "sibling-ready"
        release_sibling = self.root / "sibling-release"
        owner = get_ident()
        budget = 60

        def clock():
            # Expire the real subprocess wait once its child owns the pipes.
            # The time to launch the fixture can vary under parallel builds.
            expired = get_ident() == owner and ready.exists() and sibling_ready.exists()
            return monotonic() + (budget if expired else 0)

        with ThreadPoolExecutor(max_workers=1) as pool:
            sibling = pool.submit(_run_test_step, [sys.executable, str(self.fixture), "sibling", "sibling"],
                                  cwd=self.root, stdin=subprocess.DEVNULL, timeout=budget, cancelled=None)
            try:
                with patch.object(windows_job, "monotonic", clock):
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        _run_test_step(arguments, cwd=self.root, stdin=b"p" * 262144,
                                       timeout=budget, cancelled=None)
            finally:
                release_sibling.touch()
            alive = sibling.result()
        self.assertEqual((alive.returncode, alive.stdout, alive.stderr), (0, b"still running", b""))
        self.assertEqual((caught.exception.output, caught.exception.stderr), (b"ready\x00", b"\xff"))
        self.assert_worker_stopped("timeout")

    def test_success_preserves_piped_binary_stdin_stdout_and_stderr(self):
        payload = bytes(range(256)) * 512
        code = (
            "import sys\n"
            "data = bytes(range(256)) * 512\n"
            "sys.stdout.buffer.write(data)\n"
            "sys.stderr.buffer.write(data[::-1])\n"
            "sys.stdout.buffer.write(sys.stdin.buffer.read())\n"
            "sys.exit(7)\n"
        )
        result = _run_test_step([sys.executable, "-c", code], cwd=self.root, stdin=payload[::-1],
                                timeout=15, cancelled=None)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (7, payload + payload[::-1], payload[::-1]))

    def test_parallel_project_interrupt_stops_workers_and_skips_queued_case(self):
        import json

        payload = self.root / "input.bin"
        payload.write_bytes(b"p" * 262144)
        names = ("first", "second", "queued")
        manifest = []
        for name in names:
            arguments = json.dumps([sys.executable, str(self.fixture), name], ensure_ascii=False)
            (self.root / f"{name}.y").write_text(
                'import std.process as process;\n'
                f'result::Status main() {{ text argv[3]={arguments}; '
                'using auto task=process::run(argv,90000,32)?; return result::success(); }\n',
                encoding="utf-8",
            )
            manifest.append(f'[tests.{name}]\nsource="{name}.y"\nstdin_file="{payload.name}"\ntimeout=120\n')
        (self.root / "yproject.toml").write_text("".join(manifest), encoding="utf-8")
        harness = self.root / "interrupt.py"
        harness.write_text(
            '''from _thread import interrupt_main
from pathlib import Path
import sys
from threading import Thread
from time import monotonic, sleep

sys.path.insert(0, sys.argv[1])
from src.test_runner import main

def interrupt():
    deadline = monotonic() + 75
    ready = (Path("first-ready"), Path("second-ready"))
    while not all(path.exists() for path in ready):
        if monotonic() >= deadline:
            print("running cases did not start their child processes", file=sys.stderr)
            break
        sleep(0.02)
    interrupt_main()

Thread(target=interrupt, daemon=True).start()
raise SystemExit(main(["--jobs", "2", "--json"]))
''', encoding="utf-8",
        )
        result = subprocess.run([sys.executable, str(harness), str(ROOT)], cwd=self.root,
                                capture_output=True, timeout=100)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (130, b"", b""))
        self.assertFalse((self.root / "queued-ready").exists())
        for name in names[:2]:
            self.assert_worker_stopped(name)
