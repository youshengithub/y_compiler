"""Build the GitHub Pages lab from the same sources used by the local yc command."""

import argparse
import base64
import hashlib
from pathlib import Path
import sys
import tarfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SITE = ROOT / "docs"
ASSETS = SITE / "lab"
VERSION = "314.0.8"
INTEGRITY = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="
RUNTIME = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")

sys.path.insert(0, str(ROOT))
from src.learn import bundled_lessons, render


def install_runtime(tarball):
    if base64.b64encode(hashlib.sha512(tarball.read_bytes()).digest()).decode() != INTEGRITY:
        raise ValueError(f"Expected the official pyodide-{VERSION}.tgz package")
    target = ASSETS / "pyodide"
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tarball) as package:
        for name in RUNTIME:
            (target / name).write_bytes(package.extractfile("package/" + name).read())


def compiler_files():
    yield HERE / "session.py"
    for name in ("__init__", "artifacts", "cli", "command", "compact_native", "foreign", "foreign_types",
                 "ir", "learn", "msvc", "native", "parse_tree", "parse_tree_html", "pkg_config", "project",
                 "targets", "text_format"):
        yield ROOT / "src" / (name + ".py")
    for name in ("__init__", "debug_expression", "debug_view", "float64", "handles", "runner"):
        yield ROOT / "src/vm" / (name + ".py")
    yield from (ROOT / "src/frontend").glob("*.py")
    yield ROOT / "src/frontend/grammar.txt"
    for suffix in ("y", "txt", "dat"):
        yield from (ROOT / "lib").glob("*." + suffix)


def build(tarball=None):
    ASSETS.mkdir(parents=True, exist_ok=True)
    if tarball:
        install_runtime(tarball)
    for name in RUNTIME:
        if not (ASSETS / "pyodide" / name).is_file():
            raise FileNotFoundError(f"Missing {name}. Run with --runtime pyodide-{VERSION}.tgz")
    archive = ASSETS / "compiler.zip"
    with ZipFile(archive, "w") as package:
        for path in sorted(compiler_files(), key=lambda p: p.relative_to(ROOT).as_posix()):
            meta = ZipInfo(path.relative_to(ROOT).as_posix())
            meta.create_system = 3
            data = path.read_bytes()
            if path.suffix != ".dat":
                data = data.replace(b"\r\n", b"\n")
            package.writestr(meta, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    worker = ASSETS / "worker.mjs"
    version = hashlib.sha256(worker.read_bytes() + archive.read_bytes()).hexdigest()[:16]
    script = "\n".join((HERE / name).read_text(encoding="utf8") for name in ("writer.js", "lab.js"))
    script = script.replace("__LAB_VERSION__", version)
    style = (HERE / "lab.css").read_text(encoding="utf8")
    page = render(bundled_lessons(100000, set()), web_script="\n" + script, web_style="\n" + style)
    (SITE / "learn.html").write_text(page, encoding="utf8", newline="\n")
    print(f"Built docs/learn.html with compiler {version} ({archive.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, help="install the pinned Pyodide npm archive")
    build(parser.parse_args().runtime)
