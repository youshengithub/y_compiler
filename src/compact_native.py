"""Lower verified scalar IR functions to C locals and direct calls."""

from collections import deque
from dataclasses import dataclass
import json

from .foreign import SCALARS
from .foreign_types import ForeignScalar
from .ir import DYNAMIC_TEXT_OPERATIONS, F64_COMPARISONS, REGISTERS, TEXT_OPERATIONS, Address
from .native import (
    ARITHMETIC, BITWISE, COMPARE, FLOAT_BINARY, FLOAT_OPERATIONS, FLOAT_VALUES, OUTPUT,
    _foreign_wrapper_code, _literal_text_code, _lower_text_instruction, constant, float_value,
    foreign_scalar_guard,
)


_EAX, _EBX, _EFG = (REGISTERS[name] for name in ("EAX", "EBX", "EFG"))
_REGISTERS = {_EAX: "y_eax", _EBX: "y_ebx", _EFG: "y_efg"}
_SCALAR = {"MOV", "NOT", *ARITHMETIC, *BITWISE, *FLOAT_VALUES}
_FOREIGN_SCALARS = (SCALARS.keys() - {"ptr", "monostate"}) | {"real32"}
_MAX_FRAME_WORDS = 1024
_MAX_CALL_WORDS = 8192


class _FullRuntimeRequired(Exception):
    pass


@dataclass(frozen=True)
class _State:
    allocated: int
    initialized: frozenset[int]
    stack: tuple[str, ...] = ()

    def merge(self, other):
        if self.stack != other.stack:
            raise _FullRuntimeRequired
        return _State(min(self.allocated, other.allocated), self.initialized & other.initialized, self.stack)


@dataclass(frozen=True)
class _IndexedCell:
    base: int
    index: int
    bound: int
    stride: int

    def position(self, pc):
        index = f"y_check_index({_name(self.index)}, {self.bound}, {pc})"
        return f"{self.base} + {self.stride} * {index}" if self.stride != 1 else f"{self.base} + {index}"


def _cell(operand, state):
    if not isinstance(operand, Address):
        raise _FullRuntimeRequired
    if operand.fixed in _REGISTERS:
        return operand.fixed
    if operand.mode != "$":
        raise _FullRuntimeRequired
    base = operand.base + operand.offset
    if not 0 <= base < state.allocated:
        raise _FullRuntimeRequired
    if not operand.index_mode:
        return base
    index = operand.index
    if operand.index_frame is not None or not (
        operand.index_mode == "$" and 0 <= index < state.allocated
        or operand.index_mode == "%" and index in _REGISTERS
    ):
        raise _FullRuntimeRequired
    if index not in state.initialized or operand.index_bound < 1 or operand.index_scale < 1:
        raise _FullRuntimeRequired
    peak = base + (operand.index_bound - 1) * operand.index_scale
    if peak >= state.allocated:
        raise _FullRuntimeRequired
    return _IndexedCell(base, index, operand.index_bound, operand.index_scale)


def _name(cell):
    return _REGISTERS.get(cell, f"y_locals[{cell}]")


def _require_initialized(cell, state):
    if isinstance(cell, _IndexedCell):
        if any(cell.base + index * cell.stride not in state.initialized for index in range(cell.bound)):
            raise _FullRuntimeRequired
    elif cell not in state.initialized:
        raise _FullRuntimeRequired


def _value(operand, state, pc):
    if isinstance(operand, int):
        return constant(operand)
    cell = _cell(operand, state)
    _require_initialized(cell, state)
    if isinstance(cell, _IndexedCell):
        return f"y_locals[{cell.position(pc)}]"
    return _name(cell)


def _assignment(cell, pc, expression):
    if isinstance(cell, _IndexedCell):
        slot = "y_locals[y_destination]"
        return ["{", f"    int64_t y_destination = {cell.position(pc)};",
                f"    {slot} = {expression(slot)};", "}"]
    name = _name(cell)
    return [f"{name} = {expression(name)};"]


def _assigned(cell, state):
    if isinstance(cell, _IndexedCell):
        return state.initialized | {cell.base} if cell.bound == 1 else state.initialized
    return state.initialized | {cell}


def _definition(entry, arity):
    parameters = ", ".join(("int64_t y_return_address", *(f"int64_t y_arg{index}" for index in range(arity))))
    return f"static int64_t y_fn_{entry}({parameters})"


def _foreign_call(pc, target, state, root, wrapper):
    if (target.operation or target.uses_resource or target.variadic_start is not None
            or not all(isinstance(kind, ForeignScalar) or kind in _FOREIGN_SCALARS
                       for kind in target.parameters)
            or not (isinstance(target.result, ForeignScalar) or target.result in _FOREIGN_SCALARS | {"void"})):
        raise _FullRuntimeRequired
    if target.arity > state.allocated or not all(index in state.initialized for index in range(target.arity)):
        raise _FullRuntimeRequired
    caller = "-1" if root else "y_return_address - 1"
    fail = f"y_fail_foreign_at({pc}, {caller}, "
    checks = (foreign_scalar_guard(kind, _name(index), f"argument {index + 1}", fail=fail)
              for index, kind in target.parameter_slots())
    arguments = "y_locals" if target.arity else "NULL"
    reason = "y_ffi_cpp_exception()" if target.language == "cpp" else '"foreign function failed"'
    return [*(check for check in checks if check),
            f"if (!{wrapper}(NULL, {arguments}, &y_eax)) {fail}{reason});"]


def _lower(pc, name, operands, state, root, foreign_wrappers):
    allocated, initialized, stack = state.allocated, state.initialized, state.stack
    code = []
    following = (pc + 1,)
    call = None
    if name == "ALLOC":
        size, = operands
        if stack or not isinstance(size, int) or not 0 <= size < _MAX_FRAME_WORDS:
            raise _FullRuntimeRequired
        allocated = max(allocated, size + 1)
    elif name == "CLEAR":
        start = _cell(operands[0], state)
        count = operands[1]
        if not isinstance(start, int) or start < 0 or not isinstance(count, int) or not 0 <= count <= allocated - start:
            raise _FullRuntimeRequired
        initialized = initialized | set(range(start, start + count))
        if count:
            code.append(f"memset(&y_locals[{start}], 0, {count} * sizeof y_locals[0]);")
    elif name == "CHECKIDX":
        index, bound = (_value(operand, state, pc) for operand in operands)
        code.append(f"(void)y_check_index({index}, {bound}, {pc});")
    elif name in _SCALAR:
        destination, source = operands
        cell = _cell(destination, state)
        right = _value(source, state, pc)
        if name in ARITHMETIC or name in BITWISE or name in FLOAT_BINARY:
            _require_initialized(cell, state)

        def expression(left):
            if name in FLOAT_VALUES:
                return float_value(name, left, right, str(pc))
            if name in ARITHMETIC:
                return f"{ARITHMETIC[name]}({left}, {right}, {pc})"
            if name in BITWISE:
                return f"{left} {BITWISE[name]} {right}"
            return f"~{right}" if name == "NOT" else right

        code = _assignment(cell, pc, expression)
        initialized = _assigned(cell, state)
    elif name in COMPARE or name in F64_COMPARISONS:
        left, right = (_value(operand, state, pc) for operand in operands)
        ordered = all(isinstance(operand, Address) and operand.index_mode for operand in operands)
        if ordered:
            code.extend(("{", f"    int64_t y_left = {left};"))
            left = "y_left"
        if name in F64_COMPARISONS:
            left, right = f"y_f64_value({left})", f"y_f64_value({right})"
            name = name[1:]
        initialized = initialized | {_EFG}
        compare = f"y_efg = !({left} {COMPARE[name]} {right});"
        code.extend(("    " + compare, "}") if ordered else (compare,))
    elif name == "RF":
        if _EFG not in initialized:
            raise _FullRuntimeRequired
        code.append("y_efg = !y_efg;")
    elif name in {"JMP", "JPIF", "JPNIF"}:
        offset, = operands
        if not isinstance(offset, int):
            raise _FullRuntimeRequired
        target = pc + offset
        following = (target,)
        jump = f"goto y_pc_{target};"
        if name != "JMP":
            if _EFG not in initialized:
                raise _FullRuntimeRequired
            jump = f"if (y_efg == {int(name == 'JPIF')}) {jump}"
            following += (pc + 1,)
        code.append(jump)
    elif name == "PUSH":
        code.append(f"y_s{len(stack)} = {_value(operands[0], state, pc)};")
        stack += ("value",)
    elif name == "POP":
        if not stack or stack[-1] != "value":
            raise _FullRuntimeRequired
        cell = _cell(operands[0], state)
        stack = stack[:-1]
        initialized = _assigned(cell, state)
        code = _assignment(cell, pc, lambda _: f"y_s{len(stack)}")
    elif name == "FRAME":
        if _EBX in initialized:
            code.append(f"y_s{len(stack)} = y_ebx;")
            stack += ("frame-with-ebx",)
        else:
            stack += ("frame",)
    elif name == "CALL":
        marker = len(stack) - 1
        while marker >= 0 and stack[marker] == "value":
            marker -= 1
        if marker < 0:
            raise _FullRuntimeRequired
        positions = range(marker + 1, len(stack))
        call = pc + operands[0], len(positions)
        arguments = ", ".join((str(pc + 1), *(f"y_s{index}" for index in positions)))
        code.extend((f"y_eax = y_fn_{call[0]}({arguments});", f"y_efg = {pc + 1};"))
        initialized = initialized | {_EAX, _EFG}
        if stack[marker] == "frame-with-ebx":
            code.append(f"y_ebx = y_s{marker};")
            initialized = initialized | {_EBX}
        else:
            initialized = initialized - {_EBX}
        stack = stack[:marker]
    elif name == "FCALL":
        target, = operands
        code = _foreign_call(pc, target, state, root, foreign_wrappers[target])
        initialized = initialized | {_EAX}
    elif name in OUTPUT:
        code.append(f"{OUTPUT[name]}({_value(operands[0], state, pc)}, {pc});")
    elif name == "RSTEP":
        current, stride, stop = (_value(operand, state, pc) for operand in operands)
        code.append(f"y_eax = y_range_step({current}, {stride}, {stop}, {pc});")
        initialized = initialized | {_EAX}
    elif name in TEXT_OPERATIONS:
        if name in DYNAMIC_TEXT_OPERATIONS or name == "TFOUT":
            raise _FullRuntimeRequired
        code = _lower_text_instruction(name, operands, pc, lambda operand: _value(operand, state, pc),
                                       accumulator="y_eax", secondary="y_ebx", condition="y_efg", location=str(pc))
        if name in {"TEXT", "TLEN", "TBYTELEN", "TVALID", "TFIND", "TSTARTS", "TENDS"}:
            initialized = initialized | {_EAX}
        elif name == "TEQUAL":
            initialized = initialized | {_EFG}
        elif name == "TSTEP":
            initialized = initialized | {_EAX, _EBX}
    elif name == "EXIT" and root:
        code.append(f"return y_finish((uint8_t)({_value(operands[0], state, pc)}));")
        following = ()
    elif name == "RET" and not root and not stack and _EAX in initialized:
        code.append("return y_eax;")
        following = ()
    elif name != "NOP":
        raise _FullRuntimeRequired
    if len(stack) > _MAX_FRAME_WORDS:
        raise _FullRuntimeRequired
    return _State(allocated, initialized, stack), following, code, call


@dataclass
class _Function:
    arity: int
    states: dict
    code: dict
    calls: dict
    words: int


def _function(instructions, entry, arity, foreign_wrappers):
    root = entry == 0
    if arity > 32:
        raise _FullRuntimeRequired
    initial = frozenset(_REGISTERS if root else (_EAX, *range(arity)))
    states = {entry: _State(arity, initial)}
    fragments = {}
    calls = {}
    words = 0
    waiting = deque((entry,))
    while waiting:
        pc = waiting.popleft()
        state = states[pc]
        if pc == len(instructions) and root:
            fragments[pc] = ["return y_finish(0);"]
            continue
        if pc < 0 or pc >= len(instructions):
            raise _FullRuntimeRequired
        name, operands = instructions[pc]
        after, following, fragments[pc], call = _lower(pc, name, operands, state, root, foreign_wrappers)
        if call is not None:
            calls[pc] = call
        # A Y call marker occupies seven cells in the original stack.
        stack_words = sum(1 if item == "value" else 7 for item in after.stack)
        words = max(words, after.allocated + stack_words)
        for target in following:
            previous = states.get(target)
            current = after if previous is None else previous.merge(after)
            if current != previous:
                states[target] = current
                waiting.append(target)
    return _Function(arity, states, fragments, calls, words)


def _verified_functions(instructions, foreign_wrappers):
    functions = {}
    occupied = set()
    pending = [(0, 0)]
    while pending:
        entry, arity = pending.pop()
        if entry in functions:
            if functions[entry].arity != arity:
                raise _FullRuntimeRequired
            continue
        function = _function(instructions, entry, arity, foreign_wrappers)
        if not occupied.isdisjoint(function.states):
            raise _FullRuntimeRequired
        functions[entry] = function
        occupied.update(function.states)
        pending.extend(function.calls.values())

    def bound(entry, active):
        if entry in active:
            raise _FullRuntimeRequired
        if entry not in limits:
            function = functions[entry]
            nested = max((bound(target, active | {entry}) for target, _ in function.calls.values()), default=0)
            limits[entry] = function.words + nested
        return limits[entry]

    limits = {}
    if bound(0, set()) > _MAX_CALL_WORDS:
        raise _FullRuntimeRequired
    return functions


def emit_compact(instructions, locations=None, *, c_headers=(), cpp_imports=None, binding_locations=None,
                 constant_checks=(), startup_checks=()):
    """Return C when scalar local storage and call frames can be verified."""
    if not instructions:
        return None
    foreign_calls = dict.fromkeys(args[0] for name, args in instructions if name == "FCALL")
    foreign_wrappers = {call: f"y_ffi_{index}" for index, call in enumerate(foreign_calls)}
    try:
        functions = _verified_functions(instructions, foreign_wrappers)
    except (_FullRuntimeRequired, RecursionError):
        return None
    live = sorted(pc for function in functions.values() for pc in function.states if pc < len(instructions))
    operations = {instructions[pc][0] for pc in live}
    used_calls = dict.fromkeys(instructions[pc][1][0] for pc in live if instructions[pc][0] == "FCALL")
    if cpp_imports is None and any(call.language == "cpp" for call in used_calls):
        return None
    output = ['#include "native_runtime.h"']
    if operations & FLOAT_OPERATIONS:
        output.append('#include "native_float64.h"')
    if "TSTEP" in operations:
        output.append('#include "native_text.h"')
    if used_calls:
        output.extend(("#include <limits.h>", "#include <stdbool.h>", "#include <wchar.h>"))
    output.extend(c_headers)
    output.extend(constant_checks)
    output.append("")
    if operations & (TEXT_OPERATIONS - {"TEXT"}):
        output.extend(_literal_text_code(instructions))
    rows = [
        (pc, line, json.dumps(path, ensure_ascii=False).replace("?", r"\?"))
        for pc, (path, line) in sorted((locations or {}).items())
    ]
    if rows:
        output.append("static const YSourceLocation y_sources[] = {")
        output.extend(f"    {{{pc}, {line}, {path}}}," for pc, line, path in rows)
        output.extend(("};", ""))
    output.extend(_foreign_wrapper_code({call: foreign_wrappers[call] for call in used_calls}, c_headers,
                                        cpp_imports, binding_locations))
    output.extend(_definition(entry, function.arity) + ";" for entry, function in functions.items() if entry)
    for entry, function in functions.items():
        output.append("")
        output.append(("int main(void)" if entry == 0 else _definition(entry, function.arity)) + " {")
        initial_eax = "0" if entry == 0 else "y_return_address"
        output.append(f"    int64_t y_eax = {initial_eax}, y_ebx = 0, y_efg = 0;")
        slots = max(state.allocated for state in function.states.values())
        temporaries = max(len(state.stack) for state in function.states.values())
        if slots:
            output.append(f"    int64_t y_locals[{slots}];")
            output.extend(f"    y_locals[{slot}] = y_arg{slot};" for slot in range(function.arity))
        output.extend(f"    int64_t y_s{slot};" for slot in range(temporaries))
        if entry == 0:
            output.append("    y_io_init();")
            output.extend("    " + check for check in startup_checks)
            if rows:
                output.append("    y_init_source_locations(y_sources, sizeof y_sources / sizeof y_sources[0]);")
        output.append(f"    goto y_pc_{entry};")
        for pc, code in sorted(function.code.items()):
            output.append(f"y_pc_{pc}: ;")
            output.extend("    " + line for line in code)
        output.append("}")
    return "\n".join((*output, ""))
