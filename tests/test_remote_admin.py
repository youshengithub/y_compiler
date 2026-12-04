"""End-to-end tests for the Y administration example on loopback."""

import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
YC = [sys.executable, "-B", "-X", "utf8", str(ROOT / "main.py")]
MAX_BYTES = 8 * 1024 * 1024


def frame(data):
    return struct.pack(">I", len(data)) + data


def receive_frame(stream):
    header = stream.read(4)
    if len(header) != 4:
        raise EOFError("missing frame header")
    (size,) = struct.unpack(">I", header)
    if size > 4096:
        raise ValueError(f"oversized test frame: {size}")
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("partial test frame")
    return data


class FileChecksumTests(unittest.TestCase):
    def test_byte_limit_includes_exact_length_and_rejects_extra_data(self):
        with tempfile.TemporaryDirectory(prefix="y-crc-") as temporary:
            folder = Path(temporary)
            source = folder / "checksum_limit.y"
            source.write_text(
                "#include <file_checksum.y>\n"
                "#include <system.y>\n"
                "int path[1024];int size;size=read_arg(0,path,1024);\n"
                "outnum(crc32_file(path,size,9));out(10);\n"
                "outnum(crc32_file(path,size,8));out(10);\n"
                "outnum(crc32_file(path,size,-1));out(10);\n",
                encoding="utf-8",
            )
            data = folder / "data.bin"
            data.write_bytes(b"123456789")
            result = subprocess.run(
                [*YC, str(source), f"--arg={data}", "-o", str(folder / "checksum.ir")],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            checksum = zlib.crc32(data.read_bytes())
            self.assertEqual(result.stdout.splitlines(), [str(checksum), "-1", str(checksum)])


class RemoteAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="y-admin-")
        cls.addClassCleanup(temporary.cleanup)
        cls.folder = Path(temporary.name)
        cls.token = cls.folder / "auth.key"
        cls.token.write_bytes(secrets.token_bytes(32))
        cls.viewer = cls.folder / "viewer.key"
        cls.viewer.write_bytes(secrets.token_bytes(32))
        cls.file = cls.folder / "共享 file.bin"
        cls.file.write_bytes(bytes(range(256)) * 20)
        cls.image = cls.folder / "sample.gif"
        cls.image.write_bytes(base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"))
        cls.share = cls.folder / "共享目录"
        cls.share.mkdir()
        cls.inbox = cls.folder / "收件箱"
        cls.inbox.mkdir()
        (cls.share / cls.file.name).write_bytes(cls.file.read_bytes())
        (cls.share / cls.image.name).write_bytes(cls.image.read_bytes())
        (cls.share / "empty.txt").touch()
        (cls.share / ".internal").write_bytes(b"hidden")
        (cls.share / "nested").mkdir()
        (cls.share / "nested" / "sub folder").mkdir()
        (cls.share / "nested" / "sub folder" / "指标 report.txt").write_text("sample report\n", encoding="utf-8")
        cls.native_cc = os.environ.get("Y_ADMIN_TEST_CC")
        cls.server_program = cls.compile("remote_admin_server")
        cls.client_program = cls.compile("remote_admin_client")
        cls.server, cls.port, _ = cls.start_server("legacy", cls.file, cls.image)
        cls.workspace_server, cls.workspace_port, cls.audit = cls.start_server(
            "workspace", "--share", cls.share, cls.inbox, "--viewer-key", cls.viewer,
        )

    @classmethod
    def start_server(cls, label, *args):
        error_file = (cls.folder / f"{label}.err").open("w+", encoding="utf-8")
        cls.addClassCleanup(error_file.close)
        audit = cls.folder / f"{label}.log"
        server = subprocess.Popen(
            cls.command(cls.server_program, 0, cls.token, *args),
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=error_file, text=True, encoding="utf-8",
        )
        cls.addClassCleanup(cls.stop_server, server)
        ready = Queue()
        def capture_log():
            ready.put(server.stdout.readline())
            with audit.open("w", encoding="utf-8", buffering=1) as log:
                for line in server.stdout:
                    log.write(line)

        reader = Thread(target=capture_log, daemon=True)
        reader.start()
        line = ready.get(timeout=15)
        if not line.startswith("Listening on "):
            error_file.seek(0)
            raise RuntimeError(f"Server failed to start: {line!r} {error_file.read()}")
        return server, int(line.split()[-1]), audit

    @classmethod
    def stop_server(cls, server):
        if server.poll() is None:
            server.terminate()
        server.wait(timeout=10)
        server.stdout.close()

    @classmethod
    def compile(cls, name):
        target = "native" if cls.native_cc else "ir"
        extension = (".exe" if sys.platform == "win32" else "") if cls.native_cc else ".ir"
        output = cls.folder / (name + extension)
        compiler = ["--cc", cls.native_cc, "--cc-timeout", "180"] if cls.native_cc else []
        result = subprocess.run(
            [*YC, f"examples/{name}.y", "--strict-includes", "--target", target, "-o", str(output), *compiler],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=200,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        return output

    @staticmethod
    def command(program, *args):
        if program.suffix == ".ir":
            return [*YC, "--from-ir", str(program), *(f"--arg={arg}" for arg in args)]
        return [str(program), *map(str, args)]

    def client(self, *args, token=None, port=None):
        command = self.command(self.client_program, port or self.port, token or self.token, *args)
        return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20)

    def workspace_client(self, *args, token=None):
        return self.client(*args, port=self.workspace_port, token=token)

    def open_workspace_request(self, action):
        connection = socket.create_connection(("127.0.0.1", self.workspace_port), timeout=8)
        self.addCleanup(connection.close)
        reader = connection.makefile("rb")
        self.addCleanup(reader.close)
        connection.sendall(frame(bytes([1, action]) + self.token.read_bytes()))
        self.assertEqual(receive_frame(reader), b"\x01\x00")
        return connection, reader

    def test_authenticated_status_and_checksum(self):
        status = self.client("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(int(status.stdout), self.server.pid)
        checksum = self.client("crc32")
        self.assertEqual(checksum.returncode, 0, checksum.stderr)
        self.assertEqual(int(checksum.stdout), zlib.crc32(self.file.read_bytes()))

    def test_binary_file_and_image(self):
        for action, source in (("file", self.file), ("image", self.image)):
            with self.subTest(action=action):
                output = self.folder / f"下载 {source.name}"
                result = self.client(action, output)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_bytes(), source.read_bytes())

    def test_fragmented_client_greeting_can_coexist_with_normal_cli(self):
        request = frame(b"\x01\x09" + self.token.read_bytes())
        with socket.create_connection(("127.0.0.1", self.workspace_port), timeout=8) as peer:
            with peer.makefile("rb") as stream:
                peer.sendall(request[:2])
                started = time.monotonic()
                health = self.workspace_client("health")
                self.assertEqual(health.returncode, 0, health.stderr)
                self.assertLess(time.monotonic() - started, 3)
                peer.sendall(request[2:])
                self.assertEqual(receive_frame(stream), b"\x01\x00")
                values = struct.unpack(">6q", receive_frame(stream))
                self.assertEqual(values[0], self.workspace_server.pid)

    def test_named_request_waits_for_its_path_without_holding_other_clients(self):
        peer, stream = self.open_workspace_request(6)
        request = frame(self.file.name.encode("utf-8"))
        peer.sendall(request[:7])
        started = time.monotonic()
        health = self.workspace_client("health")
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertLess(time.monotonic() - started, 3)
        peer.sendall(request[7:])
        self.assertEqual(receive_frame(stream), b"\x01\x00")
        size, _ = struct.unpack(">2q", receive_frame(stream))
        self.assertEqual(size, self.file.stat().st_size)

    def test_wrong_token_does_not_replace_destination(self):
        wrong_token = self.folder / "wrong.key"
        actual = self.token.read_bytes()
        wrong_token.write_bytes(bytes([actual[0] ^ 1]) + actual[1:])
        output = self.folder / "unchanged.bin"
        output.write_bytes(b"previous")
        result = self.client("file", output, token=wrong_token)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("authentication failed", result.stderr)
        self.assertEqual(output.read_bytes(), b"previous")

    def test_viewer_key_reads_share_without_mutation_or_operator_access(self):
        listing = self.workspace_client("tree", token=self.viewer)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("D\tnested", listing.stdout.splitlines())
        health = self.workspace_client("health", token=self.viewer)
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(json.loads(health.stdout)["uploads"], 0)

        output = self.folder / "viewer-result.bin"
        copied = self.workspace_client("get", self.image.name, output, token=self.viewer)
        self.assertEqual(copied.returncode, 0, copied.stderr)
        self.assertEqual(output.read_bytes(), self.image.read_bytes())
        before = set(self.inbox.iterdir())
        for command in (("put", self.file), ("note", "viewer note"), ("audit",), ("job-start", self.file.name)):
            with self.subTest(command=command[0]):
                rejected = self.workspace_client(*command, token=self.viewer)
                self.assertEqual(rejected.returncode, 1, rejected.stderr)
                self.assertIn("operator key", rejected.stderr)
        self.assertEqual(set(self.inbox.iterdir()), before)

    def test_interrupted_transfer_does_not_replace_destination(self):
        output = self.folder / "interrupted.bin"
        output.write_bytes(b"previous")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(10)
            command = self.command(self.client_program, listener.getsockname()[1], self.token, "file", output)
            with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                try:
                    with listener.accept()[0] as peer:
                        peer.settimeout(5)
                        with peer.makefile("rb") as request:
                            self.assertEqual(request.read(4), struct.pack(">I", 34))
                            self.assertEqual(request.read(34), b"\x01\x02" + self.token.read_bytes())
                        peer.sendall(frame(b"\x01\x00") + frame(b"incomplete"))
                    _, stderr = client.communicate(timeout=10)
                    self.assertEqual(client.returncode, 1, stderr)
                finally:
                    if client.poll() is None:
                        client.kill()
                        client.communicate()
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertEqual(list(self.folder.glob(".yc-tmp-*")), [])

    def test_workspace_health_and_listing(self):
        status = self.workspace_client("health")
        self.assertEqual(status.returncode, 0, status.stderr)
        health = json.loads(status.stdout)
        self.assertEqual(health["pid"], self.workspace_server.pid)
        self.assertEqual((health["share"], health["uploads"], health["max_bytes"]), (1, 1, MAX_BYTES))
        self.assertGreaterEqual(health["uptime_ms"], 0)
        listing = self.workspace_client("list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertEqual(set(listing.stdout.splitlines()), {self.file.name, self.image.name, "empty.txt"})

    def test_cli_help(self):
        help_result = subprocess.run(self.command(self.client_program, "--help"), cwd=ROOT,
                                     capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("tree [DIR]", help_result.stdout)
        self.assertIn("job-cancel", help_result.stdout)

    def test_cli_profile_selects_named_local_tunnel_and_rejects_duplicates(self):
        profiles = self.folder / "connection profiles.tsv"
        label = "工作区 甲"
        row = f"{label}\t{self.workspace_port}\t{self.viewer}\n"
        profiles.write_text(f"# Only named local SSH tunnels\n{row}", encoding="utf-8")
        args = self.command(self.client_program, "--profile", profiles, label, "health")
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["pid"], self.workspace_server.pid)
        self.assertEqual(json.loads(result.stdout)["uploads"], 0)
        profiles.write_text(row + row, encoding="utf-8")
        duplicate = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(duplicate.returncode, 2, duplicate.stderr)

    def test_tree_browses_nested_share_and_reads_unicode_path(self):
        root = self.workspace_client("tree")
        self.assertEqual(root.returncode, 0, root.stderr)
        self.assertIn("D\tnested", root.stdout.splitlines())
        self.assertIn(f"F\t{self.image.name}", root.stdout.splitlines())
        inner = self.workspace_client("tree", "nested/sub folder")
        self.assertEqual(inner.returncode, 0, inner.stderr)
        self.assertEqual(inner.stdout.splitlines(), ["F\t指标 report.txt"])

        relative = "nested/sub folder/指标 report.txt"
        source = self.share / relative
        info = self.workspace_client("info", relative)
        self.assertEqual(info.returncode, 0, info.stderr)
        self.assertEqual(json.loads(info.stdout)["size"], source.stat().st_size)
        target = self.folder / "nested result.txt"
        result = self.workspace_client("get", relative, target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        rejected = self.workspace_client("get", "nested/sub folder", target)
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_remote_diagnostics_and_audit_report_verified_transfers(self):
        first = self.workspace_client("diagnostics")
        self.assertEqual(first.returncode, 0, first.stderr)
        before = json.loads(first.stdout)
        output = self.folder / "audit-download.data"
        downloaded = self.workspace_client("get", self.image.name, output)
        self.assertEqual(downloaded.returncode, 0, downloaded.stderr)
        uploaded = self.workspace_client("put", self.image)
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        diagnostics = self.workspace_client("diagnostics")
        self.assertEqual(diagnostics.returncode, 0, diagnostics.stderr)
        stats = json.loads(diagnostics.stdout)
        self.assertGreaterEqual(stats["succeeded"], before["succeeded"] + 3)
        self.assertEqual(stats["downloaded_bytes"] - before["downloaded_bytes"], output.stat().st_size)
        self.assertEqual(stats["uploaded_bytes"] - before["uploaded_bytes"], self.image.stat().st_size)
        audit = self.workspace_client("audit")
        self.assertEqual(audit.returncode, 0, audit.stderr)
        history = [json.loads(line) for line in audit.stdout.splitlines()]
        self.assertLessEqual(len(history), 32)
        self.assertTrue(any(row["operation"] == 7 and row["bytes"] == output.stat().st_size for row in history))
        self.assertTrue(any(row["operation"] == 8 and row["status"] == 0 for row in history))
        self.assertNotIn(self.image.name, audit.stdout)

    def job_result(self, *command):
        result = self.workspace_client(*command)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def completed_job(self):
        finish = time.monotonic() + 12
        while time.monotonic() < finish:
            status = self.job_result("job-status")
            if status["state"] in (2, 3, 4):
                return status
            time.sleep(0.05)
        self.fail("checksum job did not reach a terminal state")

    def test_managed_checksum_job_finishes_and_reports_progress(self):
        start = self.job_result("job-start", self.file.name)
        self.assertGreater(start["id"], 0)
        self.assertIn(start["state"], (1, 2))
        self.assertEqual(start["total"], self.file.stat().st_size)
        result = self.completed_job()
        self.assertEqual(result["id"], start["id"])
        self.assertEqual(result["state"], 2)
        self.assertEqual(result["bytes"], result["total"])
        self.assertEqual(result["crc32"], zlib.crc32(self.file.read_bytes()))

    def test_managed_checksum_can_be_cancelled(self):
        large = self.share / "job-cancel.bin"
        with large.open("wb") as file:
            file.truncate(MAX_BYTES)
        self.addCleanup(large.unlink)
        start = self.job_result("job-start", large.name)
        cancel = self.job_result("job-cancel")
        self.assertEqual(cancel["id"], start["id"])
        self.assertIn(cancel["state"], (2, 3, 5))
        result = self.completed_job()
        self.assertIn(result["state"], (2, 3))
        if not self.native_cc:
            self.assertEqual(result["state"], 3)
        if result["state"] == 3:
            self.assertEqual(result["crc32"], -1)
            self.assertLess(result["bytes"], MAX_BYTES)

    def test_slow_downloads_leave_control_commands_responsive(self):
        large = self.share / "flow-control.bin"
        with large.open("wb") as file:
            file.truncate(MAX_BYTES)
        self.addCleanup(large.unlink)
        with ExitStack() as connections:
            for _ in range(2):
                peer = connections.enter_context(socket.socket())
                peer.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
                peer.settimeout(10)
                peer.connect(("127.0.0.1", self.workspace_port))
                stream = connections.enter_context(peer.makefile("rb"))
                peer.sendall(frame(b"\x01\x07" + self.token.read_bytes()))
                self.assertEqual(receive_frame(stream), b"\x01\x00")
                peer.sendall(frame(large.name.encode()))
                self.assertEqual(receive_frame(stream), b"\x01\x00")
                self.assertEqual(receive_frame(stream), struct.pack(">q", MAX_BYTES))

            started = time.monotonic()
            health = self.workspace_client("health")
            self.assertEqual(health.returncode, 0, health.stderr)
            self.assertEqual(json.loads(health.stdout)["pid"], self.workspace_server.pid)
            self.assertLess(time.monotonic() - started, 3)
            output = self.folder / "busy-download.bin"
            busy = self.workspace_client("get", self.image.name, output)
            self.assertEqual(busy.returncode, 1, busy.stderr)
            self.assertIn("service is busy", busy.stderr)
            self.assertFalse(output.exists())

    def test_download_resumes_on_same_connection_after_receiver_pause(self):
        source = self.share / "paused-download.bin"
        payload = bytes(range(256)) * (MAX_BYTES // 256)
        source.write_bytes(payload)
        self.addCleanup(source.unlink)
        with socket.socket() as peer:
            peer.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32768)
            peer.settimeout(10)
            peer.connect(("127.0.0.1", self.workspace_port))
            with peer.makefile("rb") as stream:
                peer.sendall(frame(b"\x01\x07" + self.token.read_bytes()))
                self.assertEqual(receive_frame(stream), b"\x01\x00")
                peer.sendall(frame(source.name.encode()))
                self.assertEqual(receive_frame(stream), b"\x01\x00")
                self.assertEqual(receive_frame(stream), struct.pack(">q", len(payload)))
                time.sleep(0.25)
                health = self.workspace_client("health")
                self.assertEqual(health.returncode, 0, health.stderr)
                offset = 0
                while offset < len(payload):
                    chunk = receive_frame(stream)
                    self.assertTrue(chunk)
                    self.assertEqual(chunk, payload[offset:offset + len(chunk)])
                    offset += len(chunk)
                self.assertEqual(receive_frame(stream), b"")
                self.assertEqual(receive_frame(stream), struct.pack(">q", zlib.crc32(payload)))
    def test_workspace_metadata_checksum_and_verified_download(self):
        info = self.workspace_client("info", self.file.name)
        self.assertEqual(info.returncode, 0, info.stderr)
        metadata = json.loads(info.stdout)
        self.assertEqual(metadata["size"], self.file.stat().st_size)
        self.assertGreater(metadata["modified_ms"], 0)
        checksum = self.workspace_client("check", self.file.name)
        self.assertEqual(checksum.returncode, 0, checksum.stderr)
        self.assertEqual(int(checksum.stdout), zlib.crc32(self.file.read_bytes()))
        for name in (self.file.name, self.image.name, "empty.txt"):
            with self.subTest(name=name):
                output = self.folder / f"get-{name}"
                output.write_bytes(b"previous")
                result = self.workspace_client("get", name, output)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_bytes(), (self.share / name).read_bytes())

    def test_upload_receipt_and_server_limits(self):
        result = self.workspace_client("put", self.file)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = result.stdout.strip()
        self.assertRegex(receipt, r"^received-[0-9]+-[0-9]+\.bin$")
        self.assertEqual((self.inbox / receipt).read_bytes(), self.file.read_bytes())
        rejected = self.client("put", self.file)
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertIn("disabled", rejected.stderr)
        big = self.folder / "over-limit.bin"
        with big.open("wb") as output:
            output.truncate(MAX_BYTES + 1)
        rejected = self.workspace_client("put", big)
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertIn("transfer limit", rejected.stderr)

    def test_paused_upload_keeps_cli_responsive_and_resumes_a_partial_frame(self):
        payload = b"partial upload from a loopback fixture"
        peer, reader = self.open_workspace_request(8)
        first_chunk = frame(payload)
        peer.sendall(frame(struct.pack(">q", len(payload))) + first_chunk[:7])

        started = time.monotonic()
        health = self.workspace_client("health")
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(json.loads(health.stdout)["pid"], self.workspace_server.pid)
        self.assertLess(time.monotonic() - started, 3)
        busy = self.workspace_client("put", self.image)
        self.assertEqual(busy.returncode, 1, busy.stderr)
        self.assertIn("service is busy", busy.stderr)

        peer.sendall(first_chunk[7:] + frame(b"") + frame(struct.pack(">q", zlib.crc32(payload))))
        self.assertEqual(receive_frame(reader), b"\x01\x00")
        receipt = self.inbox / receive_frame(reader).decode("ascii")
        self.addCleanup(receipt.unlink, missing_ok=True)
        self.assertEqual(receipt.read_bytes(), payload)

        uploaded = self.workspace_client("put", self.image)
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        next_receipt = self.inbox / uploaded.stdout.strip()
        self.addCleanup(next_receipt.unlink, missing_ok=True)
        self.assertEqual(next_receipt.read_bytes(), self.image.read_bytes())

    def test_corrupt_upload_is_discarded(self):
        before = set(self.inbox.iterdir())
        connection, reader = self.open_workspace_request(8)
        connection.sendall(frame(struct.pack(">q", 3)) + frame(b"abc") + frame(b"") + frame(struct.pack(">q", 0)))
        self.assertEqual(receive_frame(reader), b"\x01\x06")
        self.assertEqual(set(self.inbox.iterdir()), before)

    def test_idle_upload_cleans_staging_and_releases_the_slot(self):
        before = set(self.inbox.iterdir())
        peer, reader = self.open_workspace_request(8)
        peer.sendall(frame(struct.pack(">q", 3)) + frame(b"a"))
        self.assertEqual(receive_frame(reader), b"\x01\x06")
        self.assertEqual(set(self.inbox.iterdir()), before)

        uploaded = self.workspace_client("put", self.image)
        self.assertEqual(uploaded.returncode, 0, uploaded.stderr)
        receipt = self.inbox / uploaded.stdout.strip()
        self.addCleanup(receipt.unlink, missing_ok=True)
        self.assertEqual(receipt.read_bytes(), self.image.read_bytes())

    def test_verified_download_with_wrong_digest_keeps_destination(self):
        output = self.folder / "wrong-digest.bin"
        output.write_bytes(b"previous")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(10)
            command = self.command(self.client_program, listener.getsockname()[1], self.token, "get", "report.txt", output)
            with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                try:
                    with listener.accept()[0] as peer:
                        peer.settimeout(5)
                        with peer.makefile("rb") as stream:
                            self.assertEqual(receive_frame(stream), b"\x01\x07" + self.token.read_bytes())
                            peer.sendall(frame(b"\x01\x00"))
                            self.assertEqual(receive_frame(stream), b"report.txt")
                            peer.sendall(frame(b"\x01\x00") + frame(struct.pack(">q", 3)) +
                                         frame(b"abc") + frame(b"") + frame(struct.pack(">q", 0)))
                    _, stderr = client.communicate(timeout=10)
                    self.assertEqual(client.returncode, 1, stderr)
                finally:
                    if client.poll() is None:
                        client.kill()
                        client.communicate()
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertEqual(list(self.folder.glob(".yc-tmp-*")), [])

    def test_cancelled_download_keeps_destination_after_receiving_data(self):
        program = self.folder / "cancel transfer.y"
        program.write_text(
            '#include <remote_admin_client_core.y>\n#include <stdio.y>\n'
            'AtomicInt expected;AtomicInt progress;AtomicInt cancelled;'
            'expected.init(0);progress.init(0);cancelled.init(0);'
            'int stop_after_data(int unused){int amount[1];int i;'
            'for(i=0;i<200;i++){progress.load(amount);if(amount[0]>0){return cancelled.store(1);}sleep_millis(10);}'
            'return -1;}\n'
            'AdminClient client;Thread worker;worker.init();'
            'if(admin_load_token(1,client.token)!=0 || worker.start(&stop_after_data,0)!=0){exit_process(2);}'
            'client.transfer.observe(expected.id(),progress.id(),cancelled.id());'
            'int name[16]="report.txt";int path[1024];int length;length=read_arg(2,path,1024);'
            'int status;status=client.begin(admin_port(0),ADMIN_GET,name,10);'
            'if(status==0){status=client.transfer.receive_file(path,length);}'
            'client.close();int result[1];worker.join(result);outnum(status);out(10);',
            encoding="utf-8",
        )
        ir = self.folder / "cancel-transfer.ir"
        compiled = subprocess.run(
            [*YC, str(program), "-I", str(ROOT / "examples"), "--target", "ir", "-o", str(ir)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=25,
        )
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        output = self.folder / "cancelled.bin"
        output.write_bytes(b"previous")
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            server.settimeout(10)
            command = self.command(ir, server.getsockname()[1], self.token, output)
            with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                try:
                    with server.accept()[0] as peer:
                        peer.settimeout(5)
                        with peer.makefile("rb") as stream:
                            self.assertEqual(receive_frame(stream), b"\x01\x07" + self.token.read_bytes())
                            peer.sendall(frame(b"\x01\x00"))
                            self.assertEqual(receive_frame(stream), b"report.txt")
                            peer.sendall(frame(b"\x01\x00") + frame(struct.pack(">q", 4)) + frame(b"ab"))
                            time.sleep(0.25)
                            try:
                                peer.sendall(frame(b"cd") + frame(b"") + frame(struct.pack(">q", zlib.crc32(b"abcd"))))
                            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                                pass  # The client may have closed before waiting for the next frame.
                    stdout, stderr = client.communicate(timeout=10)
                    self.assertEqual(client.returncode, 0, stderr)
                    self.assertEqual(stdout.strip(), b"13")
                finally:
                    if client.poll() is None:
                        client.kill()
                        client.communicate()
        self.assertEqual(output.read_bytes(), b"previous")
        self.assertEqual(list(self.folder.glob(".yc-tmp-*")), [])

    def test_local_notes_round_trip_and_exclude_control_characters(self):
        text = '交接：已验证 "report.txt"'
        posted = self.workspace_client("note", text)
        self.assertEqual(posted.returncode, 0, posted.stderr)
        timeline = self.workspace_client("notes")
        self.assertEqual(timeline.returncode, 0, timeline.stderr)
        entries = [line.split("\t", 2) for line in timeline.stdout.splitlines()]
        entry = next(item for item in entries if item[0] == posted.stdout.strip())
        self.assertGreater(int(entry[1]), 0)
        self.assertEqual(entry[2], text)
        connection, reader = self.open_workspace_request(17)
        connection.sendall(frame(b"bad\x1b[2J"))
        self.assertEqual(receive_frame(reader), b"\x01\x01")
        after = self.workspace_client("notes")
        self.assertEqual(after.stdout, timeline.stdout)

    def test_preview_is_bounded_utf8_and_rejects_binary(self):
        accepted = self.workspace_client("preview", "nested/sub folder/指标 report.txt")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(accepted.stdout, "sample report\n")
        binary = self.workspace_client("preview", self.file.name)
        self.assertEqual(binary.returncode, 1, binary.stderr)
        self.assertEqual(binary.stdout, "")
        long = self.share / "long-preview.txt"
        long.write_text("雪" * 241, encoding="utf-8")
        self.addCleanup(long.unlink)
        truncated = self.workspace_client("preview", long.name)
        self.assertEqual(truncated.returncode, 3, truncated.stderr)
        self.assertEqual(truncated.stdout, "雪" * 240)

    def test_server_rejects_outside_names_and_audits_requests(self):
        connection, reader = self.open_workspace_request(6)
        connection.sendall(frame(b"nested/../shared.txt"))
        self.assertEqual(receive_frame(reader), b"\x01\x04")
        valid = self.workspace_client("health")
        self.assertEqual(valid.returncode, 0, valid.stderr)
        log = self.audit.read_text(encoding="utf-8")
        self.assertIn("audit op=6 status=4 bytes=0", log)
        self.assertNotIn("nested/../shared.txt", log)
        self.assertNotIn(self.token.read_bytes().hex(), log)

    def test_symlink_is_excluded_and_refused_by_name(self):
        link = self.share / "alias.bin"
        try:
            link.symlink_to(self.file)
        except OSError as error:
            self.skipTest(f"system does not allow creating a test symlink: {error}")
        self.addCleanup(link.unlink)
        listing = self.workspace_client("list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertNotIn(link.name, listing.stdout.splitlines())
        output = self.folder / "symlink-download.bin"
        result = self.workspace_client("get", link.name, output)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("unavailable", result.stderr)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
