"""Execute parsed Y IR with the integer and memory rules of the native runtime."""

from contextlib import ExitStack
from dataclasses import dataclass
from operator import ne
from os import getcwd
from os.path import abspath, basename, normcase
from pathlib import Path
import re
import sys
import time
from zlib import crc32

from ..frontend.integer_literals import character_literal, integer_literal
from ..ir import (
    Address, BINARY, BYTE_SPAN_OPERATIONS, COMPARISONS, DESTINATIONS, DebugObject, I64_MAX, I64_MIN, JUMPS,
    ATOMIC_WRITE_SERVICES, F64_BINARY, F64_COMPARISONS, F64_MATH_BINARY, F64_UNARY,
    HOST_ARGUMENT_TEXT, HOST_ATOMIC_WRITE_TEXT, HOST_DECODE_BYTES, HOST_DIRECTORY_CREATE_TEXT,
    HOST_DIRECTORY_OPEN_TEXT, HOST_DIRECTORY_READ_TEXT,
    HOST_FILE_INFO_TEXT, HOST_FILE_OPEN_TEXT, HOST_FILE_READ_LINE_TEXT, HOST_FILE_REPLACE_TEXT,
    HOST_FILE_UNLINK_TEXT, HOST_FILE_WRITE_TEXT, HOST_HTTP_OPEN, HOST_HTTP_READ, HOST_HTTP_CLOSE, HOST_HTTP_HEADER,
    HOST_APPEND_UTF8_BYTES, HOST_PARSE_REAL_TEXT, HOST_PROCESS_RUN, HOST_STDIN_READ_LINE_TEXT,
    HOST_WORKING_DIRECTORY_TEXT, MEMORY_SIZE, OUTPUTS, REGISTERS, THREAD_SERVICES,
    TextLiteral, debug_variable_is_real, fits_i64, parse_ir, parse_operand,
)
from ..text_format import FORMAT_TAGS, format_chunks
from . import debug_expression, float64
from .debug_view import DebugView, _DEBUG_VARIABLE, _debug_text, debug_scalar_text


EAX = REGISTERS["EAX"]
EBX = REGISTERS["EBX"]
EBP = REGISTERS["EBP"]
ESP = REGISTERS["ESP"]
EIP = REGISTERS["EIP"]
EFG = REGISTERS["EFG"]
ETP = REGISTERS["ETP"]

_DEBUG_INTEGER = r"[+-]?[0-9]{1,19}"
_DEBUG_REAL = r"[+-]?(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+)"
_DEBUG_OPERAND = rf"(?:{_DEBUG_VARIABLE}|{_DEBUG_INTEGER}|{_DEBUG_REAL})"
_EMPTY_TEXT = TextLiteral("", b"")
_TEXT_REPEAT_MAX_BYTES = 256 * 1024 * 1024
_UNICODE_WHITESPACE = ("\t\n\v\f\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
                       "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000")
_SPACE_BYTES = re.compile(b"(?:" + b"|".join(re.escape(char.encode()) for char in _UNICODE_WHITESPACE) + b")+")
_LINE_BREAK_BYTES = re.compile(rb"\r\n|[\r\n\v\f\x1c-\x1e]|\xc2\x85|\xe2\x80[\xa8\xa9]")
_STRIP_EDGES = {1: str.lstrip, 2: str.rstrip, 3: str.strip}
_DEBUG_CONDITION = re.compile(
    rf"(?P<left>{_DEBUG_OPERAND})\s*(?P<operation>==|!=|<=|>=|<|>)\s*(?P<right>{_DEBUG_OPERAND})")
_DEBUG_OPERATIONS = {"==": COMPARISONS["EQUAL"], "!=": ne,
                     "<": COMPARISONS["LESS"], "<=": COMPARISONS["LE"],
                     ">": COMPARISONS["GREATER"], ">=": COMPARISONS["GE"]}


def _scalar_bits(kind, literal):
    if kind == "bool":
        if literal in {"true", "1", "false", "0"}:
            return int(literal in {"true", "1"})
        raise ValueError("Expected true, false, 1 or 0 for a Y bool.")
    if kind == "real":
        bits = float64.parse_decimal(literal.encode("ascii")) if literal.isascii() else None
        if bits is not None:
            return bits
        raise ValueError("Expected a finite Y real literal.")
    value = character_literal(literal)
    if value is None:
        value = integer_literal(literal)
    if not fits_i64(value):
        raise ValueError("The Y integer is outside its signed 64-bit range.")
    return value


class ExecutionError(ValueError):
    """An error in an executing Y instruction."""

    def __init__(self, message, *, output=None):
        super().__init__(message)
        self.output = output



@dataclass(slots=True)
class _BreakpointSkip:
    remaining: int


@dataclass(slots=True)
class _Watch:
    value: int
    frame: int | None = None
    name: str | None = None
    real: bool = False


class Runner(DebugView):
    # A debugger may suspend the instruction loop without unwinding its stack.
    PAUSE = object()

    def __init__(self, verbose=True, *, program_args=(), max_steps=None, backtrace_on_error=False,
                 profile=True, profile_source=False, stdin=None, stdout=None, stderr=None, _worker_memory=None, _threads=None,
                 _system_handles=None, debug_byte_types=None, coverage=None, foreign_libraries=()):
        if max_steps is not None and max_steps < 0:
            raise ValueError("max_steps must be nonnegative")
        self.verbose = verbose
        self.max_steps = max_steps
        self.backtrace_on_error = backtrace_on_error
        self.program_args = tuple(program_args)
        self.streams = (stdin, stdout, stderr)
        self._worker_memory = _worker_memory
        self._worker_frame = _worker_memory[EBP] if _worker_memory is not None else None
        self._threads = _threads
        self._system_handles = _system_handles
        self.debug_mode = False
        self._frame_observer = None
        self._wait_observer = None
        self._external_observer = None
        self.debug_commands = None
        self.set_debug_information()
        self._debug_text_context = None
        self._debug_system = None
        self.debug_byte_types = debug_byte_types or {}
        self._breakpoint_paths = None
        self._breakpoint_directory = None
        self.breakpoints = set()
        self.breakpoint_skips = {}
        self.breakpoint_conditions = {}
        self.temporary_breakpoints = set()
        self.watchpoints = {}
        self.step_mode = False
        self.source_step_from = None
        self.source_step_frame = None
        self.return_break = None
        self.profile = profile or profile_source
        self.perf_counter = {}
        self.source_counts = {} if profile_source else None
        self.coverage = coverage
        self.foreign_libraries = tuple(foreign_libraries)
        self.total_instructions = 0
        self.max_stack_depth = 0

    def _worker_options(self, memory, threads, system_handles):
        return {
            "verbose": False, "max_steps": self.max_steps, "program_args": self.program_args,
            "backtrace_on_error": self.backtrace_on_error, "profile": self.profile,
            "stdin": self.streams[0], "stdout": self.streams[1], "stderr": self.streams[2],
            "_worker_memory": memory, "_threads": threads, "_system_handles": system_handles,
            "debug_byte_types": self.debug_byte_types, "coverage": self.coverage,
            "foreign_libraries": self.foreign_libraries,
        }

    def _new_worker(self, handle, memory, threads, system_handles):
        runner = Runner(**self._worker_options(memory, threads, system_handles))
        if self.backtrace_on_error:
            runner.set_debug(enabled=False, symbols=self.debug_symbols, locations=self.debug_locations)
        return runner

    def _run_worker(self, text, instructions):
        try:
            return 0, self.RUN(text, instructions=instructions)
        except ExecutionError as error:
            print(error, file=sys.stderr)
            return -2, 0

    def set_debug(self, enabled=True, *, commands=None, symbols=None, variables=None, locations=None, blocks=None):
        self.debug_mode = enabled
        self.debug_commands = commands
        self.set_debug_information(symbols=symbols, variables=variables, locations=locations, blocks=blocks)
        self._breakpoint_paths = None

    def _source_breakpoint_paths(self):
        directory = getcwd()
        if self._breakpoint_paths is None or directory != self._breakpoint_directory:
            by_path = {}
            canonical = {}
            for pc in self._source_anchors:
                path, line = self.debug_locations[pc]
                full_path = canonical.get(path)
                if full_path is None:
                    full_path = canonical[path] = normcase(abspath(path))
                by_path.setdefault(full_path, {}).setdefault(line, []).append(pc)
            self._breakpoint_paths = by_path
            self._breakpoint_directory = directory
        return self._breakpoint_paths

    def breakpoint_index(self, name, *, instruction_count=None):
        if name in self.debug_symbols:
            return self.debug_symbols[name][0]
        try:
            value = int(name)
        except ValueError:
            raise ValueError(f"unknown debug function {name!r}") from None
        if value < 0:
            raise ValueError("breakpoints require a nonnegative instruction index")
        if instruction_count is not None and value >= instruction_count:
            raise ValueError(f"breakpoint {value} is outside the IR ({instruction_count} instructions)")
        return value

    def breakpoint_indices(self, name, *, instruction_count=None):
        file, separator, line = name.rpartition(":")
        if not separator or not line.isdecimal():
            return (self.breakpoint_index(name, instruction_count=instruction_count),)
        if not file or len(line) > 19 or int(line) < 1:
            raise ValueError("source breakpoints require FILE:LINE with a positive line number")

        paths = self._source_breakpoint_paths()
        selected = normcase(abspath(file))
        if selected not in paths and basename(file) == file:
            matches = {path for path in paths if basename(path) == normcase(file)}
            if len(matches) > 1:
                raise ValueError(f"ambiguous source file {file!r}; use its full path")
            if matches:
                selected = matches.pop()

        targets = paths.get(selected, {}).get(int(line))
        if not targets:
            raise ValueError(f"no executable statement at {name!r}")
        return tuple(targets)

    def add_breakpoint(self, line, condition=None):
        self.breakpoints.add(line)
        if condition is None:
            self.breakpoint_conditions.pop(line, None)
        else:
            self.breakpoint_conditions[line] = condition

    def remove_breakpoint(self, line):
        self.breakpoints.discard(line)
        self.breakpoint_skips.pop(line, None)
        self.breakpoint_conditions.pop(line, None)

    def set_debug_breakpoint(self, specification, *, instruction_count):
        target, condition = self._conditional_target(specification, instruction_count)
        for index in self.breakpoint_indices(target, instruction_count=instruction_count):
            self.add_breakpoint(index, condition)

    def _conditional_target(self, argument, instruction_count):
        match = re.match(r"(.+)\s+if\s+(.+)$", argument)
        if match is None:
            return argument, None
        target, expression = match.groups()
        if condition := _DEBUG_CONDITION.fullmatch(expression):
            return target.strip(), tuple(condition.group(part) for part in ("left", "operation", "right"))
        try:
            self.breakpoint_indices(argument, instruction_count=instruction_count)
        except ValueError:
            try:
                return target.strip(), debug_expression.parse(expression)
            except ValueError as error:
                raise ValueError(f"Expected a breakpoint condition such as counter >= 10. {error}") from None
        return argument, None

    def _debug_value(self, pc, operand, *, frame_base=None):
        if re.fullmatch(_DEBUG_INTEGER, operand):
            value = int(operand)
            if not I64_MIN <= value <= I64_MAX:
                raise ValueError(f"Integer {operand!r} is out of range.")
            return value
        if re.fullmatch(_DEBUG_REAL, operand):
            bits = float64.parse_decimal(operand.encode("ascii"))
            if bits is None:
                raise ValueError(f"Real literal {operand!r} is out of range.")
            return float64.value(bits)
        return self.scalar_debug_value(pc, operand, frame_base=frame_base)

    def evaluate_debug_expression(self, pc, expression, *, frame_base=None):
        if re.fullmatch(_DEBUG_OPERAND, expression):
            return self._debug_value(pc, expression, frame_base=frame_base)
        return debug_expression.evaluate(debug_expression.parse(expression),
                                         lambda name: self._debug_value(pc, name, frame_base=frame_base))

    def set_debug_value(self, selection, literal):
        if selection is None or isinstance(selection.variable, DebugObject):
            raise ValueError("Select a scalar Y variable, array element or object field.")
        variable = selection.variable
        kind = getattr(variable, "kind", "int")
        if selection.readonly or getattr(variable, "readonly", False) or kind in {"callable", "text"}:
            raise ValueError(f"Debug variable {selection.name!r} is read-only.")
        address = self._debug_element(variable, selection.base, selection.coordinates, selection.name)
        literal = literal.strip()
        if len(literal) > 256:
            raise ValueError("The Y debug value is too long.")
        bits = _scalar_bits(kind, literal)
        self.memory[address] = bits
        if watch := self.watchpoints.get(address):
            watch.value = bits
        return kind, debug_scalar_text(kind, bits)

    def ignore_breakpoint_hits(self, indices, count):
        active = self.breakpoints.intersection(indices)
        if not active:
            raise ValueError("No matching breakpoint.")
        if count < 0:
            raise ValueError("Breakpoint ignore count must be nonnegative.")
        skip = _BreakpointSkip(count)
        for index in active:
            self.breakpoint_skips[index] = skip

    def _breakpoint_condition(self, pc, condition):
        if condition is None:
            return True
        if not isinstance(condition, tuple):
            return bool(debug_expression.evaluate(condition, lambda name: self._debug_value(pc, name)))
        left, operation, right = condition
        first, second = self._debug_value(pc, left), self._debug_value(pc, right)
        if isinstance(first, float) or isinstance(second, float):
            first, second = float(first), float(second)
        return _DEBUG_OPERATIONS[operation](first, second)

    def _should_break(self, pc):
        try:
            if not self._breakpoint_condition(pc, self.breakpoint_conditions.get(pc)):
                return False
        except ValueError as error:
            print(f"  Breakpoint condition could not be evaluated: {error}", file=self._stream(2))
            return True
        skip = self.breakpoint_skips.get(pc)
        if skip is None or skip.remaining == 0:
            return True
        skip.remaining -= 1
        return False

    def get_perf_stats(self):
        return {
            "total_instructions": self.total_instructions,
            "instruction_counts": dict(sorted(self.perf_counter.items(), key=lambda item: -item[1])),
            "max_stack_depth": self.max_stack_depth,
        }

    def get_source_perf_stats(self):
        locations = {}
        unmapped = 0
        for pc, count in self.source_counts.items():
            if (location := self.debug_locations.get(pc)) is None:
                unmapped += count
            else:
                locations[location] = locations.get(location, 0) + count
        return {**self.get_perf_stats(),
                "source_lines": [{"path": path, "line": line, "instructions": count}
                                 for (path, line), count in sorted(locations.items(), key=lambda entry: (-entry[1], entry[0]))],
                "unmapped_instructions": unmapped}

    def dump_memory(self, start=0, count=20, *, stream=None):
        print(f"  Memory[{start}:{start+count}]:", file=stream)
        for address in range(max(start, ETP), min(start + count, self.max_memory)):
            value = self.memory[address]
            if value:
                character = f"  ({chr(value)!r})" if 32 <= value <= 126 else ""
                print(f"    [{address}] = {int(value)}{character}", file=stream)

    def dump_registers(self, registers=REGISTERS, *, stream=None):
        print("  Registers:", file=stream)
        for name, address in registers.items():
            print(f"    {name} = {int(self.memory[address])}", file=stream)

    def _debug(self, pc, name, args):
        self.return_break = None
        self.source_step_from = None
        self.source_step_frame = None
        stream = sys.stderr
        commands = self.debug_commands if self.debug_commands is not None else sys.stdin
        where = self._function_at(pc) + self._source_label(self.debug_locations.get(pc))
        print(f"\n  Break at instruction {pc}: {name} {args!s}{where}", file=stream)
        self.dump_registers(stream=stream)
        while True:
            print("  debug> ", end="", file=stream, flush=True)
            line = commands.readline()
            if not line:
                self.debug_mode = self.step_mode = False
                print("Continuing after end of debugger input.", file=stream)
                return True
            command = line.strip()
            parts = command.split()
            if command in {"", "n", "next", "c", "continue"}:
                self.step_mode = command not in {"c", "continue"}
                return True
            if command in {"q", "quit"}:
                return False
            if command in {"sl", "step-line", "nl", "next-line"}:
                if not self.debug_locations:
                    print("No source locations are available.", file=stream)
                    continue
                self.step_mode = False
                self.source_step_from = self.debug_locations.get(pc, ())
                if command in {"nl", "next-line"}:
                    self.source_step_frame = self.memory[EBP]
                return True
            if command in {"f", "finish"}:
                frame = self._caller(self.memory[EBP])
                if frame is None:
                    print("No caller frame is available.", file=stream)
                    continue
                self.return_break = frame
                self.step_mode = False
                return True
            if command in {"r", "regs"}:
                self.dump_registers(stream=stream)
            elif parts[:1] in (["l"], ["list"]):
                self._list_instructions(pc, stream)
            elif parts[:1] in (["bt"], ["backtrace"]):
                self._backtrace(pc, stream)
            elif parts[:1] in (["m"], ["mem"]):
                try:
                    start = int(parts[1]) if len(parts) > 1 else 0
                    count = int(parts[2]) if len(parts) > 2 else 20
                    if count < 0 or len(parts) > 3:
                        raise ValueError
                except ValueError:
                    print("Usage: mem [address] [count]", file=stream)
                    continue
                self.dump_memory(start, count, stream=stream)
            elif parts[:1] in (["b"], ["break"], ["d"], ["delete"]):
                adding = parts[0] in {"b", "break"}
                try:
                    target = command.split(maxsplit=1)
                    if len(target) != 2:
                        raise ValueError("Usage: break TARGET [if LEFT OP RIGHT] or delete TARGET")
                    count = len(self._debug_ir)
                    if adding:
                        self.set_debug_breakpoint(target[1], instruction_count=count)
                    else:
                        for index in self.breakpoint_indices(target[1], instruction_count=count):
                            self.remove_breakpoint(index)
                except ValueError as error:
                    print(error, file=stream)
            elif parts[:1] == ["ignore"]:
                if len(parts) < 3:
                    print("Usage: ignore INDEX, FUNCTION, or FILE:LINE COUNT", file=stream)
                    continue
                target, count = command.split(maxsplit=1)[1].rsplit(maxsplit=1)
                try:
                    indices = self.breakpoint_indices(target, instruction_count=len(self._debug_ir))
                    self.ignore_breakpoint_hits(indices, int(count))
                except ValueError as error:
                    print(error, file=stream)
            elif parts[:1] == ["until"]:
                if len(parts) < 2:
                    print("Usage: until INDEX, FUNCTION, or FILE:LINE", file=stream)
                    continue
                try:
                    target = command.split(maxsplit=1)[1]
                    self.temporary_breakpoints = set(self.breakpoint_indices(
                        target, instruction_count=len(self._debug_ir)))
                except ValueError as error:
                    print(error, file=stream)
                    continue
                self.step_mode = False
                return True
            elif command in {"s", "stack"}:
                start = self.memory[EBP]
                self.dump_memory(start, self.memory[ESP] - start + 1, stream=stream)
            elif command == "locals":
                self._print_locals(pc, stream)
            elif parts[:1] == ["print"]:
                if len(parts) == 2:
                    self._print_variable(pc, parts[1], stream)
                else:
                    print("Usage: print VARIABLE or ARRAY[INDEX]", file=stream)
            elif parts[:1] == ["eval"]:
                expression = " ".join(parts[1:])
                try:
                    print(self.evaluate_debug_expression(pc, expression), file=stream)
                except ValueError as error:
                    print(error, file=stream)
            elif parts[:1] == ["set"]:
                name, separator, literal = command[len("set"):].strip().partition("=")
                name = name.strip()
                if not separator or not name or not literal.strip():
                    print("Usage: set VARIABLE = LITERAL", file=stream)
                    continue
                try:
                    selection = self.debug_selection(pc, name)
                    _, value = self.set_debug_value(selection, literal)
                    print(f"  {name} = {value}", file=stream)
                except ValueError as error:
                    print(error, file=stream)
            elif command in {"p", "perf"}:
                print(self.get_perf_stats(), file=stream)
            elif command == "breakpoints":
                print("  Breakpoints:", *sorted(self.breakpoints), file=stream)
                for index, condition in sorted(self.breakpoint_conditions.items()):
                    detail = " ".join(condition) if isinstance(condition, tuple) else condition.source
                    print(f"    {index} if {detail}", file=stream)
            elif command == "watchpoints":
                print("  Watchpoints:", *sorted(self.watchpoints), file=stream)
            elif parts[:1] in (["w"], ["watch"], ["unwatch"]):
                if len(parts) != 2:
                    print("Usage: watch ADDRESS_OR_REGISTER, VARIABLE, or ARRAY[INDEX]", file=stream)
                    continue
                try:
                    address, frame, variable, real = self._watch_address(pc, parts[1])
                except ValueError as error:
                    print(error, file=stream)
                    continue
                if address is None:
                    print(f"Unknown debug variable {parts[1]!r}.", file=stream)
                    continue
                if not ETP <= address < self.max_memory:
                    print("Usage: watch ADDRESS_OR_REGISTER, VARIABLE, or ARRAY[INDEX]", file=stream)
                    continue
                if parts[0] == "unwatch":
                    self.watchpoints.pop(address, None)
                else:
                    self.watchpoints[address] = _Watch(self.memory[address], frame, variable, real)
            else:
                print("  Commands: n(ext), sl/step-line, nl/next-line, c(ontinue), f(inish), r(egs), m(em) [addr] [count], "
                      "l(ist), bt/backtrace, s(tack), p(erf), b(reak) TARGET [if LEFT OP RIGHT], "
                      "d(elete) TARGET, until TARGET, breakpoints, watch ADDRESS, unwatch ADDRESS, "
                      "watchpoints, locals, print VARIABLE, eval EXPRESSION, set VARIABLE = LITERAL, q(uit)", file=stream)

    def _watch_address(self, pc, name):
        register = REGISTERS.get(name.upper())
        if register is not None:
            return register, None, None, False
        try:
            return int(name), None, None, False
        except ValueError:
            address, frame, variable = self._variable_location(pc, name)
            if isinstance(variable, DebugObject):
                raise ValueError(f"Choose a field of {name!r} to watch.")
            return address, frame, name, debug_variable_is_real(variable)

    def _watch_changed(self):
        changed = False
        expired = []
        for address, watch in self.watchpoints.items():
            if watch.frame is not None and self.memory[EBP] < watch.frame:
                expired.append(address)
                continue
            current = self.memory[address]
            if current != watch.value:
                changed |= self._watch_triggered(address, watch, current)
                watch.value = current
        for address in expired:
            del self.watchpoints[address]
            self._watch_expired(address)
        return changed

    def _watch_triggered(self, address, watch, current):
        target = f"{watch.name} [{address}]" if watch.name else f"[{address}]"
        previous = _debug_text(watch.value, watch.real)
        updated = _debug_text(current, watch.real)
        print(f"  Watch {target} changed from {previous} to {updated}", file=sys.stderr)
        return True

    def _watch_expired(self, address):
        pass

    def _list_instructions(self, pc, stream):
        first = max(0, pc - 3)
        last = min(len(self._debug_ir), pc + 4)
        for index in range(first, last):
            marker = ">" if index == pc else " "
            print(f" {marker} {index:>6}  {self._debug_ir[index]}", file=stream)

    def _fail(self, message, *, output=None):
        detail = f"y runtime: IR instruction {self._pc}: {message}{self._source_context(self._pc)}"
        if self.backtrace_on_error:
            from io import StringIO

            trace = StringIO()
            self._backtrace(self._pc, trace)
            detail += "\n" + trace.getvalue().rstrip("\n")
        raise ExecutionError(detail, output=output)

    def _checked(self, value):
        if not I64_MIN <= value <= I64_MAX:
            self._fail("integer overflow")
        return value

    def _cell(self, address):
        if not ETP <= address < self.max_memory:
            self._fail("memory address out of range")
        return address

    def _stack_cell(self, address):
        if not 0 <= address < self.max_memory:
            self._fail("stack address out of range")
        return address

    def _position(self, operand):
        if isinstance(operand, int):
            return operand
        fixed = operand.fixed
        if fixed is not None:
            return self._checked(fixed)
        base = operand.base
        if operand.mode != "%":
            base = self._checked(self.memory[EBP] + base)
            if operand.mode in {"@", "~"}:
                base = self.memory[self._cell(base)]
        address = self._checked(base + operand.offset)
        if not operand.index_mode:
            return address
        if operand.index_mode == "$":
            index = self.memory[self._cell(self._checked(self.memory[EBP] + operand.index))]
        elif operand.index_mode == "%":
            index = self.memory[self._cell(operand.index)]
        elif operand.index_mode == "@":
            index_base = base
            if operand.index_frame is not None:
                slot = self._checked(self.memory[EBP] + operand.index_frame)
                index_base = self.memory[self._cell(slot)]
            index = self.memory[self._cell(self._checked(index_base + operand.index))]
        else:
            index = operand.index
        if operand.index_bound:
            self._check_array_index(index, operand.index_bound)
        if operand.index_scale != 1:
            index = self._checked(index * operand.index_scale)
        return self._checked(address + index)

    def _check_array_index(self, index, bound):
        if not 0 <= index < bound:
            self._fail(f"array index out of bounds (index {index}, size {bound})")

    def calc_pos(self, text, registers=REGISTERS):
        operand = Address("%", registers[text]) if text in registers else parse_operand(text)
        return ("pos" if isinstance(operand, Address) else "real", self._position(operand))

    def _address(self, operand):
        fixed = operand.fixed
        if fixed is not None and ETP <= fixed < self.max_memory:
            return fixed
        if operand.mode == "$" and not operand.index_mode:
            address = self.memory[EBP] + operand.base
            if operand.offset:
                address = self._checked(address) + operand.offset
            if ETP <= address < self.max_memory:
                return address
            return self._cell(self._checked(address))
        return self._cell(self._position(operand))

    def _value(self, operand):
        if isinstance(operand, int):
            return operand
        return self.memory[self._address(operand)]

    def _stream(self, index):
        stream = self.streams[index]
        return (sys.stdin, sys.stdout, sys.stderr)[index] if stream is None else stream

    def _read(self):
        if self._worker_memory is not None:
            self._fail("workers cannot read shared stdin")
        point = self._read_stdin_point()
        if point in {-2, -4}:
            self._fail("invalid UTF-8 on stdin")
        if point == -3:
            self._fail("could not read stdin")
        return point

    def _read_stdin_point(self):
        if self._eof:
            return -1
        try:
            stream = self._stream(0)
            char = stream.read(1)
            if self._previous_cr and char == "\n":
                char = stream.read(1)
        except UnicodeDecodeError:
            return -4
        except OSError:
            return -3
        self._eof = not char
        self._previous_cr = char == "\r"
        if not char:
            return -1
        point = ord(char)
        if 0xD800 <= point <= 0xDFFF:
            return -2
        return 10 if self._previous_cr else point

    def _array_move(self, *, require_bytes=False):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 3:
            return -1
        destination, source, count = memory[frame:frame + 3]
        if (not 0 <= count <= self.max_memory
                or not 0 <= destination <= self.max_memory - count
                or not 0 <= source <= self.max_memory - count):
            return -1
        values = memory[source:source + count]
        if require_bytes:
            try:
                bytes(values)
            except ValueError:
                return -1
        memory[destination:destination + count] = values
        return count

    def _crc32_update(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 3:
            return -1
        start, count, state = memory[frame:frame + 3]
        mask = 0xFFFFFFFF
        if (not 0 <= count <= self.max_memory or not 0 <= start <= self.max_memory - count
                or not 0 <= state <= mask):
            return -1
        try:
            data = bytes(memory[start:start + count])
        except ValueError:
            return -1
        return crc32(data, state ^ mask) ^ mask

    def _parse_real(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 3:
            return 0
        source, count, destination = memory[frame:frame + 3]
        if (not 0 < count <= self.max_memory or not 0 <= source <= self.max_memory - count
                or not 0 <= destination < self.max_memory):
            return 0
        try:
            text = bytes(memory[source:source + count])
        except ValueError:
            return 0
        number = float64.parse_decimal(text)
        if number is None:
            return 0
        memory[destination] = number
        return 1

    def _parse_real_text(self, instructions, owners):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 2:
            return 0
        handle, destination = memory[frame:frame + 2]
        if not 0 <= destination < self.max_memory:
            return 0
        source = self._find_text(handle, instructions, owners)
        if source is None:
            return 0
        text = source.value.strip(_UNICODE_WHITESPACE).encode("utf-8")
        number = float64.parse_decimal(text, grouped=True)
        if number is None:
            return 0
        memory[destination] = number
        return 1

    def _format_real(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 4:
            return -1
        number, digits, destination, capacity = memory[frame:frame + 4]
        if (not 1 <= digits <= 17 or not 0 <= capacity <= self.max_memory
                or not 0 <= destination <= self.max_memory - capacity):
            return -1
        text = float64.format_decimal(number, digits)
        if len(text) >= capacity:
            return -2
        memory[destination:destination + len(text) + 1] = [*map(ord, text), 0]
        return len(text)

    def _text_length(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 2:
            return -1
        start, capacity = memory[frame:frame + 2]
        if not 0 <= capacity <= self.max_memory or not 0 <= start <= self.max_memory - capacity:
            return -1
        for index in range(capacity):
            if memory[start + index] == 0:
                return index
        return capacity

    def _read_line(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 3:
            return -2
        destination, capacity, result = memory[frame:frame + 3]
        if (not ETP <= destination < self.max_memory
                or not 0 < capacity <= self.max_memory - destination
                or not ETP <= result < self.max_memory):
            return -2
        character = self._read()
        if character < 0:
            memory[destination] = 0
            return -1
        count = 0
        complete = 1
        while character >= 0 and character != 10:
            if count < capacity - 1:
                memory[destination + count] = character
                count += 1
            else:
                complete = 0
            character = self._read()
        memory[destination + count] = 0
        memory[result] = count
        return complete

    def _read_int(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame < self.max_memory:
            return 0
        destination = memory[frame]
        if not ETP <= destination < self.max_memory:
            return 0
        whitespace = (9, 10, 11, 12, 13, 32)
        character = self._read()
        while character in whitespace:
            character = self._read()
        if character < 0:
            return -1
        negative = character == 45
        if negative or character == 43:
            character = self._read()

        value = 0
        valid = True
        digits = False
        last = 8 if negative else 7
        while character >= 0 and character not in whitespace:
            if not 48 <= character <= 57:
                valid = False
            elif valid:
                digit = character - 48
                if value < -922337203685477580 or (value == -922337203685477580 and digit > last):
                    valid = False
                else:
                    value = value * 10 - digit
                    digits = True
            character = self._read()
        if not valid or not digits:
            return 0
        memory[destination] = value if negative else -value
        return 1

    def _write(self, name, value, *, recover=False):
        error_stream = name in {"ERR", "ERRNUM", "TERR"}
        stream = self._stream(2 if error_stream else 1)
        if name in {"OUT", "ERR"}:
            if not 0 <= value <= 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                self._fail("invalid Unicode character")
            value = chr(value)
        elif name == "OUTF64":
            value = float64.format_decimal(value)
        try:
            print(int(value) if isinstance(value, int) else value, end="", file=stream, flush=True)
        except OSError:
            if recover:
                return False
            self._fail("could not write stderr" if error_stream else "could not write stdout",
                       output=stream)
        return True

    @staticmethod
    def _find_text(handle, instructions, owners):
        if handle == 0:
            return _EMPTY_TEXT
        if handle < 0 and (text := owners.get(-handle)) is not None:
            return text
        if 1 <= handle <= len(instructions):
            name, args = instructions[handle - 1]
            if name == "TEXT":
                return args[0]
        return None

    def _text_value(self, handle, instructions, owners):
        text = self._find_text(handle, instructions, owners)
        if text is None:
            self._fail("invalid text value")
        return text

    def _format_text(self, pattern, start, count, instructions, owners):
        if not 0 <= start <= self.max_memory - 2 * count:
            self._fail("format arguments are outside Y memory")
        text = self._text_value(pattern, instructions, owners)
        parts = []
        field = 0
        try:
            for part in format_chunks(text.value):
                if part is None:
                    if field == count:
                        return -3
                    tag, value = self.memory[start + 2 * field:start + 2 * field + 2]
                    field += 1
                    if tag == FORMAT_TAGS["text"]:
                        resolved = self._find_text(value, instructions, owners)
                        if resolved is None:
                            return -4
                        part = resolved.value
                    elif tag == FORMAT_TAGS["int"]:
                        part = str(value)
                    elif tag == FORMAT_TAGS["real"]:
                        part = float64.format_decimal(value)
                    elif tag == FORMAT_TAGS["bool"]:
                        part = "true" if value else "false"
                    else:
                        return -4
                parts.append(part)
            if field != count:
                return -3
            return "".join(parts)
        except ValueError:
            return -2
        except (MemoryError, OverflowError):
            return -1

    def _text_step(self, text, cursor):
        data = text.utf8
        if 0 <= cursor < len(data):
            first = data[cursor]
            if first < 0x80:
                return first, cursor + 1
            width = 2 if first < 0xE0 else 3 if first < 0xF0 else 4
            try:
                point = data[cursor:cursor + width].decode("utf-8")
                return ord(point), cursor + width
            except UnicodeDecodeError:
                pass
        self._fail("invalid UTF-8 iteration position")

    @staticmethod
    def _find_byte_literal(handle, instructions):
        if handle < 0 and 0 <= (pc := -handle - 1) < len(instructions):
            name, operands = instructions[pc]
            if name == "BLOB":
                return operands[0]
        return None

    def _own_text(self, text, owners):
        handle = self._get_system_handles().claim()
        owners[handle] = text
        return handle

    def _own_utf8(self, data, owners):
        return self._own_text(TextLiteral(data.decode("utf-8"), data), owners)

    def _stdin_read_line_text(self, owners):
        from .system import _MAX_BUFFER_BYTES

        frame = self.memory[EBP]
        if self._worker_memory is not None or not 0 <= frame < self.max_memory:
            return -1
        maximum = self.memory[frame]
        if not 0 <= maximum <= _MAX_BUFFER_BYTES:
            return -1
        try:
            self._stream(1).flush()
        except OSError:
            return -1
        data = bytearray()
        status = 0
        while (point := self._read_stdin_point()) not in {-1, 10}:
            if point == -3:
                return -1
            if point == -4:
                # A caller-provided strict text stream cannot recover its undecodable bytes.
                return -3
            if status < 0:
                continue
            if point == -2:
                status = -3
                continue
            try:
                encoded = chr(point).encode("utf-8")
                if len(encoded) > maximum - len(data):
                    status = -2
                else:
                    data.extend(encoded)
            except (MemoryError, OverflowError):
                status = -4
        if status < 0 or (point == -1 and not data):
            return status
        try:
            return self._own_utf8(bytes(data), owners)
        except (MemoryError, OverflowError):
            return -4

    def _argument_text(self, owners):
        frame = self.memory[EBP]
        if not 0 <= frame < self.max_memory:
            return -1
        index = self.memory[frame]
        if not 0 <= index < len(self.program_args):
            return -1
        return self._copy_host_text(self.program_args[index], owners)

    def _copy_host_text(self, value, owners):
        try:
            return self._own_text(TextLiteral(value, value.encode("utf-8")), owners)
        except UnicodeEncodeError:
            return -2
        except (MemoryError, OverflowError):
            return -3

    def _split_text(self, source, separator, start, owners, *, remainder=False):
        if start == -1:
            return 0, start
        if not 0 <= start <= len(source) or not separator:
            return -2, start
        if start < len(source) and source[start] & 0xc0 == 0x80:
            return -2, start
        found = -1 if remainder else source.find(separator, start)
        try:
            data = source[start:] if found < 0 else source[start:found]
            owner = self._own_text(TextLiteral(data.decode("utf-8"), data), owners)
        except (MemoryError, OverflowError):
            return -1, start
        return owner, -1 if found < 0 else found + len(separator)

    def _split_space(self, source, start, remainder, owners):
        if start == -1:
            return 0, start
        if not 0 <= start <= len(source) or start < len(source) and source[start] & 0xc0 == 0x80:
            return -2, start
        leading = _SPACE_BYTES.match(source, start)
        first = leading.end() if leading is not None else start
        if first == len(source):
            return 0, -1
        delimiter = None if remainder else _SPACE_BYTES.search(source, first)
        ending = delimiter.start() if delimiter is not None else len(source)
        try:
            data = source[first:ending]
            owner = self._own_text(TextLiteral(data.decode("utf-8"), data), owners)
        except (MemoryError, OverflowError):
            return -1, start
        return owner, ending if delimiter is not None else -1

    def _split_line(self, source, start, keepends, owners):
        if start == -1 or start == len(source):
            return 0, -1
        if not 0 <= start < len(source) or source[start] & 0xc0 == 0x80:
            return -2, start
        delimiter = _LINE_BREAK_BYTES.search(source, start)
        following = delimiter.end() if delimiter is not None else len(source)
        ending = delimiter.start() if delimiter is not None and not keepends else following
        try:
            data = source[start:ending]
            owner = self._own_text(TextLiteral(data.decode("utf-8"), data), owners)
        except (MemoryError, OverflowError):
            return -1, start
        return owner, following if following < len(source) else -1

    def _directory_read_text(self, system, owners):
        frame = self.memory[EBP]
        if not 0 <= frame <= self.max_memory - 2:
            return -1
        handle, destination = self.memory[frame:frame + 2]
        if not ETP <= destination < self.max_memory:
            return -1
        owner, kind = system.read_directory_entry(handle, lambda name: self._copy_host_text(name, owners))
        if owner > 0:
            self.memory[destination] = kind
        return owner

    def _byte_span(self, system, base):
        if 0 <= base <= self.max_memory - 3:
            return system.byte_span(*self.memory[base:base + 3])
        return None

    def debug_object_text(self, variable, address):
        kind = self.debug_byte_types.get(variable.kind)
        if not kind:
            return super().debug_object_text(variable, address)

        def read_field(name):
            cell = self._debug_element(variable.fields[name], address, (), name)
            return self.memory[cell]

        handle = read_field("handle")
        length = read_field("length")
        offset = read_field("offset") if kind == "span" else 0
        if not handle:
            return "<closed bytes>"
        if self._debug_system is None:
            data = self._find_byte_literal(handle, self._debug_ir)
            if data is None or length < 0 or not 0 <= offset <= len(data) - length:
                return "<invalid byte span>"
            view = memoryview(data)[offset:offset + length]
        else:
            view = self._debug_system.byte_span(handle, offset, length)
            if view is None:
                return "<invalid byte span>"
        with view:
            sample = view[:16].hex(" ")
        units = "byte" if length == 1 else "bytes"
        position = f" @{offset}" if offset else ""
        prefix = f"{length} {units}{position}"
        if not sample:
            return prefix
        suffix = " …" if length > 16 else ""
        return f"{prefix} · {sample}{suffix}"

    def _decode_byte_span(self, system, owners):
        frame = self.memory[EBP]
        if 0 <= frame < self.max_memory:
            view = self._byte_span(system, self.memory[frame])
            if view is not None:
                try:
                    data = bytes(view)
                    return self._own_utf8(data, owners)
                except (UnicodeDecodeError, MemoryError, OverflowError):
                    pass
        return -1

    def _atomic_write(self, service, system, instructions, owners):
        frame = self.memory[EBP]
        if 0 <= frame <= self.max_memory - 2:
            first, second = self.memory[frame:frame + 2]
            path = self._find_text(first, instructions, owners)
            if path is not None:
                if service == HOST_ATOMIC_WRITE_TEXT:
                    text = self._find_text(second, instructions, owners)
                    data = text.utf8 if text is not None else None
                else:
                    data = self._byte_span(system, second)
                if data is not None:
                    return system.write_file_atomic(path.value, data)
        return -1

    def debug_text_value(self, value):
        if self._debug_text_context is None:
            return super().debug_text_value(value)
        instructions, owners = self._debug_text_context
        literal = self._find_text(value, instructions, owners)
        return literal.value if literal is not None else None

    @staticmethod
    def unavailable_debug_text(value):
        return "<expired text>" if value < 0 else DebugView.unavailable_debug_text(value)

    def _write_text(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 3:
            return -1
        start, length, stream = memory[frame:frame + 3]
        if stream not in (1, 2):
            return -1
        output = self._stream(stream)
        chunk = []
        error = None
        for index in range(length):
            address = start + index
            if not I64_MIN <= address <= I64_MAX:
                error = "integer overflow"
                break
            if not ETP <= address < self.max_memory:
                error = "memory address out of range"
                break
            point = memory[address]
            if point == 0:
                break
            if not 0 <= point <= 0x10FFFF or 0xD800 <= point <= 0xDFFF:
                error = "invalid Unicode character"
                break
            chunk.append(chr(point))
            if len(chunk) == 256:
                self._write_chunk(output, chunk)
                chunk.clear()
        if chunk:
            self._write_chunk(output, chunk)
        if error is not None:
            self._fail(error)
        return 0

    def _write_chunk(self, stream, characters):
        try:
            print("".join(characters), end="", file=stream, flush=True)
        except OSError:
            name = "stderr" if stream is sys.stderr else "stdout"
            self._fail(f"could not write {name}", output=stream)

    def _store(self, name, args):
        memory = self.memory
        destination = self._address(args[0])
        if name == "MOV":
            memory[destination] = self._value(args[1])
            return destination == EIP
        if name == "SEA":
            destination = self._cell(memory[destination])
        if name == "POP":
            sp = self._stack_cell(self._checked(memory[ESP] - 1))
            value = memory[sp]
            memory[ESP] = sp
        elif name == "IN":
            value = self._read()
        elif name == "ADDR":
            value = self._address(args[1])
        else:
            value = self._value(args[1])
            if name == "LEA" and isinstance(args[1], Address):
                value = memory[self._cell(value)]
            elif name == "NOT":
                value = ~value
            elif name in BINARY:
                try:
                    value = self._checked(BINARY[name](memory[destination], value))
                except ZeroDivisionError:
                    self._fail("division by zero")
            elif name in F64_BINARY:
                value = float64.binary(F64_BINARY[name], memory[destination], value)
            elif name in F64_MATH_BINARY:
                value = float64.binary_math(name, memory[destination], value)
            elif name in F64_UNARY:
                try:
                    value = float64.unary(name, value)
                except ValueError as error:
                    self._fail(str(error))
        memory[destination] = value
        return False

    def _get_system_handles(self):
        if self._system_handles is None:
            from .system import SystemHandles
            self._system_handles = SystemHandles()
        return self._system_handles

    def _http_call(self, service, system, instructions, owned_texts):
        from http.client import HTTPException
        from .http_client import open_response, read_body, valid_field_name

        memory = self.memory
        frame = memory[EBP]
        limit = self.max_memory
        responses = system.http_responses
        if service == HOST_HTTP_OPEN:
            if not 0 <= frame <= limit - 6:
                return -1
            method, url, headers, timeout, source, output = memory[frame:frame + 6]
            if not (method in (0, 1) and 1 <= timeout <= 2_147_483_647
                    and 0 <= source <= limit - 3 and 0 <= output < limit):
                return -1
            url = self._find_text(url, instructions, owned_texts)
            headers = self._find_text(headers, instructions, owned_texts)
            body = system.byte_span(*memory[source:source + 3])
            if url is None or headers is None or body is None:
                return -1
            response = open_response(method, url.value, headers.value, body, timeout)
            if response is None:
                return -1
            handle = system.system_handles.allocate(response)
            responses[handle] = response
            memory[output] = response.code
            return handle
        if not 0 <= frame <= limit - (1 if service == HOST_HTTP_CLOSE else 2):
            return -1
        handle = memory[frame]
        response = responses.get(handle)
        if response is None:
            return -1
        try:
            if service == HOST_HTTP_CLOSE:
                del responses[handle]
                response.close()
                return 0
            if service == HOST_HTTP_HEADER:
                name = self._find_text(memory[frame + 1], instructions, owned_texts)
                if name is None or not valid_field_name(name.value):
                    return -1
                value = response.headers.get(name.value)
                return 0 if value is None else self._own_utf8(value.strip(" \t").encode("utf-8"), owned_texts)
            address = memory[frame + 1]
            if not 0 <= address <= limit - 3:
                return -1
            destination = system.byte_span(*memory[address:address + 3])
            if destination is None or destination.readonly or not len(destination):
                return -1
            data = read_body(response, len(destination))
            destination[:len(data)] = data
            return len(data)
        except (OSError, ValueError, HTTPException):
            return -1

    def _process_run(self, system, instructions, owned_texts):
        from .process import run_process

        memory = self.memory
        frame = memory[EBP]
        limit = self.max_memory
        if not 0 <= frame <= limit - 6:
            return -1
        base, count, timeout, out, err, result = memory[frame:frame + 6]
        if not (1 <= count <= 256 and 0 <= base <= limit - count and 1 <= timeout <= 2_147_483_647
                and 0 <= out <= limit - 3 and 0 <= err <= limit - 3 and 0 <= result <= limit - 6):
            return -1
        stdout = system.byte_span(*memory[out:out + 3])
        stderr = system.byte_span(*memory[err:err + 3])
        if stdout is None or stderr is None or stdout.readonly or stderr.readonly:
            return -1
        arguments = []
        for handle in memory[base:base + count]:
            text = self._find_text(handle, instructions, owned_texts)
            if text is None or "\0" in text.value:
                return -1
            arguments.append(text.value)
        info = run_process(arguments, timeout, stdout, stderr) if arguments[0] else None
        if info is None:
            return -1
        memory[result:result + 6] = info
        return 0

    def _open_system_services(self, resources, instructions):
        from .system import SystemServices

        system = resources.enter_context(SystemServices(
            self.program_args, worker=self._worker_memory is not None,
            system_handles=self._get_system_handles(),
            find_byte_literal=lambda handle: self._find_byte_literal(handle, instructions),
        ))
        if self.debug_mode:
            self._debug_system = system
            resources.callback(setattr, self, "_debug_system", None)
        return system

    def RUN(self, lines, *, instructions=None):
        with ExitStack() as resources:
            coverage_hits = {} if self.coverage is not None else None
            if coverage_hits is not None:
                resources.callback(self.coverage.merge, coverage_hits)
            return self._run(lines, instructions, resources, coverage_hits)

    def _run(self, lines, instructions, resources, coverage_hits):
        machine = self._execute(lines, instructions, resources, coverage_hits)
        try:
            next(machine)
        except StopIteration as done:
            return done.value
        machine.close()
        raise RuntimeError("a paused VM requires a resumable debugger")

    def _execute(self, lines, instructions, resources, coverage_hits):
        text = lines if isinstance(lines, str) else "\n".join(lines)
        if instructions is None:
            instructions = parse_ir(text)
        if self.debug_mode or self.backtrace_on_error:
            self._debug_ir = [statement.strip() for raw in text.splitlines()
                              if (statement := raw.split("//", 1)[0]).strip()]
        self.max_memory = MEMORY_SIZE
        self.memory = self._worker_memory
        if self.memory is None:
            self.memory = [0] * (MEMORY_SIZE + len(REGISTERS))
            self._threads = None
            self._system_handles = None
        self.perf_counter.clear()
        source_counts = self.source_counts
        if source_counts is not None:
            source_counts.clear()
        self.total_instructions = 0
        self.max_stack_depth = 0
        self._pc = 0
        self._eof = self._previous_cr = False
        self.return_break = None
        self.source_step_from = None
        self.source_step_frame = None
        self.watchpoints.clear()
        self.temporary_breakpoints.clear()
        system = None
        foreign = None
        if self.foreign_libraries:
            try:
                from .foreign import ForeignBindingError, ForeignBindings
            except ImportError as error:
                raise ExecutionError("VM dynamic libraries require Python's ctypes module") from error

            foreign = ForeignBindings(self.foreign_libraries)
            resources.callback(foreign.close)
        owned_texts = {}
        claimed_texts = set()
        scoped_texts = {}
        if self.debug_mode:
            self._debug_text_context = instructions, owned_texts
            resources.callback(setattr, self, "_debug_text_context", None)
        if self.verbose:
            print(text)
            print("**********execing*********")
        start_time = time.perf_counter()
        memory = self.memory
        counts = self.perf_counter if self.profile or self.debug_mode else None
        frame_observer = self._frame_observer
        external_observer = self._external_observer
        coverage_locations = self.coverage.locations if coverage_hits is not None else None
        max_steps = self.max_steps
        instruction_count = len(instructions)
        while (pc := memory[EIP]) < instruction_count:
            if pc < 0:
                self._fail("negative jump target")
            self._pc = pc
            if max_steps is not None and self.total_instructions == max_steps:
                self._fail(f"instruction limit ({max_steps}) reached")
            name, args = instructions[pc]
            if self.debug_mode and (
                (self.watchpoints and self._watch_changed())
                or pc in self.temporary_breakpoints
                or (pc in self.breakpoints and self._should_break(pc)) or self.step_mode
                or self.return_break == (pc, memory[EBP])
                or (self.source_step_from is not None
                    and (location := self.debug_locations.get(pc)) is not None
                    and location != self.source_step_from
                    and (self.source_step_frame is None or memory[EBP] <= self.source_step_frame))
            ):
                if pc in self.temporary_breakpoints:
                    self.temporary_breakpoints.clear()
                action = self._debug(pc, name, args)
                if action is self.PAUSE:
                    yield pc
                elif not action:
                    return
            self.total_instructions += 1
            if coverage_locations is not None and pc in coverage_locations:
                coverage_hits[pc] = coverage_hits.get(pc, 0) + 1
            if counts is not None:
                counts[name] = counts.get(name, 0) + 1
                if source_counts is not None:
                    source_counts[pc] = source_counts.get(pc, 0) + 1
                if memory[ESP] > self.max_stack_depth:
                    self.max_stack_depth = memory[ESP]
            if name in DESTINATIONS and name not in {"THOLD", "TDROP"}:
                if self._store(name, args):
                    continue
            elif name in JUMPS:
                if name == "JMP" or memory[EFG] == (name == "JPIF"):
                    memory[EIP] = self._checked(pc + self._value(args[0]))
                    continue
            elif name in {"CALL", "CALLI"}:
                if name == "CALLI":
                    target = self._value(args[0])
                    if not 0 <= target < instruction_count:
                        self._fail("indirect call target is outside the program")
                else:
                    target = pc + args[0]
                frame = memory[ETP]
                if not 7 <= frame <= self.max_memory:
                    self._fail("invalid call frame")
                destination = frame - 1
                memory[EAX] = memory[destination] = pc + 1
                memory[EBX] = destination
                memory[EBP] = frame
                memory[EIP] = self._checked(target)
                if frame_observer is not None:
                    frame_observer(frame, True, memory[EIP])
                continue
            elif name == "RET":
                frame = memory[EBP]
                if not 7 <= frame <= self.max_memory:
                    self._fail("invalid return frame")
                memory[ESP], memory[EBP], _, memory[EBX], _, memory[ETP], address = memory[frame - 7:frame]
                memory[EIP] = memory[EFG] = address
                if frame_observer is not None:
                    frame_observer(frame, False, pc)
                continue
            elif name in COMPARISONS:
                memory[EFG] = not COMPARISONS[name](self._value(args[0]), self._value(args[1]))
            elif name in F64_COMPARISONS:
                left, right = (float64.value(self._value(arg)) for arg in args)
                memory[EFG] = not F64_COMPARISONS[name](left, right)
            elif name == "RF":
                memory[EFG] = not memory[EFG]
            elif name == "FLUSH":
                try:
                    self._stream(1).flush()
                except OSError:
                    self._fail("could not write stdout", output=self._stream(1))
            elif name == "CHECKIDX":
                self._check_array_index(self._value(args[0]), self._value(args[1]))
            elif name == "SLICE":
                base, length, start, count, width = map(self._value, args)
                if not 0 <= start <= length or not 0 <= count <= length - start:
                    self._fail(f"array slice (start {start}, length {count}) exceeds source length {length}")
                if (not 0 <= base <= self.max_memory or width < 0
                        or width and length > (self.max_memory - base) // width):
                    self._fail("array slice source is outside Y memory")
                memory[EAX], memory[EBX] = base + start * width, count
            elif name == "CLEAR":
                start = self._position(args[0])
                count = args[1]
                if not 0 <= start <= self.max_memory - count:
                    self._fail("memory range outside ordinary cells")
                memory[start:start + count] = [0] * count
            elif name == "NCALL":
                self._fail(f"native extension {args[0]!r} requires a native target")
            elif name == "FCALL":
                call = args[0]
                started = external_observer("foreignCall", call.symbol) if external_observer is not None else None
                if foreign is None:
                    if started is not None:
                        external_observer("foreignCall", call.symbol, started, True)
                    self._fail(f"foreign function {call.symbol!r} requires a native target")
                if call.has_packed_buffers and system is None:
                    system = self._open_system_services(resources, instructions)
                try:
                    memory[EAX] = foreign.call(call, memory, memory[EBP], self.max_memory,
                                               lambda handle: self._find_text(handle, instructions, owned_texts),
                                               system.byte_span if call.has_packed_buffers else None)
                except ForeignBindingError as error:
                    if started is not None:
                        external_observer("foreignCall", call.symbol, started, True)
                    self._fail(str(error))
                if started is not None:
                    external_observer("foreignCall", call.symbol, started)
            elif name == "HOST":
                service = args[0]
                started = external_observer("hostCall", service) if external_observer is not None else None
                if service == 26:
                    memory[REGISTERS["EAX"]] = self._read_line()
                elif service == 27:
                    memory[REGISTERS["EAX"]] = self._write_text()
                elif service == 28:
                    memory[REGISTERS["EAX"]] = self._read_int()
                elif service in (112, 116):
                    memory[REGISTERS["EAX"]] = self._array_move(require_bytes=service == 116)
                elif service == 115:
                    memory[REGISTERS["EAX"]] = self._crc32_update()
                elif service == 124:
                    memory[REGISTERS["EAX"]] = self._parse_real()
                elif service == 125:
                    memory[REGISTERS["EAX"]] = self._format_real()
                elif service == 126:
                    memory[REGISTERS["EAX"]] = self._text_length()
                elif service == HOST_PARSE_REAL_TEXT:
                    memory[EAX] = self._parse_real_text(instructions, owned_texts)
                elif service == HOST_ARGUMENT_TEXT:
                    memory[EAX] = self._argument_text(owned_texts)
                elif service == HOST_STDIN_READ_LINE_TEXT:
                    memory[EAX] = self._stdin_read_line_text(owned_texts)
                elif service in THREAD_SERVICES:
                    if self._threads is None:
                        from .concurrency import ThreadServices
                        self._threads = ThreadServices(inspect=frame_observer is not None)
                    memory[REGISTERS["EAX"]] = (
                        self._threads.invoke(service, self, text, instructions) if self._wait_observer is None
                        else self._threads.invoke_debug(service, self, text, instructions, self._wait_observer)
                    )
                else:
                    if system is None:
                        system = self._open_system_services(resources, instructions)
                    if service in (HOST_HTTP_OPEN, HOST_HTTP_READ, HOST_HTTP_CLOSE, HOST_HTTP_HEADER):
                        memory[EAX] = self._http_call(service, system, instructions, owned_texts)
                    elif service == HOST_PROCESS_RUN:
                        memory[EAX] = self._process_run(system, instructions, owned_texts)
                    elif service == HOST_DECODE_BYTES:
                        memory[EAX] = self._decode_byte_span(system, owned_texts)
                    elif service == HOST_APPEND_UTF8_BYTES:
                        frame = memory[EBP]
                        memory[EAX] = -1
                        if 0 <= frame <= self.max_memory - 2:
                            value = self._find_text(memory[frame + 1], instructions, owned_texts)
                            if value is not None:
                                memory[EAX] = system.append_utf8_bytes(memory[frame], value.utf8)
                    elif service in ATOMIC_WRITE_SERVICES:
                        memory[EAX] = self._atomic_write(service, system, instructions, owned_texts)
                    elif service in {HOST_DIRECTORY_OPEN_TEXT, HOST_DIRECTORY_CREATE_TEXT, HOST_FILE_UNLINK_TEXT}:
                        frame = memory[EBP]
                        memory[EAX] = -1
                        if 0 <= frame < self.max_memory:
                            path = self._find_text(memory[frame], instructions, owned_texts)
                            if path is not None:
                                action = {HOST_DIRECTORY_OPEN_TEXT: system.open_directory_text,
                                          HOST_DIRECTORY_CREATE_TEXT: system.create_directory_text,
                                          HOST_FILE_UNLINK_TEXT: system.unlink_file_text}[service]
                                memory[EAX] = action(path.value)
                    elif service == HOST_FILE_REPLACE_TEXT:
                        frame = memory[EBP]
                        memory[EAX] = -1
                        if 0 <= frame <= self.max_memory - 2:
                            source = self._find_text(memory[frame], instructions, owned_texts)
                            destination = self._find_text(memory[frame + 1], instructions, owned_texts)
                            if source is not None and destination is not None:
                                memory[EAX] = system.replace_file_text(source.value, destination.value)
                    elif service == HOST_DIRECTORY_READ_TEXT:
                        memory[EAX] = self._directory_read_text(system, owned_texts)
                    elif service == HOST_WORKING_DIRECTORY_TEXT:
                        try:
                            directory = getcwd()
                        except (OSError, MemoryError):
                            memory[EAX] = -1
                        else:
                            memory[EAX] = self._copy_host_text(directory, owned_texts)
                    elif service == HOST_FILE_READ_LINE_TEXT:
                        frame = memory[EBP]
                        memory[EAX] = -1
                        if 0 <= frame <= self.max_memory - 2:
                            handle, limit = memory[frame:frame + 2]
                            memory[EAX] = system.read_file_line_text(
                                handle, limit, lambda data: self._own_utf8(data, owned_texts),
                            )
                    elif service == HOST_FILE_INFO_TEXT:
                        frame = memory[EBP]
                        memory[EAX] = -1
                        if 0 <= frame <= self.max_memory - 2:
                            path = self._find_text(memory[frame], instructions, owned_texts)
                            if path is not None:
                                memory[EAX] = system.file_info_text(path.value, memory, memory[frame + 1])
                    elif service in {HOST_FILE_OPEN_TEXT, HOST_FILE_WRITE_TEXT}:
                        frame = memory[EBP]
                        memory[EAX] = -1
                        if 0 <= frame <= self.max_memory - 2:
                            first, second = memory[frame:frame + 2]
                            opening = service == HOST_FILE_OPEN_TEXT
                            text_value = self._find_text(first if opening else second, instructions, owned_texts)
                            if text_value is not None:
                                memory[EAX] = (system.open_file_text(text_value.value, second) if opening else
                                               system.write_file_text(first, text_value.utf8))
                    else:
                        memory[EAX] = system.invoke(service, memory)
                if started is not None:
                    external_observer("hostCall", service, started)
            elif name == "PUSH":
                sp = self._stack_cell(memory[ESP])
                memory[sp] = self._value(args[0])
                memory[ESP] = sp + 1
            elif name == "FRAME":
                sp = memory[ESP]
                if not 0 <= sp <= self.max_memory - 7:
                    self._fail("stack address out of range")
                memory[sp:sp + 6] = (sp, memory[EBP], memory[EAX], memory[EBX], memory[EFG], memory[ETP])
                memory[ESP] = memory[ETP] = sp + 7
            elif name == "ALLOC":
                end = self._checked(self._checked(memory[EBP] + self._position(args[0])) + 1)
                if end >= self.max_memory:
                    self._fail("stack overflow")
                memory[ESP] = max(memory[ESP], end)
            elif name in OUTPUTS:
                self._write(name, self._value(args[0]))
            elif name == "TEXT":
                memory[EAX] = pc + 1 if args[0].utf8 else 0
            elif name == "TSTEP":
                text = self._text_value(self._value(args[0]), instructions, owned_texts)
                point, cursor = self._text_step(text, self._value(args[1]))
                memory[EAX], memory[EBX] = point, cursor
            elif name == "RSTEP":
                current, stride, stop = map(self._value, args)
                if stride == 0:
                    self._fail("range step must not be zero")
                next_value = current + stride
                memory[EAX] = next_value if fits_i64(next_value) else stop
            elif name == "RLEN":
                start = self._value(args[0])
                if not ETP <= start <= self.max_memory - 3:
                    self._fail("range storage out of bounds")
                first, stop, stride = memory[start:start + 3]
                if stride == 0:
                    self._fail("range step must not be zero")
                distance = stop - first if stride > 0 else first - stop
                length = 0 if distance <= 0 else 1 + (distance - 1) // abs(stride)
                if length > I64_MAX:
                    self._fail("range length exceeds Y int")
                memory[EAX] = length
            elif name in {"TFORMAT", "TFOUT"}:
                formatted = self._format_text(self._value(args[0]), self._value(args[1]), args[2],
                                              instructions, owned_texts)
                if isinstance(formatted, int):
                    memory[EAX] = formatted
                elif name == "TFOUT":
                    memory[EAX] = -5 if formatted and not self._write("TOUT", formatted, recover=True) else 0
                else:
                    try:
                        memory[EAX] = self._own_text(TextLiteral(formatted, formatted.encode("utf-8")), owned_texts)
                    except (MemoryError, OverflowError):
                        memory[EAX] = -1
            elif name == "BLOB":
                memory[EAX] = -pc - 1
            elif name in BYTE_SPAN_OPERATIONS:
                if system is None:
                    system = self._open_system_services(resources, instructions)
                view = self._byte_span(system, self._address(args[0]))
                if view is None:
                    self._fail("invalid or closed byte span")
                with view:
                    if name == "BGET":
                        index = self._value(args[1])
                        self._check_array_index(index, len(view))
                        memory[EAX] = view[index]
                    else:
                        memory[EAX] = len(view)
            elif name in {"TDECIMAL", "TJOIN"}:
                try:
                    if name == "TDECIMAL":
                        value = str(self._value(args[0]))
                        text = TextLiteral(value, value.encode("ascii"))
                    else:
                        left = self._text_value(self._value(args[0]), instructions, owned_texts)
                        right = self._text_value(self._value(args[1]), instructions, owned_texts)
                        text = TextLiteral(left.value + right.value, left.utf8 + right.utf8)
                    memory[EAX] = self._own_text(text, owned_texts)
                except (MemoryError, OverflowError):
                    memory[EAX] = -1
            elif name == "TREPEAT":
                source = self._text_value(self._value(args[0]), instructions, owned_texts)
                count = self._value(args[1])
                try:
                    if count <= 0 or not source.utf8:
                        memory[EAX] = self._own_text(_EMPTY_TEXT, owned_texts)
                    elif count > _TEXT_REPEAT_MAX_BYTES // len(source.utf8):
                        memory[EAX] = -1
                    else:
                        repeated = TextLiteral(source.value * count, source.utf8 * count)
                        memory[EAX] = self._own_text(repeated, owned_texts)
                except (MemoryError, OverflowError):
                    memory[EAX] = -1
            elif name == "TSPLIT":
                source = self._text_value(self._value(args[0]), instructions, owned_texts).utf8
                separator = self._text_value(self._value(args[1]), instructions, owned_texts).utf8
                remainder = len(args) == 4 and self._value(args[3])
                memory[EAX], memory[EBX] = self._split_text(source, separator, self._value(args[2]), owned_texts,
                                                           remainder=remainder)
            elif name == "TSPLITWS":
                source = self._text_value(self._value(args[0]), instructions, owned_texts).utf8
                start, rest = map(self._value, args[1:])
                memory[EAX], memory[EBX] = self._split_space(source, start, rest, owned_texts)
            elif name == "TSPLITLN":
                source = self._text_value(self._value(args[0]), instructions, owned_texts).utf8
                start, keepends = map(self._value, args[1:])
                memory[EAX], memory[EBX] = self._split_line(source, start, keepends, owned_texts)
            elif name == "TREPLACE":
                source, old, replacement = (
                    self._text_value(self._value(arg), instructions, owned_texts).value for arg in args[:3]
                )
                try:
                    value = source.replace(old, replacement, self._value(args[3]))
                    memory[EAX] = self._own_text(TextLiteral(value, value.encode("utf-8")), owned_texts)
                except (MemoryError, OverflowError):
                    memory[EAX] = -1
            elif name in {"TSLICE", "TTRIM", "TSTRIP"}:
                value = self._text_value(self._value(args[0]), instructions, owned_texts).value
                try:
                    if name == "TSLICE":
                        start, count = map(self._value, args[1:])
                        part = value[start:start + count] if 0 <= start <= len(value) and 0 <= count <= len(value) - start else None
                    else:
                        edges = self._value(args[1]) if name == "TSTRIP" else 3
                        mask = (self._text_value(self._value(args[2]), instructions, owned_texts).value
                                if len(args) == 3 else _UNICODE_WHITESPACE)
                        strip = _STRIP_EDGES.get(edges)
                        part = strip(value, mask) if strip is not None else None
                    memory[EAX] = -2 if part is None else self._own_text(TextLiteral(part, part.encode("utf-8")), owned_texts)
                except (MemoryError, OverflowError):
                    memory[EAX] = -1
            elif name == "TASSERT":
                message = self._text_value(self._value(args[0]), instructions, owned_texts).value
                self._fail(f"assertion failed: {message}" if message else "assertion failed")
            elif name == "TSTRIDE":
                value = self._text_value(self._value(args[0]), instructions, owned_texts).value
                start, stop, step, omitted = map(self._value, args[1:])
                if step == 0:
                    memory[EAX] = -3
                else:
                    try:
                        text = value[slice(None if omitted & 1 else start, None if omitted & 2 else stop, step)]
                        memory[EAX] = self._own_text(TextLiteral(text, text.encode("utf-8")), owned_texts)
                    except (MemoryError, OverflowError):
                        memory[EAX] = -1
            elif name == "TVIEW":
                handle = self._value(args[0])
                if handle not in owned_texts:
                    self._fail("invalid owned text")
                memory[EAX] = -handle
            elif name == "TCLAIM":
                handle = self._value(args[0])
                claimed = handle in owned_texts and handle not in claimed_texts
                if claimed:
                    claimed_texts.add(handle)
                memory[EAX] = int(claimed)
            elif name == "TCLOSE":
                handle = self._value(args[0])
                if handle not in scoped_texts:
                    owned_texts.pop(handle, None)
                    claimed_texts.discard(handle)
            elif name == "THOLD":
                handle = self._value(args[1])
                if handle == -3:
                    self._fail("text slice step cannot be zero")
                if handle == -2:
                    self._fail("text index is out of bounds")
                if handle < 0:
                    self._fail("could not allocate text")
                if handle not in owned_texts or handle in claimed_texts:
                    self._fail("invalid owned text")
                scope = self._address(args[0])
                scoped_texts[handle] = memory[scope]
                claimed_texts.add(handle)
                memory[scope] = handle
                memory[EAX] = -handle
            elif name == "TDROP":
                scope = self._address(args[0])
                handle = memory[scope]
                memory[scope] = 0
                while handle in scoped_texts:
                    previous = scoped_texts.pop(handle)
                    owned_texts.pop(handle, None)
                    claimed_texts.discard(handle)
                    handle = previous
            elif name == "TVALID":
                memory[EAX] = int(self._find_text(self._value(args[0]), instructions, owned_texts) is not None)
            elif name in {"TLEN", "TBYTELEN", "TOUT", "TERR"}:
                literal = self._text_value(self._value(args[0]), instructions, owned_texts)
                if name in {"TOUT", "TERR"}:
                    self._write(name, literal.value)
                else:
                    memory[EAX] = len(literal.utf8 if name == "TBYTELEN" else literal.value)
            elif name in {"TEQUAL", "TCMP"}:
                left = self._text_value(self._value(args[0]), instructions, owned_texts).utf8
                right = self._text_value(self._value(args[1]), instructions, owned_texts).utf8
                if name == "TEQUAL":
                    memory[EFG] = int(left != right)
                else:
                    memory[EAX] = (left > right) - (left < right)
            elif name in {"TFIND", "TCOUNT", "TSTARTS", "TENDS"}:
                value = self._text_value(self._value(args[0]), instructions, owned_texts).value
                needle = self._text_value(self._value(args[1]), instructions, owned_texts).value
                if name == "TFIND":
                    reverse = len(args) == 3 and self._value(args[2]) != 0
                    memory[EAX] = value.rfind(needle) if reverse else value.find(needle)
                elif name == "TCOUNT":
                    memory[EAX] = value.count(needle)
                elif name == "TSTARTS":
                    memory[EAX] = int(value.startswith(needle))
                else:
                    memory[EAX] = int(value.endswith(needle))
            elif name == "EXIT":
                return self._value(args[0]) & 0xFF
            next_pc = memory[EIP] + 1
            if next_pc > I64_MAX:
                self._fail("integer overflow")
            memory[EIP] = next_pc
        if self._worker_memory is not None:
            return self.memory[REGISTERS["EAX"]]
        if self.verbose:
            print(f"\nVM execution time: {time.perf_counter() - start_time} seconds")

    def Run_from_code(self, lines, *, instructions=None):
        if self.verbose:
            print("********SYSTEM RUNNING********")
        return self.RUN(lines, instructions=instructions)

    def Run_from_file(self, file_path):
        return self.RUN(Path(file_path).read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    raise SystemExit(Runner().Run_from_file("IR.txt") or 0)
