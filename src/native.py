"""Lower the Y instruction stream to C, then compile and link it for x86-64."""

from contextlib import contextmanager, suppress
from errno import EACCES, EAGAIN, EDEADLK
from functools import partial
from hashlib import file_digest, sha256
from pathlib import Path
import json
import locale
from math import isfinite
import os
import platform
import re
import selectors
import shutil
import signal
import subprocess
import sys
from time import monotonic, sleep

from .artifacts import is_windows_reserved, replace_output, work_directory
from .pkg_config import package_flags, split_defines
from .msvc import discover_msvc
from .foreign import (
    CPP_FEATURE_MINIMUM, LITERAL_TEXT_PARAMETERS, MEMBER_OPERATIONS, MEMORY_PARAMETERS, MUTABLE_TEXT, SPANS,
    TEXT_PARAMETERS, cpp_binding_features, emit_cpp_imports, native_declaration,
    native_parameters,
    located_native_wrapper, native_type, record_operations, scalar_range_test, variant_switch,
)
from .foreign_types import (
    ForeignBitField, ForeignBuffer, ForeignCallback, ForeignContainer, ForeignObjectReference, ForeignRecord, ForeignReference,
    ForeignScalar, ForeignSharedPointer, ForeignUniquePointer,
)
from .ir import (
    Address, BYTE_SPAN_OPERATIONS, DESTINATIONS, DYNAMIC_TEXT_OPERATIONS,
    F64_BINARY, F64_COMPARISONS, F64_MATH_BINARY, F64_MATH_UNARY,
    F64_UNARY,
    ATOMIC_WRITE_SERVICES, GUI_SERVICES, HOST_ATOMIC_WRITE_BYTES, HOST_ATOMIC_WRITE_TEXT,
    HOST_ARGUMENT_TEXT, HOST_DECODE_BYTES, HOST_DIRECTORY_CREATE_TEXT, HOST_DIRECTORY_OPEN_TEXT, HOST_DIRECTORY_READ_TEXT,
    HOST_FILE_INFO_TEXT, HOST_PROCESS_RUN, HOST_HTTP_OPEN, HOST_HTTP_READ, HOST_HTTP_CLOSE, HOST_HTTP_HEADER, HOST_FILE_OPEN_TEXT, HOST_FILE_READ_LINE_TEXT, HOST_FILE_WRITE_TEXT, I64_MIN, IRError,
    HOST_FILE_REPLACE_TEXT, HOST_FILE_UNLINK_TEXT, HOST_WORKING_DIRECTORY_TEXT, UTF8_HOST_SERVICES,
    HOST_APPEND_UTF8_BYTES, HOST_PARSE_REAL_TEXT, HOST_STDIN_READ_LINE_TEXT,
    JUMPS, MEMORY_SIZE, NETWORK_SERVICES, REGISTERS, TERMINAL_INPUT_SERVICES, TEXT_OPERATIONS, THREAD_SERVICES, fits_i64,
    has_indirect_jump, may_write_pc, parse_ir, read_native_constants, read_native_cpp_features, read_native_headers,
    static_target,
)
from .targets import (
    CPP_STANDARDS, LINUX, LINUX_ARM64, LINUX_LIBCS, LINUX_TARGETS, NATIVE_SANITIZERS, OPT_LEVELS, TARGETS, WINDOWS,
)


NATIVE_ABIS = {WINDOWS: ("msvc", "gnu"), **{target: ("gnu", "musl") for target in LINUX_TARGETS}}
ABI_TARGETS = {f"{target}-{abi}": target for target, abis in NATIVE_ABIS.items() for abi in abis}
ARITHMETIC = {"ADD": "y_add", "SUB": "y_sub", "MUL": "y_mul",
              "DIV": "y_div", "MOD": "y_mod"}
BITWISE = {"AND": "&", "OR": "|", "XOR": "^"}
COMPARE = {"GREATER": ">", "LESS": "<", "EQUAL": "==", "LE": "<=", "GE": ">="}
OUTPUT = {"OUT": "y_write", "OUTNUM": "y_write_number", "OUTF64": "y_write_float64",
          "ERR": "y_write_error", "ERRNUM": "y_write_error_number"}
FLOAT_BINARY = F64_BINARY.keys() | F64_MATH_BINARY.keys()
FLOAT_VALUES = FLOAT_BINARY | F64_UNARY
FLOAT_OPERATIONS = FLOAT_VALUES | F64_COMPARISONS.keys()
_FLOAT_UNARY_FUNCTIONS = {
    "FNEG": "y_f64_neg", "FSQRT": "y_f64_sqrt", "I2F": "y_f64_from_int", "F2I": "y_f64_to_int",
    "F64TOF32": "y_f64_to_f32_bits", "F32TOF64": "y_f64_from_f32_bits",
}
RUNTIME = Path(__file__).resolve().with_name("runtime")


class NativeError(Exception):
    """Invalid IR, unsupported target, or a native toolchain failure."""


class _CompilerUnavailable(NativeError):
    pass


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
        if name in {"CALL", "CALLI", "RET"}:
            return
        if name == "HOST" and args[0] in TERMINAL_INPUT_SERVICES:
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
    if name == "HOST":
        return args[0] in TERMINAL_INPUT_SERVICES or args[0] == 27
    if name == "FCALL":
        return args[0].has_callbacks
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
_MSVC_SEGMENT_SIZE = 256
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


def foreign_scalar_guard(kind, cell, location, *, fail="y_fail_foreign(y_mem, y_pc, "):
    condition = scalar_range_test(kind, cell)
    if condition is None:
        return None
    if isinstance(kind, ForeignScalar):
        kind = f"{kind.native_type} ({kind.scalar})"
    elif isinstance(kind, ForeignBitField):
        kind = f"{kind.bits}-bit field ({kind.scalar})"
    return (f"if ({condition})"
            f' {fail}"foreign {location} out of range for {kind}");')


def foreign_record_guards(record, cell, location):
    def check_member(kind, field, offset):
        name = re.sub(r"\[y_ffi_item_\d+\]", "[]", field[1:])
        guard = foreign_scalar_guard(kind, f"y_mem[{cell} + {offset}]", f"{location} field {name}")
        return [guard] if guard else []

    def check_optional(kind, field, offset, visit_payload):
        present = check_member("bool", f"{field}.present", offset)
        fields = visit_payload(f"{field}.value")
        if fields:
            present.extend((f"if (y_mem[{cell} + {offset}]) {{",
                            *("    " + line for line in fields), "}"))
        return present

    def check_variant(kind, field, offset, alternatives):
        if kind.expected:
            return [*check_member("bool", f"{field}.present", offset),
                    *variant_switch(f"!y_mem[{cell} + {offset}]", alternatives)]
        name = re.sub(r"\[y_ffi_item_\d+\]", "[]", f"{field}.index"[1:])
        index = f"y_mem[{cell} + {offset}]"
        return [
            f"if ({index} < 0 || {index} >= {len(alternatives)})"
            f' y_fail_foreign(y_mem, y_pc, "foreign {location} field {name} is not a valid variant index");',
            *variant_switch(index, alternatives),
        ]

    return record_operations(record, check_member, optional=check_optional, variant=check_variant)


def foreign_buffer_overlap_guards(views):
    code = []
    for index, (address, count, kind) in enumerate(views):
        for other_address, other_count, other_kind in views[:index]:
            buffer = isinstance(kind, ForeignBuffer)
            other_buffer = isinstance(other_kind, ForeignBuffer)
            container = isinstance(kind, ForeignContainer)
            other_container = isinstance(other_kind, ForeignContainer)
            mutable_container = (container and kind.writable) or (other_container and other_kind.writable)
            mutable_text = kind in MUTABLE_TEXT or other_kind in MUTABLE_TEXT
            sequence = container or other_container or kind == "sequence result" or other_kind == "sequence result"
            if sequence and not (mutable_container or mutable_text):
                continue
            if not (buffer or other_buffer or mutable_container or mutable_text):
                continue
            matching_storage = (buffer and other_buffer and kind.element == other_kind.element) or (
                container and other_container and kind.shares_storage_with(other_kind)
            ) or (mutable_text and kind == other_kind)
            incompatible = (f" && ({address} != {other_address} || {count} != {other_count})"
                            if matching_storage else "")
            code.append(f"if ({count} && {other_count} && {address} < {other_address} + {other_count}"
                        f" && {other_address} < {address} + {count}{incompatible})"
                        ' y_fail_foreign(y_mem, y_pc, "overlapping foreign buffers must share type, address and length");')
    return code


def _lower_text_instruction(name, args, pc, operand, *, accumulator, secondary, condition, location):
    if name == "TEXT":
        return [f"{accumulator} = {pc + 1 if args[0].utf8 else 0};"]
    first = operand(args[0])
    if name == "TVALID":
        return [f"{{ YTextView validated; {accumulator} = y_lookup_text({first}, &validated); }}"]
    if name == "TDECIMAL":
        return [f"{accumulator} = y_owned_text_decimal({first});"]
    if name == "TCLAIM":
        return [f"{accumulator} = y_owned_text_claim({first});"]
    if name == "TCLOSE":
        return [f"y_owned_text_close({first});"]
    if name == "THOLD":
        return [f"{{ int64_t owner = {operand(args[1])};",
                f'    if (owner == -3) y_fail({location}, "text slice step cannot be zero");',
                f'    if (owner == -2) y_fail({location}, "text index is out of bounds");',
                f'    if (owner < 0) y_fail({location}, "could not allocate text");',
                f'    if (!y_owned_text_hold(&({first}), owner)) y_fail({location}, "invalid owned text");',
                f"    {accumulator} = -owner;", "}"]
    if name == "TDROP":
        return [f"y_owned_text_drop(&({first}));"]
    if name == "TVIEW":
        return [f"{{ int64_t owner = {first};", "    YTextView validated;",
                f'    if (!y_owned_text_view(owner, &validated)) y_fail({location}, "invalid owned text");',
                f"    {accumulator} = -owner;", "}"]
    text = f"y_text_value({first}, {location})"
    if name == "TASSERT":
        return [f"y_fail_assert({location}, {text});"]
    if name in {"TFORMAT", "TFOUT"}:
        count = args[2]
        formatter = "y_format_text" if name == "TFORMAT" else "y_print_text_format"
        source = "" if name == "TFORMAT" else f", {location}"
        return [f"{{ int64_t start = {operand(args[1])};",
                f'    if (start < 0 || start > Y_MEMORY_SIZE - {count * 2}) '
                f'y_fail({location}, "format arguments are outside Y memory");',
                f"    {accumulator} = {formatter}({text}, y_mem + start, {count}, y_lookup_text{source});", "}"]
    if name == "TSTEP":
        return [f"{{ YTextView view = {text};", f"    int64_t cursor = {operand(args[1])};",
                "    uint32_t point;",
                "    int width = cursor < 0 ? 0 : y_decode_utf8_point(view.data, (size_t)cursor, view.bytes, &point);",
                f'    if (!width) y_fail({location}, "invalid UTF-8 iteration position");',
                f"    {secondary} = cursor + width;", f"    {accumulator} = point;", "}"]
    if name == "TREPEAT":
        return [f"{accumulator} = y_owned_text_repeat({text}, {operand(args[1])});"]
    if name == "TSLICE":
        return [f"{accumulator} = y_owned_text_slice({text}, {operand(args[1])}, {operand(args[2])});"]
    if name == "TSTRIDE":
        bounds = ", ".join(map(operand, args[1:]))
        return [f"{accumulator} = y_owned_text_stride({text}, {bounds});"]
    if name == "TSPLIT":
        separator = f"y_text_value({operand(args[1])}, {location})"
        remainder = operand(args[3]) if len(args) == 4 else "0"
        return [f"{accumulator} = y_split_text({text}, {separator}, {operand(args[2])}, {remainder}, &{secondary});"]
    if name == "TSPLITWS":
        return [f"{accumulator} = y_split_space({text}, {operand(args[1])}, {operand(args[2])}, &{secondary});"]
    if name == "TSPLITLN":
        return [f"{accumulator} = y_split_line({text}, {operand(args[1])}, {operand(args[2])}, &{secondary});"]
    if name == "TREPLACE":
        old = f"y_text_value({operand(args[1])}, {location})"
        replacement = f"y_text_value({operand(args[2])}, {location})"
        return [f"{accumulator} = y_replace_text({text}, {old}, {replacement}, {operand(args[3])});"]
    if name == "TTRIM":
        return [f"{accumulator} = y_owned_text_trim({text});"]
    if name == "TSTRIP":
        edges = operand(args[1])
        if len(args) == 2:
            return [f"{accumulator} = y_owned_text_strip({text}, {edges}, NULL);"]
        mask = f"y_text_value({operand(args[2])}, {location})"
        return [f"{{ YTextView mask = {mask};",
                f"    {accumulator} = y_owned_text_strip({text}, {edges}, &mask); }}"]
    if name in {"TEQUAL", "TCMP", "TJOIN", "TFIND", "TCOUNT", "TSTARTS", "TENDS"}:
        code = [f"{{ YTextView left = {text};",
                f"    YTextView right = y_text_value({operand(args[1])}, {location});"]
        if name == "TJOIN":
            code.append(f"    {accumulator} = y_owned_text_join(left, right);")
        elif name == "TEQUAL":
            code.append(f"    {condition} = left.bytes != right.bytes || "
                        "(left.bytes && memcmp(left.data, right.data, left.bytes) != 0);")
        elif name == "TCMP":
            code.extend(("    size_t common = left.bytes < right.bytes ? left.bytes : right.bytes;",
                         "    int order = common ? memcmp(left.data, right.data, common) : 0;",
                         f"    {accumulator} = order ? (order > 0) - (order < 0) : "
                         "(left.bytes > right.bytes) - (left.bytes < right.bytes);"))
        elif name == "TFIND":
            operation = "y_find_text(left, right)"
            if len(args) == 3:
                operation = f"{operand(args[2])} != 0 ? y_rfind_text(left, right) : {operation}"
            code.append(f"    {accumulator} = {operation};")
        elif name == "TCOUNT":
            code.append(f"    {accumulator} = y_count_text(left, right);")
        else:
            start = "left.data + left.bytes - right.bytes" if name == "TENDS" else "left.data"
            code.append(f"    {accumulator} = right.bytes <= left.bytes && "
                        f"(!right.bytes || memcmp({start}, right.data, right.bytes) == 0);")
        return [*code, "}"]
    if name in {"TOUT", "TERR"}:
        write = "y_write_error_utf8" if name == "TERR" else "y_write_utf8"
        return [f"{{ YTextView view = {text};", f"    {write}(view.data, view.bytes, {location});", "}"]
    field = "bytes" if name == "TBYTELEN" else "characters"
    return [f"{accumulator} = (int64_t){text}.{field};"]


def float_value(name, left, right, location):
    if name in F64_BINARY:
        return f"y_f64_{name[1:].lower()}({left}, {right})"
    if name in F64_MATH_BINARY:
        return f"y_f64_math_binary({F64_MATH_BINARY[name]}, {left}, {right})"
    if name in F64_MATH_UNARY:
        return f"y_f64_math_unary({F64_MATH_UNARY[name]}, {right})"
    arguments = f"{right}, {location}" if name in {"F2I", "F32TOF64"} else right
    return f"{_FLOAT_UNARY_FUNCTIONS[name]}({arguments})"


def lower_instruction(name, args, pc, length, finish="return y_finish(0);", *,
                      segment=None, foreign_wrappers=None, callbacks=False, logical_length=None):
    target = static_target(name, args, pc)
    if name == "CALL":
        return [f"y_enter_frame(y_mem, {pc + 1}, y_pc);", jump(target, length, finish, segment)]
    if name == "CALLI":
        limit = length if logical_length is None else logical_length
        return [f"y_next = {value(args[0])};",
                f'if (y_next < 0 || y_next >= {limit}) y_fail(y_pc, "indirect call target is outside the program");',
                f"y_enter_frame(y_mem, {pc + 1}, y_pc); goto y_dispatch;"]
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
        return [f"(void)y_check_index({value(args[0])}, {value(args[1])}, y_pc);"]
    if name == "RSTEP":
        current, stride, stop = map(value, args)
        return [f"y_mem[Y_EAX] = y_range_step({current}, {stride}, {stop}, y_pc);"]
    if name == "RLEN":
        return [f"y_mem[Y_EAX] = y_range_length(y_mem, {value(args[0])}, y_pc);"]
    if name == "SLICE":
        names = ("base", "length", "start", "count", "width")
        operands = [f"    int64_t slice_{part} = {value(arg)};" for part, arg in zip(names, args, strict=True)]
        arguments = ", ".join(f"slice_{part}" for part in names)
        return ["{", *operands, f"    y_array_slice(y_mem, {arguments}, y_pc);", "}"]
    if name == "CLEAR":
        return [f"y_clear_cells(y_mem, {position(args[0])}, {constant(args[1])}, y_pc);"]
    if name == "NCALL":
        symbol, count = args
        return [
            "value = y_mem[Y_EBP];",
            f"y_mem[Y_EAX] = value >= 0 && value <= Y_MEMORY_SIZE - {count}"
            f" ? y_ext_{symbol}(y_mem + value, {count}) : -1;",
        ]
    if name == "FCALL":
        call = args[0]
        count = call.arity
        code = ["value = y_mem[Y_EBP];",
                f'if (value < 0 || value > Y_MEMORY_SIZE - {count}) y_fail_foreign(y_mem, y_pc, "invalid foreign call frame");']
        if call.operation in MEMBER_OPERATIONS:
            code.append('if (!y_mem[value]) y_fail_foreign(y_mem, y_pc, "C++ member receiver is null");')
        if call.has_callbacks:
            code.append('if (y_in_worker()) y_fail_foreign(y_mem, y_pc, "foreign callbacks require the main Y thread");')
        slots = list(call.parameter_slots())
        if call.sized_result:
            slots.append((count - 2, "sequence result" if call.sequence_result else "text result"))
        if record := call.record_result:
            result_base = f"y_mem[value + {count - 1}]"
            size = record.width
            code.append(f"if ({result_base} < 0 || {result_base} > Y_MEMORY_SIZE - {size})"
                        ' y_fail_foreign(y_mem, y_pc, "foreign record result is outside Y memory");')
        references = []
        views = []
        transfers = []
        object_references = []
        mutable_text = call.has_mutable_text
        for index, kind in slots:
            cell = f"y_mem[value + {index}]"
            if isinstance(kind, ForeignCallback):
                code.append(f"if ({cell} < 0 || {cell} >= {length})"
                            f' y_fail_foreign(y_mem, y_pc, "foreign callback argument {index + 1} has an invalid Y entry");')
                continue
            if isinstance(kind, ForeignUniquePointer):
                code.append(f"if ({cell} < 0 || {cell} >= Y_MEMORY_SIZE)"
                            f' y_fail_foreign(y_mem, y_pc, "foreign ownership argument {index + 1} is outside Y memory");')
                if kind.preserve_owner:
                    code.append(f"if (!y_mem[{cell}])"
                                f' y_fail_foreign(y_mem, y_pc, "foreign ownership argument {index + 1} has no native owner");')
                for other in transfers:
                    code.append(f"if (y_mem[{cell}] && y_mem[{cell}] == y_mem[{other}])"
                                ' y_fail_foreign(y_mem, y_pc, "cannot transfer the same native pointer twice");')
                if call.has_receiver:
                    code.append(f"if (y_mem[{cell}] && y_mem[{cell}] == y_mem[value])"
                                ' y_fail_foreign(y_mem, y_pc, "cannot transfer ownership of the current C++ receiver");')
                transfers.append(cell)
                continue
            if isinstance(kind, ForeignObjectReference):
                code.append(f"if (!{cell})"
                            f' y_fail_foreign(y_mem, y_pc, "C++ object reference argument {index + 1} is null");')
                object_references.append(cell)
                continue
            if isinstance(kind, ForeignSharedPointer):
                if kind.writable:
                    code.append(f"if (!{cell})"
                                f' y_fail_foreign(y_mem, y_pc, "writable shared pointer argument {index + 1} is null");')
                continue
            if isinstance(kind, ForeignReference):
                code.append(f"if ({cell} < 0 || {cell} > Y_MEMORY_SIZE - {kind.width})"
                            f' y_fail_foreign(y_mem, y_pc, "foreign reference argument {index + 1} is outside Y memory");')
                for previous, previous_kind in references:
                    previous_cell = f"y_mem[value + {previous}]"
                    if kind.width == previous_kind.width == 1:
                        if kind.target != previous_kind.target:
                            code.append(f"if ({cell} == {previous_cell})"
                                    ' y_fail_foreign(y_mem, y_pc, "foreign references to one cell must have the same scalar type");')
                        continue
                    compatible = f" && {cell} != {previous_cell}" if kind.target == previous_kind.target else ""
                    code.append(f"if ({cell} < {previous_cell} + {previous_kind.width}"
                                f" && {previous_cell} < {cell} + {kind.width}{compatible})"
                                ' y_fail_foreign(y_mem, y_pc, "overlapping foreign references must have the same type and address");')
                references.append((index, kind))
                views.append((cell, str(kind.width), kind))
                if kind.reads_initial:
                    location = f"reference argument {index + 1}"
                    if isinstance(kind.target, ForeignRecord):
                        code.extend(foreign_record_guards(kind.target, cell, location))
                    else:
                        guard = foreign_scalar_guard(kind.target, f"y_mem[{cell}]", location)
                        if guard:
                            code.append(guard)
                continue
            if isinstance(kind, ForeignRecord):
                code.append(f"if ({cell} < 0 || {cell} > Y_MEMORY_SIZE - {kind.width})"
                            f' y_fail_foreign(y_mem, y_pc, "foreign record argument {index + 1} is outside Y memory");')
                code.extend(foreign_record_guards(kind, cell, f"record argument {index + 1}"))
                continue
            if isinstance(kind, ForeignBuffer) and kind.packed:
                location = f"packed byte span argument {index + 1}"
                code.extend(("{", f"    const int64_t descriptor = {cell};",
                             "    if (descriptor < 0 || descriptor > Y_MEMORY_SIZE - Y_BYTE_SPAN_SLOTS)"
                             f' y_fail_foreign(y_mem, y_pc, "{location} is outside Y memory");'))
                span_size = "y_mem[descriptor + Y_BYTE_COUNT]"
                if kind.length is not None:
                    code.append(f"    if ({span_size} != {kind.length})"
                                f' y_fail_foreign(y_mem, y_pc, "{location} requires {kind.length} bytes");')
                guard = foreign_scalar_guard(kind.count_type, span_size, f"{location} length")
                if guard:
                    code.append("    " + guard)
                code.append("}")
                continue
            if kind in MEMORY_PARAMETERS or kind in {"text result", "sequence result"} or isinstance(
                    kind, (ForeignBuffer, ForeignContainer)):
                count_cell = f"y_mem[value + {index + 1}]"
                sequence = isinstance(kind, (ForeignBuffer, ForeignContainer))
                element = kind.element if sequence else call.result.element if kind == "sequence result" else None
                width = getattr(element, "width", 1)
                extent = count_cell if width == 1 else f"({count_cell} * {width})"
                mode = kind.signature() if sequence else LITERAL_TEXT_PARAMETERS.get(kind, kind)
                invalid = (f"{cell} < 0 || {count_cell} < 0 || {count_cell} > Y_MEMORY_SIZE / {width}"
                           f" || {cell} > Y_MEMORY_SIZE - {extent}")
                if kind in LITERAL_TEXT_PARAMETERS:
                    invalid = f"{count_cell} != -1 && ({invalid})"
                    extent = f"({count_cell} < 0 ? 0 : {count_cell})"
                code.append(f"if ({invalid})"
                            f' y_fail_foreign(y_mem, y_pc, "foreign {mode} argument at slot {index + 1} is outside Y memory");')
                if isinstance(kind, ForeignBuffer) and kind.count_type != "size_t":
                    guard = foreign_scalar_guard(kind.count_type, count_cell, f"buffer length at slot {index + 1}")
                    if guard:
                        code.append(guard)
                if sequence and kind.length is not None:
                    native_sequence = "std::span" if isinstance(kind, ForeignBuffer) else "std::array"
                    code.append(f"if ({count_cell} != {kind.length})"
                                f' y_fail_foreign(y_mem, y_pc, "foreign {native_sequence} requires {kind.length} elements");')
                if isinstance(kind, ForeignContainer) or isinstance(kind, ForeignBuffer) and kind.reads_initial:
                    location = f"buffer argument {index + 1}"
                    if isinstance(element, ForeignRecord):
                        guards = foreign_record_guards(element, f"{cell} + y_item * {width}", location)
                    else:
                        guard = foreign_scalar_guard(element, f"y_mem[{cell} + y_item]", location)
                        guards = [guard] if guard else []
                    if guards:
                        code.extend((f"for (int64_t y_item = 0; y_item < {count_cell}; ++y_item) {{",
                                     *("    " + guard for guard in guards), "}"))
                if (isinstance(kind, ForeignBuffer) or kind in SPANS or kind == "sequence result"
                        or isinstance(kind, ForeignContainer) and kind.reference
                        or mutable_text and (kind in TEXT_PARAMETERS or kind == "text result")):
                    views.append((cell, extent, kind))
                continue
            guard = foreign_scalar_guard(kind, cell, f"argument {index + 1}")
            if guard:
                code.append(guard)
        if mutable_text and call.record_result is not None:
            views.append((result_base, str(call.record_result.width), "record result"))
        if call.has_buffers or call.has_mutable_containers or mutable_text:
            code.extend(foreign_buffer_overlap_guards(views))
        if transfers:
            other_ranges = [(cell, extent) for cell, extent, _ in views]
            if call.record_result is not None:
                other_ranges.append((result_base, call.record_result.width))
            for transfer in transfers:
                for reference in object_references:
                    code.append(f"if (y_mem[{transfer}] == {reference})"
                                ' y_fail_foreign(y_mem, y_pc, "cannot transfer ownership of a borrowed C++ object");')
                for address, extent in other_ranges:
                    code.append(f"if ({transfer} >= {address} && {transfer} < {address} + {extent})"
                                ' y_fail_foreign(y_mem, y_pc, "foreign ownership slot overlaps a reference or buffer");')
        wrapper = foreign_wrappers[call]
        invocation = f"{wrapper}(y_mem, y_mem + value, y_mem + Y_EAX)"
        failure = 'y_ffi_cpp_exception()' if call.language == "cpp" else '"foreign function failed"'
        resizable = call.resizable_templates
        if call.uses_text or call.has_buffers or resizable:
            code.append(f"value = {invocation};")
            if call.uses_text:
                code.extend(('if (value == -1) y_fail_foreign(y_mem, y_pc, "invalid Unicode or embedded NUL in foreign text argument");',
                             'if (value == -2) y_fail_foreign(y_mem, y_pc, "could not allocate foreign text argument");'))
            if mutable_text:
                code.extend(('if (value == -5) y_fail_foreign(y_mem, y_pc, "invalid Unicode or embedded NUL in updated foreign text");',
                             'if (value == -6) y_fail_foreign(y_mem, y_pc, "updated foreign text does not fit the Y buffer");',
                             'if (value == -7) y_fail_foreign(y_mem, y_pc, "could not stage updated foreign text");'))
            if call.has_buffers:
                code.append('if (value == -3) y_fail_foreign(y_mem, y_pc, "could not allocate foreign buffer argument");')
            if call.has_packed_buffers:
                code.append('if (value == -8) y_fail_foreign(y_mem, y_pc, "invalid or closed packed byte span");')
                code.append('if (value == -9) y_fail_foreign(y_mem, y_pc, "writable native argument received a read-only byte span");')
            if resizable:
                container = next(iter(resizable)) if len(resizable) == 1 else "container"
                code.append(f'if (value == -4) y_fail_foreign(y_mem, y_pc, "foreign {container} changed its fixed Y array length");')
            code.append(f"if (value == 0) y_fail_foreign(y_mem, y_pc, {failure});")
        else:
            code.append(f"if (!{invocation}) y_fail_foreign(y_mem, y_pc, {failure});")
        return code
    if name == "HOST":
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
        if service == 124:
            return ["y_mem[Y_EAX] = y_parse_real(y_mem);"]
        if service == 125:
            return ["y_mem[Y_EAX] = y_format_real(y_mem);"]
        if service == 126:
            return ["y_mem[Y_EAX] = y_text_length(y_mem);"]
        if service == HOST_PARSE_REAL_TEXT:
            return ["y_mem[Y_EAX] = y_parse_real_text(y_mem, y_lookup_text);"]
        if service == HOST_FILE_OPEN_TEXT:
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    YTextView path;",
                    "    y_mem[Y_EAX] = frame >= 0 && frame <= Y_MEMORY_SIZE - 2",
                    "        && y_lookup_text(y_mem[frame], &path) ? y_file_open_utf8(path, y_mem[frame + 1]) : -1;",
                    "}"]
        if service in {HOST_DIRECTORY_OPEN_TEXT, HOST_DIRECTORY_CREATE_TEXT, HOST_FILE_UNLINK_TEXT}:
            action = {HOST_DIRECTORY_OPEN_TEXT: "y_directory_open_utf8",
                      HOST_DIRECTORY_CREATE_TEXT: "y_directory_create_utf8",
                      HOST_FILE_UNLINK_TEXT: "y_file_unlink_utf8"}[service]
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    YTextView path;",
                    "    y_mem[Y_EAX] = frame >= 0 && frame < Y_MEMORY_SIZE",
                    f"        && y_lookup_text(y_mem[frame], &path) ? {action}(path) : -1;",
                    "}"]
        if service == HOST_FILE_REPLACE_TEXT:
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    YTextView source, destination;",
                    "    y_mem[Y_EAX] = frame >= 0 && frame <= Y_MEMORY_SIZE - 2",
                    "        && y_lookup_text(y_mem[frame], &source) && y_lookup_text(y_mem[frame + 1], &destination)",
                    "        ? y_file_replace_utf8(source, destination) : -1;",
                    "}"]
        if service == HOST_DIRECTORY_READ_TEXT:
            return ["y_mem[Y_EAX] = y_directory_read_text(y_mem);"]
        if service == HOST_WORKING_DIRECTORY_TEXT:
            return ["y_mem[Y_EAX] = y_working_directory_text();"]
        if service == HOST_FILE_READ_LINE_TEXT:
            return ["y_mem[Y_EAX] = y_file_read_line_text(y_mem);"]
        if service == HOST_STDIN_READ_LINE_TEXT:
            return ["y_mem[Y_EAX] = y_stdin_read_line_text(y_mem);"]
        if service == HOST_FILE_INFO_TEXT:
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    y_mem[Y_EAX] = -1;",
                    "    if (frame >= 0 && frame <= Y_MEMORY_SIZE - 2) {",
                    "        int64_t destination = y_mem[frame + 1];",
                    "        YTextView path;",
                    "        if (destination >= 0 && destination <= Y_MEMORY_SIZE - 3 &&",
                    "                y_lookup_text(y_mem[frame], &path))",
                    "            y_mem[Y_EAX] = y_file_info_utf8(path, y_mem + destination);",
                    "    }",
                    "}"]
        if service == HOST_FILE_WRITE_TEXT:
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    YTextView text;",
                    "    y_mem[Y_EAX] = frame >= 0 && frame <= Y_MEMORY_SIZE - 2",
                    "        && y_lookup_text(y_mem[frame + 1], &text) ? y_file_write_utf8(y_mem[frame], text) : -1;",
                    "}"]
        if service == HOST_APPEND_UTF8_BYTES:
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    YTextView text;",
                    "    y_mem[Y_EAX] = frame >= 0 && frame <= Y_MEMORY_SIZE - 2",
                    "        && y_lookup_text(y_mem[frame + 1], &text) ?",
                    "            y_buffer_append_utf8(y_mem[frame], text) : -1;",
                    "}"]
        if service == HOST_DECODE_BYTES:
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    y_mem[Y_EAX] = -1;",
                    "    if (frame >= 0 && frame < Y_MEMORY_SIZE) {",
                    "        size_t count;",
                    "        const unsigned char *data = y_buffer_view(y_mem, y_mem[frame], &count);",
                    "        if (data) y_mem[Y_EAX] = y_owned_text_from_utf8((const char *)data, count);",
                    "    }",
                    "}"]
        if service == HOST_ARGUMENT_TEXT:
            return ["y_mem[Y_EAX] = y_argument_text(y_mem);"]
        if service in ATOMIC_WRITE_SERVICES:
            if service == HOST_ATOMIC_WRITE_TEXT:
                write = ["        YTextView data;",
                         "        if (y_lookup_text(y_mem[frame + 1], &data))",
                         "            y_mem[Y_EAX] = y_file_write_atomic(path, data.data, data.bytes);"]
            else:
                write = ["        size_t count;",
                         "        const unsigned char *data = y_buffer_view(y_mem, y_mem[frame + 1], &count);",
                         "        if (data) y_mem[Y_EAX] = y_file_write_atomic(path, data, count);"]
            return ["{",
                    "    int64_t frame = y_mem[Y_EBP];",
                    "    YTextView path;",
                    "    y_mem[Y_EAX] = -1;",
                    "    if (frame >= 0 && frame <= Y_MEMORY_SIZE - 2 && y_lookup_text(y_mem[frame], &path)) {",
                    *write, "    }", "}"]
        if service in (HOST_HTTP_OPEN, HOST_HTTP_READ, HOST_HTTP_CLOSE, HOST_HTTP_HEADER):
            entry = {HOST_HTTP_OPEN: "open", HOST_HTTP_READ: "read", HOST_HTTP_CLOSE: "close",
                     HOST_HTTP_HEADER: "header"}[service]
            lookup = ", y_lookup_text" if service in (HOST_HTTP_OPEN, HOST_HTTP_HEADER) else ""
            return [f"y_mem[Y_EAX] = y_http_{entry}(y_mem{lookup});"]
        if service == HOST_PROCESS_RUN:
            return ["y_mem[Y_EAX] = y_process_run(y_mem, y_lookup_text);"]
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
    if name in COMPARE or name in F64_COMPARISONS:
        left, right = map(value, args)
        code = []
        if all(isinstance(arg, Address) and not fixed_cell(arg) for arg in args):
            code.append(f"value = {left};")
            left = "value"
        if name in F64_COMPARISONS:
            left, right = f"y_f64_value({left})", f"y_f64_value({right})"
            name = name[1:]
        code.append(f"y_mem[Y_EFG] = !({left} {COMPARE[name]} {right});")
        return code
    if name in OUTPUT:
        return [f"{OUTPUT[name]}({value(args[0])}, y_pc);"]
    if name in TEXT_OPERATIONS:
        return _lower_text_instruction(name, args, pc, value, accumulator="y_mem[Y_EAX]",
                                       secondary="y_mem[Y_EBX]", condition="y_mem[Y_EFG]", location="y_pc")
    if name == "BLOB":
        return [f"y_mem[Y_EAX] = {-pc - 1};"]
    if name in BYTE_SPAN_OPERATIONS:
        address = position(args[0])
        if not fixed_cell(args[0]):
            address = f"y_cell(y_mem, {address}, y_pc) - y_mem"
        code = ["{ size_t count;",
                f"    const unsigned char *data = y_buffer_view(y_mem, {address}, &count);",
                '    if (!data) y_fail(y_pc, "invalid or closed byte span");']
        if name == "BGET":
            code.extend([f"    int64_t index = {value(args[1])};",
                         "    size_t element = y_check_index(index, (int64_t)count, y_pc);",
                         "    y_mem[Y_EAX] = data[element];"])
        else:
            code.append("    y_mem[Y_EAX] = (int64_t)count;")
        return [*code, "}"]
    if name == "EXIT":
        status = f"y_finish((uint8_t)({value(args[0])}))"
        code = [f"if (worker == Y_CALLBACK_EXECUTION) exit({status});"] if callbacks else []
        return [*code, _return_value(status, segment is not None)]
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
        elif name in FLOAT_VALUES:
            right = float_value(name, "*cell", right, "y_pc")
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


def _segment_router(length, finish, segment_size):
    functions = ", ".join(f"y_segment_{first}" for first in range(0, length, segment_size))
    return [
        "static int64_t y_execute(int64_t *y_mem, int64_t entry, int worker) {",
        "    static int64_t (*const segments[])(int64_t *, int64_t, int, int *) = {",
        f"        {functions}",
        "    };",
        "    int done = 0;",
        '    if (entry < 0) y_fail(0, "negative jump target");',
        f"    while (entry < {length}) {{",
        f"        entry = segments[entry / {segment_size}](y_mem, entry, worker, &done);",
        "        if (done) return entry;",
        "    }",
        f"    {finish}",
        "}",
        "",
    ]


def _callback_entry(length):
    return [
        "int64_t y_ffi_execute_callback(int64_t *memory, int64_t entry, const int64_t *args, size_t count) {",
        "    int64_t registers[-Y_ETP];",
        "    int64_t pc = memory[Y_EIP];",
        "    memcpy(registers, memory + Y_ETP, sizeof registers);",
        "    y_push_frame(memory, pc);",
        "    int64_t frame = memory[Y_ETP];",
        '    if (count > (size_t)(Y_MEMORY_SIZE - frame)) y_fail(pc, "foreign callback frame overflow");',
        "    if (count) memcpy(memory + frame, args, count * sizeof(*args));",
        "    memory[Y_ESP] = frame + (int64_t)count;",
        f"    y_enter_frame(memory, {length}, pc);",
        "    int64_t result = y_execute(memory, entry, Y_CALLBACK_EXECUTION);",
        "    memcpy(memory + Y_ETP, registers, sizeof registers);",
        "    return result;",
        "}",
        "",
    ]


def _static_bytes(label, data):
    code = [f"static const unsigned char {label}[] = {{"]
    for start in range(0, len(data), 16):
        code.append("    " + ", ".join(f"0x{octet:02x}" for octet in data[start:start + 16]) + ",")
    return [*code, "    0,", "};"]


def _literal_byte_code(rows):
    data_ids = {}
    code = []
    for pc, data in rows:
        if data not in data_ids:
            data_ids[data] = f"y_blob_{pc}"
            code.extend(_static_bytes(data_ids[data], data))
    code.append("static const YByteLiteral y_byte_literals[] = {")
    code.extend(f"    {{{-pc - 1}, {data_ids[data]}, {len(data)}}}," for pc, data in rows)
    return [*code, "};", ""]


def _literal_text_code(instructions, *, foreign=False, dynamic=False):
    rows = [(pc + 1, args[0]) for pc, (name, args) in enumerate(instructions) if name == "TEXT"]
    data_ids = {}
    code = [
        "static const unsigned char y_empty_text_data[] = { 0 };",
        "static const YTextView y_empty_text = { y_empty_text_data, 0, 0 };",
    ]
    for identifier, text in rows:
        if not text.utf8 or text.utf8 in data_ids:
            continue
        data_ids[text.utf8] = identifier
        code.extend(_static_bytes(f"y_text_data_{identifier}", text.utf8))
        code.append(f"static const YTextView y_text_{identifier} = "
                    f"{{ y_text_data_{identifier}, {len(text.utf8)}, {len(text.value)} }};")
    code.append("static int y_lookup_text(int64_t value, YTextView *view) {")
    if dynamic:
        code.append("    if (value < 0) return value != INT64_MIN && y_owned_text_view(-value, view);")
    code.extend(("    switch (value) {", "    case 0: *view = y_empty_text; return 1;"))
    for identifier, text in rows:
        label = f"y_text_{data_ids[text.utf8]}" if text.utf8 else "y_empty_text"
        code.append(f"    case {identifier}: *view = {label}; return 1;")
    code.extend(("    default: return 0;", "    }", "}", "",
                 "static YTextView y_text_value(int64_t value, int64_t pc) {",
                 "    YTextView view;",
                 '    if (!y_lookup_text(value, &view)) y_fail(pc, "invalid text value");',
                 "    return view;", "}", ""))
    if foreign:
        code.extend(("int y_ffi_borrow_text(int64_t handle, int reject_nul, YForeignText *text) {",
                     "    YTextView view;",
                     "    int64_t pinned = 0;"))
        if dynamic:
            code.extend(("    if (handle < 0) {",
                         "        if (handle == INT64_MIN || !y_owned_text_pin(-handle, &view)) return -1;",
                         "        pinned = -handle;",
                         "    } else"))
        code.extend(("    if (!y_lookup_text(handle, &view)) return -1;",
                     "    if (reject_nul && memchr(view.data, 0, view.bytes)) {",
                     "        if (pinned) y_owned_text_unpin(pinned);",
                     "        return -1;",
                     "    }",
                     "    *text = (YForeignText){(void *)view.data, view.bytes, 0, pinned};",
                     "    return 1;", "}", ""))
    return code


def _foreign_wrapper_code(wrappers, c_headers, cpp_imports, binding_locations):
    code = []
    if any(call.language == "cpp" for call in wrappers):
        code.append("extern const char *y_ffi_cpp_exception(void);")
    declarations = {}
    for call, wrapper in wrappers.items():
        parameter_types = native_parameters(call)
        result_type = native_type(call.result)
        key = (call.language, call.operation, call.member_ref, call.symbol,
               parameter_types if call.language == "cpp" else None, result_type if call.is_conversion else None)
        signature = (result_type, parameter_types)
        if declarations.setdefault(key, signature) != signature:
            raise NativeError(f"conflicting foreign declarations for {call.symbol!r}")
        if call.language == "c":
            if call.adopts_resource and not c_headers:
                raise NativeError("C resource adoption requires a C header with its release function")
            if call.accesses_variable and not c_headers:
                raise NativeError("C variable bindings require --native-c-header")
            if call.records and not c_headers:
                raise NativeError("C record bindings require --native-c-header")
            if call.pointers and not c_headers:
                raise NativeError("C typed pointer bindings require --native-c-header")
            if call.named_scalars and not c_headers:
                raise NativeError("C named scalar bindings require --native-c-header")
            if not c_headers:
                code.append(native_declaration(call))
            location = binding_locations.get(call) if binding_locations is not None else None
            code.extend(located_native_wrapper(call, wrapper, from_header=bool(c_headers), location=location))
        else:
            if cpp_imports is None:
                raise NativeError("C++ imports require a native executable target")
            cpp_imports[call] = wrapper
            code.append(f"extern int {wrapper}(int64_t *, const int64_t *, int64_t *);")
    return code


def emit_c(ir, *, instructions=None, locations=None, gui_backend="tk", cpp_imports=None, c_headers=(), native_debug=False,
           binding_locations=None, constant_checks=(), startup_checks=(),
           segment_size=_SEGMENT_SIZE, segment_threshold=_SEGMENT_THRESHOLD, instruction_lines=None):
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
                if name == "HOST" and args[0] == 64]
    callbacks = any(name == "FCALL" and args[0].has_callbacks for name, args in instructions)
    main_instructions = instructions.copy() if launches else instructions
    if not callbacks:
        _lower_zero_frame(main_instructions)
    reachable = reachable_instructions(main_instructions)
    parallel = any(reachable is None or reachable[pc] for pc in launches)
    if parallel or callbacks:
        reachable = None
    else:
        instructions = main_instructions
    length = len(instructions)
    dispatch = reachable is None
    # Keep C compiler control-flow graphs bounded for large dynamic programs.
    segmented = dispatch and length >= segment_threshold
    helper_entry = parallel or segmented or callbacks
    live = range(length) if dispatch else [pc for pc in range(length) if reachable[pc]]
    labels = {
        target for pc in live
        if (target := static_target(*instructions[pc], pc)) is not None and 0 <= target < length
        and (not segmented or pc // segment_size == target // segment_size)
    }
    argv = any(instructions[pc][0] == "HOST" and instructions[pc][1][0] in (22, 23, HOST_ARGUMENT_TEXT)
               for pc in live)
    gui = any(instructions[pc][0] == "HOST"
              and instructions[pc][1][0] in GUI_SERVICES
              for pc in live)
    source_rows = []
    for pc, (path, line) in sorted((locations or {}).items()):
        if not 1 <= line <= 2_147_483_647:
            raise NativeError("native debug line is outside the C toolchain's range")
        literal = json.dumps(path, ensure_ascii=False).replace("?", r"\?")
        source_rows.append((pc, (literal, line)))
    step_anchors = {}
    if native_debug:
        first_on_line = {}
        for pc, location in source_rows:
            step_anchors[pc] = first_on_line.setdefault(location, pc)
    # Reuse temporaries so unoptimized builds need a fixed-size C stack frame.
    initialization = ["    y_io_init();", *("    " + check for check in startup_checks)]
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
    if not parallel and any(instructions[pc][0] == "HOST"
                            and instructions[pc][1][0] in THREAD_SERVICES
                            for pc in live):
        initialization.append(f"    y_threads_init(0, {length});")
    foreign_calls = dict.fromkeys(instructions[pc][1][0] for pc in live if instructions[pc][0] == "FCALL")
    host_services = {instructions[pc][1][0] for pc in live if instructions[pc][0] == "HOST"}
    decodes_bytes = HOST_DECODE_BYTES in host_services
    byte_literals = [(pc, instructions[pc][1][0]) for pc in live if instructions[pc][0] == "BLOB"]
    code = ['#include "native_runtime.h"', "#include <limits.h>", "#include <stdbool.h>", "#include <wchar.h>"]
    if step_anchors:
        code.extend((
            "#ifdef _MSC_VER",
            "_Thread_local volatile int64_t y_debug_step;",
            "enum { Y_STEP_OVER = 1, Y_STEP_INTO = 2, Y_STEP_OUT = 3, Y_STEP_MODES = 4 };",
            "static int y_source_step_due(int64_t frame, int64_t anchor) {",
            "    int64_t request = y_debug_step;",
            "    if (request <= 0) return 0;",
            "    int mode = (int)(request % Y_STEP_MODES);",
            "    request /= Y_STEP_MODES;",
            "    int64_t origin_frame = request % (Y_MEMORY_SIZE + 1);",
            "    int64_t origin_anchor = request / (Y_MEMORY_SIZE + 1) - 1;",
            "    if (mode == Y_STEP_OUT) {",
            "        if (frame >= origin_frame) return 0;",
            "    } else {",
            "        if (mode == Y_STEP_OVER && frame > origin_frame) return 0;",
            "        if (mode != Y_STEP_OVER && mode != Y_STEP_INTO) return 0;",
            "        if (frame == origin_frame && anchor == origin_anchor) return 0;",
            "    }",
            "    y_debug_step = 0;",
            "    return 1;",
            "}",
            "#define Y_SOURCE_STEP(frame, anchor) do { if (y_source_step_due((frame), (anchor))) __debugbreak(); } while (0)",
            "#else",
            "#define Y_SOURCE_STEP(frame, anchor) ((void)0)",
            "#endif",
        ))
    if any(call.language == "c" and call.code_units for call in foreign_calls):
        code.append("#include <uchar.h>")
    if any(instructions[pc][0] in FLOAT_OPERATIONS for pc in live):
        code.append('#include "native_float64.h"')
    if any(instructions[pc][0] == "TSTEP" for pc in live):
        code.append('#include "native_text.h"')
    if any(instructions[pc][0] in {"TFORMAT", "TFOUT"} for pc in live):
        code.append('#include "native_text_format.h"')
    if decodes_bytes or any(call.uses_text for call in foreign_calls):
        code.append('#include "native_foreign_text.h"')
    if (decodes_bytes or HOST_ATOMIC_WRITE_BYTES in host_services
            or any(instructions[pc][0] in BYTE_SPAN_OPERATIONS for pc in live)
            or any(call.has_packed_buffers or call.byte_result_type for call in foreign_calls)):
        code.append('#include "native_foreign_buffer.h"')
    if callbacks:
        code.append('#include "native_foreign_callback.h"')
    if any(call.uses_resource for call in foreign_calls):
        code.append('#include "native_foreign_resource.h"')
    if any(call.language == "c" and call.uses_real32_cells for call in foreign_calls):
        code.append('#include "native_foreign_numeric.h"')
    if callbacks or any(call.language == "c" and call.has_buffers for call in foreign_calls):
        code.append('#include <stdlib.h>')
    code.extend([*c_headers, *constant_checks, ""])
    if byte_literals:
        code.extend(_literal_byte_code(byte_literals))
        initialization.append("    y_init_byte_literals(y_byte_literals, sizeof y_byte_literals / sizeof y_byte_literals[0]);")
    literal_arguments = any(call.borrows_literal_text for call in foreign_calls)
    dynamic_text = (bool(host_services & {HOST_ARGUMENT_TEXT, HOST_DIRECTORY_READ_TEXT, HOST_WORKING_DIRECTORY_TEXT,
                                         HOST_FILE_READ_LINE_TEXT,
                                         HOST_STDIN_READ_LINE_TEXT, HOST_HTTP_OPEN, HOST_HTTP_HEADER})
                    or any(instructions[pc][0] in DYNAMIC_TEXT_OPERATIONS for pc in live)
                    or any(call.owned_text_result or call.record_owned_text_result for call in foreign_calls))
    reads_text = bool(host_services & (UTF8_HOST_SERVICES | ATOMIC_WRITE_SERVICES |
                                       {HOST_PROCESS_RUN, HOST_HTTP_OPEN, HOST_PARSE_REAL_TEXT,
                                        HOST_APPEND_UTF8_BYTES})) or any(
        instructions[pc][0] in TEXT_OPERATIONS - {"TEXT"} for pc in live)
    if literal_arguments or dynamic_text or reads_text:
        code.extend(_literal_text_code(instructions, foreign=literal_arguments, dynamic=dynamic_text))
    if callbacks:
        code.append("enum { Y_CALLBACK_EXECUTION = 2 };")
    if source_rows:
        code.append("static const YSourceLocation y_sources[] = {")
        code.extend(f"    {{{pc}, {line}, {path}}}," for pc, (path, line) in source_rows)
        code.extend(["};", ""])
    extension_symbols = sorted({instructions[pc][1][0] for pc in live if instructions[pc][0] == "NCALL"})
    code.extend(f"extern int64_t y_ext_{symbol}(const int64_t *, int64_t);" for symbol in extension_symbols)
    foreign_wrappers = {call: f"y_ffi_{number}" for number, call in enumerate(foreign_calls)}
    code.extend(_foreign_wrapper_code(foreign_wrappers, c_headers, cpp_imports, binding_locations))
    if not segmented:
        if helper_entry:
            code.append("static int64_t y_execute(int64_t *y_mem, int64_t entry, int worker) {")
        else:
            code.extend([main, *storage])
        code.extend(_LOCALS)
        if dispatch:
            code.append("    int64_t y_next = entry;" if helper_entry else "    int64_t y_next = 0;")
        if not helper_entry:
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
        if segmented and pc % segment_size == 0:
            if pc:
                _close_segment(code, pc, locations)
            _open_segment(code, pc)
            segment = pc, min(pc + segment_size, length)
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
        if name == "NOP" and pc not in step_anchors:
            continue
        lowered = ([] if name == "NOP" else
                   lower_instruction(name, args, pc, length, finish, segment=segment, foreign_wrappers=foreign_wrappers,
                                     callbacks=callbacks, logical_length=logical_length))
        if pc in step_anchors:
            lowered.insert(0, f"Y_SOURCE_STEP(y_mem[Y_EBP], {step_anchors[pc]});")
        materialize_pc = reads_pc(name, args)
        if materialize_pc or pc in step_anchors or any("y_pc" in line for line in lowered):
            lowered.insert(0, f"y_pc = {pc};")
        if materialize_pc:
            lowered.insert(1, "y_mem[Y_EIP] = y_pc;")
        if instruction_lines is not None and lowered:
            instruction_lines[pc] = lowered
        if location is not None and lowered:
            escaped, line = location
            code.extend([f"#line {line} {escaped}", "        " + " ".join(lowered)])
        else:
            code.extend(f"        {line}" for line in lowered)
    if segmented:
        _close_segment(code, length, locations)
        code.extend(_segment_router(length, _return_value(result, False), segment_size))
    else:
        if locations:
            code.append('#line 1 "yc-generated.c"')
        if dispatch:
            code.extend(["    default:", f"        {finish}", "    }"])
        else:
            code.append("    return y_finish(0);")
        code.extend(["}", ""])
    if callbacks:
        code.extend(_callback_entry(length))
    if helper_entry:
        if parallel:
            initialization.append(f"    y_threads_init(y_execute, {logical_length});")
        code.extend([main, *storage, *initialization,
                     "    return (int)y_execute(y_mem, 0, 0);", "}", ""])
    return "\n".join(code)


def host_target():
    systems = {"win32": WINDOWS, "linux": LINUX}
    machine = platform.machine().lower()
    if sys.platform == "linux" and machine in {"aarch64", "arm64"}:
        return LINUX_ARM64
    if sys.platform in systems and machine in {"amd64", "x86_64"}:
        return systems[sys.platform]
    raise NativeError("native target requires x86-64 Windows or x86-64/ARM64 Linux; select an explicit target")


def compiler_command(target, compiler, *, dynamic_linux=False, linux_libc=None):
    if linux_libc is not None and (target not in LINUX_TARGETS or linux_libc not in LINUX_LIBCS):
        raise NativeError("select glibc or musl for a Linux executable target")
    try:
        same_host = target == host_target()
    except NativeError:
        same_host = False
    executable = compiler or os.environ.get("Y_CC")
    if not executable and linux_libc is not None:
        executable = shutil.which("zig")
        if executable is None:
            raise NativeError("selecting a Linux libc requires Zig; set --cc to its path")
    if not executable:
        candidates = ["cc", "gcc", "clang"] if same_host else []
        if same_host and target == WINDOWS:
            candidates.append("cl")
        if target == WINDOWS and sys.platform != "win32":
            candidates.insert(0, "x86_64-w64-mingw32-gcc")
        elif target == LINUX_ARM64 and not same_host:
            candidates.append("aarch64-linux-gnu-gcc")
        executable = next((found for name in [*candidates, "zig"]
                           if (found := shutil.which(name))), None)
    if not executable:
        raise _CompilerUnavailable("no C toolchain found; install Zig or set --cc to a target C compiler")
    driver = Path(executable).stem.lower()
    if linux_libc is not None and driver != "zig":
        raise NativeError("selecting a Linux libc requires a Zig toolchain")
    if driver == "cl":
        if target != WINDOWS or not same_host:
            raise NativeError("MSVC requires a Windows x64 build environment")
        return [executable]
    if driver == "zig":
        if linux_libc is not None:
            dynamic_linux = linux_libc == "glibc"
        triple = target + ("-gnu" if target == WINDOWS or dynamic_linux else "-musl")
        command = [executable, "cc", "-target", triple]
        if target in LINUX_TARGETS and not dynamic_linux:
            command.append("-static")
        return command
    return [executable] if target == LINUX_ARM64 else [executable, "-m64"]


def cplusplus_command(c_command):
    compiler = Path(c_command[0])
    if compiler.stem.lower() == "zig":
        return [c_command[0], "c++", *c_command[2:]]
    driver = re.fullmatch(r"(.*?)(gcc|clang|cc)(-[0-9.]+)?(\.exe)?", compiler.name)
    if driver is None:
        raise NativeError("C++ imports require Zig or a paired GCC/G++ or Clang/Clang++ toolchain")
    prefix, family, version, suffix = driver.groups()
    name = prefix + {"gcc": "g++", "clang": "clang++", "cc": "c++"}[family]
    paired = compiler.with_name(name + (version or "") + (suffix or ""))
    return [str(paired), *c_command[1:]]


def compiler_setup(target, compiler=None, *, linux_libc=None, cache_dir=None):
    environment = None
    try:
        command = compiler_command(target, compiler, linux_libc=linux_libc)
    except _CompilerUnavailable:
        setup = discover_msvc(cache_dir) if target == WINDOWS and host_target() == WINDOWS else None
        if setup is None:
            raise
        tool, environment = setup
        command = [tool]
    if Path(command[0]).stem.lower() == "cl" and environment is None and not (
            os.environ.get("INCLUDE") and os.environ.get("LIB")):
        setup = discover_msvc(cache_dir)
        if setup is not None:
            tool, variables = setup
            selected = shutil.which(command[0])
            bare = command[0].lower() in {"cl", "cl.exe"}
            if (selected is not None and Path(selected).resolve() == Path(tool).resolve()) or (not selected and bare):
                command[0], environment = tool, variables
    return command, environment


def select_native_abi(target, compiler=None, linux_libc=None):
    """Identify the platform ABI used to choose packaged native inputs."""
    try:
        command = compiler_command(target, compiler, dynamic_linux=True, linux_libc=linux_libc)
    except _CompilerUnavailable:
        if target == WINDOWS and host_target() == WINDOWS:
            return f"{target}-msvc", None
        raise
    driver = Path(command[0]).stem.lower()
    if driver in {"cl", "clang-cl"}:
        return f"{target}-msvc", None
    if driver == "zig":
        selector = command[command.index("-target") + 1]
        libc = ("musl" if selector.endswith("-musl") else "glibc") if target in LINUX_TARGETS else None
        return selector, libc
    if "mingw" in driver:
        return f"{target}-gnu", None
    if "musl" in driver and target in LINUX_TARGETS:
        return f"{target}-musl", None
    triple = run_compiler([command[0], "-dumpmachine"], timeout=5).decode("ascii", errors="replace").strip().lower()
    _, reported = split_native_triple(triple)
    if reported is not None and ABI_TARGETS[reported] == target:
        return reported, None
    raise NativeError(f"cannot select an ABI for {target} from C compiler target {triple!r}")


def split_native_triple(triple):
    architecture, *parts = triple.split("-")
    gnu = any(part.startswith("gnu") for part in parts)
    if "windows" in parts or "mingw32" in parts:
        platform = f"{architecture}-windows"
        if "mingw32" in parts or gnu:
            abi = "gnu"
        else:
            abi = "msvc" if any(part.startswith("msvc") for part in parts) else None
    elif "linux" in parts:
        platform = f"{architecture}-linux"
        abi = "musl" if any(part.startswith("musl") for part in parts) else "gnu" if gnu else None
    else:
        return None, None
    selector = f"{platform}-{abi}"
    return platform, selector if selector in ABI_TARGETS else None


def _uint(data, start, size):
    return int.from_bytes(data[start:start + size], "little")


def _windows_entry_point(binary, header, size, subsystem=None):
    if len(header) != 64 or not header.startswith(b"MZ"):
        return 0
    offset = _uint(header, 60, 4)
    if not 64 <= offset <= size - 94:
        return 0
    binary.seek(offset)
    pe = binary.read(94)
    if not pe.startswith(b"PE\0\0\x64\x86") or _uint(pe, 22, 2) & 0x2002 != 0x0002:
        return 0
    optional_size = _uint(pe, 20, 2)
    sections = _uint(pe, 6, 2)
    table = offset + 24 + optional_size
    entry = _uint(pe, 40, 4)
    if (optional_size < 70 or sections == 0 or table + sections * 40 > size
            or pe[24:26] != b"\x0b\x02" or not entry
            or (subsystem is not None and _uint(pe, 92, 2) != subsystem)):
        return 0
    binary.seek(table)
    for _ in range(sections):
        section = binary.read(40)
        raw_size = _uint(section, 16, 4)
        raw_start = _uint(section, 20, 4)
        if (_uint(section, 36, 4) & 0x20000000
                and 0 <= entry - _uint(section, 12, 4) < raw_size
                and raw_start > 0 and raw_start + raw_size <= size):
            return entry
    return 0


def windows_entry_point(path):
    with path.open("rb") as binary:
        entry = _windows_entry_point(binary, binary.read(64), os.fstat(binary.fileno()).st_size)
    if not entry:
        raise NativeError("the debugger requires a Windows x64 executable")
    return entry


def _linux_executable(binary, header, size, *, machine):
    if (len(header) != 64 or not header.startswith(b"\x7fELF\x02\x01\x01")
            or _uint(header, 16, 2) not in (2, 3)  # EXEC or PIE
            or _uint(header, 18, 2) != machine or _uint(header, 20, 4) != 1):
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
    windows = partial(_windows_entry_point, subsystem=2 if windows_gui else 3)
    validators = {WINDOWS: windows, LINUX: partial(_linux_executable, machine=62),
                  LINUX_ARM64: partial(_linux_executable, machine=183)}
    validator = validators.get(target)
    with path.open("rb") as binary:
        valid = validator and validator(binary, binary.read(64), os.fstat(binary.fileno()).st_size)
    if not valid:
        raise NativeError(f"the toolchain did not produce a {target} executable; select a target compiler or Zig")


_TEST_COMPILER_SESSION = "_YC_TEST_COMPILER_SESSION"
_WAIT_UNREAPED = hasattr(os, "waitid") and hasattr(os, "WNOWAIT")


def _toolchain_environment(environment):
    values = os.environ if environment is None else environment
    if _TEST_COMPILER_SESSION not in values:
        return environment
    return {name: value for name, value in values.items() if name != _TEST_COMPILER_SESSION}


def _stop_process_group(pid):
    with suppress(ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)


def _wait_unreaped(pid, check_timeout):
    # Keep the process group number reserved until failure cleanup is finished.
    while True:
        interval = check_timeout()
        state = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if state is not None:
            return state
        sleep(min(interval, 0.01))


def _communicate_toolchain(process, data, timeout, cancelled):
    if cancelled is None and not _WAIT_UNREAPED:
        return process.communicate(data, timeout=timeout)
    deadline = monotonic() + timeout
    output, errors = bytearray(), bytearray()

    def poll_timeout():
        if cancelled is not None and cancelled.is_set():
            raise KeyboardInterrupt
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout, output=bytes(output), stderr=bytes(errors))
        return min(remaining, 0.1)

    pending = memoryview(data) if data is not None else None
    with selectors.DefaultSelector() as streams:
        if pending:
            os.set_blocking(process.stdin.fileno(), False)
            streams.register(process.stdin, selectors.EVENT_WRITE)
        elif process.stdin is not None:
            process.stdin.close()
        streams.register(process.stdout, selectors.EVENT_READ, output)
        streams.register(process.stderr, selectors.EVENT_READ, errors)
        while streams.get_map():
            for key, _ in streams.select(poll_timeout()):
                if key.fileobj is process.stdin:
                    try:
                        sent = os.write(key.fd, pending[:65536])
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        pending = None
                    else:
                        pending = pending[sent:]
                    if pending:
                        continue
                else:
                    chunk = os.read(key.fd, 32768)
                    if chunk:
                        key.data.extend(chunk)
                        continue
                streams.unregister(key.fileobj)
                key.fileobj.close()
    if _WAIT_UNREAPED:
        _wait_unreaped(process.pid, poll_timeout)
    else:
        while True:
            interval = poll_timeout()
            try:
                process.wait(timeout=interval)
            except subprocess.TimeoutExpired:
                continue
            break
    return bytes(output), bytes(errors)


def _run_toolchain(arguments, *, timeout, stdin, environment=None, cwd=None, own_group=True, cancelled=None):
    input_data = None if stdin is subprocess.DEVNULL else stdin
    input_file = subprocess.DEVNULL if stdin is subprocess.DEVNULL else None
    if timeout is None or os.name != "posix" or not own_group:
        return subprocess.run(arguments, input=input_data, stdin=input_file, capture_output=True, check=False,
                              timeout=timeout, env=environment, cwd=cwd)
    pipe = subprocess.PIPE
    with subprocess.Popen(arguments, stdin=pipe if input_data is not None else input_file,
                          stdout=pipe, stderr=pipe, start_new_session=True, env=environment, cwd=cwd) as process:
        try:
            output, errors = _communicate_toolchain(process, input_data, timeout, cancelled)
        except (subprocess.TimeoutExpired, KeyboardInterrupt, OSError):
            # A driver may have spawned assembler and compiler children.
            if process.returncode is None:
                _stop_process_group(process.pid)
            raise
        return subprocess.CompletedProcess(arguments, process.wait(), output, errors)


def run_compiler(arguments, *, timeout=None, stdin=None, environment=None):
    # A test compiler already leads its own session, which yc test cleans on failure.
    test_session = (os.name == "posix" and os.environ.get(_TEST_COMPILER_SESSION) == str(os.getppid())
                    and os.getpid() == os.getpgrp() == os.getsid(0))
    environment = _toolchain_environment(environment)
    try:
        result = _run_toolchain(arguments, timeout=timeout, stdin=stdin, environment=environment,
                                own_group=not test_session)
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


def default_native_cache():
    windows = os.name == "nt"
    configured = os.environ.get("LOCALAPPDATA" if windows else "XDG_CACHE_HOME")
    try:
        if configured and Path(configured).is_absolute():
            base = Path(configured)
        elif windows:
            return None
        else:
            base = Path.home() / ".cache"
        path = base / "y-compiler" / "native"
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not windows:
            permissions = path.stat()
            if permissions.st_uid != os.getuid() or permissions.st_mode & 0o022:
                return None
        return path
    except (OSError, RuntimeError):
        return None


def runtime_cache_key(command, target, source, *, environment=None):
    # Include paths and system headers are already represented in preprocessed bytes.
    executable = Path(command[0]).resolve()
    info = executable.stat()
    environment = _toolchain_environment(os.environ if environment is None else environment)
    configuration = [command, target, str(executable), info.st_size, info.st_mtime_ns,
                     info.st_ctime_ns, info.st_dev, info.st_ino, sorted(environment.items())]
    if executable.stem.lower() == "cl":
        for component in ("c1.dll", "c2.dll"):
            try:
                info = executable.with_name(component).stat()
            except FileNotFoundError:
                continue
            configuration.append((component, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))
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
        with work_directory(".runtime-", parent=path.parent) as temporary:
            pending = temporary / "object"
            pending.write_bytes(sha256(obj).digest() + obj)
            replace_output(pending, path)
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


@contextmanager
def cache_entry_lock(path, *, required=False):
    """Coordinate cache misses using a lock released when the file handle closes."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.with_suffix(".lock").open("a+b")
    except OSError:
        if required:
            raise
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
                    if required:
                        raise
                    break
                sleep(min(0.05, remaining))
        yield


def _cached_object(cache, obj, compile_object):
    data = read_cached_object(cache)
    if data is None:
        with cache_entry_lock(cache):
            data = read_cached_object(cache)
            if data is None:
                compile_object()
                save_cached_object(cache, obj.read_bytes())
                return obj
    obj.write_bytes(data)
    return obj


def cached_runtime(command, target, runtime, staging, cache_dir, *, preprocessor_flags=(),
                   execute=None, source_text=None, object_path=None):
    if execute is None:
        execute = run_compiler
    runtime = Path(runtime)
    cpp = runtime.suffix.lower() in {".cc", ".cpp", ".cxx"}
    if source_text is None:
        source = execute([*command, "-E", *preprocessor_flags, str(runtime)])
    else:
        source = execute([*command, "-E", *preprocessor_flags, "-x", "c++" if cpp else "c", "-"],
                         stdin=source_text.encode("utf-8"))
    obj = object_path or staging / (runtime.stem + (".obj" if target == WINDOWS else ".o"))
    cache = Path(cache_dir) / f"{runtime_cache_key(command, target, source)}.bin"

    def compile_object():
        prepared = obj.with_suffix(".ii" if cpp else ".i")
        prepared.write_bytes(source)
        execute([*command, "-c", str(prepared), "-o", str(obj)])

    return _cached_object(cache, obj, compile_object)


def include_headers(headers, output):
    directives = []
    for header in headers:
        header = os.fspath(header)
        explicit_system = header.startswith("<") and header.endswith(">")
        if not explicit_system and Path(header).is_file():
            path = Path(header).resolve()
            if path == output:
                raise NativeError(f"native output would overwrite header: {path}")
            location = path.as_posix()
            if '"' in location or "\n" in location or "\r" in location:
                raise NativeError(f"invalid native header path {location!r}")
            directives.append(f'#include "{location}"')
            continue
        name = header[1:-1] if explicit_system else header
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+(?:/[A-Za-z0-9_.+-]+)*", name):
            raise NativeError(f"invalid or missing native header {header!r}")
        directives.append(f"#include <{name}>")
    return tuple(dict.fromkeys(directives))


def native_constant_checks(language, constants):
    declaration = "_Static_assert" if language == "c" else "static_assert"
    assertions = ["#include <type_traits>"] if constants and language == "cpp" else []
    startup = []
    if any(isinstance(value, bytes) for _, value in constants):
        if language == "c":
            assertions.append("#include <string.h>")
        else:
            assertions.extend((
                "#include <cstddef>",
                "template<class Value, std::size_t Size>",
                "static constexpr bool y_header_text_matches(const Value& actual, const char (&expected)[Size]) {",
                "    using Unit = std::remove_cv_t<std::remove_extent_t<Value>>;",
                "    if constexpr (std::extent_v<Value> == Size && (std::is_same_v<Unit, char>",
                "#ifdef __cpp_char8_t",
                "                    || std::is_same_v<Unit, char8_t>",
                "#endif",
                "                    )) {",
                "        for (std::size_t i = 0; i < Size; ++i)",
                "            if ((unsigned char)actual[i] != (unsigned char)expected[i]) return false;",
                "        return true;",
                "    }",
                "    return false;",
                "}",
            ))
    for name, value in dict.fromkeys(constants):
        message = f"Native header constant {name} changed. Regenerate the Y binding for this target."
        if isinstance(value, bytes):
            expected = '"' + "".join(f"\\x{byte:02x}" for byte in value) + '"'
            if language == "cpp":
                assertions.append(f'static_assert(y_header_text_matches(({name}), {expected}), "{message}");')
            else:
                size = len(value) + 1
                char_array = f"_Generic(&({name}), char (*)[{size}]: 1, const char (*)[{size}]: 1, default: 0)"
                assertions.append(f'_Static_assert({char_array}, "{message}");')
                startup.append(f'if (memcmp(({name}), {expected}, {size}) != 0) y_fail(-1, "{message}");')
            continue
        bits = value & ((1 << 64) - 1)
        expected = f"UINT64_C({bits})"
        if language == "cpp":
            kind = f"std::remove_reference_t<decltype(({name}))>"
            integer = f"(std::is_integral_v<{kind}> || std::is_enum_v<{kind}>)"
        else:
            integer = f"(({name}) % 1 == 0)"
        assertions.append(f'{declaration}({integer} && sizeof({name}) <= sizeof(uint64_t) && '
                          f'(uint64_t)({name}) == {expected}, "{message}");')
    return tuple(assertions), tuple(startup)


def macro_definitions(definitions):
    selected = {}
    for definition in definitions:
        name, _, _ = definition.partition("=")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or any(char in definition for char in "\r\n\0"):
            raise NativeError(f"invalid native macro definition {definition!r}; expected NAME or NAME=VALUE")
        selected[name] = definition
    return tuple(selected.values())


def link_msvc(compiler, sources, library_flags, binary, *, include_dirs, opt_level,
              windows_gui, win32_widgets, pdb, cache_dir, execute, cpp_standard="17", environment=None,
              definitions=(), package_cflags=(), cache_sources=()):
    optimization = {"0": "/Od", "1": "/O1", "2": "/O2", "3": "/O2", "s": "/O1"}
    common = [compiler, "/nologo", "/utf-8", "/MD", optimization[opt_level]]
    standard_flag = "/std:c++23preview" if cpp_standard == "23" else f"/std:c++{cpp_standard}"
    common.extend("/I" + str(path) for path in (RUNTIME, *include_dirs))
    common.extend(package_cflags)
    common.extend("/D" + definition for definition in definitions)
    if win32_widgets:
        common.append("/DY_WIN32_WIDGETS")
    if pdb is not None:
        common.append("/Z7")
    objects = []
    for index, source in enumerate(sources):
        mode = (["/TC", "/std:c11"] if source.suffix.lower() == ".c"
                else ["/TP", standard_flag, "/EHsc"])
        obj = binary.with_name(f"unit-{index}.obj")
        command = [*common, *mode]
        compile_command = [*command, "/c", "/Fo" + str(obj)]
        generated = source.parent == binary.parent
        if cache_dir and (generated or source in cache_sources or source.parent == RUNTIME and source.suffix.lower() == ".c"):
            prepared = obj.with_suffix(".i")
            execute([*command, "/P", "/Fi" + str(prepared), str(source)])
            contents = prepared.read_bytes()
            if generated:
                staged_name = json.dumps(str(source), ensure_ascii=False).encode("utf-8")
                stable_name = json.dumps(source.name).encode("ascii")
                line_marker = rb"(?m)^(#line [0-9]+ )" + re.escape(staged_name) + rb"(?=\r?$)"
                contents = re.sub(line_marker, lambda match: match[1] + stable_name, contents)

            def compile_prepared():
                if generated:
                    prepared.write_bytes(contents)
                execute([*compile_command, str(prepared)])

            fingerprint = runtime_cache_key(command, WINDOWS, contents, environment=environment)
            _cached_object(Path(cache_dir) / f"{fingerprint}.bin", obj, compile_prepared)
        else:
            execute([*compile_command, str(source)])
        objects.append(str(obj))
    linker = str(Path(compiler).with_name("link.exe"))
    options = ["/NOLOGO", "/MACHINE:X64", "/OUT:" + str(binary)]
    if windows_gui:
        options.extend(("/SUBSYSTEM:WINDOWS", "/ENTRY:mainCRTStartup"))
    if pdb is not None:
        options.extend(("/DEBUG:FULL", "/PDB:" + str(pdb), "/PDBALTPATH:%_PDB%"))
    libraries = [flag[2:] + ".lib" if flag.startswith("-l") else flag for flag in library_flags]
    execute([linker, *options, *objects, *libraries])


def is_native_library_path(name):
    return "/" in name or "\\" in name or re.search(r"\.(?:a|lib|so(?:\.\d+)*)$", name) is not None


def _same_file_contents(left, right):
    if left.samefile(right):
        return True
    if left.stat().st_size != right.stat().st_size:
        return False
    with left.open("rb") as first, right.open("rb") as second:
        return file_digest(first, "sha256").digest() == file_digest(second, "sha256").digest()


def _runtime_libraries(paths, target):
    layout = {}
    for path in paths:
        source = Path(os.path.abspath(path))
        if not source.is_file():
            raise NativeError(f"runtime library does not exist: {source}")
        if target == WINDOWS:
            if source.suffix.casefold() != ".dll" or is_windows_reserved(source.name):
                raise NativeError(f"Windows runtime libraries require a DLL filename: {source}")
            destination = Path(source.name)
        else:
            if not re.search(r"\.so(?:\.[0-9]+)*$", source.name):
                raise NativeError(f"Linux runtime libraries require a shared object filename: {source}")
            destination = Path("lib") / source.name
        key = source.name.casefold() if target == WINDOWS or os.name == "nt" else source.name
        if key in layout:
            previous_destination, previous = layout[key]
            if ((target != WINDOWS and previous_destination.name != destination.name)
                    or not _same_file_contents(previous, source)):
                raise NativeError(f"runtime library filename conflict between {previous} and {source}")
        else:
            layout[key] = destination, source
    return tuple(layout.values())


@contextmanager
def _publish_runtime_libraries(layout, staging, output):
    if not layout:
        yield
        return
    pending_files = []
    for relative, source in layout:
        pending = staging / "runtime" / relative
        pending.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, pending)
        pending_files.append((pending, output.parent / relative))

    with cache_entry_lock(output.parent / ".yc-runtime", required=True):
        new_files = []
        for pending, destination in pending_files:
            if destination == output or destination.parent != destination.parent.resolve() or destination.is_symlink():
                raise NativeError(f"invalid runtime library output path: {destination}")
            if destination.exists():
                if not destination.is_file() or not _same_file_contents(pending, destination):
                    raise NativeError(f"runtime library differs from existing {destination}; choose a fresh output directory")
            else:
                new_files.append((pending, destination))
        published = []
        try:
            for pending, destination in new_files:
                destination.parent.mkdir(parents=True, exist_ok=True)
                replace_output(pending, destination)
                published.append(destination)
            yield
        except BaseException:
            for destination in reversed(published):
                with suppress(OSError):
                    destination.unlink(missing_ok=True)
            raise


def _foreign_call_locations(instructions, locations):
    if not locations:
        return {}
    pending = iter(sorted(locations.items()))
    next_location = next(pending, None)
    current = None
    result = {}
    for pc, (opcode, operands) in enumerate(instructions):
        while next_location is not None and next_location[0] <= pc:
            current = next_location[1]
            next_location = next(pending, None)
        if opcode == "FCALL" and current is not None:
            result.setdefault(operands[0], current)
    return result


def _validate_cpp_headers(imports, headers):
    if headers:
        return
    if any(call.accesses_variable for call in imports):
        raise NativeError("C++ variable bindings require a C++ header")
    if any(call.operation for call in imports):
        raise NativeError("C++ object bindings require --native-cpp-header")
    if any(call.overloaded_operator for call in imports):
        raise NativeError("C++ operator bindings require a C++ header")
    if any(call.records for call in imports):
        raise NativeError("C++ record bindings require --native-cpp-header")
    if any(call.pointers for call in imports):
        raise NativeError("C++ typed pointer bindings require --native-cpp-header")
    if any(call.named_scalars for call in imports):
        raise NativeError("C++ named scalar bindings require --native-cpp-header")
    if any("<" in call.symbol for call in imports):
        raise NativeError("C++ template bindings require a C++ header")


def emit_cpp_adapter(ir, *, instructions=None, locations=None, c_headers=(), cpp_headers=(), constant_checks=()):
    """Render the same C++ wrappers used by a native build."""
    if instructions is None:
        try:
            instructions = parse_ir(ir)
        except IRError as error:
            raise NativeError(str(error)) from error
    binding_locations = _foreign_call_locations(instructions, locations)
    imports = {}
    emit_c(ir, instructions=instructions, cpp_imports=imports, c_headers=c_headers,
           binding_locations=binding_locations)
    _validate_cpp_headers(imports, cpp_headers)
    return emit_cpp_imports(imports, cpp_headers, binding_locations, constant_checks=constant_checks)


def build(ir, target, output, compiler=None, *, opt_level="2", cache_dir=None, instructions=None,
          compiler_timeout=None, native_debug=False, locations=None, diagnostic_locations=None, windows_gui=False,
          native_sources=(), native_libraries=(), native_runtime_libraries=(), gui_backend="tk",
          native_c_headers=(), native_cpp_headers=(), native_include_dirs=(), cpp_standard=None, native_defines=(),
          native_packages=(), pkg_config=None, pkg_config_static=False, native_sanitizers=(), native_rpaths=(),
          linux_libc=None, compact_native=False):
    """Build a native executable, or validate it in temporary storage if output is None."""
    if target not in TARGETS:
        raise NativeError(f"unsupported target {target!r}")
    if opt_level not in OPT_LEVELS:
        raise NativeError(f"unsupported optimization level {opt_level!r}")
    if cpp_standard is not None and cpp_standard not in CPP_STANDARDS:
        raise NativeError(f"unsupported C++ standard {cpp_standard!r}")
    if windows_gui and target != WINDOWS:
        raise NativeError("the Windows GUI subsystem requires a Windows target")
    runtime_libraries = _runtime_libraries(native_runtime_libraries, target)
    if runtime_libraries and target in LINUX_TARGETS:
        native_rpaths = ("$ORIGIN/lib", *native_rpaths)
    if native_rpaths and target not in LINUX_TARGETS:
        raise NativeError("native runtime library paths require a Linux target")
    if native_rpaths and linux_libc == "musl":
        raise NativeError("runtime library paths require a dynamic build")
    if any(not isinstance(path, str) or not path or "\0" in path for path in native_rpaths):
        raise NativeError("native runtime library paths must be nonempty strings")
    if gui_backend not in {"tk", "win32"} or (gui_backend == "win32" and target != WINDOWS):
        raise NativeError("the Win32 widget backend requires a Windows target")
    if compiler_timeout is not None and (not isfinite(compiler_timeout) or compiler_timeout <= 0):
        raise NativeError("C toolchain timeout must be positive and finite")
    output = Path(output).resolve() if output is not None else None
    cache_dir = os.environ.get("Y_CACHE_DIR") if cache_dir is None else cache_dir
    command, environment = compiler_setup(target, compiler, linux_libc=linux_libc, cache_dir=cache_dir)
    driver = Path(command[0]).stem.lower()
    uses_zig = driver == "zig"
    uses_msvc = driver == "cl"
    sanitizer_flags = []
    if native_sanitizers:
        selected = tuple(dict.fromkeys(native_sanitizers))
        if any(name not in NATIVE_SANITIZERS for name in selected):
            raise NativeError("native sanitizers must be address or undefined")
        if target not in LINUX_TARGETS or uses_zig or uses_msvc:
            raise NativeError("native sanitizers require a Linux GCC or Clang target")
        sanitizer_flags = ["-fsanitize=" + ",".join(selected), "-fno-omit-frame-pointer", "-fno-sanitize-recover=all"]
        native_debug = True
    try:
        cross = target != host_target()
    except NativeError:
        cross = True
    headers_after_libc = uses_zig and target in LINUX_TARGETS and linux_libc != "musl"
    package_cflags, package_libraries = package_flags(native_packages, executable=pkg_config, msvc=uses_msvc,
                                                     static=pkg_config_static, cross=cross, timeout=compiler_timeout,
                                                     headers_after_libc=headers_after_libc)
    package_defines, package_cflags = split_defines(package_cflags, msvc=uses_msvc)
    debug_defines = ("YC_DEBUG_OWNED_TEXT=1", "YC_DEBUG_BYTE_BUFFERS=1") if native_debug else ()
    definitions = macro_definitions((*package_defines, *native_defines, *debug_defines))
    execute = partial(run_compiler, timeout=compiler_timeout, environment=environment)
    headers = read_native_headers(ir)
    constants = read_native_constants(ir)
    c_headers = include_headers((*headers["c"], *native_c_headers), output)
    cpp_headers = include_headers((*headers["cpp"], *native_cpp_headers), output)
    c_checks, startup_checks = native_constant_checks("c", constants["c"])
    cpp_checks, _ = native_constant_checks("cpp", constants["cpp"])
    include_dirs = []
    for directory in native_include_dirs:
        path = Path(directory).resolve()
        if not path.is_dir():
            raise NativeError(f"native include directory does not exist: {path}")
        include_dirs.append(path)
    include_flags = [option for path in include_dirs for option in ("-I", str(path))]
    compile_flags = [*include_flags, *package_cflags, *("-D" + definition for definition in definitions)]
    cpp_imports = {}
    segmentation = ({"segment_size": _MSVC_SEGMENT_SIZE, "segment_threshold": _MSVC_SEGMENT_SIZE}
                    if uses_msvc else {})
    if instructions is None and (compact_native or diagnostic_locations or locations):
        try:
            instructions = parse_ir(ir)
        except IRError as error:
            raise NativeError(str(error)) from error
    source = None
    binding_locations = _foreign_call_locations(instructions, diagnostic_locations or locations)
    if compact_native and not native_debug and not windows_gui:
        from .compact_native import emit_compact

        source = emit_compact(instructions, locations, c_headers=c_headers, cpp_imports=cpp_imports,
                              binding_locations=binding_locations, constant_checks=c_checks, startup_checks=startup_checks)
    if source is None:
        source = emit_c(ir, instructions=instructions, locations=locations, binding_locations=binding_locations,
                        gui_backend=gui_backend, cpp_imports=cpp_imports, c_headers=c_headers, constant_checks=c_checks,
                        startup_checks=startup_checks,
                        native_debug=native_debug, **segmentation)
    features = read_native_cpp_features(ir) | cpp_binding_features(cpp_imports)
    if cpp_standard is None:
        cpp_standard = str(max((CPP_FEATURE_MINIMUM[feature] for feature in features), default=17))
    else:
        for feature, minimum in CPP_FEATURE_MINIMUM.items():
            if feature in features and int(cpp_standard) < minimum:
                raise NativeError(f"{feature} bindings require C++{minimum}")
    _validate_cpp_headers(cpp_imports, cpp_headers)
    native_sources = tuple(Path(path).resolve() for path in native_sources)
    c_sources, cpp_sources = [], []
    for path in native_sources:
        suffix = path.suffix.lower()
        if suffix not in {".c", ".cc", ".cpp", ".cxx"} or not path.is_file():
            raise NativeError(f"native extension source must be a C or C++ file: {path}")
        if path == output:
            raise NativeError(f"native output would overwrite extension source: {path}")
        (c_sources if suffix == ".c" else cpp_sources).append(path)
    library_flags = []
    for name in native_libraries:
        if is_native_library_path(name):
            library = Path(name).resolve()
            if not library.is_file():
                raise NativeError(f"native library file does not exist: {library}")
            if library == output:
                raise NativeError(f"native output would overwrite library: {library}")
            library_flags.append(str(library))
        elif re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", name):
            library_flags.append("-l" + name)
        else:
            raise NativeError(f"invalid native library name {name!r}")
    library_flags.extend(package_libraries)
    gui = " = y_gui_call(" in source
    win32_widgets = gui and gui_backend == "win32"
    threads = " = y_thread_call(" in source
    http = any(f" = y_http_{name}(" in source for name in ("open", "read", "close", "header"))
    http_libraries = ("-lcurl", "-pthread")
    if http and headers_after_libc:
        curl_cflags, curl_libraries = package_flags(("libcurl",), executable=pkg_config, cross=cross,
                                                 timeout=compiler_timeout, headers_after_libc=True)
        compile_flags.extend(curl_cflags)
        http_libraries = (*curl_libraries, "-pthread")
    use_cpp = bool(cpp_imports or cpp_headers or cpp_sources or cpp_checks)
    if gui and linux_libc == "musl":
        raise NativeError("the Linux GUI requires a dynamic glibc build")
    if (uses_zig and target in LINUX_TARGETS and linux_libc is None
            and (gui or http or library_flags or use_cpp or native_rpaths)):
        command = compiler_command(target, command[0], dynamic_linux=True)
    if cache_dir and not uses_zig and not uses_msvc:
        # Resolve a bare tool name once so the cache keys the same executable we run.
        executable = shutil.which(command[0])
        if executable is None:
            raise NativeError(f"could not start C toolchain: {command[0]!r} not found")
        command[0] = str(Path(executable).absolute())
    elif uses_zig:
        cache_dir = None
    cpp_command = cplusplus_command(command) if use_cpp and not uses_msvc else None
    debug_flags = []
    if native_debug:
        # The staged executable is published on its own, so keep PE line tables in it.
        debug_flags.append("-gdwarf" if target == WINDOWS and uses_zig else "-g")
    elif uses_zig:
        # Zig otherwise records the generated sources' temporary paths in DWARF.
        debug_flags.append("-g0")
    release_size = opt_level == "s" and not native_debug
    trim_sections = release_size and target in LINUX_TARGETS
    section_flags = ("-ffunction-sections", "-fdata-sections") if trim_sections else ()
    command.extend(["-std=c11", f"-O{opt_level}", "-I", str(RUNTIME), *compile_flags, *sanitizer_flags, *debug_flags,
                    *section_flags])
    if win32_widgets:
        command.append("-DY_WIN32_WIDGETS")
    if threads and target in LINUX_TARGETS:
        command.append("-pthread")
    staging_parent = None
    if output is not None:
        # Stage the link beside the final output so a failed build cannot replace it.
        staging_parent = output.parent
        staging_parent.mkdir(parents=True, exist_ok=True)
    with work_directory(".y-build-", parent=staging_parent) as staging:
        c_path = staging / "program.c"
        c_path.write_text(source, encoding="utf-8")
        binary = staging / ("program.exe" if target == WINDOWS else "program")
        units = [RUNTIME / "native_runtime.c"]
        if '#include "native_foreign_text.h"' in source:
            units.append(RUNTIME / "native_foreign_text.c")
        argument_text = " = y_argument_text(" in source
        directory_text = any(call in source for call in (" = y_directory_read_text(", " = y_working_directory_text("))
        file_line_text = " = y_file_read_line_text(" in source
        stdin_line_text = " = y_stdin_read_line_text(" in source
        if (argument_text or directory_text or file_line_text or stdin_line_text or "y_owned_text_view(" in source
                or '#include "native_foreign_text.h"' in source):
            units.append(RUNTIME / "native_owned_text.c")
        if '#include "native_text_format.h"' in source:
            units.append(RUNTIME / "native_text_format.c")
        if " = y_format_text(" in source:
            units.append(RUNTIME / "native_text_format_owned.c")
        text_split = any(call in source for call in (" = y_split_text(", " = y_split_space(", " = y_split_line("))
        text_replace = " = y_replace_text(" in source
        if text_split or text_replace or any(helper in source for helper in (
                " = y_find_text(", "y_rfind_text(", " = y_count_text(")):
            units.append(RUNTIME / "native_text_search.c")
        if text_split:
            units.append(RUNTIME / "native_text_split.c")
        if text_replace:
            units.append(RUNTIME / "native_text_replace.c")
        if '#include "native_foreign_callback.h"' in source:
            units.append(RUNTIME / "native_foreign_callback.c")
        if '#include "native_foreign_resource.h"' in source:
            units.append(RUNTIME / "native_foreign_resource.c")
        if http:
            units.append(RUNTIME / "native_http.c")
        process = " = y_process_run(" in source
        if process:
            units.append(RUNTIME / "native_process.c")
        packed_file = " = y_packed_file_call(" in source
        packed_socket = " = y_packed_socket_call(" in source
        desktop = " = y_desktop_call(" in source
        if (packed_file or directory_text or file_line_text
                or any(helper in source for helper in (" = y_system_call(", "y_file_open_utf8(", "y_file_info_utf8(",
                                                       "y_directory_open_utf8(", "y_directory_create_utf8(",
                                                       "y_file_unlink_utf8(", "y_file_replace_utf8(",
                                                       "y_file_write_utf8(", "y_file_write_atomic("))):
            units.append(RUNTIME / "native_system.c")
        if directory_text:
            units.append(RUNTIME / "native_directory_text.c")
        if file_line_text:
            units.append(RUNTIME / "native_file_line.c")
        if stdin_line_text:
            units.append(RUNTIME / "native_input_text.c")
        network = " = y_network_call(" in source or packed_socket
        arguments = argument_text or " = y_argument_call(" in source
        if network:
            units.append(RUNTIME / "native_network.c")
        if gui:
            units.append(RUNTIME / "native_gui.c")
        if win32_widgets:
            units.append(RUNTIME / "native_gui_win32.c")
        if ('#include "native_foreign_buffer.h"' in source or " = y_buffer_call(" in source
                or "y_init_byte_literals(" in source or "y_buffer_append_utf8(" in source
                or packed_file or packed_socket or desktop or process or http):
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
        if argument_text:
            units.append(RUNTIME / "native_args_text.c")
        program = c_path
        if cache_dir and not uses_msvc:
            units = [cached_runtime(command, target, unit, staging, cache_dir, execute=execute)
                     for unit in units]
            if native_debug:
                # Reading from stdin keeps the generated filename stable and preserves user #line markers.
                program = cached_runtime(command, target, c_path, staging, cache_dir,
                                         execute=execute, source_text=source)
            else:
                program = cached_runtime(command, target, c_path, staging, cache_dir,
                                         preprocessor_flags=("-P",), execute=execute)
                c_sources = [cached_runtime(command, target, path, staging, cache_dir, execute=execute,
                                            object_path=staging / f"application-c-{index}.o")
                             for index, path in enumerate(c_sources)]
        link_options = ["-s"] if release_size and not uses_msvc else []
        if trim_sections:
            link_options.append("-Wl,--gc-sections")
        if gui and target in LINUX_TARGETS:
            link_options.append("-ldl")
        if target in LINUX_TARGETS and ("y_f64_sqrt(" in source or "y_f64_math_" in source):
            link_options.append("-lm")
        for path in dict.fromkeys(native_rpaths):
            link_options.extend(("-Xlinker", "-rpath", "-Xlinker", path))
        if target == WINDOWS:
            if windows_gui and not uses_msvc:
                link_options.append("-Wl,--subsystem,windows")
            if network:
                link_options.append("-lws2_32")
            if arguments:
                link_options.append("-lshell32")
            if desktop or win32_widgets:
                link_options.extend(("-luser32", "-lgdi32"))
            if win32_widgets:
                link_options.extend(("-lcomctl32", "-lcomdlg32", "-lole32", "-lwindowscodecs", "-luuid"))
        if http:
            link_options.extend(("-lwinhttp",) if target == WINDOWS else http_libraries)
        link_options.extend(library_flags)
        inputs = [program, *units, *c_sources]
        link_command = command
        adapter = None
        adapter_text = None
        application_sources = frozenset((*c_sources, *cpp_sources))
        if cpp_imports or cpp_headers or cpp_checks:
            adapter = staging / "foreign.cpp"
            adapter_text = emit_cpp_imports(cpp_imports, cpp_headers, binding_locations, constant_checks=cpp_checks)
            adapter.write_text(adapter_text, encoding="utf-8")
            cpp_sources.append(adapter)
        pdb = None
        if uses_msvc:
            if native_debug:
                pdb = binary.with_name((output or binary).name + ".pdb")
            link_msvc(command[0], [*inputs, *cpp_sources], link_options, binary,
                      include_dirs=include_dirs, opt_level=opt_level, windows_gui=windows_gui,
                      win32_widgets=win32_widgets, pdb=pdb, cache_dir=cache_dir if not native_debug else None,
                      execute=execute, cpp_standard=cpp_standard, environment=environment, definitions=definitions,
                      package_cflags=package_cflags, cache_sources=application_sources)
        elif cpp_command:
            cpp_flags = [f"-O{opt_level}", *sanitizer_flags, *debug_flags, *section_flags]
            if uses_zig and "std::expected" in features:
                # Zig's libc++ can expose the removed function alongside the C++23 class template.
                cpp_flags.append("-U_LIBCPP_ENABLE_CXX17_REMOVED_UNEXPECTED_FUNCTIONS")
            if threads and target in LINUX_TARGETS:
                cpp_flags.append("-pthread")
            objects = []
            for index, path in enumerate([*inputs, *cpp_sources]):
                suffix = path.suffix.lower()
                if suffix not in {".c", ".cc", ".cpp", ".cxx"}:
                    objects.append(path)
                    continue
                obj = staging / f"foreign-link-{index}.o"
                driver = (command if suffix == ".c" else
                          [*cpp_command, *cpp_flags, f"-std=c++{cpp_standard}", "-I", str(RUNTIME), *compile_flags])
                if cache_dir and not native_debug:
                    cached_runtime(driver, target, path, staging, cache_dir, execute=execute, object_path=obj,
                                   source_text=adapter_text if path == adapter else None)
                else:
                    execute([*driver, "-c", str(path), "-o", str(obj)])
                objects.append(obj)
            inputs = objects
            link_command = [*cpp_command, *cpp_flags]
        if not uses_msvc:
            execute([*link_command, *map(str, inputs), *link_options, "-o", str(binary)])
        check_executable(binary, target, windows_gui=windows_gui)
        if output is not None:
            with _publish_runtime_libraries(runtime_libraries, staging, output):
                if pdb is not None:
                    replace_output(pdb, output.with_name(pdb.name))
                replace_output(binary, output)
    return output
