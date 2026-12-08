"""UTF-8 message framing shared by the editor and debugger protocols."""

import json
from threading import Lock


class MessageStream:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.write_lock = Lock()

    def read(self):
        length = None
        while True:
            header = self.reader.readline(8193)
            if not header:
                if length is not None:
                    raise ValueError("incomplete editor message header")
                return None
            if header in {b"\r\n", b"\n"}:
                break
            if len(header) > 8192 or not header.endswith(b"\n"):
                raise ValueError("invalid editor message header")
            key, separator, value = header.partition(b":")
            if not separator:
                raise ValueError("invalid editor message header")
            if key.lower() == b"content-length":
                if length is not None:
                    raise ValueError("duplicate Content-Length")
                length = int(value.strip())
        if length is None or not 0 < length <= 16 * 1024 * 1024:
            raise ValueError("invalid Content-Length")
        payload = self.reader.read(length)
        if len(payload) != length:
            raise ValueError("incomplete editor message")
        message = json.loads(payload.decode("utf-8"))
        if not isinstance(message, dict):
            raise ValueError("editor messages must be JSON objects")
        return message

    def send(self, message):
        payload = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        header = f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
        with self.write_lock:
            self.writer.write(header + payload)
            self.writer.flush()
