
import json
from pathlib import Path
from subprocess import PIPE, Popen
import sys

entry = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("yc")
cli = [sys.executable, str(entry)] if entry.suffix == ".py" else [str(entry)]
process = Popen([*cli, "lsp"], stdin=PIPE, stdout=PIPE, stderr=PIPE)

def send(message):
    payload = json.dumps(message).encode()
    header = f"Content-Length: {len(payload)}\r\n\r\n".encode()
    process.stdin.write(header + payload)
    process.stdin.flush()

def receive():
    length = 0
    while True:
        line = process.stdout.readline()
        if not line:
            raise RuntimeError("server closed the stream")
        if line == b"\r\n":
            break
        name, value = line.split(b":", 1)
        if name.lower() == b"content-length":
            length = int(value)
    return json.loads(process.stdout.read(length))

send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
      "params": {"processId": None, "capabilities": {}}})
hello = receive()["result"]["capabilities"]
for capability in ("completionProvider", "signatureHelpProvider",
                   "definitionProvider", "documentFormattingProvider",
                   "inlayHintProvider"):
    print(f"{capability}={bool(hello.get(capability))}")
send({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": None})
receive()
send({"jsonrpc": "2.0", "method": "exit"})
process.stdin.close()
raise SystemExit(process.wait(timeout=10))
