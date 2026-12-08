
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from subprocess import run
import sys
from threading import Thread
from uuid import uuid4

compiler = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("yc")
driver = [str(compiler)]
if compiler.suffix == ".py":
    driver = [sys.executable, str(compiler)]
work_base = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else Path.cwd()
root = work_base / ("registry-work-" + uuid4().hex[:8])
root.mkdir(parents=True)
mirror = root / "mirror"
application = root / "app"
application.mkdir()

def yc(*arguments):
    result = run([*driver, *map(str, arguments)], cwd=application,
                 capture_output=True, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout.strip()

def publish(name, version, body, dependencies=""):
    library = root / (name + "-" + version)
    (library / "lib").mkdir(parents=True)
    (library / "yproject.toml").write_text(
        f'[library]\nname="{name}"\nversion="{version}"\n{dependencies}',
        encoding="utf-8",
    )
    (library / "lib" / (name + ".y")).write_text(body, encoding="utf-8")
    bundle = root / (library.name + ".ylib")
    yc("lib", "pack", "--project", library, "-o", bundle)
    yc("lib", "index", mirror, "--bundle", bundle)

publish("core", "1.1.0", "int core_value(){return 41;}\n")
publish("core", "2.0.0", "int core_value(){return 99;}\n")
bridge = '#include <core.y>\nint bridge_value(){return core_value()+1;}\n'
publish("bridge", "1.0.0", bridge, '[dependencies]\ncore={version="^1.0.0"}\n')
publish("bridge", "1.1.0", bridge, '[dependencies]\ncore={version="2.0.0"}\n')
(application / "yproject.toml").write_text(
    '[project]\nsource="main.y"\nstrict_includes=true\n'
    '[dependencies]\ncore={version="^1.0.0"}\nbridge={version="^1.0.0"}\n',
    encoding="utf-8",
)
(application / "main.y").write_text(
    '#include <bridge.y>\noutnum(bridge_value());out(10);\n',
    encoding="utf-8",
)

class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass

with ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=mirror)) as server:
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        yc("lib", "lock", "--index", url)
        lock = json.loads((application / "y.lock.json").read_text(encoding="utf-8"))
        for entry in sorted(lock["libraries"], key=lambda item: item["name"]):
            print(entry["name"], entry["version"])
        print("output:", yc("run", "--locked"))
    finally:
        server.shutdown()
        thread.join()
