"""Read compiler and linker flags for installed native libraries."""

import os
import re
import shlex
from shutil import which
import subprocess


_REQUIREMENT = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_.+\-]*)(?:[ \t]*(>=|<=|!=|=|>|<)[ \t]*([A-Za-z0-9_.+:~\-]+))?"
)


def package_flags(packages, *, executable=None, msvc=False, static=False, cross=False, link=True, timeout=None):
    if not packages:
        return (), ()
    requirements = {}
    for package in packages:
        match = _REQUIREMENT.fullmatch(package.strip())
        if match is None:
            raise ValueError(f"invalid pkg-config package requirement {package!r}")
        requirements[" ".join(part for part in match.groups() if part is not None)] = None
    packages = tuple(requirements)
    if not packages:
        return (), ()
    configured = executable or os.environ.get("PKG_CONFIG")
    if cross and configured is None and not os.environ.get("PKG_CONFIG_LIBDIR"):
        raise ValueError("cross-compilation requires a target pkg-config executable or PKG_CONFIG_LIBDIR")
    selected = configured or "pkg-config"
    command = which(selected)
    if command is None:
        raise ValueError(f"pkg-config executable {selected!r} was not found")
    prefix = [command]
    if msvc:
        prefix.append("--msvc-syntax")
    if static:
        prefix.append("--static")

    def query(option):
        try:
            result = subprocess.run([*prefix, option, *packages], stdin=subprocess.DEVNULL, capture_output=True,
                                     encoding="utf-8", errors="replace", timeout=timeout or 15)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"pkg-config timed out after {error.timeout:g} seconds") from error
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            raise ValueError(f"pkg-config could not resolve {', '.join(packages)}\n{detail}")
        return tuple(shlex.split(result.stdout))

    return query("--cflags"), query("--libs") if link else ()


def split_defines(flags, *, msvc=False):
    prefix = "/D" if msvc else "-D"
    names = []
    remaining = []
    values = iter(flags)
    for flag in values:
        if flag.startswith(prefix):
            definition = flag[len(prefix):] or next(values, "")
            if not definition:
                raise ValueError("pkg-config returned an empty macro definition")
            names.append(definition)
        else:
            remaining.append(flag)
    return names, remaining
