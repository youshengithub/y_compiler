"""Export the Y recognizer's syntax tree as a self-contained HTML file."""

import argparse
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
import sys


def _pack_units(units):
    report = {"units": [], "nodes": [], "matches": [], "files": []}
    files = {}
    matches = {}
    for index, (path, name, text, preprocessor, statements) in enumerate(units):
        roots = []
        astral = [offset for offset, char in enumerate(text) if ord(char) > 0xffff]
        report["units"].append({"path": str(path), "name": name, "text": text, "roots": roots, "astral": astral})

        @lru_cache(maxsize=None)
        def location(offset):
            origin = preprocessor.source_location(text, offset)
            if origin is None:
                return None
            path, line, column = origin
            path = str(path)
            if path not in files:
                files[path] = len(report["files"])
                report["files"].append(path)
            return files[path], line, column

        pending = [(node, roots, None) for node in reversed(statements)]
        while pending:
            node, siblings, parent = pending.pop()
            identity = len(report["nodes"])
            siblings.append(identity)
            groups = [[] for _ in node.children]
            item = {"unit": index, "name": node.name, "parent": parent, "groups": groups}
            report["nodes"].append(item)
            match = node.syntax_match
            if match is not None:
                if match not in matches:
                    matches[match] = len(report["matches"])
                    report["matches"].append(asdict(match))
                item["match"] = matches[match]
                if match.kind == "grammar" and node.rule != match.rule:
                    item["normalizedRule"] = node.rule
            if node.offset is not None and (match is None or match.kind != "implicit"):
                first = node.offset
                end = first + len(node.source)
                item["span"] = first, end
                item["start"] = location(first)
                item["end"] = location(end - 1) if end > first else None
            if not any(node.children) and node.oplist:
                item["captures"] = list(node.oplist)
            for children, group in zip(reversed(node.children), reversed(groups), strict=True):
                pending.extend((child, group, identity) for child in reversed(children))
        location.cache_clear()
    return report


def _read_parse(source, project, include_dirs, strict, with_imports):
    from .cli import FRONTEND_GRAMMAR, LIBRARY_DIRECTORIES, ROOT
    from .frontend.modules import ModuleGraph, has_module_context, may_use_modules, module_reader
    from .frontend.parser import Compiler
    from .frontend.preprocessor import Preprocesser, SourceError, read_utf8_source

    preprocessor = Preprocesser(strict_includes=strict, include_dirs=include_dirs)
    preprocessor.set_lib_dirs(LIBRARY_DIRECTORIES)
    text = preprocessor.process(read_utf8_source(source), source_path=source, track_locations=True)
    compiler = Compiler(trace=None, track_parse_matches=True)
    grammar = ROOT / FRONTEND_GRAMMAR
    compiler.construct_componets(grammar)
    module_syntax = may_use_modules(text) and has_module_context(project, text)
    valid, statements = compiler.ana2(text, module_syntax=module_syntax)
    units = [(source, source.name, text, preprocessor, statements)]
    inputs = {grammar, *map(Path, preprocessor.included_files)}
    diagnostic = None
    if not valid:
        origin = preprocessor.source_location(text, compiler.syntax_position)
        if origin is None:
            diagnostic = f"{source}: invalid syntax at normalized offset {compiler.syntax_position}\n{compiler.syntax_diagnostic}"
        else:
            diagnostic = str(SourceError(*origin, "invalid syntax\n" + compiler.syntax_diagnostic))
    elif with_imports and module_syntax:
        reader = module_reader(LIBRARY_DIRECTORIES, include_dirs, strict_includes=strict)

        def track_module(path, library):
            inputs.add(path)
            text, processor = reader(path, library)
            inputs.update(map(Path, processor.included_files))
            return text, processor

        graph = ModuleGraph(project, LIBRARY_DIRECTORIES[0], compiler, track_module)
        try:
            sources = graph.prepare(source, text, preprocessor, statements)
        except SourceError as error:
            diagnostic = str(error)
        else:
            units = [(item.path, item.name, item.text, item.preprocessor, item.statements)
                     for item in [sources.sources[-1], *sources.sources[:-1]]]
    report = _pack_units(units)
    report["diagnostic"] = diagnostic
    return report, inputs


def _write_report(output, rendered):
    from .artifacts import replace_output, work_directory

    output.parent.mkdir(parents=True, exist_ok=True)
    with work_directory(".y-parse-tree-", parent=output.parent) as staging:
        ready = staging / "report.html"
        ready.write_text(rendered, encoding="utf-8", newline="\n")
        replace_output(ready, output)


def main(argv):
    parser = argparse.ArgumentParser(prog="yc parse-tree", description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, help="Y file (default: project source)")
    parser.add_argument("--project", type=Path, help="read yproject.toml from a file or project directory")
    parser.add_argument("--build-profile", metavar="NAME", help="apply project source and include settings")
    parser.add_argument("--with-imports", action="store_true", help="include the raw trees for resolved modules")
    parser.add_argument("-I", "--include-dir", type=Path, action="append", default=[], metavar="DIR",
                        help="add a Y include directory (may be repeated)")
    parser.add_argument("--strict-includes", action="store_true", help="treat missing includes as source errors")
    parser.add_argument("-o", "--output", type=Path, metavar="HTML", help="HTML output (default: output/<source>.parse.html)")
    args = parser.parse_args(argv)
    from .cli import check_output
    from .native import NativeError
    from .parse_tree_html import render
    from .project import find_project, load_project, manifest_path

    try:
        manifest = manifest_path(args.project) if args.project is not None else find_project(args.source or Path.cwd())
        if args.build_profile and manifest is None:
            raise ValueError("--build-profile requires a yproject.toml")
        project = load_project(manifest, profile=args.build_profile) if manifest is not None else None
        source = args.source or (project.source if project else None)
        if source is None:
            parser.error("choose a Y source file or set project.source in yproject.toml")
        source = source.resolve()
        output = (args.output or Path("output") / f"{source.stem}.parse.html").resolve()
        if output.suffix.lower() not in (".html", ".htm"):
            raise ValueError("the parse tree output must have an .html or .htm extension")
        check_output(source, output)
        include_dirs = tuple(dict.fromkeys([*(path.resolve() for path in args.include_dir),
                                            *(project.include_dirs if project else ())]))
        strict = args.strict_includes or (project.strict_includes if project else False)
        report, inputs = _read_parse(source, project, include_dirs, strict, args.with_imports)
        if manifest is not None:
            inputs.add(manifest)
        for input_path in inputs:
            check_output(input_path, output)
        _write_report(output, render(source.name, report))
        print(output)
        if report["diagnostic"] is not None:
            print(report["diagnostic"], file=sys.stderr)
            return 1
        return 0
    except (OSError, NativeError, ValueError, RecursionError) as error:
        print(f"yc parse-tree: {error}", file=sys.stderr)
        return 1
