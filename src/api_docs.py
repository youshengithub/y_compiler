"""Build a self-contained, searchable reference for exported Y APIs."""

import argparse
from html import escape
from pathlib import Path
import sys

from .cli import LIBRARY_DIRECTORIES, ROOT, FRONTEND_GRAMMAR
from .editor_symbols import syntax_symbols
from .frontend.modules import ModuleGraph, _declaration, _exports, _rename_export, _shift, module_reader
from .frontend.parser import Compiler
from .frontend.preprocessor import SourceError, read_utf8_source
from .project import find_project, load_project


def _documentation(point, files):
    if point is None:
        return ()
    path, line, _ = point
    if path not in files:
        files[path] = read_utf8_source(path).splitlines()
    prior = line - 2
    comments = []
    while prior >= 0:
        text = files[path][prior].strip()
        if not text.startswith("///"):
            break
        comments.append(text[3:].removeprefix(" "))
        prior -= 1
    return tuple(reversed(comments))


def _comment_html(lines):
    def render(block, code):
        if not block:
            return ""
        text = escape("\n".join(block))
        return f"<pre><code>{text}</code></pre>" if code else f"<p>{text}</p>"

    output, block = [], []
    code = False
    for line in lines:
        if line.startswith("```"):
            output.append(render(block, code))
            block.clear()
            code = not code
        elif not code and not line:
            output.append(render(block, False))
            block.clear()
        else:
            block.append(line)
    output.append(render(block, code))
    return "".join(output)


def _exports_by_module(project, paths):
    compiler = Compiler(trace=None)
    compiler.construct_componets(str(ROOT / FRONTEND_GRAMMAR))
    reader = module_reader(LIBRARY_DIRECTORIES, project.include_dirs if project is not None else (),
                           strict_includes=True)
    names = {path: name for name, path in project.modules.items()} if project is not None else {}
    for path in paths:
        normalized, processor = reader(path, None)
        valid, statements = compiler.ana2(normalized, module_syntax=True)
        if not valid:
            origin = processor.source_location(normalized, compiler.syntax_position or 0)
            raise SourceError(*(origin or (path, 1, 1)), "could not parse the module for documentation")
        if path in names:
            graph = ModuleGraph(project, LIBRARY_DIRECTORIES[0], compiler, reader)
            sources = graph.prepare(path, normalized, processor, statements, editor=True)
            entry = sources.sources[-1]
            positions = {id(source): offset
                         for source, offset in zip(sources.sources, sources.offsets, strict=True)}
            exported = [_shift(node, positions[id(entry)]) for node in entry.public_declarations()]
            for public, (origin, original) in entry.reexports.items():
                exported.extend(_shift(_rename_export(node, original, public), positions[id(origin)])
                                for node in origin.exports[original])
            symbols = syntax_symbols(compiler, sources, sources.text, True, exported)
        else:
            exported = [node for nodes in _exports(statements).values() for node in nodes]
            if not exported:
                exported = [_declaration(node) for node in statements]
            symbols = syntax_symbols(compiler, processor, normalized, True, exported)
        yield names.get(path, path.stem), [symbol for symbol in symbols
                                           if not symbol.private and not symbol.receiver_type_only]


def _render(title, modules):
    parts = []
    source_files = {}
    for name, symbols in modules:
        parts.append(f"<section><h2>{escape(name)}</h2>")
        for symbol in symbols:
            full = f"{symbol.owner}.{symbol.name}" if symbol.owner else symbol.name
            signature = symbol.detail.strip()
            if symbol.kind in (2, 3):
                arguments = ", ".join(symbol.parameters)
                signature = f"{symbol.value_type} {full}({arguments})"
                if symbol.detail.strip().endswith("const"):
                    signature += " const"
            point = symbol.extent[0] if symbol.extent is not None else symbol.position
            comments = _comment_html(_documentation(point, source_files))
            parts.append(f"<article><h3>{escape(full)}</h3><pre><code>{escape(signature)}</code></pre>"
                         f"{comments}</article>")
        parts.append("</section>")
    return ('<!doctype html>\n<html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)} · Y API</title>'
            '<style>body{max-width:60rem;margin:2rem auto;padding:0 1.25rem;font:1rem system-ui;color:#202631}'
            'input{font:inherit;padding:.5rem;max-width:100%;box-sizing:border-box;width:28rem}'
            'article{border-top:1px solid #d6dbe3;padding-bottom:.75rem}'
            'pre{overflow:auto;background:#f1f4f8;padding:.65rem}h3{margin-bottom:.5rem}</style>'
            f'<main><h1>{escape(title)} API</h1><label for="query">Search</label> '
            '<input id="query" type="search"><p id="status" role="status"></p>'
            + "".join(parts) + '</main><script>'
            'const query=document.querySelector("#query"), status=document.querySelector("#status");'
            'query.addEventListener("input",()=>{const words=query.value.toLowerCase().trim().split(/\\s+/);'
            'let count=0;for(const section of document.querySelectorAll("section")){let visible=false;'
            'for(const entry of section.querySelectorAll("article")){'
            'const text=(section.querySelector("h2").textContent+" "+entry.textContent).toLowerCase();'
            'entry.hidden=!words.every(word=>text.includes(word));if(!entry.hidden){visible=true;count++;}}'
            'section.hidden=!visible;}status.textContent=query.value?count+" matching declarations":"";});'
            '</script></html>\n')


def main(argv):
    parser = argparse.ArgumentParser(prog="yc doc", description=__doc__)
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("-o", "--output", type=Path, default=Path("output/api/index.html"))
    args = parser.parse_args(argv)
    try:
        manifest = args.project
        if manifest is None:
            manifest = find_project(args.sources[0] if args.sources else Path.cwd())
        elif manifest.is_dir():
            manifest /= "yproject.toml"
        project = load_project(manifest) if manifest is not None else None
        paths = tuple(dict.fromkeys(path.resolve() for path in args.sources))
        if not paths and project is not None:
            paths = tuple(dict.fromkeys(project.modules.values())) or (project.source,)
        if not paths:
            raise ValueError("provide Y source files or a project")
        title = manifest.parent.name if manifest is not None else paths[0].stem if len(paths) == 1 else "Y"
        output = _render(title, _exports_by_module(project, paths))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8", newline="\n")
        print(args.output.resolve())
        return 0
    except (OSError, ValueError) as error:
        print(f"yc doc: {error}", file=sys.stderr)
        return 1
