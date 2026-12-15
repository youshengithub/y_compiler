"""Compile Y source or execute an existing Y IR program."""

import argparse
from pathlib import Path
import sys

from . import __version__
from .targets import CPP_STANDARDS, LINUX_LIBCS, NATIVE_SANITIZERS, OPT_LEVELS, PROJECT_TARGETS, TARGETS


def main(argv=None, *, default_output=Path("output"), announce_native=True):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline=None if stream.isatty() else "\n")
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "bind-header":
        from .cli import bind_header

        return bind_header(argv[1:])
    if argv == ["lsp"]:
        from .language_server import main as language_server

        return language_server()
    if argv == ["debug-adapter"]:
        from .debug_adapter import main as debugger

        return debugger()
    if argv and argv[0] == "debug-native":
        from .native_debugger import main as native_debugger

        return native_debugger(argv[1:])
    if argv and argv[0] == "doctor":
        from .doctor import main as doctor

        return doctor(argv[1:])
    if argv and argv[0] == "lib":
        from .library_manager import main as libraries

        return libraries(argv[1:])
    if argv and argv[0] == "init":
        from .project_init import main as initialize_project

        return initialize_project(argv[1:])
    if argv and argv[0] == "test":
        from .test_runner import main as run_tests

        return run_tests(argv[1:])
    if argv and argv[0] == "doc":
        from .api_docs import main as generate_docs

        return generate_docs(argv[1:])
    if argv and argv[0] == "learn":
        from .learn import main as learn

        return learn(argv[1:])
    if argv and argv[0] == "parse-tree":
        from .parse_tree import main as export_parse_tree

        return export_parse_tree(argv[1:])
    if argv and argv[0] == "doctest":
        from .test_runner import doctest_main

        return doctest_main(argv[1:])
    if argv and argv[0] == "env":
        from .project_environment import main as environments

        return environments(argv[1:])
    if argv and argv[0] == "sync":
        from .project_sync import main as sync_project

        return sync_project(argv[1:])
    if argv and argv[0] == "fmt":
        from .source_format import main as format_source

        return format_source(argv[1:])
    command = argv[0] if argv else None
    run_mode = command == "run"
    build_mode = command == "build"
    check_mode = command == "check"
    forwarded = []
    if run_mode or build_mode or check_mode:
        argv = argv[1:]
    if run_mode:
        if "--" in argv:
            boundary = argv.index("--")
            argv, forwarded = argv[:boundary], argv[boundary + 1:]
    parser = argparse.ArgumentParser(
        prog="yc run" if run_mode else "yc build" if build_mode else "yc check" if check_mode else None,
        description=("Build a Y source file or publish a project application." if build_mode else
                     "Check a Y source file or project without running it." if check_mode else __doc__),
        epilog=("Arguments after -- are passed to the Y program." if run_mode else
                 "Pass a source file for a native executable. Omit it for a complete project application."
                 if build_mode else None if check_mode else
                     "More commands: yc run, yc build, yc check, yc init, yc test, yc doc, yc learn, yc parse-tree, yc doctest, yc fmt, yc doctor, yc sync, yc env, yc lib, yc lsp, "
                 "yc debug-adapter, yc debug-native, yc bind-header.")
    )
    parser.add_argument("--version", action="version", version=f"y_compiler {__version__}")
    parser.add_argument("input", nargs="?", type=Path,
                        help="Y source file (optional for project application builds)" if build_mode else
                        "Y source file (default: project source)" if run_mode or check_mode else
                        "Y source file (default: project source or bundled example)")
    parser.add_argument("--project", type=Path, metavar="PATH",
                        help="load yproject.toml from a file or project directory")
    parser.add_argument("--build-profile", metavar="NAME", help="apply a named project build profile")
    parser.add_argument("--locked", action="store_true", help="verify local libraries against y.lock.json")
    parser.add_argument("--from-ir", action="store_true", help="read a postprocessed IR file")
    parser.add_argument("--entry", metavar="FUNCTION", help="use a named Y function as the source program entry")
    parser.add_argument("-I", "--include-dir", type=Path, action="append", default=[], metavar="DIR",
                        help="add a Y include directory (may be repeated)")
    parser.add_argument("--strict-includes", action="store_true",
                        help="treat missing and unreadable includes as source errors")
    action = parser.add_mutually_exclusive_group()
    if check_mode:
        parser.set_defaults(target=None, run_native=False)
        action.add_argument("--native", dest="check_native", action="store_true",
                            help="also compile and link with the host C/C++ toolchain")
    else:
        action.add_argument("--target", choices=("native", *TARGETS) if build_mode else PROJECT_TARGETS,
                            help="native executable target (default: host)" if build_mode else
                            "execute in the VM, save IR, C or C++ adapters, or build a native executable")
    if run_mode:
        action.add_argument("--vm", dest="target", action="store_const", const="vm", help="run in the Y VM")
        action.add_argument("--staged", action="store_true", help="run the native project from a temporary application directory")
    else:
        parser.set_defaults(staged=False)
    if build_mode:
        parser.set_defaults(check=False, check_native=False, run_native=False)
    elif not check_mode:
        action.add_argument("--check", action="store_true",
                            help="validate source or IR without executing or writing an output file")
        action.add_argument("--check-native", action="store_true",
                            help="compile and link for the host without keeping or running the executable")
        action.add_argument("--run-native", "--native", action="store_true",
                            help="build and run a host executable, keeping it when an output path is configured")
    parser.add_argument("--diagnostic-format", choices=("text", "json"), default="text",
                        help="diagnostic output format for source or native checks (default: text)")
    parser.add_argument("-o", "--output", type=Path,
                        help="executable path with a source file, application directory without one" if build_mode
                        else "executable or generated source output path")
    parser.add_argument("--cc", help="path or name of Zig or a target C compiler (also Y_CC)")
    parser.add_argument("--linux-libc", choices=LINUX_LIBCS, help="select the Linux system library when building with Zig")
    parser.add_argument("--cpp-standard", choices=CPP_STANDARDS,
                        help="C++ standard for native sources (normally 17, 20 for std::span, 23 for std::expected)")
    parser.add_argument("--native-source", type=Path, action="append", default=[], metavar="FILE",
                        help="compile and link an application-owned C or C++ source file")
    parser.add_argument("--native-lib", action="append", default=[], metavar="NAME_OR_FILE",
                        help="link a native library by name or path")
    parser.add_argument("--vm-library", type=Path, action="append", default=[], metavar="FILE",
                        help="allow VM extern c calls to a local DLL or shared library (repeatable)")
    parser.add_argument("--native-runtime-library", type=Path, action="append", default=[], metavar="FILE",
                        help="ship a shared library alongside the native application")
    parser.add_argument("--native-rpath", action="append", default=[], metavar="PATH",
                        help="add a Linux runtime library search path (such as $ORIGIN/lib)")
    parser.add_argument("--native-c-header", action="append", default=[], metavar="HEADER",
                        help="validate C imports against a native header")
    parser.add_argument("--native-cpp-header", action="append", default=[], metavar="HEADER",
                        help="resolve C++ imports against a native header")
    parser.add_argument("--native-include-dir", type=Path, action="append", default=[], metavar="DIR",
                        help="add a C or C++ include search directory")
    parser.add_argument("--native-define", action="append", default=[], metavar="NAME[=VALUE]",
                        help="define a macro when compiling native C/C++ sources")
    parser.add_argument("--package", dest="native_package", metavar="REQUIREMENT", action="append", default=[],
                        help="use an installed pkg-config library (may be repeated)")
    parser.add_argument("--pkg-config", help="pkg-config executable (also PKG_CONFIG)")
    parser.add_argument("--pkg-config-static", action="store_true", help="include private pkg-config link dependencies")
    parser.add_argument("--cc-timeout", type=float, metavar="SECONDS",
                        help="limit each native C toolchain invocation")
    cache_options = parser.add_mutually_exclusive_group()
    cache_options.add_argument("--cache-dir", type=Path,
                               help="cache source IR and supported native objects in this directory (also Y_CACHE_DIR)")
    cache_options.add_argument("--no-cache", action="store_true", help="disable caches for this invocation")
    parser.add_argument("-O", dest="opt_level", choices=OPT_LEVELS,
                        help="native optimization level (default: 2)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show compiler and VM tracing")
    parser.add_argument("--native-debug", action="store_true",
                        help="include source lines and debugger information in a native build")
    parser.add_argument("--sanitize", dest="native_sanitizer", choices=NATIVE_SANITIZERS, action="append", default=[],
                        help="enable a Linux native runtime check with GCC or Clang (may be repeated)")
    parser.add_argument("--windows-gui", action="store_true",
                        help="build a Windows executable that launches without a console window")
    parser.add_argument("--gui-backend", choices=("tk", "win32"),
                        help="select the widget backend for a native executable")
    parser.add_argument("--arg", action="append", default=[], metavar="VALUE",
                        help="pass one argument to the program; repeat for additional arguments")
    parser.add_argument("--max-steps", type=int, metavar="N",
                        help="stop the VM with an error after at most N instructions")
    parser.add_argument("--profile", action="store_true",
                        help="write a JSON summary of VM execution counters to stderr")
    parser.add_argument("--profile-source", type=Path, metavar="PATH",
                        help="write VM instruction counts grouped by source line as JSON")
    parser.add_argument("--coverage", type=Path, metavar="PATH", help="write VM source line coverage as LCOV")
    parser.add_argument("--source-dependencies", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--debug", action="store_true", help="step through VM IR instructions")
    parser.add_argument("--backtrace-on-error", action="store_true",
                        help="show VM call frames after a runtime error without stepping")
    parser.add_argument("--breakpoint", action="append", default=[], metavar="TARGET",
                        help="pause at an IR index, a function, or FILE:LINE, optionally followed by an if condition")
    parser.add_argument("--debug-commands", type=Path, metavar="FILE",
                        help="read debugger commands from a file instead of stdin")
    parser.add_argument("--debug-symbols", action="store_true",
                        help="include function names, variable scopes, and source positions in exported IR")
    parser.add_argument("--source-locations", action="store_true",
                        help="include function names and source positions in exported IR")
    parser.add_argument("--compact-ir", action="store_true",
                        help="remove unreachable instructions when compiling Y for the VM or IR export")
    parser.add_argument("--native-debug-metadata", type=Path, metavar="PATH",
                        help="write debugger source and variable metadata for a native debug build")
    args = parser.parse_args(argv)

    from .cli import _execute

    return _execute(args, parser, argv, forwarded, command=command,
                    default_output=default_output, announce_native=announce_native)
