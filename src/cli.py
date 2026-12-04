#!/usr/bin/env python3
"""Compile Y source or execute an existing Y IR program."""

import argparse
from contextlib import nullcontext, suppress
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import shutil
import sys
import tempfile

from . import __version__
from .artifacts import replace_output
from .Construct_tree import Compiler, SemanticError
from .ir import (
    IRError, annotate_debug_symbols, parse_ir, read_debug_blocks, read_debug_locations,
    read_debug_symbols, read_debug_variables,
)
from .native import (
    OPT_LEVELS, TARGETS, WINDOWS, NativeError, build, cache_entry_lock, emit_c, host_target,
    read_cached_object, save_cached_object,
)
from .postprocesser import Postprocesser, UnresolvedFunction
from .preprocesser import Preprocesser, SourceError, read_utf8_source
from .runner import ExecutionError, Runner


ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def _frontend_fingerprint():
    digest = sha256(b"y-frontend-ir-v2\0")
    source = ROOT / "src"
    names = ("cli.py", "Config.txt", "Construct_tree.py", "Compile_tree.py",
             "ir.py", "postprocesser.py", "preprocesser.py", "token_ana.py")
    for path in (source / name for name in names):
        digest.update(path.name.encode("utf-8") + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.digest()


def _frontend_cache_path(cache_dir, text):
    try:
        identity = _frontend_fingerprint()
    except OSError:
        return None
    fingerprint = sha256(identity + text.encode("utf-8")).hexdigest()
    return Path(cache_dir) / "ir" / (fingerprint + ".bin")


def _read_frontend_cache(path, parsed):
    entry = read_cached_object(path)
    if entry is None:
        return None
    try:
        ir = entry.decode("utf-8")
        instructions = parse_ir(ir)
    except (UnicodeError, IRError):
        return None
    if parsed is not None:
        parsed[:] = instructions
    return ir


def compile_source(source, verbose=False, *, symbols=None, variables=None, parsed=None,
                   strict_includes=False, locations=None, blocks=None, cache_dir=None,
                   include_dirs=(), warning_handler=None):
    if variables is not None and symbols is None:
        symbols = {}
    compiler = Compiler(trace=sys.stderr if verbose else None, track_statements=locations is not None,
                        track_blocks=blocks is not None)
    preprocessor = Preprocesser(strict_includes=strict_includes, include_dirs=include_dirs,
                                warning_handler=warning_handler)
    preprocessor.set_lib_dirs([ROOT / "lib", ROOT])
    try:
        original = read_utf8_source(source)
        text = preprocessor.process(original, source_path=source, track_locations=True)
        cache_path = None
        if cache_dir and not verbose and all(
                info is None for info in (symbols, variables, locations, blocks)):
            cache_path = _frontend_cache_path(cache_dir, text)
            if cache_path is not None:
                cached = _read_frontend_cache(cache_path, parsed)
                if cached is not None:
                    return cached
        lock = cache_entry_lock(cache_path) if cache_path is not None else nullcontext()
        with lock:
            if cache_path is not None:
                cached = _read_frontend_cache(cache_path, parsed)
                if cached is not None:
                    return cached
            compiler.construct_componets(str(ROOT / "src" / "Config.txt"))
            success, ir = compiler.Complie_file(text)
            if success:
                offsets = {} if locations is not None else None
                ranges = {} if blocks is not None else None
                ir = Postprocesser().process(ir, symbols=symbols, parsed=parsed, source_offsets=offsets,
                                             block_ranges=ranges)
                if blocks is not None:
                    blocks.extend(compiler.debug_blocks(ranges))
                if locations is not None:
                    positions = preprocessor.statement_locations(text, offsets.values())
                    locations.update((pc, positions[offset]) for pc, offset in offsets.items() if offset in positions)
                if variables is not None:
                    for scope, names in compiler.debug_variables().items():
                        if not scope or scope in symbols:
                            variables[scope] = names
                if cache_path is not None and ir:
                    save_cached_object(cache_path, ir.encode("utf-8"))
                return ir
    except SourceError:
        raise
    except (SemanticError, UnresolvedFunction) as error:
        offset = error.offset if isinstance(error, SemanticError) else compiler.call_offset(error.name)
        if offset is not None:
            position = preprocessor.source_location(text, offset)
            if position is not None:
                raise SourceError(*position, str(error)) from error
        raise NativeError(f"{source}: compilation failed ({error})") from error
    except (AssertionError, ValueError, RecursionError) as error:
        detail = str(error) or type(error).__name__
        raise NativeError(f"{source}: compilation failed ({detail})") from error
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
    if source.resolve() == output.resolve() or (output.exists() and source.samefile(output)):
        raise NativeError("the output path would overwrite the input")


def save_ir(output, ir):
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".y-ir-", dir=output.parent) as staging:
        pending = Path(staging) / "ir.txt"
        pending.write_text(ir, encoding="utf-8")
        try:
            shutil.copymode(output, pending)
        except FileNotFoundError:
            pass
        replace_output(pending, output)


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


def main(argv=None, *, default_output=Path("output")):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"y_compiler {__version__}")
    parser.add_argument("input", nargs="?", type=Path, help="Y source file (default: bundled example)")
    parser.add_argument("--from-ir", action="store_true", help="read a postprocessed IR file")
    parser.add_argument("-I", "--include-dir", type=Path, action="append", default=[], metavar="DIR",
                        help="add a Y include directory (may be repeated)")
    parser.add_argument("--strict-includes", action="store_true",
                        help="treat missing and unreadable includes as source errors")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--target", choices=("vm", "ir", "c", "native", *TARGETS), default="vm",
                        help="execute in the VM, save IR or C, or build a native executable")
    action.add_argument("--check", action="store_true",
                        help="validate source or IR without executing or writing an output file")
    parser.add_argument("--diagnostic-format", choices=("text", "json"), default="text",
                        help="error format for --check (default: text)")
    parser.add_argument("-o", "--output", type=Path, help="executable, IR, or C output path")
    parser.add_argument("--cc", help="path or name of Zig or a target C compiler (also Y_CC)")
    parser.add_argument("--native-source", type=Path, action="append", default=[], metavar="FILE",
                        help="compile and link an application-owned C source file")
    parser.add_argument("--native-lib", action="append", default=[], metavar="NAME",
                        help="link a library needed by a native C extension")
    parser.add_argument("--cc-timeout", type=float, metavar="SECONDS",
                        help="limit each native C toolchain invocation")
    parser.add_argument("--cache-dir", type=Path,
                        help="cache source IR and GCC/Clang objects in this directory (also Y_CACHE_DIR)")
    parser.add_argument("-O", dest="opt_level", choices=OPT_LEVELS,
                        help="native optimization level (default: 2)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show compiler and VM tracing")
    parser.add_argument("--native-debug", action="store_true",
                        help="include source lines and debugger information in a native build")
    parser.add_argument("--windows-gui", action="store_true",
                        help="build a Windows executable that launches without a console window")
    parser.add_argument("--gui-backend", choices=("tk", "win32"), default="tk",
                        help="select the widget backend for a native executable")
    parser.add_argument("--arg", action="append", default=[], metavar="VALUE",
                        help="pass one argument to the VM program; repeat for additional arguments")
    parser.add_argument("--max-steps", type=int, metavar="N",
                        help="stop the VM with an error after at most N instructions")
    parser.add_argument("--profile", action="store_true",
                        help="write a JSON summary of VM execution counters to stderr")
    parser.add_argument("--debug", action="store_true", help="step through VM IR instructions")
    parser.add_argument("--backtrace-on-error", action="store_true",
                        help="show VM call frames after a runtime error without stepping")
    parser.add_argument("--breakpoint", action="append", default=[], metavar="TARGET",
                        help="pause at a zero-based IR index, a function, or FILE:LINE")
    parser.add_argument("--debug-commands", type=Path, metavar="FILE",
                        help="read debugger commands from a file instead of stdin")
    parser.add_argument("--debug-symbols", action="store_true",
                        help="include function names, variable scopes, and source positions in exported IR")
    args = parser.parse_args(argv)
    if args.windows_gui and args.target not in ("native", WINDOWS):
        parser.error("--windows-gui requires a Windows executable target")
    if args.gui_backend == "win32" and args.target not in ("native", WINDOWS):
        parser.error("--gui-backend win32 requires a Windows executable target")
    if args.debug_symbols and (args.target != "ir" or args.from_ir):
        parser.error("--debug-symbols requires Y source and --target ir")
    if args.from_ir and args.strict_includes:
        parser.error("--strict-includes requires Y source")
    if args.from_ir and args.include_dir:
        parser.error("-I/--include-dir requires Y source")
    if args.from_ir and args.input is None:
        parser.error("--from-ir requires an input file")
    if args.cc and args.target in {"vm", "ir", "c"}:
        parser.error("--cc requires a native target")
    if (args.native_source or args.native_lib) and args.target in {"vm", "ir", "c"}:
        parser.error("--native-source/--native-lib require a native executable target")
    if args.cc_timeout is not None:
        if args.target in {"vm", "ir", "c"}:
            parser.error("--cc-timeout requires a native target")
        if not isfinite(args.cc_timeout) or args.cc_timeout <= 0:
            parser.error("--cc-timeout must be positive and finite")
    if args.cache_dir is not None and args.target in {"vm", "ir", "c"}:
        parser.error("--cache-dir requires a native target")
    if args.opt_level is not None and args.target in {"vm", "ir", "c"}:
        parser.error("-O requires a native target")
    if args.native_debug and args.target in {"vm", "ir"}:
        parser.error("--native-debug requires a native or C target")
    if args.diagnostic_format == "json" and (not args.check or args.verbose):
        parser.error("--diagnostic-format json requires --check without --verbose")
    debugging = args.debug or bool(args.breakpoint) or args.debug_commands is not None
    if args.check and (debugging or args.backtrace_on_error or args.arg or args.profile or args.max_steps is not None):
        parser.error("--check cannot be combined with VM execution or debugging options")
    if args.check and args.output is not None:
        parser.error("--check cannot be combined with -o/--output")
    if (debugging or args.backtrace_on_error) and args.target != "vm":
        parser.error("debugging requires the VM target")
    if args.arg and args.target != "vm":
        parser.error("--arg requires the VM target")
    if args.profile and (args.target != "vm" or args.verbose or debugging):
        parser.error("--profile requires VM execution without tracing or debugger commands")
    if args.max_steps is not None:
        if args.target != "vm":
            parser.error("--max-steps requires the VM target")
        if args.max_steps < 0:
            parser.error("--max-steps must be nonnegative")
    source = args.input if args.input is not None else ROOT / "examples" / "code.txt"
    symbols = {} if debugging or args.debug_symbols or args.backtrace_on_error else None
    variables = {} if debugging or args.debug_symbols else None
    blocks = [] if variables is not None else None
    locations = {} if (debugging or args.debug_symbols or args.backtrace_on_error or args.native_debug) and not args.from_ir else None
    instructions = [] if not args.from_ir and args.target != "ir" else None
    frontend_cache = None
    if args.target not in {"vm", "ir", "c"} and not args.from_ir:
        frontend_cache = args.cache_dir or os.environ.get("Y_CACHE_DIR")
    try:
        ir = (read_utf8_source(source) if args.from_ir
              else compile_source(source, args.verbose, symbols=symbols, variables=variables,
                                  parsed=instructions, strict_includes=args.strict_includes,
                                  locations=locations, blocks=blocks, cache_dir=frontend_cache,
                                  include_dirs=args.include_dir,
                                  warning_handler=_machine_warning if args.diagnostic_format == "json" else None))
        if args.check:
            if instructions is None:
                parse_ir(ir)
            return 0
        if args.native_debug and args.from_ir:
            instructions = parse_ir(ir)
            locations = read_debug_locations(ir, len(instructions))
            if not locations:
                lines = (number for number, raw in enumerate(ir.splitlines(), 1)
                         if raw.partition("//")[0].strip())
                locations = {pc: (str(source), number) for pc, number in enumerate(lines)}
        if args.target == "c":
            output = args.output or default_output / (source.stem + ".c")
            check_output(source, output)
            save_ir(output, emit_c(ir, instructions=instructions,
                              locations=locations if args.native_debug else None))
            print(f"C: {output}", file=sys.stderr)
            return 0
        if args.target == "vm":
            runner = Runner(verbose=args.verbose, program_args=args.arg, max_steps=args.max_steps,
                            backtrace_on_error=args.backtrace_on_error, profile=args.verbose or debugging or args.profile)
        if debugging or args.backtrace_on_error:
            if instructions is None:
                instructions = parse_ir(ir)
            if args.from_ir:
                symbols = read_debug_symbols(ir, len(instructions))
                if debugging:
                    variables = read_debug_variables(ir, symbols)
                    blocks = read_debug_blocks(ir, len(instructions))
                locations = read_debug_locations(ir, len(instructions))
            runner.set_debug(enabled=debugging, symbols=symbols, variables=variables,
                             locations=locations, blocks=blocks)
        if debugging:
            for point in args.breakpoint:
                try:
                    for index in runner.breakpoint_indices(point, instruction_count=len(instructions)):
                        runner.add_breakpoint(index)
                except ValueError as error:
                    parser.error(str(error))
        if args.target in {"vm", "ir"}:
            if args.debug_symbols:
                ir = annotate_debug_symbols(ir, symbols, variables, locations, blocks)
            output = args.output
            if output is None and (args.target == "ir" or not args.from_ir):
                output = default_output / "IR.txt"
            if output is not None:
                check_output(source, output)
                if args.from_ir and instructions is None:
                    instructions = parse_ir(ir)
                save_ir(output, ir)
                if args.verbose or args.target == "ir":
                    print(f"IR: {output}", file=sys.stderr)
            if args.target == "ir":
                return 0
            for stream in (sys.stdin, sys.stdout, sys.stderr):
                if hasattr(stream, "reconfigure"):
                    if stream is sys.stdin:
                        stream.reconfigure(encoding="utf-8", errors="surrogateescape", newline="")
                    else:
                        newline = "\n" if not stream.isatty() else None
                        stream.reconfigure(encoding="utf-8", newline=newline)
            if not debugging:
                status = runner.Run_from_code(ir, instructions=instructions) or 0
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
        output = args.output or Path("output") / (source.stem + suffix)
        check_output(source, output)
        level = args.opt_level or ("0" if args.native_debug else "2")
        result = build(ir, target, output, args.cc, opt_level=level, cache_dir=args.cache_dir,
                       instructions=instructions, compiler_timeout=args.cc_timeout,
                       native_debug=args.native_debug, locations=locations, windows_gui=args.windows_gui,
                       native_sources=args.native_source, native_libraries=args.native_lib,
                       gui_backend=args.gui_backend)
        print(f"{target}: {result}", file=sys.stderr)
        return 0
    except ExecutionError as error:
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
