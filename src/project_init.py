"""Create a small application or library project."""

import argparse
import json
from pathlib import Path
import re
import sys

from .project import application_name


_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
_APPLICATION_BODY = 'println(u8"Hello, Y!");\n'


def _vscode_launch(source, *, native):
    entry = {
        "type": "y",
        "request": "launch",
        "program": "${workspaceFolder}/" + source,
        "cwd": "${workspaceFolder}",
    }
    configurations = [{"name": "Debug Y", **entry}]
    if native:
        configurations.insert(0, {**entry, "name": "Debug Y natively", "type": "y-native",
                                  "buildProfile": "debug", "windows": {"backend": "visualStudio"}})
    return json.dumps({"version": "0.2.0", "configurations": configurations}, indent=2) + "\n"


def main(argv):
    parser = argparse.ArgumentParser(prog="yc init", description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--library", action="store_true", help="initialize a Y library")
    kind.add_argument("--native", action="store_true", help="initialize a native application with a local build cache")
    parser.add_argument("--name", help="project name (default: directory name)")
    parser.add_argument("--vscode", action="store_true", help="include a VS Code launch configuration")
    args = parser.parse_args(argv)
    directory = args.directory.resolve()
    if args.library:
        name = args.name or directory.name
        if not _NAME.fullmatch(name):
            parser.error("a library name starts with a letter and uses letters, digits, dots, dashes or underscores")
        module = re.sub(r"[^A-Za-z0-9_]+", "_", name)
        namespace = "library_" + re.sub(r"[^A-Za-z0-9_]", "_", name)
        source_path = "lib/module/api.y"
        debug_source = "tests/smoke.y"
        contents = {
            directory / "yproject.toml": (
                f'[library]\nname = {json.dumps(name)}\nversion = "0.1.0"\n\n'
                f'[modules]\n{module} = {json.dumps(source_path)}\n\n'
                f'[tests.smoke]\nsource = "{debug_source}"\nstdout = "42"\n'
            ),
            directory / f"lib/{name}.y": (
                f"namespace {namespace} {{\n    int identity(int value) {{ return value; }}\n}}\n"
            ),
            directory / source_path: (
                f'#include "../{name}.y"\n'
                f"export int identity(int value) {{\n    return {namespace}::identity(value);\n}}\n"
            ),
            directory / debug_source: f"import {module} as library;\noutnum(library::identity(42));\n",
        }
    else:
        try:
            name = application_name(directory.name if args.name is None else args.name)
        except ValueError as error:
            if args.name is not None:
                parser.error(str(error))
            name = "app"
        target = "native" if args.native else "vm"
        native = '[native]\ncache_dir = ".y/cache"\n\n' if args.native else ""
        entry = 'entry = "main"\n' if args.native else ""
        smoke_target = 'target = "native"\n' if args.native else ""
        debug_source = "src/main.y"
        source = (f"int main() {{\n    {_APPLICATION_BODY}    return 0;\n}}\n"
                  if args.native else _APPLICATION_BODY)
        contents = {
            directory / "yproject.toml": (
                f'[project]\nname = {json.dumps(name, ensure_ascii=False)}\n'
                f'source = "{debug_source}"\n{entry}target = "{target}"\nstrict_includes = true\n\n'
                f'{native}[profiles.debug.native]\noptimization = 0\ndebug = true\n\n'
                f'[tests.smoke]\nsource = "{debug_source}"\n{smoke_target}stdout = "Hello, Y!\\n"\n'
            ),
            directory / debug_source: source,
        }
    if args.vscode:
        contents[directory / ".vscode" / "launch.json"] = _vscode_launch(debug_source, native=args.native)
    written = []
    try:
        for path in contents:
            if not path.resolve().is_relative_to(directory):
                raise OSError(f"project file resolves outside the destination: {path}")
            if path.exists() or path.is_symlink():
                raise FileExistsError(f"project file already exists: {path}")
        for path, text in contents.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as output:
                written.append(path)
                output.write(text)
    except OSError as error:
        for path in reversed(written):
            try:
                path.unlink()
            except OSError:
                pass
        print(f"yc init: {error}", file=sys.stderr)
        return 1
    print(directory / "yproject.toml")
    return 0
