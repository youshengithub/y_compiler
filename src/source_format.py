"""Indent Y source while preserving tokens and preprocessor lines."""

import argparse
from bisect import bisect_right
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import sys

from .frontend.preprocessor import _CONDITIONAL, _SOURCE_TOKENS


_WHITESPACE = re.compile(r"[^\r\n]")
_FORMAT_TOKENS = re.compile(_SOURCE_TOKENS.pattern + r'''|"[^\r\n]*|'[^\r\n]*''', re.MULTILINE)
_DELIMITER = re.compile(r"[{}()\[\]]")
_LEADING_CLOSERS = re.compile(r"(?:[})\]][ \t]*)*")
_MACRO_CONTINUATION = re.compile(r"\\[ \t]*$")
_PHYSICAL_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n|$)")
_BUILD_DIRECTORIES = {"__pycache__", "build", "dist", "node_modules", "output"}


@dataclass
class _Branch:
    start: int
    depths: set[int] = field(default_factory=set)
    has_else: bool = False


def format_source(source, indent="    "):
    if not indent or any(character not in " \t" for character in indent):
        raise ValueError("indentation must contain spaces or tabs")
    bom = "\ufeff" if source.startswith("\ufeff") else ""
    source = source.removeprefix("\ufeff")
    lines = [match for match in _PHYSICAL_LINE.finditer(source) if match[0]]
    starts = [line.start() for line in lines]
    protected = set()

    def mask(token):
        if token.lastgroup in {"multiline", "unclosed_multiline"}:
            first = bisect_right(starts, token.start())
            after = bisect_right(starts, token.end() - 1)
            protected.update(range(first, after))
        elif token.lastgroup in {"comment", "unclosed"} and token[0].startswith("/*"):
            first = bisect_right(starts, token.start()) - 1
            after = bisect_right(starts, token.end() - 1)
            protected.update(range(first, after))
        return _WHITESPACE.sub(" ", token[0])

    masked = _FORMAT_TOKENS.sub(mask, source)
    indentation = 0
    branches = []
    continued = False
    result = [bom]
    for index, line in enumerate(lines):
        raw = line[0]
        code = masked[line.start():line.end()].lstrip(" \t")
        body = raw.lstrip(" \t")
        # Macros can contain code fragments whose delimiters belong to their callers.
        directive = code.startswith("#") or body.startswith("#include") and not code.strip() and index not in protected
        if directive or continued:
            if directive and not continued and (branch := _CONDITIONAL.fullmatch(code.rstrip("\r\n"))):
                kind = branch[1]
                if kind in {"if", "ifdef", "ifndef"}:
                    branches.append(_Branch(indentation))
                elif branches:
                    state = branches[-1]
                    state.depths.add(indentation)
                    indentation = state.start
                    if kind == "else":
                        state.has_else = True
                    elif kind == "endif":
                        if not state.has_else:
                            state.depths.add(state.start)
                        if len(state.depths) == 1:
                            indentation = state.depths.pop()
                        branches.pop()
            continued = bool(_MACRO_CONTINUATION.search(raw.rstrip("\r\n")))
            result.append(raw)
            continue
        if index in protected:
            result.append(raw)
        elif body.strip("\r\n"):
            leading = len(_DELIMITER.findall(_LEADING_CLOSERS.match(code)[0]))
            result.append(indent * max(0, indentation - leading) + body)
        else:
            result.append(body)
        for token in _DELIMITER.finditer(code):
            indentation = indentation + 1 if token[0] in "{([" else max(0, indentation - 1)
    return "".join(result)


def _directory_sources(path):
    base = path.resolve()

    def fail(error):
        raise error

    for parent, directories, files in os.walk(base, onerror=fail):
        folder = Path(parent)
        directories[:] = sorted(name for name in directories
                                if not name.startswith(".") and name not in _BUILD_DIRECTORIES
                                and (folder / name).resolve() == folder / name)
        for name in sorted(files):
            source = folder / name
            if not name.startswith(".") and source.suffix.lower() == ".y" and source.is_file() and not source.is_symlink():
                yield path / source.relative_to(base)


def main(argv):
    from .cli import save_ir

    parser = argparse.ArgumentParser(prog="yc fmt", description=__doc__)
    parser.add_argument("paths", nargs="+", help="source files, source directories, or - for standard input")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="list files that need formatting")
    mode.add_argument("--write", action="store_true", help="format files in place")
    parser.add_argument("--indent", type=int, choices=range(1, 17), default=4, metavar="SPACES")
    parser.add_argument("--tabs", action="store_true", help="indent with tabs")
    args = parser.parse_args(argv)
    if "-" in args.paths and (args.paths != ["-"] or args.write):
        parser.error("standard input must be used alone and cannot be written in place")
    if not (args.write or args.check) and (len(args.paths) > 1 or Path(args.paths[0]).is_dir()):
        parser.error("choose --check or --write when formatting multiple files or directories")
    changed = False
    try:
        files = []
        for name in args.paths:
            path = Path(name)
            files.extend(map(str, _directory_sources(path)) if path.is_dir() else (name,))
        seen = set()
        for name in files:
            path = Path(name)
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            source = (sys.stdin.buffer.read() if name == "-" else path.read_bytes()).decode("utf-8")
            result = format_source(source, "\t" if args.tabs else " " * args.indent)
            if args.check:
                if result != source:
                    changed = True
                    print(name)
            elif args.write:
                if result != source:
                    save_ir(path, result, newline="")
            else:
                sys.stdout.buffer.write(result.encode("utf-8"))
    except (OSError, ValueError) as error:
        print(f"yc fmt: {error}", file=sys.stderr)
        return 2
    return int(changed)
