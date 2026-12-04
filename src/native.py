"""Lower the Y instruction stream to C, then compile and link it for x86-64."""

from contextlib import contextmanager, suppress
from errno import EACCES, EAGAIN, EDEADLK
from functools import partial
from hashlib import sha256
from pathlib import Path
import json
import locale
from math import isfinite
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from time import monotonic, sleep

from .artifacts import replace_output
from .ir import (
    Address, DESTINATIONS, GUI_SERVICES, I64_MIN, IRError, JUMPS, MEMORY_SIZE, NETWORK_SERVICES, REGISTERS, TERMINAL_INPUT_SERVICES, THREAD_SERVICES, fits_i64,
    has_indirect_jump, may_write_pc, parse_ir, static_target,
)


WINDOWS = "x86_64-windows"
LINUX = "x86_64-linux"
TARGETS = (WINDOWS, LINUX)
ARITHMETIC = {"ADD": "y_add", "SUB": "y_sub", "MUL": "y_mul",
              "DIV": "y_div", "MOD": "y_mod"}
BITWISE = {"AND": "&", "OR": "|", "XOR": "^"}
COMPARE = {"GREATER": ">", "LESS": "<", "EQUAL": "==", "LE": "<=", "GE": ">="}
OUTPUT = {"OUT": "y_write", "OUTNUM": "y_write_number",
          "ERR": "y_write_error", "ERRNUM": "y_write_error_number"}
OPT_LEVELS = ("0", "1", "2", "3", "s")
RUNTIME = Path(__file__).resolve().parent


class NativeError(Exception):
    """Invalid IR, unsupported target, or a native toolchain failure."""


def constant(value):
    if value == I64_MIN:
        return "INT64_MIN"
    if value < 0:
        return f"(-INT64_C({-value}))"
    return f"INT64_C({value})"


def load(address):
    return f"(*y_cell(y_mem, {address}, y_pc))"


def add(left, right):
    return f"y_add({left}, {right}, y_pc)"


def position(arg):
    if isinstance(arg, int):
        return constant(arg)
    if arg.mode == "%":
        if not arg.index_mode and fits_i64(arg.fixed):
            return constant(arg.fixed)
        address = constant(arg.base)
    else:
        address = add("y_mem[Y_EBP]", constant(arg.base))
        if arg.mode in {"@", "~"}:
            address = load(address)
    object_base = address
    if arg.offset:
        address = add(address, constant(arg.offset))
    if arg.index_mode in {"$", "%", "@"}:
        index_base = {"$": "y_mem[Y_EBP]", "%": "INT64_C(0)", "@": object_base}[arg.index_mode]
        if arg.index_frame is not None:
            index_base = load(add("y_mem[Y_EBP]", constant(arg.index_frame)))
        return (f"y_indexed(y_mem, {address}, {index_base}, {constant(arg.index)}, "
                f"{constant(arg.index_bound)}, {constant(arg.index_scale)}, y_pc)")
    if arg.index_mode == "constant":
        return add(address, constant(arg.index))
    return address


def value(arg):
    address = position(arg)
    if not isinstance(arg, Address):
        return address
    if fixed_cell(arg):
        return f"y_mem[{address}]"
    return load(address)


def fixed_cell(arg):
    return arg.fixed is not None and REGISTERS["ETP"] <= arg.fixed < MEMORY_SIZE


def _relative_slot(arg):
    return isinstance(arg, Address) and arg.mode == "$" and not arg.index_mode


def _lower_zero_frame(instructions):
    """Resolve frame-relative slots when every instruction preserves zero EBP."""
    for name, args in instructions:
        if name in {"CALL", "RET"}:
            return
        if name == "SYS" and args[0] in TERMINAL_INPUT_SERVICES:
            return
        if name not in DESTINATIONS:
            continue
        destination = args[0]
        slot = destination.base + destination.offset if _relative_slot(destination) else destination.fixed
        if name == "SEA" or slot is None or slot == REGISTERS["EBP"]:
            return

    fixed_slots = {}
    for pc, (name, args) in enumerate(instructions):
        if not any(_relative_slot(arg) for arg in args):
            continue
        operands = []
        for arg in args:
            if _relative_slot(arg):
                if arg not in fixed_slots:
                    fixed_slots[arg] = Address("%", arg.base, arg.offset)
                arg = fixed_slots[arg]
            operands.append(arg)
        instructions[pc] = (name, tuple(operands))


def reads_pc(name, args):
    if name == "SYS":
        return args[0] in TERMINAL_INPUT_SERVICES or args[0] == 27
    if static_target(name, args, 0) is not None:
        # No operand load is emitted for an instruction with a known destination.
        return False
    # Indirect addresses can alias the EIP slot, including when loading a pointer.
    if name == "LEA" and isinstance(args[1], Address):
        return True
    return any(isinstance(arg, Address) and arg.fixed in (None, REGISTERS["EIP"])
               for arg in args)


_SEGMENT_SIZE = 512
_SEGMENT_THRESHOLD = 4096
_DISPATCH = (
    "    goto y_dispatch;",
    "y_dispatch:",
    '    if (y_next < 0) y_fail(y_pc, "negative jump target");',
    "    switch (y_next) {",
)
_LOCALS = ("    int64_t y_pc = 0, dst, value, sp;", "    int64_t *cell;")


def _return_value(value, segmented):
    statement = f"return {value};"
    return f"{{ *done = 1; {statement} }}" if segmented else statement


def jump(target, length, finish, segment=None):
    if not fits_i64(target):
        return 'y_fail(y_pc, "integer overflow");'
    if target < 0:
        return 'y_fail(y_pc, "negative jump target");'
    if target >= length:
        return finish
    if segment is not None and not segment[0] <= target < segment[1]:
        return f"return {target};"
    return f"goto y_{target};"


def lower_instruction(name, args, pc, length, finish="return y_finish(0);", *, segment=None):
    target = static_target(name, args, pc)
    if name == "CALL":
        return [f"y_enter_frame(y_mem, {pc + 1}, y_pc);", jump(target, length, finish, segment)]
    if name == "RET":
        return ["y_next = y_return_frame(y_mem, y_pc); goto y_dispatch;"]
    if target == pc + 1:
        return []
    if name in JUMPS:
        if target is None:
            branch = f"y_next = y_add(y_pc, {value(args[0])}, y_pc); goto y_dispatch;"
        else:
            branch = jump(target, length, finish, segment)
        if name == "JMP":
            return [branch]
        flag = int(name == "JPIF")
        return [f"if (y_mem[Y_EFG] == {flag}) {{ {branch} }}"]
    if target is not None:
        return [jump(target, length, finish, segment)]

    if name == "ALLOC":
        return [
            f"value = y_add(y_add(y_mem[Y_EBP], {position(args[0])}, y_pc), 1, y_pc);",
            'if (value >= Y_MEMORY_SIZE) y_fail(y_pc, "stack overflow");',
            "if (value > y_mem[Y_ESP]) y_mem[Y_ESP] = value;",
        ]
    if name == "PUSH":
        return [
            "sp = y_mem[Y_ESP];",
            "cell = y_stack_cell(y_mem, sp, y_pc);",
            f"*cell = {value(args[0])};",
            "y_mem[Y_ESP] = sp + 1;",
        ]
    if name == "FRAME":
        return ["y_push_frame(y_mem, y_pc);"]
    if name == "RF":
        return ["y_mem[Y_EFG] = !y_mem[Y_EFG];"]
    if name == "FLUSH":
        return ["y_flush_stdout();"]
    if name == "CHECKIDX":
        return [f"(void)y_check_index({value(args[0])}, {constant(args[1])}, y_pc);"]
    if name == "CLEAR":
        return [f"y_clear_cells(y_mem, {position(args[0])}, {constant(args[1])}, y_pc);"]
    if name == "NCALL":
        symbol, count = args
        return [
            "value = y_mem[Y_EBP];",
            f"y_mem[Y_EAX] = value >= 0 && value <= Y_MEMORY_SIZE - {count}"
            f" ? y_ext_{symbol}(y_mem + value, {count}) : -1;",
        ]
    if name == "SYS":
        service = args[0]
        if service == 24:
            return ["y_mem[Y_EAX] = y_terminal_call(y_mem);"]
        if service == 112:
            return ["y_mem[Y_EAX] = y_array_move(y_mem);"]
        if service == 115:
            return ["y_mem[Y_EAX] = y_crc32_update(y_mem);"]
        if service == 116:
            return ["y_mem[Y_EAX] = y_array_copy_bytes(y_mem);"]
        if service == 117:
            return ["y_mem[Y_EAX] = y_desktop_call(y_mem);"]
        if service == 118:
            return ["y_mem[Y_EAX] = y_buffer_call(y_mem);"]
        if service == 120:
            return ["y_mem[Y_EAX] = y_packed_file_call(y_mem);"]
        if service == 121:
            return ["y_mem[Y_EAX] = y_packed_socket_call(y_mem);"]
        if service in THREAD_SERVICES:
            return [f"y_mem[Y_EAX] = y_thread_call(y_mem, {service});"]
        if service in GUI_SERVICES:
            return [f"y_mem[Y_EAX] = y_gui_call(y_mem, {service});"]
        if service in TERMINAL_INPUT_SERVICES:
            reader = "y_terminal_read_line" if service == 26 else "y_terminal_read_int"
            return [
                f"y_mem[Y_EAX] = {reader}(y_mem, y_pc);",
                "if (y_mem[Y_EIP] != y_pc) {",
                "    y_next = y_add(y_mem[Y_EIP], 1, y_pc);",
                "    goto y_dispatch;",
                "}",
            ]
        if service == 27:
            return ["y_mem[Y_EAX] = y_terminal_write_text(y_mem, y_pc);"]
        if service in (22, 23):
            helper = "y_argument_call"
        else:
            helper = "y_network_call" if service in NETWORK_SERVICES else "y_system_call"
        return [f"y_mem[Y_EAX] = {helper}(y_mem, {service});"]
    if name in COMPARE:
        left, right = map(value, args)
        code = []
        if all(isinstance(arg, Address) and not fixed_cell(arg) for arg in args):
            code.append(f"value = {left};")
            left = "value"
        code.append(f"y_mem[Y_EFG] = !({left} {COMPARE[name]} {right});")
        return code
    if name in OUTPUT:
        return [f"{OUTPUT[name]}({value(args[0])}, y_pc);"]
    if name == "EXIT":
        return [_return_value(f"y_finish((uint8_t)({value(args[0])}))", segment is not None)]
    if name != "SEA" and not may_write_pc(name, args) and fixed_cell(args[0]):
        code = [f"cell = &y_mem[{position(args[0])}];"]
    else:
        code = [f"dst = {position(args[0])};"]
        if name == "SEA":
            code.append("dst = *y_cell(y_mem, dst, y_pc);")
        code.append("cell = y_cell(y_mem, dst, y_pc);")
    if name == "POP":
        code.extend([
            "sp = y_sub(y_mem[Y_ESP], 1, y_pc);",
            "value = *y_stack_cell(y_mem, sp, y_pc);",
            "y_mem[Y_ESP] = sp;",
        ])
    elif name == "IN":
        code.append("value = y_read(y_pc);")
    elif name == "ADDR":
        address = position(args[1])
        if not fixed_cell(args[1]):
            address = f"y_cell(y_mem, {address}, y_pc) - y_mem"
        code.append(f"value = {address};")
    else:
        right = value(args[1])
        if name == "LEA" and isinstance(args[1], Address):
            right = load(right)
        elif name in ARITHMETIC:
            right = f"{ARITHMETIC[name]}(*cell, {right}, y_pc)"
        elif name in BITWISE:
            right = f"*cell {BITWISE[name]} {right}"
        elif name == "NOT":
            right = f"~{right}"
        code.append(f"value = {right};")
    code.append("*cell = value;")
    if may_write_pc(name, args):
        next_pc = "value" if name == "MOV" else "y_add(value, 1, y_pc)"
        code.append(f"if (dst == Y_EIP) {{ y_next = {next_pc}; goto y_dispatch; }}")
    return code


def reachable_instructions(instructions):
    """Return known reachable PCs, or None if a reachable branch is dynamic."""
    reachable = bytearray(len(instructions))
    pending = [0]
    while pending:
        pc = pending.pop()
        while 0 <= pc < len(instructions) and not reachable[pc]:
            reachable[pc] = 1
            name, args = instructions[pc]
            if name == "EXIT":
                break
            if has_indirect_jump(name, args):
                return None
            target = static_target(name, args, pc)
            if target is None:
                pc += 1
            elif name in {"JPIF", "JPNIF"}:
                pending.append(target)
                pc += 1
            else:
                pc = target
    return reachable


def _open_segment(code, first):
    code.extend([
        f"static int64_t y_segment_{first}(int64_t *y_mem, int64_t y_next, int worker, int *done) {{",
        *_LOCALS,
        *_DISPATCH,
    ])


def _close_segment(code, following, debug):
    if debug:
        code.append('#line 1 "yc-generated.c"')
    code.extend([f"        return {following};", "    default:", "        return y_next;", "    }", "}", ""])


def _segment_router(length, finish):
    functions = ", ".join(f"y_segment_{first}" for first in range(0, length, _SEGMENT_SIZE))
    return [
        "static int64_t y_execute(int64_t *y_mem, int64_t entry, int worker) {",
        "    static int64_t (*const segments[])(int64_t *, int64_t, int, int *) = {",
        f"        {functions}",
        "    };",
        "    int done = 0;",
        '    if (entry < 0) y_fail(0, "negative jump target");',
        f"    while (entry < {length}) {{",
        f"        entry = segments[entry / {_SEGMENT_SIZE}](y_mem, entry, worker, &done);",
        "        if (done) return entry;",
        "    }",
        f"    {finish}",
        "}",
        "",
    ]


def emit_c(ir, *, instructions=None, locations=None, gui_backend="tk"):
    """Translate opcodes at build time. Dispatch is only used for dynamic jumps."""
    if instructions is None:
        try:
            instructions = parse_ir(ir)
        except IRError as error:
            raise NativeError(str(error)) from error
    else:
        # Native lowering rewrites some operands without changing the VM's view.
        instructions = list(instructions)
    # Any entry into trailing NOPs has the same effect as reaching the end.
    logical_length = len(instructions)
    while instructions and instructions[-1][0] == "NOP":
        instructions.pop()
    # A zero-frame rewrite is valid for the main entry when no worker launch
    # is reachable. Keep the original program until that is proven, since a
    # worker can start at any PC with a different EBP.
    launches = [pc for pc, (name, args) in enumerate(instructions)
                if name == "SYS" and args[0] == 64]
    main_instructions = instructions.copy() if launches else instructions
    _lower_zero_frame(main_instructions)
    reachable = reachable_instructions(main_instructions)
    parallel = any(reachable is None or reachable[pc] for pc in launches)
    if parallel:
        reachable = None
    else:
        instructions = main_instructions
    length = len(instructions)
    dispatch = reachable is None
    # Keep C compiler control-flow graphs bounded for large dynamic programs.
    segmented = dispatch and length >= _SEGMENT_THRESHOLD
    helper_entry = parallel or segmented
    live = range(length) if dispatch else [pc for pc in range(length) if reachable[pc]]
    labels = {
        target for pc in live
        if (target := static_target(*instructions[pc], pc)) is not None and 0 <= target < length
        and (not segmented or pc // _SEGMENT_SIZE == target // _SEGMENT_SIZE)
    }
    argv = any(instructions[pc][0] == "SYS" and instructions[pc][1][0] in (22, 23) for pc in live)
    gui = any(instructions[pc][0] == "SYS"
              and instructions[pc][1][0] in GUI_SERVICES
              for pc in live)
    source_rows = []
    for pc, (path, line) in sorted((locations or {}).items()):
        if not 1 <= line <= 2_147_483_647:
            raise NativeError("native debug line is outside the C toolchain's range")
        literal = json.dumps(path, ensure_ascii=False).replace("?", r"\?")
        source_rows.append((pc, (literal, line)))
    # Reuse temporaries so unoptimized builds need a fixed-size C stack frame.
    initialization = ["    y_io_init();"]
    if source_rows:
        initialization.append("    y_init_source_locations(y_sources, sizeof y_sources / sizeof y_sources[0]);")
    if argv:
        initialization.append("    y_args_init(argc, argv);")
    if gui:
        script = (RUNTIME / "gui_commands.tcl").read_text(encoding="utf-8") if gui_backend == "tk" else ""
        initialization.append(f'    y_gui_init(argc > 0 ? argv[0] : "", {json.dumps(script)});')
    main = "int main(int argc, char **argv) {" if argv or gui else "int main(void) {"
    storage = ["    static int64_t memory[Y_MEMORY_SIZE - Y_ETP];",
               "    int64_t *y_mem = memory - Y_ETP;"]
    if not parallel and any(instructions[pc][0] == "SYS"
                            and instructions[pc][1][0] in THREAD_SERVICES
                            for pc in live):
        initialization.append(f"    y_threads_init(0, {length});")
    code = ['#include "native_runtime.h"', ""]
    if source_rows:
        code.append("static const YSourceLocation y_sources[] = {")
        code.extend(f"    {{{pc}, {line}, {path}}}," for pc, (path, line) in source_rows)
        code.extend(["};", ""])
    extension_symbols = sorted({instructions[pc][1][0] for pc in live if instructions[pc][0] == "NCALL"})
    code.extend(f"extern int64_t y_ext_{symbol}(const int64_t *, int64_t);" for symbol in extension_symbols)
    if not segmented:
        if parallel:
            code.append("static int64_t y_execute(int64_t *y_mem, int64_t entry, int worker) {")
        else:
            code.extend([main, *storage])
        code.extend(_LOCALS)
        if dispatch:
            code.append("    int64_t y_next = entry;" if parallel else "    int64_t y_next = 0;")
        if not parallel:
            code.extend(initialization)
        if dispatch:
            code.extend(_DISPATCH)
    result = "worker ? y_mem[Y_EAX] : y_finish(0)" if helper_entry else "y_finish(0)"
    finish = _return_value(result, segmented)
    segment = None
    source_points = iter(source_rows)
    upcoming = next(source_points, None)
    location = None
    for pc in live:
        if segmented and pc % _SEGMENT_SIZE == 0:
            if pc:
                _close_segment(code, pc, locations)
            _open_segment(code, pc)
            segment = pc, min(pc + _SEGMENT_SIZE, length)
        while upcoming is not None and upcoming[0] <= pc:
            _, location = upcoming
            upcoming = next(source_points, None)
        name, args = instructions[pc]
        if dispatch:
            code.append(f"    case {pc}:")
        if pc in labels:
            code.append(f"    y_{pc}:")
        # Adjacent labels enter the same executable block. Keep individual IR
        # positions addressable without generating an assignment for each NOP.
        if name == "NOP":
            continue
        lowered = lower_instruction(name, args, pc, length, finish, segment=segment)
        materialize_pc = reads_pc(name, args)
        if materialize_pc or any("y_pc" in line for line in lowered):
            lowered.insert(0, f"y_pc = {pc};")
        if materialize_pc:
            lowered.insert(1, "y_mem[Y_EIP] = y_pc;")
        if location is not None and lowered:
            escaped, line = location
            code.extend([f"#line {line} {escaped}", "        " + " ".join(lowered)])
        else:
            code.extend(f"        {line}" for line in lowered)
    if segmented:
        _close_segment(code, length, locations)
        code.extend(_segment_router(length, _return_value(result, False)))
    else:
        if locations:
            code.append('#line 1 "yc-generated.c"')
        if dispatch:
            code.extend(["    default:", f"        {finish}", "    }"])
        else:
            code.append("    return y_finish(0);")
        code.extend(["}", ""])
    if helper_entry:
        if parallel:
            initialization.append(f"    y_threads_init(y_execute, {logical_length});")
        code.extend([main, *storage, *initialization,
                     "    return (int)y_execute(y_mem, 0, 0);", "}", ""])
    return "\n".join(code)


def host_target():
    systems = {"win32": WINDOWS, "linux": LINUX}
    if sys.platform in systems and platform.machine().lower() in {"amd64", "x86_64"}:
        return systems[sys.platform]
    raise NativeError("native target requires x86-64 Windows or Linux; select an explicit target")


def compiler_command(target, compiler, *, dynamic_linux=False):
    try:
        same_host = target == host_target()
    except NativeError:
        same_host = False
    executable = compiler or os.environ.get("Y_CC")
    if not executable:
        candidates = ["cc", "gcc", "clang"] if same_host else []
        if target == WINDOWS and sys.platform != "win32":
            candidates.insert(0, "x86_64-w64-mingw32-gcc")
        executable = next((found for name in [*candidates, "zig"]
                           if (found := shutil.which(name))), None)
    if not executable:
        raise NativeError("no C toolchain found; install Zig or set --cc to a target C compiler")
    if Path(executable).stem.lower() == "zig":
        linux = "x86_64-linux-gnu" if dynamic_linux else "x86_64-linux-musl"
        triple = {WINDOWS: "x86_64-windows-gnu", LINUX: linux}[target]
        command = [executable, "cc", "-target", triple]
        if target == LINUX and not dynamic_linux:
            command.append("-static")
        return command
    return [executable, "-m64"]


def _uint(data, start, size):
    return int.from_bytes(data[start:start + size], "little")


def _windows_executable(binary, header, size, subsystem):
    if len(header) != 64 or not header.startswith(b"MZ"):
        return False
    offset = _uint(header, 60, 4)
    if not 64 <= offset <= size - 94:
        return False
    binary.seek(offset)
    pe = binary.read(94)
    if not pe.startswith(b"PE\0\0\x64\x86") or _uint(pe, 22, 2) & 0x2002 != 0x0002:
        return False
    optional_size = _uint(pe, 20, 2)
    sections = _uint(pe, 6, 2)
    table = offset + 24 + optional_size
    entry = _uint(pe, 40, 4)
    if (optional_size < 70 or sections == 0 or table + sections * 40 > size
            or pe[24:26] != b"\x0b\x02" or _uint(pe, 92, 2) != subsystem or not entry):
        return False
    binary.seek(table)
    for _ in range(sections):
        section = binary.read(40)
        raw_size = _uint(section, 16, 4)
        raw_start = _uint(section, 20, 4)
        if (_uint(section, 36, 4) & 0x20000000
                and 0 <= entry - _uint(section, 12, 4) < raw_size
                and raw_start > 0 and raw_start + raw_size <= size):
            return True
    return False


def _linux_executable(binary, header, size):
    if (len(header) != 64 or not header.startswith(b"\x7fELF\x02\x01\x01")
            or _uint(header, 16, 2) not in (2, 3)  # EXEC or PIE
            or header[18:24] != b"\x3e\0\x01\0\0\0"):
        return False
    entry = _uint(header, 24, 8)
    table = _uint(header, 32, 8)
    count = _uint(header, 56, 2)
    if (not entry or table < 64 or not count or table + count * 56 > size
            or _uint(header, 52, 2) != 64 or _uint(header, 54, 2) != 56):
        return False
    binary.seek(table)
    for _ in range(count):
        segment = binary.read(56)
        start = _uint(segment, 8, 8)
        length = _uint(segment, 32, 8)
        if (_uint(segment, 0, 4) == 1 and _uint(segment, 4, 4) & 1  # executable PT_LOAD
                and 0 <= entry - _uint(segment, 16, 8) < length
                and length <= _uint(segment, 40, 8) and start + length <= size):
            return True
    return False


def check_executable(path, target, *, windows_gui=False):
    windows = partial(_windows_executable, subsystem=2 if windows_gui else 3)
    validators = {WINDOWS: windows, LINUX: _linux_executable}
    validator = validators.get(target)
    with path.open("rb") as binary:
        valid = validator and validator(binary, binary.read(64), os.fstat(binary.fileno()).st_size)
    if not valid:
        raise NativeError(f"the toolchain did not produce a {target} executable; select a target compiler or Zig")


def _run_toolchain(arguments, *, timeout, stdin):
    if timeout is None or os.name != "posix":
        return subprocess.run(arguments, input=stdin, capture_output=True, check=False, timeout=timeout)
    pipe = subprocess.PIPE
    with subprocess.Popen(arguments, stdin=pipe if stdin is not None else None,
                          stdout=pipe, stderr=pipe, start_new_session=True) as process:
        try:
            output, errors = process.communicate(stdin, timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            # A driver may have spawned assembler and compiler children.
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            raise
        return subprocess.CompletedProcess(arguments, process.returncode, output, errors)


def run_compiler(arguments, *, timeout=None, stdin=None):
    try:
        result = _run_toolchain(arguments, timeout=timeout, stdin=stdin)
    except subprocess.TimeoutExpired as error:
        raise NativeError(f"C toolchain timed out after {error.timeout:g} seconds") from error
    except OSError as error:
        raise NativeError(f"could not start C toolchain: {error}") from error
    if result.returncode:
        diagnostic = result.stderr.strip() or result.stdout.strip()
        try:
            detail = diagnostic.decode("utf-8")
        except UnicodeDecodeError:
            detail = diagnostic.decode(locale.getpreferredencoding(False), errors="replace")
        raise NativeError(f"C toolchain failed ({result.returncode})\n{detail}")
    return result.stdout


def runtime_cache_key(command, target, source):
    # Include paths and system headers are already represented in preprocessed bytes.
    executable = Path(command[0]).resolve()
    info = executable.stat()
    configuration = [command, target, str(executable), info.st_size, info.st_mtime_ns,
                     info.st_ctime_ns, info.st_dev, info.st_ino, sorted(os.environ.items())]
    if "-g" in command:
        # Relative source positions are interpreted in the compilation directory.
        configuration.append(os.getcwd())
    fingerprint = json.dumps(configuration).encode("utf-8")
    digest = sha256(b"y-runtime-object-v2\0")
    digest.update(fingerprint)
    digest.update(b"\0")
    digest.update(source)
    return digest.hexdigest()


def read_cached_object(path):
    try:
        entry = path.read_bytes()
    except OSError:
        return None
    obj = entry[32:]
    return obj if obj and sha256(obj).digest() == entry[:32] else None


def save_cached_object(path, obj):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".runtime-", dir=path.parent) as temporary:
            pending = Path(temporary) / "object"
            pending.write_bytes(sha256(obj).digest() + obj)
            os.replace(pending, path)
    except OSError:
        # An unavailable cache should not prevent a build.
        pass


def _lock_file(handle):
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


_PROCESS_LOCKS = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


def _process_cache_lock(path):
    """Serialize cache misses between threads that share one process."""
    key = os.path.normcase(os.path.abspath(str(path)))
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(key)
        if lock is None:
            lock = _PROCESS_LOCKS[key] = threading.RLock()
        return lock


@contextmanager
def cache_entry_lock(path):
    """Coordinate cache misses across threads and processes.

    Advisory file locks are per process on Windows, so two threads of one
    interpreter would both win the lock and compile the same object twice.
    A process-local lock is taken first to keep single-flight inside the
    process, then the file lock coordinates separate processes.
    """
    with _process_cache_lock(path):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = path.with_suffix(".lock").open("a+b")
        except OSError:
            yield
            return
        with lock:
            deadline = monotonic() + 30
            while True:
                try:
                    _lock_file(lock)
                    break
                except OSError as error:
                    remaining = deadline - monotonic()
                    if error.errno not in (EACCES, EAGAIN, EDEADLK) or remaining <= 0:
                        break
                    sleep(min(0.05, remaining))
            yield


def cached_runtime(command, target, runtime, staging, cache_dir, *, preprocessor_flags=(),
                   execute=None, source_text=None):
    if execute is None:
        execute = run_compiler
    if source_text is None:
        source = execute([*command, "-E", *preprocessor_flags, str(runtime)])
    else:
        source = execute([*command, "-E", *preprocessor_flags, "-x", "c", "-"],
                         stdin=source_text.encode("utf-8"))
    unit = Path(runtime).stem
    obj = staging / (unit + (".obj" if target == WINDOWS else ".o"))
    cache = Path(cache_dir) / f"{runtime_cache_key(command, target, source)}.bin"
    data = read_cached_object(cache)
    if data is None:
        with cache_entry_lock(cache):
            data = read_cached_object(cache)
            if data is None:
                prepared = staging / (unit + ".i")
                prepared.write_bytes(source)
                execute([*command, "-c", str(prepared), "-o", str(obj)])
                save_cached_object(cache, obj.read_bytes())
                return obj
    obj.write_bytes(data)
    return obj


def build(ir, target, output, compiler=None, *, opt_level="2", cache_dir=None, instructions=None,
          compiler_timeout=None, native_debug=False, locations=None, windows_gui=False,
          native_sources=(), native_libraries=(), gui_backend="tk"):
    if target not in TARGETS:
        raise NativeError(f"unsupported target {target!r}")
    if opt_level not in OPT_LEVELS:
        raise NativeError(f"unsupported optimization level {opt_level!r}")
    if windows_gui and target != WINDOWS:
        raise NativeError("the Windows GUI subsystem requires a Windows target")
    if gui_backend not in {"tk", "win32"} or (gui_backend == "win32" and target != WINDOWS):
        raise NativeError("the Win32 widget backend requires a Windows target")
    if compiler_timeout is not None and (not isfinite(compiler_timeout) or compiler_timeout <= 0):
        raise NativeError("C toolchain timeout must be positive and finite")
    execute = (run_compiler if compiler_timeout is None
               else partial(run_compiler, timeout=compiler_timeout))
    source = emit_c(ir, instructions=instructions, locations=locations if native_debug else None,
                    gui_backend=gui_backend)
    gui = " = y_gui_call(" in source
    win32_widgets = gui and gui_backend == "win32"
    threads = " = y_thread_call(" in source
    command = (compiler_command(target, compiler, dynamic_linux=True) if gui or native_libraries
               else compiler_command(target, compiler))
    uses_zig = Path(command[0]).stem.lower() == "zig"
    cache_dir = cache_dir or os.environ.get("Y_CACHE_DIR")
    if cache_dir and not uses_zig:
        # Resolve a bare tool name once so the cache keys the same executable we run.
        executable = shutil.which(command[0])
        if executable is None:
            raise NativeError(f"could not start C toolchain: {command[0]!r} not found")
        command[0] = str(Path(executable).absolute())
    else:
        cache_dir = None
    command.extend(["-std=c11", f"-O{opt_level}", "-I", str(RUNTIME)])
    if win32_widgets:
        command.append("-DY_WIN32_WIDGETS")
    if native_debug:
        # The staged executable is published on its own, so keep PE line tables in it.
        command.append("-gdwarf" if target == WINDOWS and uses_zig else "-g")
    if threads and target == LINUX:
        command.append("-pthread")
    output = Path(output).resolve()
    native_sources = tuple(Path(path).resolve() for path in native_sources)
    for path in native_sources:
        if path.suffix.lower() != ".c" or not path.is_file():
            raise NativeError(f"native extension source must be a C file: {path}")
        if path == output:
            raise NativeError(f"native output would overwrite extension source: {path}")
    for name in native_libraries:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", name):
            raise NativeError(f"invalid native library name {name!r}")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Stage the link beside the final output so a failed build cannot replace it.
    with tempfile.TemporaryDirectory(prefix=".y-build-", dir=output.parent) as staging:
        c_path = Path(staging) / "program.c"
        c_path.write_text(source, encoding="utf-8")
        binary = Path(staging) / ("program.exe" if target == WINDOWS else "program")
        units = [RUNTIME / "native_runtime.c"]
        packed_file = " = y_packed_file_call(" in source
        packed_socket = " = y_packed_socket_call(" in source
        desktop = " = y_desktop_call(" in source
        if " = y_system_call(" in source or packed_file:
            units.append(RUNTIME / "native_system.c")
        network = " = y_network_call(" in source or packed_socket
        arguments = " = y_argument_call(" in source
        if network:
            units.append(RUNTIME / "native_network.c")
        if gui:
            units.append(RUNTIME / "native_gui.c")
        if win32_widgets:
            units.append(RUNTIME / "native_gui_win32.c")
        if " = y_buffer_call(" in source or packed_file or packed_socket or desktop:
            units.append(RUNTIME / "native_buffer.c")
        if packed_file:
            units.append(RUNTIME / "native_buffer_file.c")
        if packed_socket:
            units.append(RUNTIME / "native_buffer_socket.c")
        if desktop:
            units.append(RUNTIME / "native_desktop.c")
        if threads:
            units.append(RUNTIME / "native_threads.c")
        if arguments:
            units.append(RUNTIME / "native_args.c")
        program = c_path
        if cache_dir:
            staging = Path(staging)
            units = [cached_runtime(command, target, unit, staging, cache_dir, execute=execute)
                     for unit in units]
            if native_debug:
                # Reading from stdin keeps the generated filename stable and preserves user #line markers.
                program = cached_runtime(command, target, c_path, staging, cache_dir,
                                         execute=execute, source_text=source)
            else:
                program = cached_runtime(command, target, c_path, staging, cache_dir,
                                         preprocessor_flags=("-P",), execute=execute)
        link_options = ["-s"] if opt_level == "s" and not native_debug else []
        if gui and target == LINUX:
            link_options.append("-ldl")
        if target == WINDOWS:
            if windows_gui:
                link_options.append("-Wl,--subsystem,windows")
            if network:
                link_options.append("-lws2_32")
            if arguments:
                link_options.append("-lshell32")
            if desktop or win32_widgets:
                link_options.extend(("-luser32", "-lgdi32"))
            if win32_widgets:
                link_options.extend(("-lcomctl32", "-lcomdlg32", "-lole32", "-lwindowscodecs", "-luuid"))
        link_options.extend("-l" + name for name in native_libraries)
        execute([*command, str(program), *map(str, units), *map(str, native_sources),
                 *link_options, "-o", str(binary)])
        check_executable(binary, target, windows_gui=windows_gui)
        replace_output(binary, output)
    return output
