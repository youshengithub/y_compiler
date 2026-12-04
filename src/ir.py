"""Shared instruction syntax and control-flow rules for Y IR."""

from dataclasses import dataclass, field
from functools import lru_cache
import json
import operator
import re


REGISTERS = {name: -slot for slot, name in enumerate(
    ("EAX", "EBX", "EBP", "ESP", "EIP", "EFG", "ETP"), 1)}
MEMORY_SIZE = 100_000
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1
BINARY = {"ADD": operator.add, "SUB": operator.sub, "MUL": operator.mul,
          "DIV": operator.floordiv, "MOD": operator.mod, "AND": operator.and_,
          "OR": operator.or_, "XOR": operator.xor}
COMPARISONS = {"GREATER": operator.gt, "LESS": operator.lt, "EQUAL": operator.eq,
               "LE": operator.le, "GE": operator.ge}
JUMPS = {"JMP", "JPIF", "JPNIF"}
OUTPUTS = {"OUT", "OUTNUM", "ERR", "ERRNUM"}
# Numbers are part of the IR ABI. Arguments start at EBP, and results use EAX.
SYSTEM_ARITY = {
    1: 3, 2: 3, 3: 3, 4: 1, 5: 1, 6: 3, 7: 3, 8: 1, 9: 2, 10: 4, 11: 2, 12: 4, 13: 1, 14: 2, 15: 2,
    16: 0, 17: 0, 18: 0, 19: 4, 20: 1, 21: 0, 22: 0, 23: 3, 24: 1, 25: 2, 26: 3, 27: 3, 28: 1, 29: 2, 30: 4, 31: 3,
    32: 3, 33: 3, 34: 1, 35: 3, 36: 3, 37: 1, 38: 1, 39: 2, 40: 3, 41: 1, 42: 2, 43: 4, 44: 4, 45: 3, 46: 6, 47: 6,
    48: 4, 49: 5, 50: 1, 51: 1, 52: 1, 53: 3, 54: 1, 55: 1, 56: 3, 57: 1, 58: 2,
    59: 3, 60: 1, 61: 1, 62: 2, 63: 4,
    64: 2, 65: 2, 66: 0, 67: 1, 68: 1, 69: 1, 70: 1,
    71: 1, 72: 2, 73: 2, 74: 3, 75: 1, 76: 1, 77: 1, 78: 1, 79: 1, 80: 1,
    81: 1, 82: 2, 83: 2, 84: 2, 85: 2, 86: 1, 87: 1, 88: 2, 89: 2, 90: 3, 91: 3, 92: 2, 93: 4, 94: 4,
    95: 1, 96: 2, 97: 1, 98: 1, 99: 1, 100: 4, 101: 3, 102: 4, 103: 3, 104: 4, 105: 5, 106: 2, 107: 4, 108: 2, 109: 3, 110: 1, 111: 1, 112: 3, 113: 6, 114: 3, 115: 3, 116: 3, 117: 4, 118: 5, 119: 5,
    120: 5, 121: 5, 122: 2, 123: 2,
}
NETWORK_SERVICES = frozenset((*range(32, 48), 100, 107, 119, 122))
GUI_SERVICES = frozenset((*range(48, 64), 101, 106, 108, 110, 113, 114, 123))
TERMINAL_INPUT_SERVICES = frozenset((26, 28))
THREAD_SERVICES = frozenset((*range(64, 100), 102, 103, 104, 105, 109))
DESTINATIONS = BINARY.keys() | {"MOV", "NOT", "LEA", "SEA", "ADDR", "POP", "IN"}
ARITY = dict.fromkeys({"NOP", "RF", "FLUSH", "FRAME", "RET"}, 0)
ARITY.update(dict.fromkeys(JUMPS | OUTPUTS | {"ALLOC", "CALL", "PUSH", "POP", "IN", "EXIT", "SYS"}, 1))
ARITY.update(dict.fromkeys((DESTINATIONS - {"POP", "IN"}) | COMPARISONS.keys(), 2))
ARITY.update(NCALL=2, CHECKIDX=2, CLEAR=2)
DECIMAL = re.compile(r"[+-]?[0-9]+")
NATIVE_SYMBOL = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_INDEX = r"([$%]?[+-]?[0-9]+|@[+-]?[0-9]+(?:\.[+-]?[0-9]+)?)"
ADDRESS = re.compile(rf"([$%@~])([+-]?[0-9]+)(?::{_INDEX})?(?::{_INDEX})?(?:!([0-9]+))?(?:\*([0-9]+))?")


class IRError(ValueError):
    """Malformed Y instructions."""

    def __init__(self, detail, *, line=None, column=None):
        self.detail = detail
        self.line = line
        self.column = column
        super().__init__(detail if line is None else f"IR line {line}: {detail}")

    def at_path(self, path):
        return f"{path}:{self.line}:{self.column}: error: {self.detail}"


def fits_i64(value):
    return I64_MIN <= value <= I64_MAX


def number(token):
    if not DECIMAL.fullmatch(token):
        raise IRError(f"invalid integer {token!r}")
    return _decimal_value(token)


def _decimal_value(token):
    # Python limits decimal conversion independently of Y's integer range.
    normalized = token
    if len(token) > 20:
        digits = token.lstrip("+-0")
        normalized = ("-" if token.startswith("-") else "") + (digits or "0")
    if len(normalized) <= 20 and fits_i64(value := int(normalized)):
        return value
    display = token if len(token) <= 64 else f"{token[:32]}... ({len(token)} characters)"
    raise IRError(f"integer outside the signed 64-bit range: {display}")


@dataclass(frozen=True, slots=True)
class Address:
    mode: str
    base: int
    offset: int = 0
    index_mode: str = ""
    index: int = 0
    index_frame: int | None = None
    index_bound: int = 0
    index_scale: int = 1
    fixed: int | None = field(init=False, default=None)

    def __post_init__(self):
        if self.mode == "%" and not self.index_mode:
            object.__setattr__(self, "fixed", self.base + self.offset)


def parse_operand(token):
    if token in REGISTERS:
        return Address("%", REGISTERS[token])
    if DECIMAL.fullmatch(token):
        return _decimal_value(token)
    match = ADDRESS.fullmatch(token)
    if not match:
        raise IRError(f"invalid operand {token!r}")
    mode, base, index, member_index, bound, scale = match.groups()
    base = _decimal_value(base)
    offset = 0
    if mode == "@":
        offset = number(index) if index is not None else 0
        index = member_index
    elif member_index is not None:
        raise IRError(f"invalid address {token!r}")
    elif mode == "$" and base < 0 and index is None:
        mode = "%"
    index_mode = ""
    offset_index = 0
    index_frame = None
    if index is not None:
        if index.startswith("@") and "." in index:
            frame, member = index[1:].split(".")
            index_mode, index_frame, offset_index = "@", number(frame), number(member)
        elif index.startswith(("$", "%")) or (mode == "@" and index.startswith("@")):
            index_mode, offset_index = index[0], number(index[1:])
        else:
            # Keep the two additions separate for a struct member's constant index.
            if mode == "@":
                index_mode, offset_index = "constant", number(index)
            else:
                offset = number(index)
    index_bound = number(bound) if bound is not None else 0
    if bound is not None and (index_bound <= 0 or index_mode not in {"$", "%", "@"}):
        raise IRError("array address bound requires a positive size and a variable index")
    if scale is not None and index_mode not in {"$", "%", "@"}:
        raise IRError("array address scale requires a variable index")
    index_scale = number(scale) if scale is not None else 1
    return Address(mode, base, offset, index_mode, offset_index, index_frame, index_bound, index_scale)


def parse_ir(text):
    # Generated IR repeats both operands and complete instructions. Keep
    # immutable decodings local to this parse and cap retained input strings.
    operand = lru_cache(maxsize=1024)(parse_operand)
    decoded = {}
    instructions = []
    for line, raw in enumerate(text.splitlines(), 1):
        statement = raw.split("//", 1)[0]
        if (instruction := decoded.get(statement)) is not None:
            instructions.append(instruction)
            continue
        fields = statement.split()
        if not fields:
            continue
        name, *tokens = fields
        field_index = 0
        try:
            if name not in ARITY:
                raise IRError(f"unsupported instruction {name!r}")
            if len(tokens) != ARITY[name]:
                field_index = ARITY[name] + 1
                raise IRError(f"{name} expects {ARITY[name]} operand(s), got {len(tokens)}")
            args = []
            if name == "NCALL":
                field_index = 1
                if not NATIVE_SYMBOL.fullmatch(tokens[0]):
                    raise IRError("NCALL requires a C identifier")
                field_index = 2
                count = number(tokens[1])
                if not 0 <= count <= MEMORY_SIZE:
                    raise IRError("NCALL argument count is outside the Y frame")
                args = [tokens[0], count]
            else:
                for field_index, token in enumerate(tokens, 1):
                    args.append(operand(token))
            if name in DESTINATIONS and not isinstance(args[0], Address):
                field_index = 1
                raise IRError(f"{name} requires a writable destination")
            if name == "SYS" and (not isinstance(args[0], int) or args[0] not in SYSTEM_ARITY):
                raise IRError("SYS requires a supported immediate service number")
            if name == "CALL" and not isinstance(args[0], int):
                raise IRError("CALL requires an immediate displacement")
            if name == "ADDR" and not isinstance(args[1], Address):
                raise IRError("ADDR requires an address operand")
            if name == "CHECKIDX" and (not isinstance(args[1], int) or args[1] <= 0):
                raise IRError("CHECKIDX requires a positive immediate bound")
            if name == "CLEAR":
                field_index = 1
                if not isinstance(args[0], Address):
                    raise IRError("CLEAR requires an address operand")
                field_index = 2
                if not isinstance(args[1], int) or not 0 < args[1] <= MEMORY_SIZE:
                    raise IRError("CLEAR count is outside the Y memory")
        except ValueError as error:
            starts = [match.start() + 1 for match in re.finditer(r"\S+", statement)]
            column = starts[field_index] if field_index < len(starts) else len(statement.rstrip()) + 1
            raise IRError(str(error), line=line, column=column) from error
        instruction = (name, tuple(args))
        if len(statement) <= 128 and len(decoded) < 1024:
            decoded[statement] = instruction
        instructions.append(instruction)
    return instructions


@dataclass(frozen=True, slots=True)
class DebugArray:
    slot: int
    shape: tuple[int, ...]
    indirect: bool = False


@dataclass(frozen=True, slots=True)
class DebugReference:
    slot: int


@dataclass(frozen=True, slots=True)
class DebugBlock:
    start: int
    end: int
    depth: int
    variables: dict[str, int | DebugArray]


def debug_variable_fits_memory(variable):
    if isinstance(variable, int):
        return 0 <= variable < MEMORY_SIZE
    if isinstance(variable, DebugReference):
        return 0 <= variable.slot < MEMORY_SIZE
    if not 0 <= variable.slot < MEMORY_SIZE or not variable.shape:
        return False
    available = MEMORY_SIZE if variable.indirect else MEMORY_SIZE - variable.slot
    for dimension in variable.shape:
        if not 1 <= dimension <= available:
            return False
        available //= dimension
    return True


def _debug_slot_text(variable):
    if isinstance(variable, DebugArray):
        mode = "ref" if variable.indirect else "direct"
        dimensions = " ".join(map(str, variable.shape))
        return f"{variable.slot} {mode} {dimensions}"
    if isinstance(variable, DebugReference):
        return f"{variable.slot} ref"
    return str(variable)


def _debug_variable_line(scope, name, variable):
    tag = "y-array" if isinstance(variable, DebugArray) else "y-variable"
    return f"// {tag} {scope or '-'} {name} {_debug_slot_text(variable)}\n"


def annotate_debug_symbols(text, symbols, variables, locations=None, blocks=None):
    header = "".join(f"// y-symbol {name} {entry} {end}\n"
                     for name, (entry, end) in sorted(symbols.items()))
    local_header = "".join(_debug_variable_line(scope, name, variable)
                           for scope, entries in sorted(variables.items())
                           for name, variable in sorted(entries.items()))
    location_header = "".join(f"// y-location {pc} {line} {json.dumps(path)}\n"
                              for pc, (path, line) in sorted((locations or {}).items()))
    block_header = "".join(
        f"// y-block {block.start} {block.end} {block.depth} {name} {_debug_slot_text(variable)}\n"
        for block in sorted(blocks or (), key=lambda item: (item.start, item.end, item.depth))
        for name, variable in sorted(block.variables.items())
    )
    return header + local_header + location_header + block_header + text


def read_debug_symbols(text, instruction_count):
    symbols = {}
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.strip().split()
        if fields[:2] != ["//", "y-symbol"]:
            continue
        if (len(fields) != 5
                or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*(?:\.\$fields)?", fields[2]) is None
                or any(re.fullmatch(r"[0-9]{1,19}", index) is None for index in fields[3:])):
            raise IRError("invalid debug symbol annotation", line=line, column=1)
        name = fields[2]
        entry, end = map(int, fields[3:])
        if not 0 <= entry < end <= instruction_count:
            raise IRError(f"debug symbol {name!r} is outside the IR", line=line, column=1)
        if name in symbols:
            raise IRError(f"duplicate debug symbol {name!r}", line=line, column=1)
        symbols[name] = entry, end
    return symbols


def read_debug_variables(text, symbols):
    variables = {}
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.split()
        if fields[:2] not in (["//", "y-variable"], ["//", "y-array"]):
            continue
        array = fields[1] == "y-array"
        reference = not array and len(fields) == 6 and fields[5] == "ref" and fields[2] != "-"
        width_ok = len(fields) >= 7 if array else len(fields) == 5 or reference
        if (not width_ok or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", fields[3]) is None
                or re.fullmatch(r"[0-9]{1,19}", fields[4]) is None):
            raise IRError("invalid debug variable annotation", line=line, column=1)
        scope, name, raw_slot = fields[2:5]
        variable = int(raw_slot)
        if array:
            mode, *shape = fields[5:]
            if (mode not in {"direct", "ref"} or (mode == "ref" and scope == "-")
                    or any(re.fullmatch(r"[0-9]{1,19}", size) is None for size in shape)):
                raise IRError("invalid debug array annotation", line=line, column=1)
            variable = DebugArray(variable, tuple(map(int, shape)), mode == "ref")
        elif reference:
            variable = DebugReference(variable)
        if ((scope != "-" and scope not in symbols) or not debug_variable_fits_memory(variable)):
            raise IRError("invalid debug variable location", line=line, column=1)
        entries = variables.setdefault("" if scope == "-" else scope, {})
        if name in entries:
            raise IRError(f"duplicate debug variable {name!r}", line=line, column=1)
        entries[name] = variable
    return variables


def read_debug_blocks(text, instruction_count):
    groups = {}
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.split()
        if fields[:2] != ["//", "y-block"]:
            continue
        try:
            if (len(fields) < 7
                    or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", fields[5]) is None
                    or any(re.fullmatch(r"[0-9]{1,19}", item) is None for item in fields[2:5] + [fields[6]])):
                raise ValueError
            start, end, depth = map(int, fields[2:5])
            name, slot = fields[5], int(fields[6])
            if not 0 <= start < end <= instruction_count or depth < 1:
                raise ValueError
            variable = slot
            if len(fields) > 7:
                if (fields[7] != "direct" or len(fields) == 8
                        or any(re.fullmatch(r"[0-9]{1,19}", item) is None for item in fields[8:])):
                    raise ValueError
                variable = DebugArray(slot, tuple(map(int, fields[8:])))
            entries = groups.setdefault((start, end, depth), {})
            if name in entries or not debug_variable_fits_memory(variable):
                raise ValueError
            entries[name] = variable
        except ValueError as error:
            raise IRError("invalid debug block annotation", line=line, column=1) from error
    return [DebugBlock(*key, variables) for key, variables in groups.items()]


def read_debug_locations(text, instruction_count):
    locations = {}
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.split(maxsplit=4)
        if fields[:2] != ["//", "y-location"]:
            continue
        try:
            if (len(fields) != 5
                    or any(re.fullmatch(r"[0-9]{1,19}", item) is None for item in fields[2:4])):
                raise ValueError
            pc, source_line = map(int, fields[2:4])
            path = json.loads(fields[4])
            if not isinstance(path, str) or not path or not 0 <= pc < instruction_count or source_line < 1:
                raise ValueError
        except (ValueError, RecursionError) as error:
            raise IRError("invalid debug source location", line=line, column=1) from error
        if pc in locations:
            raise IRError(f"duplicate debug source location for instruction {pc}", line=line, column=1)
        locations[pc] = path, source_line
    return locations


def static_target(name, args, pc):
    if name == "CALL":
        return pc + args[0]
    if name in JUMPS:
        if isinstance(args[0], int):
            return pc + args[0]
        if args[0].fixed == REGISTERS["EIP"]:
            return pc + pc
    if (name in {"MOV", "ADD", "SUB"} and args[0].fixed == REGISTERS["EIP"]
            and isinstance(args[1], int)):
        if name == "MOV":
            return args[1]
        offset = args[1] if name == "ADD" else -args[1]
        # The VM advances after arithmetic but not after MOV. Any overflow in
        # the arithmetic or the following increment is detected at this PC.
        return pc + offset + 1
    return None


def may_write_pc(name, args):
    return name in DESTINATIONS and (
        name == "SEA" or args[0].fixed in (None, REGISTERS["EIP"]))


def has_indirect_jump(name, args):
    if name == "RET":
        return True
    if name == "SYS":
        return args[0] in TERMINAL_INPUT_SERVICES
    if name in JUMPS:
        return static_target(name, args, 0) is None
    return may_write_pc(name, args) and static_target(name, args, 0) is None
