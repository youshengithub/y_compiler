"""Resolve front-end function markers and fold safe literal IR operations."""

from bisect import bisect_left

from ..ir import (
    ADDRESS, BINARY, DESTINATIONS, HOST_SERVICES, Address, IRError, JUMPS, REGISTERS, fits_i64, has_indirect_jump,
    legacy_host_id, may_write_pc, parse_ir, static_target,
)


class UnresolvedFunction(IRError):
    def __init__(self, label):
        super().__init__(f"unknown function marker {label}")
        self.name = label.removeprefix("@")


_FRAME_REGISTERS = frozenset(REGISTERS[name] for name in ("EBP", "ESP", "EIP", "ETP"))
_PROGRAM_COUNTER = REGISTERS["EIP"]


def _reachable_native_source(instructions, unsafe):
    """Follow verified source-level calls. Raw addresses retain the full dispatcher."""
    if any(name in {"NCALL", "FCALL"} for name, _ in instructions):
        return None
    reachable = set()
    pending = [0]
    while pending:
        pc = pending.pop()
        if pc in reachable or not 0 <= pc < len(instructions):
            continue
        reachable.add(pc)
        name, args = instructions[pc]
        if pc in unsafe or name == "CALLI":
            return None
        if name in DESTINATIONS and args[0].fixed in _FRAME_REGISTERS:
            return None
        if any(isinstance(arg, Address) and (
            arg.fixed == _PROGRAM_COUNTER
            or arg.index_mode in {"%", "$"} and arg.index == _PROGRAM_COUNTER
        ) for arg in args):
            return None
        if name in JUMPS or name == "CALL":
            target = static_target(name, args, pc)
            if target is None or not 0 <= target <= len(instructions):
                return None
            pending.append(target)
        if name not in {"JMP", "RET", "EXIT"}:
            pending.append(pc + 1)
    return reachable


def _rebase_ranges(ranges, ordered):
    if ranges is None:
        return
    rebased = {}
    for name, (first, last) in ranges.items():
        if first is not None and last is not None:
            start, stop = bisect_left(ordered, first), bisect_left(ordered, last)
            if start < stop:
                rebased[name] = start, stop
    ranges.clear()
    ranges.update(rebased)


def _rebase_native_source(lines, instructions, live, source_offsets, symbols, block_ranges):
    ordered = sorted(live)
    indices = {old: new for new, old in enumerate(ordered)}
    indices[len(instructions)] = len(ordered)
    compacted = []
    if source_offsets is not None:
        locations = {indices[pc]: offset for pc, offset in source_offsets.items() if pc in live}
        source_offsets.clear()
        source_offsets.update(locations)
    _rebase_ranges(symbols, ordered)
    _rebase_ranges(block_ranges, ordered)
    for pc in ordered:
        name, args = instructions[pc]
        if name in JUMPS or name == "CALL":
            target = static_target(name, args, pc)
            compacted.append(f"{name} {indices[target] - indices[pc]}\n")
        else:
            compacted.append(lines[pc].rstrip() + "\n")
    return "".join(compacted)


class Postprocesser:
    def process_note(self, text):
        return "".join(raw.split("//", 1)[0] + "\n" for raw in text.split("\n"))

    def constant_fold(self, text, *, instructions=None):
        """Fold a literal pair when execution can only enter its first instruction."""
        if instructions is None:
            instructions = parse_ir(text)
        if any(has_indirect_jump(name, args) for name, args in instructions):
            return text
        targets = {
            target for pc, (name, args) in enumerate(instructions)
            if (target := static_target(name, args, pc)) is not None
        }
        lines = text.splitlines(keepends=True)
        slots = [index for index, raw in enumerate(lines) if raw.split("//", 1)[0].strip()]
        for pc, (name, args) in enumerate(instructions[:-1]):
            if name != "MOV" or may_write_pc(name, args) or pc + 1 in targets:
                continue
            next_name, next_args = instructions[pc + 1]
            if (next_name not in BINARY or args[0] != next_args[0]
                    or not isinstance(args[1], int) or not isinstance(next_args[1], int)):
                continue
            result = self._try_fold(next_name, args[1], next_args[1])
            if result is not None:
                slot = slots[pc]
                original = lines[slot].splitlines()[0]
                destination = original.split()[1]
                lines[slot] = f"MOV {destination} {result}" + lines[slot][len(original):]
                slot = slots[pc + 1]
                original = lines[slot].splitlines()[0]
                lines[slot] = "NOP" + lines[slot][len(original):]
                instructions[pc] = "MOV", (args[0], result)
                instructions[pc + 1] = "NOP", ()
        return "".join(lines)

    def _try_fold(self, op, first, second):
        if op not in BINARY:
            return None
        try:
            result = BINARY[op](first, second)
        except ZeroDivisionError:
            return None
        return result if fits_i64(result) else None

    def process(self, text, *, symbols=None, parsed=None, source_offsets=None, block_ranges=None, trim_native=False,
                compact_ir=False):
        compact = compact_ir or (trim_native and symbols is None and block_ranges is None)
        unsafe = set()
        if source_offsets is None and block_ranges is None and not compact:
            lines = [line for line in self.process_note(text).splitlines() if line.strip()]
        else:
            lines = []
            for raw in text.splitlines():
                line, *comments = raw.split("//")
                if not line.strip():
                    continue
                pc = len(lines)
                for comment in comments:
                    if compact and comment.strip() == "yc-unsafe":
                        unsafe.add(pc)
                        continue
                    parts = comment.split()
                    if (len(parts) != 2 or len(parts[1]) > 19
                            or not parts[1].isascii() or not parts[1].isdecimal()):
                        continue
                    tag, identifier = parts[0], int(parts[1])
                    if tag == "yc-source" and source_offsets is not None:
                        source_offsets[pc] = identifier
                    elif block_ranges is not None and tag in {"yc-block-start", "yc-block-end"}:
                        bounds = block_ranges.setdefault(identifier, [None, None])
                        if tag == "yc-block-start":
                            bounds[0] = pc
                        else:
                            bounds[1] = pc + 1
                lines.append(line)
        tags = {}
        symbolic_jumps = []
        symbolic_addresses = []
        for pc, raw in enumerate(lines):
            fields = raw.split()
            if len(fields) == 3 and fields[:2] == ["MOV", "EAX"] and fields[2].startswith("@"):
                if not ADDRESS.fullmatch(fields[2]):
                    symbolic_addresses.append((pc, fields[2]))
            if len(fields) != 2:
                continue
            name, label = fields
            if name == "SYS":
                try:
                    service = legacy_host_id(label)
                except IRError:
                    # Leave malformed input to the IR parser's line and column diagnostics.
                    continue
                lines[pc] = f"HOST {HOST_SERVICES[service][0]}"
                continue
            if name == "JMP":
                if label == "BREAK_PLACEHOLDER":
                    raise IRError("break requires a loop or switch")
                if label == "CONTINUE_PLACEHOLDER":
                    raise IRError("continue requires a loop")
                if label == "END":
                    raise IRError("return requires a function or method")
            if not label.startswith("@") or ADDRESS.fullmatch(label):
                continue
            if name in {"ALLOC", "LABEL"}:
                if label in tags:
                    raise IRError(f"duplicate {'function' if name == 'ALLOC' else 'branch'} marker {label}")
                tags[label] = pc + 2 if name == "ALLOC" else pc
                lines[pc] = "NOP"
                if name == "ALLOC" and symbols is not None and pc + 1 < len(lines):
                    fields = lines[pc + 1].split()
                    if len(fields) == 2 and fields[0] == "JMP" and fields[1].isdigit():
                        entry, limit = pc + 2, pc + 1 + int(fields[1])
                        if entry < limit <= len(lines):
                            symbols[label[1:]] = (entry, limit)
            elif name in JUMPS or name == "CALL":
                symbolic_jumps.append((pc, name, label))
        for pc, name, label in symbolic_jumps:
            if label not in tags:
                raise UnresolvedFunction(label)
            lines[pc] = f"{name} {tags[label] - pc}"
        for pc, label in symbolic_addresses:
            if label not in tags:
                raise UnresolvedFunction(label)
            lines[pc] = f"MOV EAX {tags[label]}"
        text = "".join(raw + "\n" for raw in lines)
        if compact and not symbolic_addresses:
            instructions = parse_ir(text)
            live = _reachable_native_source(instructions, unsafe)
            if live is not None and len(live) < len(instructions):
                text = _rebase_native_source(lines, instructions, live, source_offsets, symbols, block_ranges)
                instructions = parse_ir(text)
            text = self.constant_fold(text, instructions=instructions)
            if parsed is not None:
                parsed[:] = instructions
            return text
        if parsed is not None:
            parsed[:] = parse_ir(text)
        return self.constant_fold(text, instructions=parsed)
