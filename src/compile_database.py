"""Read header parsing settings from a Clang compilation database."""

from ctypes import POINTER, byref, c_char_p, c_int, c_uint, c_void_p
from dataclasses import dataclass
import os
from pathlib import Path

from .header_bindings import _String, _text, load_clang


_PATH_FLAGS = ("-I", "-isystem", "-iquote", "-idirafter", "-F", "-iframework")
_RAW_FLAGS = {"-nostdinc", "-nostdinc++", "-nobuiltininc", "-fshort-wchar", "-fshort-enums",
              "-fsigned-char", "-funsigned-char", "-fms-extensions", "-fms-compatibility"}
_MS_FLAGS = {"/external:I": "-isystem", "/imsvc": "-isystem", "/FI": "-include", "/I": "-I", "/D": "-D", "/U": "-U"}


@dataclass(slots=True)
class CompileSettings:
    flags: tuple[str, ...]
    language: str
    source: Path
    standard: str | None = None
    target: str | None = None
    sysroot: Path | None = None


def _command_settings(directory, path, arguments):
    compiler, *arguments = arguments
    msvc = Path(compiler).stem.lower() in {"cl", "clang-cl"} or "--driver-mode=cl" in arguments
    items = iter(arguments)
    flags = []
    logical = "c" if path.suffix == ".c" else "cpp"
    options = CompileSettings((), logical, path)
    rules = {flag: flag for flag in (*_PATH_FLAGS, "-include", "-imacros", "-D", "-U", "-x",
                                    "-std", "--target", "-target", "--sysroot", "-isysroot")}
    if msvc:
        rules.update(_MS_FLAGS)
        rules["/std:"] = "-std"
    joined = {"-I", "-D", "-U", "-F", *_MS_FLAGS, "/std:"}
    for argument in items:
        if msvc and argument in {"/TC", "/TP"}:
            options.language = "cpp" if argument == "/TP" else "c"
            continue
        if argument in _RAW_FLAGS:
            flags.append(argument)
            continue
        for flag, translated in rules.items():
            if argument == flag:
                value = next(items, "")
            elif argument.startswith(flag + "="):
                value = argument[len(flag) + 1:]
            elif flag in joined and argument.startswith(flag):
                value = argument[len(flag):]
            else:
                continue
            if not value:
                raise ValueError(f"compile command is missing the value for {flag}")
            if translated in _PATH_FLAGS:
                flags.extend((translated, os.fspath((directory / value).absolute())))
            elif translated in {"-include", "-imacros"}:
                candidate = (directory / value).absolute()
                flags.extend((translated, os.fspath(candidate) if candidate.is_file() else value))
            elif translated in {"-D", "-U"}:
                flags.append(translated + value)
            elif translated == "-x":
                if value in {"c", "c-header", "c++", "c++-header"}:
                    options.language = "cpp" if value.startswith("c++") else "c"
            elif translated == "-std":
                options.standard = "c++23" if value == "c++latest" else value
            elif translated in {"--target", "-target"}:
                options.target = value
            else:
                options.sysroot = (directory / value).absolute()
            break
    options.flags = tuple(flags)
    return options


def _api(clang):
    signatures = {
        "CompilationDatabase_fromDirectory": (c_void_p, [c_char_p, POINTER(c_int)]),
        "CompilationDatabase_dispose": (None, [c_void_p]),
        "CompilationDatabase_getCompileCommands": (c_void_p, [c_void_p, c_char_p]),
        "CompilationDatabase_getAllCompileCommands": (c_void_p, [c_void_p]),
        "CompileCommands_dispose": (None, [c_void_p]),
        "CompileCommands_getSize": (c_uint, [c_void_p]),
        "CompileCommands_getCommand": (c_void_p, [c_void_p, c_uint]),
        "CompileCommand_getDirectory": (_String, [c_void_p]),
        "CompileCommand_getFilename": (_String, [c_void_p]),
        "CompileCommand_getNumArgs": (c_uint, [c_void_p]),
        "CompileCommand_getArg": (_String, [c_void_p, c_uint]),
    }
    for name, (result, arguments) in signatures.items():
        try:
            function = getattr(clang, "clang_" + name)
        except AttributeError as error:
            raise ValueError("libclang does not provide the compilation database API") from error
        function.argtypes = arguments
        function.restype = result


def compilation_settings(path, unit=None, *, library=None):
    directory = (path if path.is_dir() else path.parent).absolute()
    if not path.is_dir() and path.name != "compile_commands.json":
        raise ValueError("--compile-db requires a build directory or its compile_commands.json")
    if not (directory / "compile_commands.json").is_file():
        raise ValueError(f"compile_commands.json was not found in {directory}")
    clang = load_clang(library)
    _api(clang)
    error = c_int()
    database = clang.clang_CompilationDatabase_fromDirectory(os.fspath(directory).encode("utf-8"), byref(error))
    if not database:
        raise ValueError(f"could not read the compilation database in {directory}")
    commands = None
    try:
        if unit is None:
            commands = clang.clang_CompilationDatabase_getAllCompileCommands(database)
        else:
            commands = clang.clang_CompilationDatabase_getCompileCommands(database, os.fspath(unit.absolute()).encode("utf-8"))
        count = clang.clang_CompileCommands_getSize(commands) if commands else 0
        if count == 0:
            raise ValueError(f"no compilation command found for {unit or directory}")
        if count > 1:
            if unit is None:
                raise ValueError("the compilation database has multiple entries; choose a source with --compile-unit")
            raise ValueError(f"multiple compile commands for {unit}; select a database for one build configuration")
        command = clang.clang_CompileCommands_getCommand(commands, 0)
        working = directory / _text(clang, clang.clang_CompileCommand_getDirectory(command))
        source = working / _text(clang, clang.clang_CompileCommand_getFilename(command))
        arguments = tuple(_text(clang, clang.clang_CompileCommand_getArg(command, index))
                          for index in range(clang.clang_CompileCommand_getNumArgs(command)))
        if not arguments:
            raise ValueError(f"empty compilation command for {source}")
        return _command_settings(working, source, arguments)
    finally:
        if commands:
            clang.clang_CompileCommands_dispose(commands)
        clang.clang_CompilationDatabase_dispose(database)
