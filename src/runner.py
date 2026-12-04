"""Execute parsed Y IR with the integer and memory rules of the native runtime."""

from bisect import bisect_right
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

from .ir import (
    Address, BINARY, COMPARISONS, DESTINATIONS, DebugArray, DebugReference, I64_MAX, I64_MIN, JUMPS,
    MEMORY_SIZE, OUTPUTS, REGISTERS, THREAD_SERVICES, parse_ir, parse_operand,
)


EAX = REGISTERS["EAX"]
EBX = REGISTERS["EBX"]
EBP = REGISTERS["EBP"]
ESP = REGISTERS["ESP"]
EIP = REGISTERS["EIP"]
EFG = REGISTERS["EFG"]
ETP = REGISTERS["ETP"]

_DEBUG_VARIABLE = r"([A-Za-z][A-Za-z0-9_]*)(?:\[[+-]?[0-9]{1,19}\])*"
_DEBUG_INTEGER = r"[+-]?[0-9]{1,19}"
_DEBUG_OPERAND = rf"(?:{_DEBUG_VARIABLE}|{_DEBUG_INTEGER})"
_DEBUG_CONDITION = re.compile(
    rf"(?P<left>{_DEBUG_OPERAND})\s*(?P<operation>==|!=|<=|>=|<|>)\s*(?P<right>{_DEBUG_OPERAND})")
_DEBUG_OPERATIONS = {"==": COMPARISONS["EQUAL"], "!=": ne,
                     "<": COMPARISONS["LESS"], "<=": COMPARISONS["LE"],
                     ">": COMPARISONS["GREATER"], ">=": COMPARISONS["GE"]}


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


class Runner:
    def __init__(self, verbose=True, *, program_args=(), max_steps=None, backtrace_on_error=False,
                 profile=True, _worker_memory=None, _threads=None, _system_handles=None):
        if max_steps is not None and max_steps < 0:
            raise ValueError("max_steps must be nonnegative")
        self.verbose = verbose
        self.max_steps = max_steps
        self.backtrace_on_error = backtrace_on_error
        self.program_args = tuple(program_args)
        self._worker_memory = _worker_memory
        self._worker_frame = _worker_memory[EBP] if _worker_memory is not None else None
        self._threads = _threads
        self._system_handles = _system_handles
        self.debug_mode = False
        self.debug_commands = None
        self.debug_symbols = {}
        self.debug_variables = {}
        self.debug_blocks = ()
        self.debug_locations = {}
        self._source_anchors = []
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
        self.profile = profile
        self.perf_counter = {}
        self.total_instructions = 0
        self.max_stack_depth = 0

    def set_debug(self, enabled=True, *, commands=None, symbols=None, variables=None, locations=None, blocks=None):
        self.debug_mode = enabled
        self.debug_commands = commands
        self.debug_symbols = symbols if symbols is not None else {}
        self.debug_variables = variables if variables is not None else {}
        self.debug_blocks = sorted(blocks or (), key=lambda block: block.depth, reverse=True)
        self.debug_locations = locations if locations is not None else {}
        self._source_anchors = sorted(self.debug_locations)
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

    def _conditional_target(self, argument):
        match = re.match(r"(.+)\s+if\s+(.+)$", argument)
        if match is None:
            return argument, None
        target, expression = match.groups()
        if condition := _DEBUG_CONDITION.fullmatch(expression):
            return target.strip(), tuple(condition.group(part) for part in ("left", "operation", "right"))
        try:
            self.breakpoint_indices(argument, instruction_count=len(self._debug_ir))
        except ValueError:
            raise ValueError("Expected a breakpoint condition such as counter >= 10.") from None
        return argument, None

    def _debug_value(self, pc, operand):
        register = REGISTERS.get(operand.upper())
        if register is not None:
            return self.memory[register]
        if re.fullmatch(_DEBUG_INTEGER, operand):
            value = int(operand)
            if not I64_MIN <= value <= I64_MAX:
                raise ValueError(f"Integer {operand!r} is out of range.")
            return value
        address, _ = self._variable_address(pc, operand)
        if address is None:
            raise ValueError(f"Unknown debug variable {operand!r}.")
        if not 0 <= address < self.max_memory:
            raise ValueError(f"Debug variable {operand!r} has an invalid address.")
        return self.memory[address]

    def ignore_breakpoint_hits(self, indices, count):
        active = self.breakpoints.intersection(indices)
        if not active:
            raise ValueError("No matching breakpoint.")
        if count < 0:
            raise ValueError("Breakpoint ignore count must be nonnegative.")
        skip = _BreakpointSkip(count)
        for index in active:
            self.breakpoint_skips[index] = skip

    def _should_break(self, pc):
        if condition := self.breakpoint_conditions.get(pc):
            left, operation, right = condition
            try:
                if not _DEBUG_OPERATIONS[operation](self._debug_value(pc, left), self._debug_value(pc, right)):
                    return False
            except ValueError as error:
                print(f"  Breakpoint condition could not be evaluated: {error}", file=sys.stderr)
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
                    argument, condition = self._conditional_target(target[1]) if adding else (target[1], None)
                    indices = self.breakpoint_indices(argument, instruction_count=len(self._debug_ir))
                except ValueError as error:
                    print(error, file=stream)
                    continue
                for index in indices:
                    if adding:
                        self.add_breakpoint(index, condition)
                    else:
                        self.remove_breakpoint(index)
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
            elif command in {"p", "perf"}:
                print(self.get_perf_stats(), file=stream)
            elif command == "breakpoints":
                print("  Breakpoints:", *sorted(self.breakpoints), file=stream)
                for index, condition in sorted(self.breakpoint_conditions.items()):
                    print(f"    {index} if {' '.join(condition)}", file=stream)
            elif command == "watchpoints":
                print("  Watchpoints:", *sorted(self.watchpoints), file=stream)
            elif parts[:1] in (["w"], ["watch"], ["unwatch"]):
                if len(parts) != 2:
                    print("Usage: watch ADDRESS_OR_REGISTER, VARIABLE, or ARRAY[INDEX]", file=stream)
                    continue
                try:
                    address, frame, variable = self._watch_address(pc, parts[1])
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
                    self.watchpoints[address] = _Watch(self.memory[address], frame, variable)
            else:
                print("  Commands: n(ext), sl/step-line, nl/next-line, c(ontinue), f(inish), r(egs), m(em) [addr] [count], "
                      "l(ist), bt/backtrace, s(tack), p(erf), b(reak) TARGET [if LEFT OP RIGHT], "
                      "d(elete) TARGET, until TARGET, breakpoints, watch ADDRESS, unwatch ADDRESS, "
                      "watchpoints, locals, print VARIABLE, q(uit)", file=stream)

    def _watch_address(self, pc, name):
        register = REGISTERS.get(name.upper())
        if register is not None:
            return register, None, None
        try:
            return int(name), None, None
        except ValueError:
            address, frame = self._variable_address(pc, name)
            return address, frame, name

    def _watch_changed(self):
        changed = False
        expired = []
        for address, watch in self.watchpoints.items():
            if watch.frame is not None and self.memory[EBP] < watch.frame:
                expired.append(address)
                continue
            current = self.memory[address]
            if current != watch.value:
                changed = True
                target = f"{watch.name} [{address}]" if watch.name else f"[{address}]"
                print(f"  Watch {target} changed from {watch.value} to {current}", file=sys.stderr)
                watch.value = current
        for address in expired:
            del self.watchpoints[address]
        return changed

    def _list_instructions(self, pc, stream):
        first = max(0, pc - 3)
        last = min(len(self._debug_ir), pc + 4)
        for index in range(first, last):
            marker = ">" if index == pc else " "
            print(f" {marker} {index:>6}  {self._debug_ir[index]}", file=stream)

    def _backtrace(self, pc, stream):
        print(f"  #0 IR instruction {pc}{self._function_at(pc)}{self._source_context(pc)}", file=stream)
        frame = self.memory[EBP]
        depth = 1
        while frame != self._worker_frame and (caller := self._caller(frame)):
            destination, parent = caller
            caller_location = self._source_context(destination - 1)
            print(f"  #{depth} return to IR instruction {destination}{self._function_at(destination)}"
                  f"{caller_location}", file=stream)
            frame = parent
            depth += 1

    @staticmethod
    def _source_label(location):
        if location is None:
            return ""
        path, line = location
        display = path if path.isprintable() else repr(path)
        return f" ({display}:{line})"

    def _source_context(self, pc):
        # The current source statement starts at the preceding anchor in this function.
        previous = bisect_right(self._source_anchors, pc)
        if previous:
            anchor = self._source_anchors[previous - 1]
            if self._function_name_at(anchor) == self._function_name_at(pc):
                return self._source_label(self.debug_locations[anchor])
        return ""

    def _caller(self, frame):
        if 7 <= frame < self.max_memory:
            parent, destination = self.memory[frame - 6], self.memory[frame - 1]
            if 0 <= parent < frame and 0 < destination <= len(self._debug_ir):
                return destination, parent
        return None

    def _function_name_at(self, pc):
        function = max(((entry, name) for name, (entry, end) in self.debug_symbols.items()
                        if entry <= pc < end), default=None)
        return "" if function is None else function[1]

    def _function_at(self, pc):
        name = self._function_name_at(pc)
        return f" [{name}]" if name else ""

    def _variable_address(self, pc, name):
        match = re.fullmatch(_DEBUG_VARIABLE, name)
        if match is None:
            return None, None
        symbol = match[1]
        indices = tuple(map(int, re.findall(r"\[([+-]?[0-9]+)\]", name)))
        local = next((block.variables[symbol] for block in self.debug_blocks
                      if block.start <= pc < block.end and symbol in block.variables), None)
        if local is None:
            scope = self._function_name_at(pc)
            local = self.debug_variables.get(scope, {}).get(symbol) if scope else None
        frame = self.memory[EBP] if local is not None else None
        variable = local if frame is not None else self.debug_variables.get("", {}).get(symbol)
        base = frame if frame is not None else 0
        if not isinstance(variable, DebugArray):
            if variable is None:
                return None, None
            if indices:
                raise ValueError(f"Debug variable {symbol!r} is a scalar.")
            if isinstance(variable, DebugReference):
                slot = base + variable.slot
                if 0 <= slot < self.max_memory and 0 <= self.memory[slot] < self.max_memory:
                    return self.memory[slot], frame
                raise ValueError(f"Debug variable {name!r} has an invalid address.")
            return base + variable, frame

        if len(indices) != len(variable.shape):
            raise ValueError(f"Array {symbol!r} requires {len(variable.shape)} index(es).")
        index = 0
        for coordinate, dimension in zip(indices, variable.shape):
            if not 0 <= coordinate < dimension:
                raise ValueError(f"Array index {coordinate} is outside 0..{dimension - 1} for {symbol!r}.")
            index = index * dimension + coordinate
        address = base + variable.slot
        if not 0 <= address < self.max_memory:
            raise ValueError(f"Debug variable {name!r} has an invalid address.")
        if variable.indirect:
            address = self.memory[address]
        if address < 0 or address + index >= self.max_memory:
            raise ValueError(f"Debug variable {name!r} has an invalid address.")
        return address + index, frame

    def _print_locals(self, pc, stream):
        scope = self._function_name_at(pc)
        visible = self.debug_variables.get(scope, {}).copy()
        for block in reversed(self.debug_blocks):
            if block.start <= pc < block.end:
                visible.update(block.variables)
        if not visible:
            print("No variables are available in this scope.", file=stream)
            return
        for name, variable in sorted(visible.items()):
            if isinstance(variable, DebugArray):
                shape = "".join(f"[{dimension}]" for dimension in variable.shape)
                print(f"  {name}{shape}", file=stream)
            else:
                self._print_variable(pc, name, stream)

    def _print_variable(self, pc, name, stream):
        try:
            address, _ = self._variable_address(pc, name)
        except ValueError as error:
            print(error, file=stream)
            return
        if address is None:
            print(f"Unknown debug variable {name!r}.", file=stream)
        elif not 0 <= address < self.max_memory:
            print(f"Debug variable {name!r} has an invalid address.", file=stream)
        else:
            print(f"  {name} [{address}] = {self.memory[address]}", file=stream)

    def _fail(self, message, *, output=None):
        detail = f"y runtime: IR instruction {self._pc}: {message}"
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

    def _read(self):
        if self._worker_memory is not None:
            self._fail("workers cannot read shared stdin")
        if self._eof:
            return -1
        try:
            char = sys.stdin.read(1)
            if self._previous_cr and char == "\n":
                char = sys.stdin.read(1)
        except UnicodeDecodeError:
            self._fail("invalid UTF-8 on stdin")
        except OSError:
            self._fail("could not read stdin")
        if char and 0xDC80 <= ord(char) <= 0xDCFF:
            self._fail("invalid UTF-8 on stdin")
        self._eof = not char
        self._previous_cr = char == "\r"
        return 10 if self._previous_cr else ord(char) if char else -1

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

    def _write(self, name, value):
        stream = sys.stderr if name in {"ERR", "ERRNUM"} else sys.stdout
        if name in {"OUT", "ERR"}:
            if not 0 <= value <= 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                self._fail("invalid Unicode character")
            value = chr(value)
        try:
            print(int(value) if isinstance(value, int) else value, end="", file=stream, flush=True)
        except OSError:
            self._fail("could not write stderr" if stream is sys.stderr else "could not write stdout",
                       output=stream)

    def _write_text(self):
        memory = self.memory
        frame = memory[EBP]
        if not 0 <= frame <= self.max_memory - 3:
            return -1
        start, length, stream = memory[frame:frame + 3]
        if stream not in (1, 2):
            return -1
        output = sys.stdout if stream == 1 else sys.stderr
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
        memory[destination] = value
        return False

    def _get_system_handles(self):
        if self._system_handles is None:
            from .system import SystemHandles
            self._system_handles = SystemHandles()
        return self._system_handles

    def RUN(self, lines, *, instructions=None):
        with ExitStack() as resources:
            return self._run(lines, instructions, resources)

    def _run(self, lines, instructions, resources):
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
        if self.verbose:
            print(text)
            print("**********execing*********")
        start_time = time.perf_counter()
        memory = self.memory
        counts = self.perf_counter if self.profile or self.debug_mode else None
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
                if not self._debug(pc, name, args):
                    return
            self.total_instructions += 1
            if counts is not None:
                counts[name] = counts.get(name, 0) + 1
                if memory[ESP] > self.max_stack_depth:
                    self.max_stack_depth = memory[ESP]
            if name in DESTINATIONS:
                if self._store(name, args):
                    continue
            elif name in JUMPS:
                if name == "JMP" or memory[EFG] == (name == "JPIF"):
                    memory[EIP] = self._checked(pc + self._value(args[0]))
                    continue
            elif name == "CALL":
                frame = memory[ETP]
                if not 7 <= frame <= self.max_memory:
                    self._fail("invalid call frame")
                destination = frame - 1
                memory[EAX] = memory[destination] = pc + 1
                memory[EBX] = destination
                memory[EBP] = frame
                memory[EIP] = self._checked(pc + args[0])
                continue
            elif name == "RET":
                frame = memory[EBP]
                if not 7 <= frame <= self.max_memory:
                    self._fail("invalid return frame")
                memory[ESP], memory[EBP], _, memory[EBX], _, memory[ETP], address = memory[frame - 7:frame]
                memory[EIP] = memory[EFG] = address
                continue
            elif name in COMPARISONS:
                memory[EFG] = not COMPARISONS[name](self._value(args[0]), self._value(args[1]))
            elif name == "RF":
                memory[EFG] = not memory[EFG]
            elif name == "FLUSH":
                try:
                    sys.stdout.flush()
                except OSError:
                    self._fail("could not write stdout", output=sys.stdout)
            elif name == "CHECKIDX":
                self._check_array_index(self._value(args[0]), args[1])
            elif name == "CLEAR":
                start = self._position(args[0])
                count = args[1]
                if not 0 <= start <= self.max_memory - count:
                    self._fail("memory range outside ordinary cells")
                memory[start:start + count] = [0] * count
            elif name == "NCALL":
                self._fail(f"native extension {args[0]!r} requires a native target")
            elif name == "SYS":
                service = args[0]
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
                elif service in THREAD_SERVICES:
                    if self._threads is None:
                        from .concurrency import ThreadServices
                        self._threads = ThreadServices()
                    memory[REGISTERS["EAX"]] = self._threads.invoke(service, self, text, instructions)
                else:
                    if system is None:
                        from .system import SystemServices
                        system = resources.enter_context(SystemServices(
                            self.program_args, worker=self._worker_memory is not None,
                            system_handles=self._get_system_handles()))
                    memory[REGISTERS["EAX"]] = system.invoke(service, memory)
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
