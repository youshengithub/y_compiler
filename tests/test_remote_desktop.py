"""Exercise the desktop CLI against synthetic image data on loopback."""

import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import tempfile
import unittest
import zlib

from tests.test_remote_admin import ROOT, YC, frame, receive_frame


class DesktopSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build_directory = tempfile.TemporaryDirectory(prefix="y-desktop-cli-")
        cls.addClassCleanup(build_directory.cleanup)
        compiler = os.environ.get("Y_ADMIN_TEST_CC")
        cls.program = Path(build_directory.name) / ("client.exe" if compiler else "client.ir")
        options = ["--target", "native", "--cc", compiler] if compiler else ["--target", "ir"]
        build = subprocess.run(
            [*YC, "examples/remote_desktop_client.y", "--strict-includes", *options, "-o", str(cls.program)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180,
        )
        if build.returncode != 0:
            raise RuntimeError(build.stderr)

    def fetch_snapshot(self, folder, metadata, payload, checksum):
        key = folder / "operator.key"
        key.write_bytes(secrets.token_bytes(32))
        output = folder / "window.bmp"
        output.write_bytes(b"existing output")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(8)
            arguments = (listener.getsockname()[1], key, "snapshot", output)
            if self.program.suffix == ".ir":
                command = [*YC, "--from-ir", str(self.program), *(f"--arg={value}" for value in arguments)]
            else:
                command = [str(self.program), *map(str, arguments)]
            with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                try:
                    with listener.accept()[0] as peer:
                        peer.settimeout(8)
                        with peer.makefile("rb") as stream:
                            self.assertEqual(receive_frame(stream), b"\x01\x29" + key.read_bytes())
                            peer.sendall(frame(b"\x01\x0e") + frame(b"\x01\x00") + frame(struct.pack(">q", 0)))
                            self.assertEqual(receive_frame(stream), struct.pack(">qqqq", 1, 0, 0, 0))
                            response = frame(b"\x01\x00") + frame(struct.pack(">qqq", *metadata))
                            if payload is not None:
                                response += b"".join(frame(payload[i:i + 2048]) for i in range(0, len(payload), 2048))
                                response += frame(struct.pack(">q", checksum))
                            peer.sendall(response)
                    stdout, stderr = client.communicate(timeout=10)
                finally:
                    if client.poll() is None:
                        client.kill()
        self.assertEqual(list(folder.glob(".yc-tmp-*")), [])
        return client.returncode, stdout, stderr, output.read_bytes()

    def test_snapshot_verifies_pixels_before_writing_bitmap(self):
        pixels = bytes((48, 32, 16, 0, 12, 34, 56, 0))
        with tempfile.TemporaryDirectory() as temporary:
            status, stdout, stderr, output = self.fetch_snapshot(
                Path(temporary), (2, 1, len(pixels)), pixels, zlib.crc32(pixels),
            )
        self.assertEqual(status, 0, stderr)
        self.assertIn(b"verified 2x1", stdout)
        self.assertEqual(output[:2], b"BM")
        self.assertEqual(struct.unpack_from("<ii", output, 18), (2, -1))
        self.assertEqual(output[54:], pixels)

    def test_invalid_checksum_or_oversized_metadata_keeps_destination(self):
        pixels = bytes((48, 32, 16, 0))
        for metadata, payload in [((1, 1, len(pixels)), pixels), ((641, 1, 2564), None)]:
            with self.subTest(metadata=metadata), tempfile.TemporaryDirectory() as temporary:
                status, _, stderr, output = self.fetch_snapshot(Path(temporary), metadata, payload, 0)
                self.assertEqual(status, 1)
                self.assertIn(b"transfer interrupted or checksum failed", stderr)
                self.assertEqual(output, b"existing output")

    def test_full_size_frame_survives_chunking_and_bitmap_export(self):
        pixels = bytes(range(256)) * 3600
        with tempfile.TemporaryDirectory() as temporary:
            status, stdout, stderr, output = self.fetch_snapshot(
                Path(temporary), (640, 360, len(pixels)), pixels, zlib.crc32(pixels),
            )
        self.assertEqual(status, 0, stderr)
        self.assertIn(b"verified 640x360", stdout)
        self.assertEqual(struct.unpack_from("<ii", output, 18), (640, -360))
        self.assertEqual(output[54:], pixels)
