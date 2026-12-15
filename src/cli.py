#!/usr/bin/env python3
"""Compile Y source or execute an existing Y IR program."""

import argparse
from contextlib import nullcontext, suppress
from functools import lru_cache, partial
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from .command import main
from .artifacts import replace_output, work_directory
from .frontend.modules import ModuleGraph, ModuleSources, has_module_context, may_use_modules, module_reader
from .frontend.parser import Compiler, SemanticError, check_cancelled
from .frontend.postprocessor import Postprocesser, UnresolvedFunction
from .frontend.preprocessor import Preprocesser, SourceError, read_utf8_source
from .ir import (
    IRError, _debug_function_name, annotate_debug_symbols, format_native_constants, format_native_cpp_features,
    format_native_headers,
    parse_ir, read_debug_blocks,
    read_debug_locations, read_debug_source_files, read_debug_symbols, read_debug_variables,
    read_native_constants, read_native_headers,
)
from .native import (
    CPP_STANDARDS, TARGETS, WINDOWS, NativeError, build, cache_entry_lock,
    default_native_cache, emit_c, emit_cpp_adapter,
    host_target, include_headers, native_constant_checks, read_cached_object, save_cached_object, split_native_triple,
)
from .project import entry_name, find_project, load_project, manifest_path
from .vm.runner import ExecutionError, Runner


ROOT = Path(__file__).resolve().parents[1]
LIBRARY_DIRECTORIES = (ROOT / "lib", ROOT)
FRONTEND_GRAMMAR = Path("src/frontend/grammar.txt")
_MAIN_NAMES = re.compile(r"(?<![\w:.])main\(")


@lru_cache(maxsize=1)
def _frontend_fingerprint():
    digest = sha256(b"y-frontend-ir-v5\0")
    paths = (
        Path("src/cli.py"), Path("src/ir.py"), Path("src/foreign.py"),
        Path("src/foreign_types.py"), Path("src/text_format.py"), FRONTEND_GRAMMAR,
        Path("src/frontend/parser.py"), Path("src/frontend/modules.py"), Path("src/frontend/codegen.py"),
        Path("src/frontend/postprocessor.py"), Path("src/frontend/preprocessor.py"),
        Path("src/frontend/tokens.py"), Path("src/frontend/float_literals.py"), Path("src/frontend/inference.py"),
        Path("src/frontend/generics.py"), Path("src/frontend/overloads.py"), Path("src/frontend/call_layout.py"),
        Path("src/frontend/integer_literals.py"), Path("src/frontend/text_literals.py"), Path("src/frontend/conditions.py"),
    )
    for path in paths:
        digest.update(path.as_posix().encode("utf-8") + b"\0")
        digest.update(sha256((ROOT / path).read_bytes()).digest())
    return digest.digest()


def _frontend_cache_path(cache_dir, text):
    try:
        identity = _frontend_fingerprint()
    except OSError:
        return None
    fingerprint = sha256(identity + text.encode("utf-8")).hexdigest()
    return Path(cache_dir) / "ir" / (fingerprint + ".bin")


def _read_frontend_cache(path, parsed, source_length, symbols):
    entry = read_cached_object(path)
    if entry is None:
        return None
    try:
        metadata, separator, ir = entry.decode("utf-8").partition("\n")
        if not separator:
            return None
        offsets_raw, symbols_raw = json.loads(metadata)
        if not isinstance(offsets_raw, list) or not isinstance(symbols_raw, list):
            return None
        offsets = dict(offsets_raw)
        cached_symbols = {name: (first, last) for name, first, last in symbols_raw}
        instructions = parse_ir(ir)
        if len(offsets) != len(offsets_raw) or any(
                type(pc) is not int or not 0 <= pc < len(instructions)
                or type(offset) is not int or not 0 <= offset < source_length
                for pc, offset in offsets.items()):
            return None
        if len(cached_symbols) != len(symbols_raw) or any(
                not isinstance(name, str) or not _debug_function_name(name)
                or type(first) is not int or type(last) is not int or not 0 <= first < last <= len(instructions)
                for name, (first, last) in cached_symbols.items()):
            return None
    except (ValueError, TypeError, RecursionError):
        return None
    if parsed is not None:
        parsed[:] = instructions
    if symbols is not None:
        symbols.update(cached_symbols)
    return ir, offsets


def compile_source(source, verbose=False, *, symbols=None, variables=None, parsed=None,
                   strict_includes=False, locations=None, blocks=None, cache_dir=None,
                   include_dirs=(), warning_handler=None, source_text=None, overlays=None, included_files=None,
                   declaration_types=None, syntax_handler=None, cancelled=None, project=None, debug_type_names=None,
                   selected_overloads=None, debug_byte_types=None, entry_override=None, trim_native=False,
                   compact_ir=False, track_parse_matches=False):
    if variables is not None and symbols is None:
        symbols = {}

    def entry_source(offset):
        location = preprocessor.source_location(text, offset)
        return location is not None and Path(location[0]).resolve() == source_path

    def new_compiler(track_statements):
        compiler = Compiler(trace=sys.stderr if verbose else None, track_statements=track_statements,
                            track_blocks=blocks is not None, track_declarations=declaration_types is not None,
                            track_overloads=selected_overloads is not None, track_parse_matches=track_parse_matches,
                            cancelled=cancelled, entry=entry, entry_source=entry_source if implicit_entry else None,
                            track_unsafe=trim_native or compact_ir)
        compiler.construct_componets(str(ROOT / FRONTEND_GRAMMAR))
        return compiler

    preprocessor = Preprocesser(strict_includes=strict_includes, include_dirs=include_dirs,
                                warning_handler=warning_handler, overlays=overlays)
    preprocessor.set_lib_dirs(LIBRARY_DIRECTORIES)
    try:
        check_cancelled(cancelled)
        original = read_utf8_source(source) if source_text is None else source_text
        text = preprocessor.process(original, source_path=source, track_locations=True)
        check_cancelled(cancelled)
        header_metadata = (format_native_headers(preprocessor.native_headers)
                           + format_native_constants(preprocessor.native_constants))
        use_modules = False
        if may_use_modules(text):
            if project is None and (manifest := find_project(source)) is not None:
                project = load_project(manifest)
            use_modules = has_module_context(project, text)
        source_path = Path(source).resolve()
        entry = entry_override or (project.entry if project is not None and project.source == source_path else None)
        implicit_entry = entry is None and (project is None or source_path not in project.modules.values())

        cacheable = cache_dir and not verbose and all(
            info is None for info in (variables, blocks, declaration_types, syntax_handler, debug_type_names,
                                      selected_overloads, debug_byte_types)
        )
        compiler = None
        cache_metadata = f"entry {entry}\n" if entry is not None else ""
        if implicit_entry and cacheable:
            # Whitespace and relocation are immaterial. The same expanded main
            # can be the entry file's function or an included helper.
            main_origins = "".join("1" if entry_source(match.start()) else "0"
                                   for match in _MAIN_NAMES.finditer(text))
            cache_metadata = f"implicit entry {main_origins}\n"
        if compact_ir:
            cache_metadata += "compact source IR\n"
        elif trim_native:
            cache_metadata += "trim native source\n" if symbols is None else "keep native symbols\n"
        if use_modules:
            compiler = new_compiler(locations is not None or bool(cacheable))
            success, statements = compiler.ana2(text, module_syntax=True)
            syntax_position, syntax_diagnostic = compiler.syntax_position, compiler.syntax_diagnostic
            reader = module_reader(LIBRARY_DIRECTORIES, include_dirs, strict_includes=strict_includes,
                                   warning_handler=warning_handler, overlays=overlays)
            graph = ModuleGraph(project, LIBRARY_DIRECTORIES[0], compiler, reader)
            try:
                sources = graph.prepare(Path(source).resolve(), text, preprocessor, statements,
                                        editor=syntax_handler is not None)
            except SourceError:
                if syntax_handler is not None:
                    syntax_handler(compiler, preprocessor, text, success, statements)
                raise
            if syntax_handler is not None:
                syntax_handler(compiler, sources, sources.text, success, sources.editor_statements)
            if success:
                preprocessor = sources
                text = sources.text
                header_metadata = (format_native_headers(sources.native_headers)
                                   + format_native_constants(sources.native_constants))
                cache_metadata += json.dumps(sources.import_routes(), separators=(",", ":")) + "\n"
            else:
                cacheable = False
                compiler.syntax_position, compiler.syntax_diagnostic = syntax_position, syntax_diagnostic

        def locate(offsets):
            if locations is not None:
                positions = preprocessor.statement_locations(text, offsets.values())
                locations.update((pc, positions[offset]) for pc, offset in offsets.items() if offset in positions)

        cache_path = None
        if cacheable:
            cache_path = _frontend_cache_path(cache_dir, cache_metadata + header_metadata + text)
            if cache_path is not None:
                cached = _read_frontend_cache(cache_path, parsed, len(text), symbols)
                if cached is not None:
                    ir, offsets = cached
                    locate(offsets)
                    return ir
        lock = cache_entry_lock(cache_path) if cache_path is not None else nullcontext()
        with lock:
            if cache_path is not None:
                cached = _read_frontend_cache(cache_path, parsed, len(text), symbols)
                if cached is not None:
                    ir, offsets = cached
                    locate(offsets)
                    return ir
            track_statements = locations is not None or cache_path is not None
            if use_modules:
                if success:
                    statements = graph.compiler_statements(sources)
                    success, ir = compiler.compile_statements(
                        text, statements, module_scopes=sources.scopes, module_exports=sources.exports,
                        standard_calls=sources.standard_calls, extension_routes=sources.extension_routes,
                        packed_byte_type=graph.standard_type(sources, "std.bytes", "Span"),
                        integer_range_type=graph.standard_type(sources, "std.iter", "range"),
                        list_type=graph.standard_type(sources, "std.collections", "List"),
                        dict_type=graph.standard_type(sources, "std.collections", "Dict"),
                        record_list_type=graph.standard_type(sources, "std.collections", "RecordList"),
                        list_dict_type=graph.standard_type(sources, "std.collections", "ListDict"),
                        text_list_type=graph.standard_type(sources, "std.collections", "TextList"),
                        text_dict_type=graph.standard_type(sources, "std.collections", "TextDict"),
                        text_groups_type=graph.standard_type(sources, "std.collections", "TextGroups"),
                        set_types=tuple(kind for name in ("IntSet", "TextSet")
                                        if (kind := graph.standard_type(sources, "std.sets", name)) is not None),
                        owned_text_type=graph.standard_type(sources, "std.text", "OwnedText"),
                        path_type=graph.standard_type(sources, "std.fs", "Path"),
                        standard_println=graph.standard_type(sources, "std.io", "println"))
            else:
                compiler = new_compiler(track_statements)
                if syntax_handler is None:
                    success, ir = compiler.Complie_file(text)
                else:
                    on_syntax = partial(syntax_handler, compiler, preprocessor, text)
                    success, ir = compiler.Complie_file(text, on_syntax=on_syntax)
            if success:
                check_cancelled(cancelled)
                offsets = {} if track_statements else None
                ranges = {} if blocks is not None else None
                cache_symbols = cache_path is not None and (compact_ir or not trim_native)
                compiled_symbols = {} if symbols is not None or cache_symbols else None
                ir = Postprocesser().process(ir, symbols=compiled_symbols, parsed=parsed, source_offsets=offsets,
                                             block_ranges=ranges, trim_native=trim_native, compact_ir=compact_ir)
                if symbols is not None:
                    symbols.update(compiled_symbols)
                ir = header_metadata + format_native_cpp_features(compiler.native_cpp_features()) + ir
                if blocks is not None:
                    blocks.extend(compiler.debug_blocks(ranges))
                locate(offsets)
                if variables is not None:
                    for scope, names in compiler.debug_variables().items():
                        if not scope or scope in symbols:
                            variables[scope] = names
                if debug_type_names is not None and isinstance(preprocessor, ModuleSources):
                    debug_type_names.update(preprocessor.entry_names)
                if debug_byte_types is not None and use_modules:
                    for kind in ("Buffer", "Span"):
                        if name := graph.standard_type(sources, "std.bytes", kind):
                            debug_byte_types[name] = kind.lower()
                if declaration_types is not None:
                    for (offset, name), kinds in compiler.inferred_declarations.items():
                        if (point := preprocessor.source_location(text, offset)) is not None:
                            if isinstance(preprocessor, ModuleSources):
                                kinds = {preprocessor.display_names(kind, offset, entry_scope=True) for kind in kinds}
                            declaration_types.setdefault((*point, name), set()).update(kinds)
                if selected_overloads is not None:
                    for offset, declarations in compiler.selected_overloads.items():
                        if (point := preprocessor.source_location(text, offset)) is not None:
                            destinations = {preprocessor.source_location(text, declaration)
                                            for declaration in declarations if declaration is not None}
                            selected_overloads[point] = destinations - {None}
                warnings_reported = False
                for offset, detail in sorted(compiler.discard_warnings.items()):
                    if (point := preprocessor.source_location(text, offset)) is not None:
                        if Path(point[0]).resolve().is_relative_to(LIBRARY_DIRECTORIES[0]):
                            continue
                        warnings_reported = True
                        if warning_handler is None:
                            print(f"{point[0]}:{point[1]}:{point[2]}: warning: {detail}", file=sys.stderr)
                        else:
                            warning_handler(*point, detail)
                if cache_path is not None and ir and not warnings_reported:
                    spans = [(name, *bounds) for name, bounds in (compiled_symbols or {}).items()]
                    metadata = json.dumps((list(offsets.items()), spans), separators=(",", ":"))
                    save_cached_object(cache_path, (metadata + "\n" + ir).encode("utf-8"))
                return ir
    except SourceError:
        raise
    except (SemanticError, UnresolvedFunction) as error:
        offset = error.offset if isinstance(error, SemanticError) else compiler.call_offset(error.name)
        if offset is not None:
            position = preprocessor.source_location(text, offset)
            if position is not None:
                message = str(error)
                if isinstance(preprocessor, ModuleSources):
                    message = preprocessor.display_names(message, offset)
                raise SourceError(*position, message) from error
        raise NativeError(f"{source}: compilation failed ({error})") from error
    except (AssertionError, ValueError, RecursionError) as error:
        detail = str(error) or type(error).__name__
        raise NativeError(f"{source}: compilation failed ({detail})") from error
    finally:
        if included_files is not None:
            included_files.update(preprocessor.included_files)
    if not success:
        details = "\n" + ("\n" + compiler.syntax_diagnostic)[-1500:] if not verbose else ""
        located = preprocessor.source_location(text, compiler.syntax_position)
        if located is not None:
            raise SourceError(*located, f"invalid syntax{details}")
        position = preprocessor.plain_source_location(original, text, compiler.syntax_position)
        if position is not None:
            raise SourceError(source, *position, f"invalid syntax{details}")
        raise NativeError(f"{source}: compilation failed{details}")


def check_output(source, output):
    if source.resolve() == output.resolve() or (source.exists() and output.exists() and source.samefile(output)):
        raise NativeError("the output path would overwrite the input")


def save_ir(output, ir, *, newline=None):
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with work_directory(".y-ir-", parent=output.parent) as staging:
        pending = staging / "ir.txt"
        pending.write_text(ir, encoding="utf-8", newline=newline)
        try:
            shutil.copymode(output, pending)
        except FileNotFoundError:
            pass
        replace_output(pending, output)


def _write_source_profile(output, runner):
    save_ir(output, json.dumps(runner.get_source_perf_stats(), indent=2) + "\n", newline="\n")


def _write_machine_diagnostic(severity, path, line, column, detail):
    message, *details = detail.splitlines() or ["Compilation failed"]
    value = {"severity": severity, "path": str(path), "line": line,
             "column": column, "message": message}
    if any(details):
        value["details"] = [item for item in details if item]
    print(json.dumps(value), file=sys.stderr)


def _machine_warning(path, line, column, detail):
    _write_machine_diagnostic("warning", path, line, column, detail)


def _machine_diagnostic(error, source, from_ir):
    path, line, column, detail = source, None, None, str(error)
    diagnostic = error
    while diagnostic is not None:
        if isinstance(diagnostic, SourceError):
            path = diagnostic.path or source
            line, column, detail = diagnostic.line, diagnostic.column, diagnostic.detail
            break
        if from_ir and isinstance(diagnostic, IRError):
            line, column, detail = diagnostic.line, diagnostic.column, diagnostic.detail
            break
        diagnostic = diagnostic.__cause__
    _write_machine_diagnostic("error", path, line, column, detail)


def _apply_project(args, project, *, use_project_output=True):
    args.input = args.input or project.source
    if args.input is None:
        raise ValueError("set project.source or pass an input file")
    configured_target = project.target or "vm"
    if not args.check:
        args.target = args.target or project.target
    if use_project_output and not (args.check or args.check_native) and (args.target or "vm") == configured_target:
        args.output = args.output or project.output
    if not args.from_ir:
        args.include_dir.extend(project.include_dirs)
        args.strict_includes = args.strict_includes or project.strict_includes
    if args.target in {None, "vm", "ir", "c"}:
        return
    platform = args.target
    if project.native_targets and platform in {"native", "cpp-adapter"}:
        platform = host_target()
    _, options = project.native_selection(platform, args.cc, args.linux_libc)
    for key, value in options.items():
        if args.target == "cpp-adapter" and key not in {"native_c_header", "native_cpp_header"}:
            continue
        supplied = getattr(args, key)
        if isinstance(value, list):
            combined = supplied + value if key == "native_include_dir" else value + supplied
            setattr(args, key, combined)
        elif type(value) is bool:
            setattr(args, key, supplied or value)
        elif supplied is None:
            setattr(args, key, value)


def bind_header(argv):
    from .header_bindings import generate_bindings
    from .pkg_config import package_flags

    parser = argparse.ArgumentParser(prog="yc bind-header", description="Generate Y declarations from a native header")
    parser.add_argument("header", nargs="?", help="path or a system header such as <math.h>")
    parser.add_argument("--include-as", metavar="HEADER", help="emit this angle-bracket include in the binding")
    parser.add_argument("--language", choices=("c", "cpp"), help="header language (inferred from the extension)")
    parser.add_argument("--project", type=Path, help="read native settings from yproject.toml or a project directory")
    parser.add_argument("--binding", metavar="NAME", help="apply a named binding recipe from yproject.toml")
    parser.add_argument("--build-profile", metavar="NAME")
    parser.add_argument("--compile-db", type=Path, help="read headers and macros from a C/C++ compile_commands.json")
    parser.add_argument("--compile-unit", type=Path, metavar="SOURCE", help="select a source in the compilation database")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--symbol", action="append",
                           help="native function, explicit C++ template instance or public member (may be repeated)")
    selection.add_argument("--all", action="store_true", help="bind free functions declared in the local header")
    parser.add_argument("--overload", action="append", default=[], metavar="SYMBOL=SIGNATURE",
                        help="select an exact C++ overload, such as name=double(double)")
    parser.add_argument("--export", dest="exports", action="append", default=[], metavar="SYMBOL=NAME",
                        help="generate a public Y module function for this native symbol")
    parser.add_argument("--enum", action="append", default=[], metavar="NAME",
                        help="generate constants from a C or C++ enum (may be repeated)")
    parser.add_argument("--constant", action="append", default=[], metavar="NAME",
                        help="import an integer or UTF-8 text constant from C or C++ (may be repeated)")
    parser.add_argument("--c-string", action="append", default=[], metavar="SYMBOL:POSITION",
                        help="bind a zero-terminated C string argument (1-based) or result (return)")
    parser.add_argument("--text-output", action="append", default=[], metavar="SYMBOL",
                        help="copy the function's text result into a Y array passed as the last argument")
    parser.add_argument("--owned-text-result", action="append", default=[], metavar="SYMBOL",
                        help="return a UTF-8 text owner for the selected native function")
    parser.add_argument("--status-result", action="append", default=[], metavar="SYMBOL[=SUCCESS_CODE]",
                        help="map a public integer status and optional output pointer to a Y Result")
    parser.add_argument("--argument-value", action="append", default=[], metavar="SYMBOL:POSITION=VALUE",
                        help="supply a numeric or boolean argument in a public binding")
    parser.add_argument("--discard-output", action="append", default=[], metavar="SYMBOL:POSITION",
                        help="discard an auxiliary pointer output in a public binding")
    parser.add_argument("--pointer-arg", action="append", default=[], metavar="SYMBOL:POSITION=MODE",
                        help="adapt a pointer to Y storage (in, out or inout)")
    parser.add_argument("--buffer-arg", action="append", default=[], metavar="SYMBOL:POSITION=MODE",
                        help="pass a Y array to a pointer and the following integer length (in, out or inout)")
    parser.add_argument("--packed-arg", action="append", default=[], metavar="SYMBOL:POSITION",
                        help="borrow a Y byte span for a uint8_t pointer and length or a C++ std::span")
    parser.add_argument("--variadic", action="append", default=[], metavar="SYMBOL=TYPES",
                        help="declare the comma-separated Y types for a variadic function's extra arguments")
    parser.add_argument("--namespace", help="limit C++ bulk import to this namespace")
    parser.add_argument("--skip-unsupported", action="store_true", help="report unsupported functions and bind the others")
    parser.add_argument("--prefix", help="prefix for generated Y names (default: ffi)")
    parser.add_argument("--libclang", type=Path, help="path to the LLVM libclang library")
    parser.add_argument("--resource-dir", type=Path, help="Clang resource directory containing builtin headers")
    parser.add_argument("--target", help="Clang target triple, for example aarch64-linux-gnu")
    parser.add_argument("--sysroot", type=Path, help="root of the target compiler's system headers")
    parser.add_argument("-I", "--include-dir", type=Path, action="append", default=[], help="native header search path")
    parser.add_argument("-D", "--define", action="append", default=[], help="native macro definition (NAME or NAME=VALUE)")
    parser.add_argument("--package", action="append", default=[], metavar="REQUIREMENT",
                        help="read include flags for a pkg-config package, optionally with a version constraint")
    parser.add_argument("--pkg-config", help="pkg-config executable (also PKG_CONFIG)")
    parser.add_argument("--cpp-standard", choices=CPP_STANDARDS)
    parser.add_argument("-o", "--output", type=Path, help="write a Y source file (default: stdout)")
    args = parser.parse_args(argv)
    if args.binding is None and args.header is None:
        parser.error("choose a header or set --binding NAME")
    if args.compile_unit is not None and args.compile_db is None:
        parser.error("--compile-unit requires --compile-db")
    try:
        options = {}
        resources = {}
        project = None
        if args.project is not None or args.build_profile is not None or args.binding is not None:
            manifest = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
            if manifest is None:
                setting = "--binding" if args.binding is not None else "--build-profile"
                raise ValueError(f"{setting} requires a yproject.toml")
            project = load_project(manifest, profile=args.build_profile)
            options = project.native_options
            if args.binding is not None:
                if args.binding not in project.bindings:
                    available = ", ".join(sorted(project.bindings)) or "none"
                    raise ValueError(f"unknown binding recipe {args.binding!r}; available: {available}")
                recipe = project.bindings[args.binding]
                resources = recipe.get("resources", {})
                explicit_selection = args.symbol or args.all
                for name, value in recipe.items():
                    if name == "resources":
                        continue
                    if explicit_selection and name in {"symbol", "all"}:
                        continue
                    if getattr(args, name) == parser.get_default(name):
                        setattr(args, name, value)
            if args.output is not None:
                check_output(manifest, args.output)
        if not (args.symbol or args.all or args.enum or args.constant or args.overload or args.exports):
            parser.error("select declarations with --symbol, --all, --enum, --constant, --overload or --export")
        extension = Path(args.header.rstrip(">")).suffix.lower()
        language = args.language or ("c" if extension == ".h" else "cpp")
        if args.output is not None and not args.header.startswith("<"):
            check_output(Path(args.header), args.output)
        settings = None
        if args.compile_db is not None:
            from .compile_database import compilation_settings

            if args.output is not None:
                database = args.compile_db / "compile_commands.json" if args.compile_db.is_dir() else args.compile_db
                check_output(database, args.output)
            settings = compilation_settings(args.compile_db, args.compile_unit, library=args.libclang)
            if args.output is not None:
                check_output(settings.source, args.output)
            language = args.language or settings.language
        target = args.target or (settings.target if settings else None)
        if project is not None and project.native_targets:
            platform = project.target if project.target in TARGETS else None
            if target:
                platform, selection = split_native_triple(target)
                options = (project.native_abi_options(platform, selection) if selection
                           else project.native_options_for(platform))
            else:
                _, options = project.native_selection(platform or host_target())
        packages = (*options.get("native_package", ()), *args.package)
        sysroot = args.sysroot or (settings.sysroot if settings else None)
        cpp_standard = args.cpp_standard or options.get("cpp_standard")
        native_standard = (settings.standard if settings and settings.language == language
                           and (language == "c" or cpp_standard is None) else None)
        cross = sysroot is not None
        if packages and target and not cross:
            try:
                arch, system = host_target().split("-", 1)
                requested_arch, *target_parts = target.split("-")
                cross = requested_arch != arch or system not in target_parts
            except NativeError:
                cross = True
        flags, _ = package_flags(packages, executable=args.pkg_config or options.get("pkg_config"), link=False,
                                 cross=cross, static=options.get("pkg_config_static", False))
        source = generate_bindings(args.header, language, args.symbol or (), library=args.libclang, output=args.output,
                                   include_dirs=(*args.include_dir, *options.get("native_include_dir", ())),
                                   cpp_standard=cpp_standard or "17",
                                   prefix=args.prefix if args.prefix is not None else "ffi",
                                   definitions=(*options.get("native_define", ()), *args.define),
                                   resource_dir=args.resource_dir, bulk=args.all,
                                   namespace=args.namespace, skip_unsupported=args.skip_unsupported,
                                   warning=lambda message: print(f"yc bind-header: {message}", file=sys.stderr),
                                   package_cflags=flags, target=target, sysroot=sysroot, enum_names=args.enum,
                                   constant_names=args.constant,
                                   c_strings=args.c_string, pointer_args=args.pointer_arg, buffer_args=args.buffer_arg,
                                   packed_args=args.packed_arg,
                                   variadics=args.variadic,
                                   overloads=args.overload, text_outputs=args.text_output,
                                   owned_text_results=args.owned_text_result,
                                   exports=args.exports, status_results=args.status_result, resources=resources,
                                   argument_values=args.argument_value, discard_outputs=args.discard_output,
                                   compile_flags=settings.flags if settings else (), native_standard=native_standard,
                                   include_as=args.include_as)
        if args.output is None:
            sys.stdout.write(source)
        else:
            save_ir(args.output, source)
    except (OSError, ValueError, NativeError) as error:
        print(f"yc bind-header: {error}", file=sys.stderr)
        return 1
    return 0


def _execute(args, parser, argv, forwarded, *, command, default_output, announce_native):
    run_mode = command == "run"
    build_mode = command == "build"
    check_mode = command == "check"
    if check_mode:
        args.check = not args.check_native
    if build_mode:
        if args.input is None:
            from .application_bundle import main as build_application

            return build_application(argv)
        args.target = args.target or "native"
    if args.entry is not None:
        if args.from_ir:
            parser.error("--entry requires Y source")
        try:
            args.entry = entry_name(args.entry, "--entry")
        except ValueError as error:
            parser.error(str(error))
    if run_mode:
        if args.check or args.check_native:
            parser.error("yc run requires an executable target")
        args.arg.extend(forwarded)
    if args.staged:
        if args.output is not None or args.from_ir:
            parser.error("--staged builds the project's source into a temporary application directory")
        args.run_native = True
    if args.project is None and (run_mode or (check_mode or args.input is None) and not args.from_ir
                                 or args.build_profile is not None or args.locked):
        args.project = find_project(args.input or Path.cwd())
    if args.check_native or args.run_native:
        args.target = "native"
    native_output_directory = Path("output")
    project = None
    project_file = None
    if (args.build_profile is not None or args.locked) and args.project is None:
        parser.error("--build-profile and --locked require a yproject.toml")
    if args.project is not None:
        project_file = args.project
        try:
            project_file = manifest_path(args.project)
            project = load_project(project_file, profile=args.build_profile)
            if args.locked:
                from .library_manager import verify_lock

                verify_lock(project_file, project)
            _apply_project(args, project, use_project_output=not build_mode or args.input.resolve() == project.source)
            if args.staged:
                args.output = None
        except (NativeError, OSError, UnicodeError, ValueError) as error:
            if args.diagnostic_format == "json":
                _write_machine_diagnostic("error", project_file, None, None, str(error))
            else:
                print(f"{project_file}: error: {error}", file=sys.stderr)
            return 1
        default_output = native_output_directory = project_file.parent / "output"
    if args.staged and (project is None or args.input.resolve() != project.source):
        parser.error("--staged requires the source declared in yproject.toml")
    if check_mode and args.input is None and not args.from_ir:
        parser.error("choose a source file or set project.source in yproject.toml")
    args.target = args.target or "vm"
    if run_mode:
        if args.input is None:
            parser.error("choose a source file or set project.source in yproject.toml")
        if args.target != "vm":
            try:
                if args.target != "native" and args.target != host_target():
                    parser.error("yc run requires vm or a native target matching this host")
            except NativeError as error:
                parser.error(str(error))
            args.run_native = True
    args.gui_backend = args.gui_backend or "tk"
    if args.windows_gui and args.target not in ("native", WINDOWS):
        parser.error("--windows-gui requires a Windows executable target")
    if args.gui_backend == "win32" and args.target not in ("native", WINDOWS):
        parser.error("--gui-backend win32 requires a Windows executable target")
    export_locations = args.debug_symbols or args.source_locations
    if export_locations and (args.target != "ir" or args.from_ir):
        option = "--debug-symbols" if args.debug_symbols else "--source-locations"
        parser.error(f"{option} requires Y source and --target ir")
    if args.compact_ir and (args.from_ir or args.target not in {"vm", "ir"}):
        parser.error("--compact-ir requires Y source and a VM or IR target")
    if args.from_ir and args.strict_includes:
        parser.error("--strict-includes requires Y source")
    if args.from_ir and args.include_dir:
        parser.error("-I/--include-dir requires Y source")
    if args.from_ir and args.source_dependencies is not None:
        parser.error("--source-dependencies requires Y source")
    if args.from_ir and args.input is None:
        parser.error("--from-ir requires an input file")
    native_compile = args.target not in {"vm", "ir", "c", "cpp-adapter"}
    if args.native_sanitizer:
        if not native_compile:
            parser.error("--sanitize requires a native executable target")
        args.native_debug = True
    if args.cc and not native_compile:
        parser.error("--cc requires a native target")
    if args.linux_libc and not native_compile:
        parser.error("--linux-libc requires a Linux native target")
    if args.cpp_standard and not native_compile:
        parser.error("--cpp-standard requires a native target")
    if (args.native_source or args.native_lib) and not native_compile:
        parser.error("--native-source/--native-lib require a native executable target")
    if args.vm_library and (args.target != "vm" or args.check):
        parser.error("--vm-library requires VM execution")
    if args.native_runtime_library and not native_compile:
        parser.error("--native-runtime-library requires a native executable target")
    if args.native_rpath and not native_compile:
        parser.error("--native-rpath requires a Linux native target")
    if (args.native_c_header or args.native_cpp_header) and args.target in {"vm", "ir", "c"}:
        parser.error("native headers and native include directories require a native executable target")
    if args.native_include_dir and not native_compile:
        parser.error("--native-include-dir requires a native executable target")
    if args.native_define and not native_compile:
        parser.error("--native-define requires a native executable target")
    if (args.native_package or args.pkg_config or args.pkg_config_static) and not native_compile:
        parser.error("pkg-config options require a native executable target")
    if args.cc_timeout is not None:
        if not native_compile:
            parser.error("--cc-timeout requires a native target")
        if not isfinite(args.cc_timeout) or args.cc_timeout <= 0:
            parser.error("--cc-timeout must be positive and finite")
    if args.from_ir and not native_compile and (args.cache_dir is not None or args.no_cache):
        parser.error("cache options require Y source or a native target")
    if args.opt_level is not None and not native_compile:
        parser.error("-O requires a native target")
    if args.native_debug and args.target in {"vm", "ir"}:
        parser.error("--native-debug requires a native or C target")
    if args.native_debug_metadata and (not native_compile or not args.native_debug
                                       or args.from_ir or args.check or args.check_native):
        parser.error("--native-debug-metadata requires a native debug build from Y source")
    if args.diagnostic_format == "json" and (not (args.check or args.check_native) or args.verbose):
        parser.error("--diagnostic-format json requires --check or --check-native without --verbose")
    debugging = args.debug or bool(args.breakpoint) or args.debug_commands is not None
    profiling = args.profile or args.profile_source is not None
    reporting_coverage = args.coverage is not None
    if args.check and (debugging or args.backtrace_on_error or args.arg or profiling
                       or reporting_coverage or args.max_steps is not None):
        parser.error("--check cannot be combined with VM execution or debugging options")
    if (args.check or args.check_native) and args.output is not None:
        mode = "--check-native" if args.check_native else "--check"
        parser.error(f"{mode} cannot be combined with -o/--output")
    if (debugging or args.backtrace_on_error) and args.target != "vm":
        parser.error("debugging requires the VM target")
    if args.arg and args.target != "vm" and not args.run_native:
        parser.error("--arg requires the VM target or --run-native")
    if profiling and (args.target != "vm" or args.verbose or debugging):
        parser.error("--profile and --profile-source require VM execution without tracing or debugger commands")
    if reporting_coverage and (args.target != "vm" or args.verbose or debugging):
        parser.error("--coverage requires VM execution without tracing or debugger commands")
    if args.max_steps is not None:
        if args.target != "vm":
            parser.error("--max-steps requires the VM target")
        if args.max_steps < 0:
            parser.error("--max-steps must be nonnegative")
    source = args.input if args.input is not None else ROOT / "examples" / "automatic_types.y"
    artifact_name = project.artifact_name(source) if project is not None else source.stem
    run_source_in_vm = args.target == "vm" and not args.check and not args.from_ir
    variables = {} if debugging or args.debug_symbols or args.native_debug_metadata else None
    debug_type_names = {} if args.native_debug_metadata else None
    debug_byte_types = {} if args.native_debug_metadata or debugging else None
    symbols = {} if run_source_in_vm or export_locations or variables is not None or args.backtrace_on_error else None
    blocks = [] if variables is not None else None
    native_locations = native_compile or args.target == "cpp-adapter"
    locations = ({} if not args.from_ir and (run_source_in_vm or debugging or export_locations
                                             or args.backtrace_on_error or args.native_debug or native_locations)
                 else None)
    instructions = [] if not args.from_ir and args.target != "ir" else None
    coverage = None
    source_dependencies = args.source_dependencies
    source_inputs = {source}

    def check_source_output(path):
        for input_path in source_inputs:
            check_output(Path(input_path), path)

    native_cache = None
    source_cache = False if args.no_cache else args.cache_dir or os.environ.get("Y_CACHE_DIR") or None
    if native_compile:
        native_cache = source_cache
        if native_cache is None and not args.from_ir and project is not None and project.source == source.resolve():
            native_cache = default_native_cache()
        source_cache = native_cache
    try:
        if args.from_ir:
            ir = read_utf8_source(source)
        else:
            try:
                ir = compile_source(source, args.verbose, symbols=symbols, variables=variables,
                                    parsed=instructions, strict_includes=args.strict_includes,
                                    locations=locations, blocks=blocks, cache_dir=source_cache,
                                    include_dirs=args.include_dir, project=project, debug_type_names=debug_type_names,
                                    debug_byte_types=debug_byte_types, included_files=source_inputs,
                                    entry_override=args.entry,
                                    compact_ir=args.compact_ir,
                                    trim_native=(native_compile or args.target == "c")
                                    and not (args.native_debug or args.check_native),
                                    warning_handler=_machine_warning if args.diagnostic_format == "json" else None)
            finally:
                if source_dependencies is not None:
                    # A failed compile may already have read a test report's destination.
                    paths = {Path(path).resolve() for path in source_inputs}
                    for path in (*paths, *args.vm_library, args.output, args.coverage, args.profile_source,
                                 args.native_debug_metadata, project_file):
                        if path is not None:
                            check_output(path, source_dependencies)
                    save_ir(source_dependencies, json.dumps(sorted(map(str, paths))) + "\n", newline="\n")
        if args.check:
            if instructions is None:
                parse_ir(ir)
            return 0
        if args.from_ir and (native_locations or args.native_debug or args.profile_source is not None
                             or reporting_coverage):
            instructions = parse_ir(ir)
            if args.native_debug or args.run_native or args.profile_source is not None or reporting_coverage:
                locations = read_debug_locations(ir, len(instructions))
            else:
                with suppress(IRError):
                    locations = read_debug_locations(ir, len(instructions))
            if reporting_coverage:
                compiled_sources = read_debug_source_files(ir)
                if not (locations or compiled_sources):
                    raise ValueError("--coverage requires source locations; export IR with --debug-symbols or --source-locations")
                source_inputs.update(compiled_sources)
            elif args.profile_source is not None:
                profile_sources = set()
                with suppress(IRError):
                    profile_sources = read_debug_source_files(ir)
                if not profile_sources:
                    location_paths = {path for path, _ in locations.values()}
                    profile_sources = {path for path in location_paths if Path(path).is_file()}
                source_inputs.update(profile_sources)
            if not locations and not reporting_coverage:
                lines = (number for number, raw in enumerate(ir.splitlines(), 1)
                         if raw.partition("//")[0].strip())
                locations = {pc: (str(source), number) for pc, number in enumerate(lines)}
        if args.target == "c":
            output = args.output or default_output / (artifact_name + ".c")
            check_source_output(output)
            c_headers = include_headers(read_native_headers(ir)["c"], output.resolve())
            checks, startup_checks = native_constant_checks("c", read_native_constants(ir)["c"])
            save_ir(output, emit_c(ir, instructions=instructions,
                              locations=locations if args.native_debug else None, c_headers=c_headers,
                              constant_checks=checks, startup_checks=startup_checks, native_debug=args.native_debug))
            print(f"C: {output}", file=sys.stderr)
            return 0
        if args.target == "cpp-adapter":
            output = args.output or default_output / (artifact_name + ".cpp")
            check_source_output(output)
            headers = read_native_headers(ir)
            c_headers = include_headers((*headers["c"], *args.native_c_header), output.resolve())
            cpp_headers = include_headers((*headers["cpp"], *args.native_cpp_header), output.resolve())
            checks, _ = native_constant_checks("cpp", read_native_constants(ir)["cpp"])
            save_ir(output, emit_cpp_adapter(ir, instructions=instructions, locations=locations,
                                            c_headers=c_headers, cpp_headers=cpp_headers, constant_checks=checks))
            print(f"C++ adapter: {output}", file=sys.stderr)
            return 0
        if args.target == "vm":
            if reporting_coverage:
                from .line_coverage import LineCoverage

                coverage = LineCoverage(locations)
            runner = Runner(verbose=args.verbose, program_args=args.arg, max_steps=args.max_steps,
                            backtrace_on_error=args.backtrace_on_error, profile=args.verbose or debugging or profiling,
                            profile_source=args.profile_source is not None, debug_byte_types=debug_byte_types,
                            coverage=coverage, foreign_libraries=args.vm_library)
        if run_source_in_vm or debugging or args.backtrace_on_error or args.profile_source is not None:
            if instructions is None:
                instructions = parse_ir(ir)
            if args.from_ir:
                symbols = read_debug_symbols(ir, len(instructions))
                if debugging:
                    variables = read_debug_variables(ir, symbols)
                    blocks = read_debug_blocks(ir, len(instructions))
                if locations is None:
                    locations = read_debug_locations(ir, len(instructions))
            runner.set_debug(enabled=debugging, symbols=symbols, variables=variables,
                             locations=locations, blocks=blocks)
        elif args.target == "vm" and args.from_ir and "// y-location " in ir:
            instructions = parse_ir(ir)
            # Source metadata is optional for a regular run from IR.
            with suppress(IRError):
                locations = read_debug_locations(ir, len(instructions))
                symbols = read_debug_symbols(ir, len(instructions))
                runner.set_debug(enabled=False, symbols=symbols, locations=locations)
        if debugging:
            for point in args.breakpoint:
                try:
                    runner.set_debug_breakpoint(point, instruction_count=len(instructions))
                except ValueError as error:
                    parser.error(str(error))
        if args.target in {"vm", "ir"}:
            if export_locations:
                ir = annotate_debug_symbols(ir, symbols, variables or {}, locations, blocks,
                                            source_files={str(Path(path).resolve()) for path in source_inputs})
            output = args.output
            if output is None and (args.target == "ir" or not (args.from_ir or run_mode)):
                output = default_output / "IR.txt"
            if args.profile_source is not None:
                check_source_output(args.profile_source)
                if output is not None:
                    check_output(output, args.profile_source)
                for library in args.vm_library:
                    check_output(library, args.profile_source)
            if reporting_coverage:
                report_inputs = source_inputs.union(path for path, _ in coverage.locations.values())
                report_inputs.update(path for path in (output, args.profile_source) if path is not None)
                report_inputs.update(args.vm_library)
                if project is not None:
                    from .library_manager import LOCK_NAME

                    report_inputs.update((project_file, project_file.parent / LOCK_NAME))
                for path in report_inputs:
                    check_output(Path(path), args.coverage)
            if output is not None:
                if args.from_ir and instructions is None:
                    instructions = parse_ir(ir)
                try:
                    check_source_output(output)
                    for library in args.vm_library:
                        check_output(library, output)
                    save_ir(output, ir)
                except (NativeError, OSError) as error:
                    if args.output is not None or args.target == "ir":
                        raise
                    if args.verbose:
                        print(f"could not save default IR: {error}", file=sys.stderr)
                else:
                    if args.verbose or args.target == "ir":
                        print(f"IR: {output}", file=sys.stderr)
            if args.target == "ir":
                return 0
            if hasattr(sys.stdin, "reconfigure"):
                sys.stdin.reconfigure(encoding="utf-8", errors="surrogateescape", newline="")
            if not debugging:
                status = runner.Run_from_code(ir, instructions=instructions) or 0
                if args.profile_source is not None:
                    _write_source_profile(args.profile_source, runner)
                if reporting_coverage:
                    save_ir(args.coverage, coverage.lcov(), newline="\n")
                if args.profile:
                    print(json.dumps(runner.get_perf_stats()), file=sys.stderr)
                return status
            command_input = (args.debug_commands.open(encoding="utf-8-sig")
                             if args.debug_commands is not None else nullcontext(sys.stdin))
            with command_input as commands:
                runner.debug_commands = commands
                runner.step_mode = not args.breakpoint
                return runner.Run_from_code(ir, instructions=instructions) or 0

        target = host_target() if args.target == "native" else args.target
        suffix = ".exe" if target == WINDOWS else ""
        staging = (work_directory("yc-run-", ignore_cleanup_errors=True)
                   if args.run_native and args.output is None else nullcontext())
        with staging as run_directory:
            output = None
            if not args.check_native:
                directory = Path(run_directory) if run_directory is not None else native_output_directory
                output = args.output or directory / (artifact_name + suffix)
                check_source_output(output)
                if args.native_debug_metadata:
                    check_source_output(args.native_debug_metadata)
                    check_output(output, args.native_debug_metadata)
                    check_output(Path(str(output) + ".pdb"), args.native_debug_metadata)
            level = args.opt_level or ("0" if args.native_debug else "2")
            result = build(ir, target, output, args.cc, opt_level=level, cache_dir=native_cache,
                           instructions=instructions, compiler_timeout=args.cc_timeout,
                           native_debug=args.native_debug,
                           locations=locations if args.native_debug or args.run_native else None,
                           diagnostic_locations=locations, windows_gui=args.windows_gui,
                           native_sources=args.native_source, native_libraries=args.native_lib,
                           native_runtime_libraries=args.native_runtime_library,
                           gui_backend=args.gui_backend, native_c_headers=args.native_c_header,
                           native_cpp_headers=args.native_cpp_header, native_include_dirs=args.native_include_dir,
                           cpp_standard=args.cpp_standard, native_defines=args.native_define,
                           native_packages=args.native_package, pkg_config=args.pkg_config,
                           pkg_config_static=args.pkg_config_static, native_sanitizers=args.native_sanitizer,
                           native_rpaths=args.native_rpath, linux_libc=args.linux_libc,
                           compact_native=not (args.from_ir or args.native_debug_metadata))
            if args.native_debug_metadata:
                from .native_debug_view import editor_metadata

                metadata = editor_metadata(symbols, variables, locations, blocks, instructions,
                                           type_names=debug_type_names, byte_types=debug_byte_types)
                metadata["sourceStep"] = target == WINDOWS
                save_ir(args.native_debug_metadata, json.dumps(metadata, ensure_ascii=True) + "\n")
            if args.run_native:
                directory = None
                if args.staged:
                    from .application_bundle import stage_application_files

                    directory = Path(run_directory)
                    variant, _ = project.native_selection(target, args.cc, args.linux_libc)
                    stage_application_files(directory, project.assets, target, variant, result.name, args.native_package)
                status = subprocess.run([str(result), *args.arg], cwd=directory, check=False).returncode
                return status if status >= 0 else 128 - status
        if result is not None and announce_native:
            print(f"{target}: {result}", file=sys.stderr)
        return 0
    except ExecutionError as error:
        if args.profile_source is not None:
            try:
                _write_source_profile(args.profile_source, runner)
            except OSError as profile_error:
                print(f"y_compiler: could not write source profile: {profile_error}", file=sys.stderr)
        if coverage is not None:
            try:
                save_ir(args.coverage, coverage.lcov(), newline="\n")
            except OSError as coverage_error:
                print(f"y_compiler: could not write coverage: {coverage_error}", file=sys.stderr)
        if error.output is not None:
            # A failed flush can leave bytes that Python would retry at shutdown.
            with suppress(OSError):
                error.output.close()
        if error.output is not sys.stderr:
            print(error, file=sys.stderr)
        return 1
    except (SourceError, NativeError, OSError, ValueError) as error:
        if args.diagnostic_format == "json":
            _machine_diagnostic(error, source, args.from_ir)
        elif isinstance(error, SourceError):
            print(error, file=sys.stderr)
        else:
            diagnostic = error.__cause__ if isinstance(error, NativeError) else error
            if args.from_ir and isinstance(diagnostic, IRError) and diagnostic.line is not None:
                print(diagnostic.at_path(source), file=sys.stderr)
            else:
                print(f"y_compiler: {error}", file=sys.stderr)
        return 1
