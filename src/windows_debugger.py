"""Set CDB breakpoints by resolving source lines in a generated PDB."""

import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import re
from threading import Lock

from .native import windows_entry_point


_SYMBOL_OPTIONS = 0x00000010 | 0x00000400  # Load line data and require matching symbols.
_SYMBOL_LOCK = Lock()
_STOP = b"Y_SOURCE_BREAKPOINT "
_EXIT = re.compile(rb"^Last event: .* Exit process .*\bcode (?:0x)?([0-9a-fA-F]+)\b")


class _Line(C.Structure):
    _fields_ = [("size", W.DWORD), ("key", C.c_void_p), ("number", W.DWORD),
                ("file", W.LPWSTR), ("address", C.c_uint64)]


def _debug_help():
    library = C.WinDLL("dbghelp.dll", winmode=0x00000800, use_last_error=True)
    signatures = {
        "SymGetOptions": (W.DWORD, ()),
        "SymSetOptions": (W.DWORD, (W.DWORD,)),
        "SymInitializeW": (W.BOOL, (W.HANDLE, W.LPCWSTR, W.BOOL)),
        "SymLoadModuleExW": (C.c_uint64, (W.HANDLE, W.HANDLE, W.LPCWSTR, W.LPCWSTR, C.c_uint64,
                                         W.DWORD, C.c_void_p, W.DWORD)),
        "SymGetLineFromNameW64": (W.BOOL, (W.HANDLE, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                                          C.POINTER(W.LONG), C.POINTER(_Line))),
        "SymCleanup": (W.BOOL, (W.HANDLE,)),
    }
    for name, (result, parameters) in signatures.items():
        function = getattr(library, name)
        function.restype = result
        function.argtypes = parameters
    return library


def _breakpoint_offsets(executable, breakpoints):
    pdb = executable.with_name(executable.name + ".pdb")
    if not pdb.is_file():
        raise ValueError("CDB source breakpoints require a PDB; build with MSVC or use GDB for DWARF")
    entry = windows_entry_point(executable)
    symbols = _debug_help()
    identity = C.c_char()
    handle = C.cast(C.pointer(identity), W.HANDLE)
    options = symbols.SymGetOptions()
    symbols.SymSetOptions(_SYMBOL_OPTIONS)
    try:
        if not symbols.SymInitializeW(handle, str(executable.parent), False):
            raise OSError("could not initialize Windows debug symbols")
        try:
            module = "y_program"
            base = symbols.SymLoadModuleExW(handle, None, str(executable), module, 0, 0, None, 0)
            if not base:
                raise OSError(f"could not open the debug symbols for {executable.name}")
            offsets = []
            for source, number in breakpoints:
                line = _Line(size=C.sizeof(_Line))
                displacement = W.LONG()
                found = symbols.SymGetLineFromNameW64(handle, module, str(source), number,
                                                    C.byref(displacement), C.byref(line))
                if not found or line.number != number or not line.file or Path(line.file).resolve() != source:
                    raise ValueError(f"the PDB has no instruction for {source}:{number}")
                offsets.append(line.address - base - entry)
            return offsets
        finally:
            symbols.SymCleanup(handle)
    finally:
        symbols.SymSetOptions(options)


def command(debugger, executable, program_args, breakpoints, *, batch):
    with _SYMBOL_LOCK:
        offsets = _breakpoint_offsets(executable, breakpoints) if breakpoints else ()
    script = executable.with_suffix(".cdb")
    log = executable.with_suffix(".log")
    launch = [debugger, "-lines", "-cf", str(script)]
    commands = []
    for index, (offset, (source, line)) in enumerate(zip(offsets, breakpoints, strict=True), 1):
        print(f"Y breakpoint {index} at {source}:{line}", flush=True)
        breakpoint = f"bp @$exentry{offset:+#x}"
        if batch:
            breakpoint += f' ".echo {_STOP.decode("ascii")}{index};kb;q"'
        commands.append(breakpoint)
    if batch:
        launch.extend(("-logo", str(log)))
        commands.extend(("g", ".lastevent", "q"))
    script.write_text("".join(line + "\n" for line in commands), encoding="ascii", newline="")
    return [*launch, str(executable), *program_args], log


def batch_status(log, breakpoints):
    exit_code = None
    with log.open("rb") as source:
        for line in source:
            line = line.strip()
            if line.startswith(_STOP) and (index := line[len(_STOP):]).isdigit():
                number = int(index)
                if 1 <= number <= len(breakpoints):
                    path, location = breakpoints[number - 1]
                    print(f"Stopped at {path}:{location}")
                    return 0
            if match := _EXIT.search(line):
                exit_code = int(match[1], 16)
    if breakpoints:
        raise ValueError("the program exited or stopped before reaching a requested source breakpoint")
    if exit_code is None:
        raise ValueError("the program stopped before it exited")
    return exit_code
