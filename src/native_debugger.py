"""Build a Y program with native source locations and launch a debugger."""

import argparse
import json
import os
from pathlib import Path
import re
from shutil import which
import subprocess
import sys

from .artifacts import work_directory
from .native import NativeError, WINDOWS, host_target
from .project import find_project, load_project, manifest_path


def debugger_path(executable=None):
    name = executable or os.environ.get("Y_GDB") or "gdb"
    if path := which(name):
        return str(Path(path).resolve())
    raise ValueError(f"GDB executable {name!r} was not found; use --debugger or Y_GDB")


def _cdb_path(executable=None):
    if name := executable or os.environ.get("Y_CDB"):
        path = which(name)
        return str(Path(path).resolve()) if path is not None else None
    from .project_environment import _path_executable

    if path := _path_executable("cdb"):
        return path
    for field in ("ProgramFiles(x86)", "ProgramFiles"):
        if root := os.environ.get(field):
            path = Path(root) / "Windows Kits/10/Debuggers/x64/cdb.exe"
            if path.is_file():
                return str(path)
    return None


def _choose_debugger(backend, executable, y_frames):
    windows = host_target() == WINDOWS
    if backend is None:
        name = Path(executable).stem.casefold() if executable else ""
        if name == "cdb" or name.partition("-")[0] == "lldb":
            backend = name.partition("-")[0]
        elif windows and not (executable or y_frames or os.environ.get("Y_GDB")) and (cdb := _cdb_path()):
            return "cdb", cdb
        else:
            backend = "gdb"
    if backend == "gdb":
        return backend, debugger_path(executable)
    if backend == "lldb":
        name = executable or os.environ.get("Y_LLDB") or "lldb"
        if path := which(name):
            return backend, str(Path(path).resolve())
        raise ValueError(f"LLDB executable {name!r} was not found; use --debugger or Y_LLDB")
    if not windows:
        raise ValueError("CDB debugging requires Windows")
    if y_frames:
        raise ValueError("--y-frames requires a Python-enabled GDB or LLDB")
    if path := _cdb_path(executable):
        return backend, path
    raise ValueError("CDB was not found; use --debugger or Y_CDB with the Windows Debugging Tools cdb.exe")


def build_program(source, manifest, profile, compiler, executable, *, metadata=None):
    from .cli import main as yc

    project_options = []
    if manifest is not None:
        project_options.extend(("--project", str(manifest)))
    if profile is not None:
        project_options.extend(("--build-profile", profile))
    input_options = [str(source)]
    if metadata is not None:
        status = yc([*project_options, str(source), "--target", "ir", "--debug-symbols", "-o", str(metadata)])
        if status:
            return status
        input_options = ["--from-ir", str(metadata)]
    options = [*project_options, *input_options, "--target", "native", "--native-debug", "-O0", "-o", str(executable)]
    if compiler is not None:
        options.extend(("--cc", compiler))
    return yc(options)


def _breakpoint(location, source, cwd):
    file, separator, line = location.rpartition(":")
    if not separator:
        file, line = str(source), location
    if not line.isascii() or not line.isdecimal() or not 1 <= int(line) <= 0x7fffffff:
        raise ValueError("breakpoints require a positive line number or FILE:LINE")
    path = (cwd / file).resolve(strict=True)
    if not path.is_file() or any(character in str(path) for character in "\r\n"):
        raise ValueError("the source breakpoint must point to an existing source file")
    return path, int(line)


def _wait_for_debugger(command, cwd):
    with subprocess.Popen(command, cwd=cwd) as session:
        while True:
            try:
                return session.wait()
            except KeyboardInterrupt:
                # The debugger handles terminal interrupts while the parent waits for the session.
                continue


def _lldb_command(debugger, executable, args, breakpoints, conditions, metadata, batch):
    command = [debugger, "--no-lldbinit", "-o", "settings set target.disable-aslr false"]
    if metadata is not None:
        module_root = Path(__file__).resolve().parents[len(__package__.split("."))]
        module = f"{__package__}.lldb_debugger"
        load = (f"import sys; sys.path.insert(0, {str(module_root)!a}); "
                f"import {module}; {module}.install(lldb.debugger, {str(metadata)!a}, {conditions!a})")
        load = load.replace("`", r"\x60")
        command.extend(("-o", "script " + load))
    for path, line in breakpoints:
        source = json.dumps(path.as_posix(), ensure_ascii=False)
        command.extend(("-o", f"breakpoint set --move-to-nearest-code false --file {source} --line {line}"))
    if batch:
        command.extend(("--batch", "-k", "quit 1", "-o", "run"))
        if breakpoints or conditions:
            command.extend(("-o", "thread backtrace"))
            if metadata is not None:
                command.extend(("-o", "y-backtrace", "-o", "y-locals"))
        else:
            command.extend(("-o", 'script lldb.debugger.HandleCommand(f"quit {lldb.process.GetExitStatus()}")'))
    return [*command, "--", str(executable), *args]


def main(argv):
    parser = argparse.ArgumentParser(prog="yc debug-native", description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, help="Y source file (default: project source)")
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("--build-profile", metavar="NAME")
    parser.add_argument("--cc", help="native compiler executable")
    parser.add_argument("--backend", choices=("gdb", "lldb", "cdb"), help="select GDB, LLDB or the Windows Console Debugger")
    parser.add_argument("--debugger", help="debugger executable (also Y_GDB, Y_LLDB or Y_CDB)")
    parser.add_argument("--breakpoint", "-b", action="append", default=[], metavar="LOCATION",
                        help="FILE:LINE, optionally followed by ' if Y-expression' with GDB or LLDB")
    parser.add_argument("--arg", action="append", default=[], help="program argument (may be repeated)")
    parser.add_argument("--batch", action="store_true", help="run and print a backtrace at the first breakpoint")
    parser.add_argument("--y-frames", action="store_true",
                        help="enable named Y frames and variables in Python-enabled GDB or LLDB")
    args = parser.parse_args(argv)
    try:
        source = args.source.resolve() if args.source is not None else None
        manifest = manifest_path(args.project) if args.project is not None else find_project(source or Path.cwd())
        if source is None and manifest is not None:
            source = load_project(manifest, profile=args.build_profile).source
        if source is None or not source.is_file():
            raise ValueError("provide a Y source file or set project.source")
        cwd = manifest.parent if manifest is not None else source.parent
        breakpoints = []
        conditions = []
        for point in args.breakpoint:
            if match := re.fullmatch(r"((?:.+?:)?[0-9]+)[ \t]+if[ \t]+(.+)", point):
                from .vm import debug_expression

                path, line = _breakpoint(match[1], source, cwd)
                expression = match[2].strip()
                debug_expression.parse(expression)
                conditions.append((path.as_posix(), line, expression))
            else:
                breakpoints.append(_breakpoint(point, source, cwd))
        y_frames = args.y_frames or bool(conditions)
        backend, debugger = _choose_debugger(args.backend, args.debugger, y_frames)
        with work_directory("yc-native-debug-", ignore_cleanup_errors=True) as staging:
            executable = staging / ("program.exe" if host_target() == WINDOWS else "program")
            metadata = staging / "debug.ir" if y_frames else None
            status = build_program(source, manifest, args.build_profile, args.cc, executable, metadata=metadata)
            if status:
                return status
            if backend == "cdb":
                from .windows_debugger import batch_status, command as cdb_command

                launch, log = cdb_command(debugger, executable, args.arg, breakpoints, batch=args.batch)
                status = _wait_for_debugger(launch, cwd)
                return batch_status(log, breakpoints) if args.batch and status == 0 else status
            if backend == "lldb":
                command = _lldb_command(debugger, executable, args.arg, breakpoints, conditions, metadata, args.batch)
                return _wait_for_debugger(command, cwd)
            command = [debugger, "--quiet", "--nx"]
            if args.batch:
                command.append("--batch")
                if not (breakpoints or conditions):
                    command.append("--return-child-result")
            command.extend(("-ex", "set breakpoint pending off"))
            if metadata is not None:
                module_root = Path(__file__).resolve().parents[len(__package__.split("."))]
                load = (f"python import sys; sys.path.insert(0, {str(module_root)!a}); "
                        f"from {__package__}.gdb_debugger import install; install({str(metadata)!a}, {conditions!a})")
                command.extend(("-ex", load))
            for path, line in breakpoints:
                command.extend(("-ex", f"break -source {json.dumps(path.as_posix(), ensure_ascii=False)} -line {line}"))
            if args.batch:
                command.extend(("-ex", "run"))
                if breakpoints or conditions:
                    command.extend(("-ex", "backtrace"))
                    if metadata is not None:
                        command.extend(("-ex", "y-backtrace", "-ex", "y-locals"))
            return _wait_for_debugger([*command, "--args", str(executable), *args.arg], cwd)
    except (NativeError, OSError, ValueError) as error:
        print(f"yc debug-native: {error}", file=sys.stderr)
        return 1
