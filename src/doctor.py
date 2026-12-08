"""Inspect the toolchain selected for a Y project."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
from shutil import which
from subprocess import TimeoutExpired, run
import sys

from . import __version__
from .artifacts import work_directory
from .header_bindings import clang_resource_dir, clang_version, load_clang
from .library_manager import LOCK_NAME, verify_lock
from .native import LINUX_LIBCS, TARGETS, WINDOWS, NativeError, build, compiler_setup, cplusplus_command, host_target
from .native_debugger import _cdb_path
from .project import find_project, load_project, manifest_path
from .project_environment import ENV_LOCK_NAME, ProjectEnvironments


def _check_native(report, compiler, options, pkg_config):
    target = report["target"]
    run_here = target == report["host"]
    mode = "compile-link-run" if run_here else "compile-link"
    report["nativeCheckMode"] = mode
    compiler_timeout = options.get("cc_timeout", 45)
    probes = (
        ("c", "abs", {"native_c_headers": ("stdlib.h",)}),
        ("cpp", "std::abs", {"native_cpp_headers": ("cstdlib",)}),
    )
    checks = report["checks"]
    for language, symbol, headers in probes:
        if report[language] is None:
            checks[language] = "compiler unavailable"
            continue
        phase = "compile/link"
        try:
            staging = work_directory("yc-doctor-") if run_here else nullcontext()
            with staging as directory:
                executable = None
                if directory is not None:
                    executable = directory / ("probe.exe" if target == WINDOWS else "probe")
                ir = f"ALLOC 1\nMOV $0 -42\nFCALL {language} {symbol} i32,i32\nOUTNUM EAX\n"
                build(ir, target, executable, compiler, opt_level="0", compiler_timeout=compiler_timeout,
                      cpp_standard=options.get("cpp_standard"), native_defines=options.get("native_define", ()),
                      native_packages=report["nativePackages"], pkg_config=pkg_config,
                      pkg_config_static=options.get("pkg_config_static", False),
                      native_sanitizers=options.get("native_sanitizer", ()), native_rpaths=options.get("native_rpath", ()),
                      linux_libc=report["linuxLibc"], **headers)
                if executable is not None:
                    phase = "execution"
                    process = run([str(executable)], cwd=directory, capture_output=True, check=False,
                                  timeout=min(compiler_timeout, 10))
                    if process.returncode:
                        detail = process.stderr.decode("utf-8", errors="replace").strip()
                        raise NativeError(f"exit status {process.returncode}" + (f"\n{detail}" if detail else ""))
                    if process.stdout != b"42" or process.stderr:
                        raise NativeError(f"expected output 42, got stdout {process.stdout[:128]!r}, "
                                          f"stderr {process.stderr[:128]!r}")
        except (NativeError, OSError, ValueError, TimeoutExpired) as error:
            checks[language] = f"{phase}: {error}"
        else:
            checks[language] = "ok"


def _check_locks(manifest, project):
    checks = {}
    library_lock = manifest.parent / LOCK_NAME
    if project.libraries or library_lock.exists():
        try:
            verify_lock(manifest, project)
        except (OSError, ValueError) as error:
            checks["libraries"] = str(error)
        else:
            checks["libraries"] = "ok"
    if (manifest.parent / ENV_LOCK_NAME).exists():
        try:
            ProjectEnvironments(manifest).check()
        except (OSError, ValueError, TimeoutExpired) as error:
            checks["environment"] = str(error)
        else:
            checks["environment"] = "ok"
    return checks


def main(argv):
    parser = argparse.ArgumentParser(prog="yc doctor", description="Inspect the Y development environment")
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("--build-profile", metavar="NAME")
    parser.add_argument("--target", choices=("native", *TARGETS), help="native target to inspect")
    parser.add_argument("--cc", help="override the project C compiler")
    parser.add_argument("--linux-libc", choices=LINUX_LIBCS, help="select a Linux system library for Zig")
    parser.add_argument("--check-native", action="store_true",
                        help="build C and C++ probes and run them when targeting this machine")
    parser.add_argument("--check-locks", action="store_true", help="verify the project library and environment locks")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    args = parser.parse_args(argv)
    manifest = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
    try:
        if args.build_profile is not None and manifest is None:
            raise ValueError("--build-profile requires a yproject.toml")
        if args.check_locks and manifest is None:
            raise ValueError("--check-locks requires a yproject.toml")
        project = load_project(manifest, profile=args.build_profile) if manifest is not None else None
        host = host_target()
        target = args.target or (project.target if project else None)
        if target not in TARGETS:
            target = host
        selection, options = project.native_selection(target, args.cc, args.linux_libc) if project else (target, {})
    except (NativeError, OSError, ValueError) as error:
        print(f"yc doctor: {error}", file=sys.stderr)
        return 1

    compiler = args.cc or options.get("cc")
    linux_libc = args.linux_libc or options.get("linux_libc")
    pkg_config = options.get("pkg_config") or os.environ.get("PKG_CONFIG")
    report = {
        "version": __version__, "python": sys.version.split()[0], "host": host, "target": target,
        "nativeVariant": selection,
        "manifest": str(manifest) if manifest else None, "buildProfile": args.build_profile,
        "availableProfiles": list(project.profiles) if project else [],
        "linuxLibc": linux_libc,
        "c": None, "cpp": None, "libclang": None, "clangVersion": None, "clangResourceDir": None,
        "gdb": which(os.environ.get("Y_GDB") or "gdb"), "lldb": which(os.environ.get("Y_LLDB") or "lldb"),
        "lldbDap": which(os.environ.get("Y_LLDB_DAP") or "lldb-dap"), "cdb": _cdb_path() if os.name == "nt" else None,
        "pkgConfig": which(pkg_config or "pkg-config"), "nativePackages": options.get("native_package", []), "checks": {},
    }
    try:
        command, _ = compiler_setup(target, compiler, linux_libc=linux_libc)
        report["c"] = which(command[0])
        if report["c"] is None:
            raise NativeError(f"C compiler {command[0]!r} was not found")
        cpp = command if Path(command[0]).stem.lower() == "cl" else cplusplus_command(command)
        report["cpp"] = which(cpp[0])
        if report["cpp"] is None:
            raise NativeError(f"C++ compiler {cpp[0]!r} was not found")
    except NativeError as error:
        report["toolchainError"] = str(error)
    try:
        clang = load_clang()
        report["libclang"] = str(clang._name)
        report["clangVersion"] = clang_version(clang)
        if resources := clang_resource_dir(clang):
            report["clangResourceDir"] = str(resources)
    except OSError:
        pass
    except ValueError as error:
        report["libclangError"] = str(error)

    if args.check_native:
        _check_native(report, compiler, options, pkg_config)

    if args.check_locks:
        report["lockChecks"] = _check_locks(manifest, project)

    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        print(f"Y {report['version']}  Python {report['python']}  {host}")
        if manifest:
            print(f"Project {manifest}")
            if args.build_profile:
                print(f"Build profile {args.build_profile}")
        print(f"Native target {target}")
        if linux_libc:
            print(f"Linux libc {linux_libc}")
        tools = [("c", "C"), ("cpp", "C++"), ("libclang", "libclang"), ("gdb", "GDB"),
                 ("lldb", "LLDB"), ("lldbDap", "LLDB DAP"), ("pkgConfig", "pkg-config")]
        if os.name == "nt":
            tools.append(("cdb", "CDB"))
        for key, label in tools:
            version = f" ({report['clangVersion']})" if key == "libclang" and report["clangVersion"] else ""
            print(f"{label} {report[key] or 'unavailable'}{version}")
        if report["clangResourceDir"]:
            print(f"Clang builtin headers {report['clangResourceDir']}")
        if "libclangError" in report:
            print(report["libclangError"])
        for language, result in report["checks"].items():
            print(f"{language} {report['nativeCheckMode']} probe {result}")
        if args.check_locks:
            for name, result in report["lockChecks"].items():
                print(f"{name} lock {result}")
            if not report["lockChecks"]:
                print("No project locks to verify")
        if "toolchainError" in report:
            print(report["toolchainError"])
    results = (*report["checks"].values(), *report.get("lockChecks", {}).values())
    return int(any(result != "ok" for result in results))
