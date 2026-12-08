"""Discover a VS x64 environment without changing the calling process."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from time import time

from .artifacts import replace_output, work_directory


_VARIABLES = {"INCLUDE", "LIB", "LIBPATH", "PATH", "VCTOOLSINSTALLDIR"}
_CACHE_SECONDS = 120


def _file_stamp(path):
    try:
        status = path.stat()
        return status.st_mtime_ns, status.st_size
    except OSError:
        return None


def _sdk_root(program_files):
    return Path(os.environ.get("WindowsSdkDir") or Path(program_files) / "Windows Kits" / "10")


def _cache_key(install, setup, program_files):
    tools = install / "Common7" / "Tools"
    sdk = _sdk_root(program_files)
    tracked = (
        setup, setup.with_name("vcvarsall.bat"), setup.with_name("Microsoft.VCToolsVersion.default.txt"),
        install / "VC" / "Tools" / "MSVC", tools / "vsdevcmd.bat", tools / "vsdevcmd" / "core" / "winsdk.bat",
        tools / "vsdevcmd" / "ext" / "vcvars.bat", sdk / "Include", sdk / "Lib", sdk / "bin",
    )
    # VS scripts can read the caller's environment. Keep the fingerprint alone on disk.
    settings = ([(str(path), _file_stamp(path)) for path in tracked], sorted(os.environ.items()))
    return sha256(json.dumps(settings, ensure_ascii=True).encode("ascii")).hexdigest()


def _cached_variables(path, key):
    try:
        age = time() - path.stat().st_mtime
        if not 0 <= age < _CACHE_SECONDS:
            return {}
        cached = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cached, dict) or cached.get("key") != key:
            return {}
        variables = cached.get("variables")
        if (isinstance(variables, dict) and variables.keys() <= _VARIABLES
                and all(isinstance(value, str) and "\0" not in value for value in variables.values())):
            return variables
    except (OSError, ValueError):
        pass
    return {}


def _save_variables(path, key, variables):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with work_directory(".msvc-", parent=path.parent) as staging:
            pending = staging / path.name
            pending.write_text(json.dumps({"key": key, "variables": variables}), encoding="utf-8")
            replace_output(pending, path)
    except OSError:
        # A cache may have been cleared or made read-only during a build.
        pass


def _environment(variables):
    tools = Path(variables.get("VCTOOLSINSTALLDIR", ""))
    compiler = tools / "bin" / "Hostx64" / "x64" / "cl.exe"
    if tools.is_absolute() and compiler.is_file() and variables.get("INCLUDE") and variables.get("LIB"):
        return str(compiler), {**os.environ, **{key: value for key, value in variables.items()
                                                 if key != "VCTOOLSINSTALLDIR"}}
    return None


def _versioned_directories(directory, preferred=""):
    if not directory.is_dir():
        return ()
    versions = [entry for entry in directory.iterdir()
                if entry.is_dir() and all(part.isdecimal() for part in entry.name.split("."))]
    return sorted(
        versions,
        key=lambda path: (path.name == preferred, tuple(map(int, path.name.split(".")))),
        reverse=True,
    )


def _installed_variables(install, setup, program_files):
    default = setup.with_name("Microsoft.VCToolsVersion.default.txt")
    tool_version = default.read_text(encoding="utf-8-sig").strip() if default.is_file() else ""
    tools = next((path for path in _versioned_directories(install / "VC" / "Tools" / "MSVC", tool_version)
                  if all((path / file).is_file()
                         for file in ("bin/Hostx64/x64/cl.exe", "bin/Hostx64/x64/link.exe",
                                      "include/vcruntime.h", "lib/x64/libcmt.lib"))), None)
    if tools is None:
        return {}
    sdk = _sdk_root(program_files)
    sdk_version = os.environ.get("WindowsSDKVersion", "").rstrip("/\\")
    for headers in _versioned_directories(sdk / "Include", sdk_version):
        libs = sdk / "Lib" / headers.name
        if not all(path.is_file() for path in (
            headers / "ucrt" / "corecrt.h", headers / "um" / "Windows.h",
            libs / "ucrt" / "x64" / "ucrt.lib", libs / "um" / "x64" / "kernel32.lib",
        )) or not (headers / "shared").is_dir():
            continue
        includes = tools / "include", *(headers / name for name in ("ucrt", "um", "shared", "winrt", "cppwinrt"))
        libraries = tools / "lib" / "x64", libs / "ucrt" / "x64", libs / "um" / "x64"
        executables = tools / "bin" / "Hostx64" / "x64", sdk / "bin" / headers.name / "x64"
        previous_path = os.environ.get("PATH", "")
        search_path = [str(path) for path in executables if path.is_dir()]
        if previous_path:
            search_path.append(previous_path)
        return {
            "VCTOOLSINSTALLDIR": str(tools),
            "INCLUDE": os.pathsep.join(str(path) for path in includes if path.is_dir()),
            "LIB": os.pathsep.join(map(str, libraries)),
            "PATH": os.pathsep.join(search_path),
        }
    return {}


def _configured_variables(command, setup):
    if not command or not setup.is_file() or "%" in str(setup):
        return {}
    # cmd.exe uses different quoting rules from native argv parsing.
    batch = 'call "%Y_NATIVE_VCVARS%" >nul && set INCLUDE && set LIB && set PATH && set VCToolsInstallDir'
    setup_env = dict(os.environ, Y_NATIVE_VCVARS=str(setup))
    try:
        result = subprocess.run(
            f'"{command}" /d /u /v:off /c {batch}', executable=command,
            env=setup_env, capture_output=True, timeout=30, check=True,
        )
        lines = result.stdout.decode("utf-16-le").lstrip("\ufeff").splitlines()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return {}
    variables = {}
    for line in lines:
        name, separator, value = line.partition("=")
        if separator and name.upper() in _VARIABLES:
            variables[name.upper()] = value
    return variables


def discover_msvc(cache_dir=None):
    if sys.platform != "win32":
        return None
    if os.environ.get("VSCMD_ARG_TGT_ARCH", "").casefold() == "x64":
        active = {name: os.environ[name] for name in _VARIABLES if name in os.environ}
        if environment := _environment(active):
            return environment
    program_files = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
    command = os.environ.get("COMSPEC")
    if not program_files:
        return None
    locator = Path(program_files) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not locator.is_file():
        return None
    try:
        result = subprocess.run(
            [str(locator), "-utf8", "-latest", "-products", "*", "-requires",
             "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            capture_output=True, timeout=10, check=True,
        )
        install = Path(result.stdout.decode("utf-8-sig").strip())
        setup = install / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
        if not install.is_absolute():
            return None
        cache = Path(cache_dir) / "msvc-environment.json" if cache_dir else None
        if cache is not None:
            key = _cache_key(install, setup, program_files)
            if environment := _environment(_cached_variables(cache, key)):
                return environment
        variables = _configured_variables(command, setup)
        environment = _environment(variables)
        if environment is None:
            variables = _installed_variables(install, setup, program_files)
            environment = _environment(variables)
        if cache is not None and environment is not None:
            _save_variables(cache, key, variables)
        return environment
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None
