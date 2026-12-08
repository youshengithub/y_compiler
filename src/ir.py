"""Shared instruction syntax and control-flow rules for Y IR."""

from dataclasses import dataclass, field
from functools import lru_cache
import json
import operator
import re

from .foreign import CPP_FEATURE_MINIMUM, ForeignCall
from .foreign_types import cpp_name_parts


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
F64_BINARY = {"FADD": operator.add, "FSUB": operator.sub, "FMUL": operator.mul, "FDIV": operator.truediv}
F64_MATH_BINARY = {"FPOW": "pow", "FATAN2": "atan2", "FHYPOT": "hypot", "FFMOD": "fmod"}
F64_MATH_UNARY = {
    "FSIN": "sin", "FCOS": "cos", "FTAN": "tan", "FASIN": "asin", "FACOS": "acos", "FATAN": "atan",
    "FEXP": "exp", "FEXPM1": "expm1", "FLOG": "log", "FLOG1P": "log1p", "FLOG2": "log2", "FLOG10": "log10",
}
F64_COMPARISONS = {"F" + name: function for name, function in COMPARISONS.items()}
F64_UNARY = frozenset(("FNEG", "FSQRT", "I2F", "F2I", "F64TOF32", "F32TOF64", *F64_MATH_UNARY))
JUMPS = {"JMP", "JPIF", "JPNIF"}
OUTPUTS = {"OUT", "OUTNUM", "OUTF64", "ERR", "ERRNUM"}
DYNAMIC_TEXT_OPERATIONS = frozenset(
    ("TDECIMAL", "TJOIN", "TREPEAT", "TFORMAT", "TSLICE", "TSPLIT", "TSPLITWS", "TSPLITLN",
     "TREPLACE", "TTRIM", "TSTRIP", "TCLAIM", "TVIEW", "TCLOSE", "TSTRIDE", "THOLD", "TDROP"),
)
TEXT_OPERATIONS = DYNAMIC_TEXT_OPERATIONS | {
    "TEXT", "TLEN", "TBYTELEN", "TOUT", "TERR", "TEQUAL", "TCMP", "TVALID", "TSTEP", "TFOUT", "TFIND", "TCOUNT",
    "TSTARTS", "TENDS", "TASSERT",
}
BYTE_SPAN_OPERATIONS = frozenset(("BSIZE", "BGET"))
HOST_FILE_OPEN_TEXT = 127
HOST_FILE_WRITE_TEXT = 128
HOST_DECODE_BYTES = 129
HOST_ATOMIC_WRITE_TEXT = 130
HOST_ATOMIC_WRITE_BYTES = 131
HOST_ARGUMENT_TEXT = 132
HOST_DIRECTORY_OPEN_TEXT = 133
HOST_DIRECTORY_READ_TEXT = 134
HOST_FILE_READ_LINE_TEXT = 135
HOST_STDIN_READ_LINE_TEXT = 136
HOST_FILE_INFO_TEXT = 137
HOST_PROCESS_RUN = 138
HOST_HTTP_OPEN, HOST_HTTP_READ, HOST_HTTP_CLOSE, HOST_HTTP_HEADER = range(139, 143)
HOST_PARSE_REAL_TEXT = 143
HOST_APPEND_UTF8_BYTES = 144
HOST_DIRECTORY_CREATE_TEXT = 145
HOST_FILE_UNLINK_TEXT = 146
HOST_FILE_REPLACE_TEXT = 147
HOST_WORKING_DIRECTORY_TEXT = 148
ATOMIC_WRITE_SERVICES = frozenset((HOST_ATOMIC_WRITE_TEXT, HOST_ATOMIC_WRITE_BYTES))
UTF8_HOST_SERVICES = frozenset((HOST_FILE_OPEN_TEXT, HOST_FILE_WRITE_TEXT, HOST_DIRECTORY_OPEN_TEXT,
                                HOST_FILE_INFO_TEXT, HOST_DIRECTORY_CREATE_TEXT,
                                HOST_FILE_UNLINK_TEXT, HOST_FILE_REPLACE_TEXT))
# Names form the serialized ABI. Numeric IDs are used by runtime dispatch and legacy IR decoding.
HOST_SERVICES = {
    1: ("file_open", 3),
    2: ("file_read", 3),
    3: ("file_write", 3),
    4: ("file_close", 1),
    5: ("file_flush", 1),
    6: ("file_seek", 3),
    7: ("file_write_text", 3),
    8: ("file_read_char", 1),
    9: ("file_path_kind", 2),
    10: ("file_read_line", 4),
    11: ("directory_open", 2),
    12: ("directory_read", 4),
    13: ("directory_close", 1),
    14: ("directory_create", 2),
    15: ("directory_remove", 2),
    16: ("process_id", 0),
    17: ("unix_millis", 0),
    18: ("monotonic_millis", 0),
    19: ("get_environment", 4),
    20: ("sleep_millis", 1),
    21: ("host_platform", 0),
    22: ("args_count", 0),
    23: ("read_arg", 3),
    24: ("is_terminal", 1),
    25: ("working_directory", 2),
    26: ("try_read_line", 3),
    27: ("write_text_stream", 3),
    28: ("try_read_int", 1),
    29: ("file_remove_path", 2),
    30: ("file_replace_path", 4),
    31: ("file_info", 3),
    32: ("tcp_listen", 3),
    33: ("tcp_connect", 3),
    34: ("tcp_accept", 1),
    35: ("tcp_receive", 3),
    36: ("tcp_send", 3),
    37: ("tcp_close", 1),
    38: ("tcp_local_port", 1),
    39: ("tcp_set_read_timeout", 2),
    40: ("tcp_connect_host", 3),
    41: ("tcp_shutdown_write", 1),
    42: ("tcp_set_write_timeout", 2),
    43: ("tcp_peer_endpoint", 4),
    44: ("tcp_local_endpoint", 4),
    45: ("udp_bind", 3),
    46: ("udp_send_to", 6),
    47: ("udp_receive_from", 6),
    48: ("gui_open", 4),
    49: ("gui_add", 5),
    50: ("gui_poll", 1),
    51: ("gui_wait", 1),
    52: ("gui_close", 1),
    53: ("gui_set_text", 3),
    54: ("gui_remove", 1),
    55: ("gui_invoke", 1),
    56: ("gui_read_text", 3),
    57: ("gui_get_checked", 1),
    58: ("gui_set_checked", 2),
    59: ("gui_list_append", 3),
    60: ("gui_list_clear", 1),
    61: ("gui_list_selected", 1),
    62: ("gui_list_select", 2),
    63: ("gui_list_read", 4),
    64: ("thread_start", 2),
    65: ("thread_join", 2),
    66: ("mutex_new", 0),
    67: ("mutex_lock", 1),
    68: ("mutex_try_lock", 1),
    69: ("mutex_unlock", 1),
    70: ("mutex_close", 1),
    71: ("atomic_new", 1),
    72: ("atomic_load", 2),
    73: ("atomic_store", 2),
    74: ("atomic_add", 3),
    75: ("atomic_close", 1),
    76: ("semaphore_new", 1),
    77: ("semaphore_acquire", 1),
    78: ("semaphore_try_acquire", 1),
    79: ("semaphore_release", 1),
    80: ("semaphore_close", 1),
    81: ("channel_new", 1),
    82: ("channel_send", 2),
    83: ("channel_try_send", 2),
    84: ("channel_receive", 2),
    85: ("channel_try_receive", 2),
    86: ("channel_seal", 1),
    87: ("channel_close", 1),
    88: ("mutex_lock_for", 2),
    89: ("semaphore_acquire_for", 2),
    90: ("channel_send_for", 3),
    91: ("channel_receive_for", 3),
    92: ("thread_try_join", 2),
    93: ("channel_send_batch", 4),
    94: ("channel_try_receive_batch", 4),
    95: ("barrier_new", 1),
    96: ("barrier_wait", 2),
    97: ("barrier_reset", 1),
    98: ("barrier_cancel", 1),
    99: ("barrier_close", 1),
    100: ("tcp_receive_for", 4),
    101: ("gui_set_progress", 3),
    102: ("atomic_compare_exchange", 4),
    103: ("channel_send_record", 3),
    104: ("channel_receive_record", 4),
    105: ("channel_receive_record_for", 5),
    106: ("gui_wait_for", 2),
    107: ("tcp_connect_for", 4),
    108: ("gui_set_enabled", 2),
    109: ("thread_join_for", 3),
    110: ("gui_focus", 1),
    111: ("file_sync", 1),
    112: ("array_move", 3),
    113: ("gui_pick_file", 6),
    114: ("gui_load_image", 3),
    115: ("crc32_update_bytes", 3),
    116: ("array_copy_bytes", 3),
    117: ("desktop_call", 4),
    118: ("byte_buffer_call", 5),
    119: ("net_wait", 5),
    120: ("byte_buffer_file_call", 5),
    121: ("byte_buffer_socket_call", 5),
    122: ("tcp_set_nonblocking", 2),
    123: ("gui_list_on_activate", 2),
    124: ("parse_real", 3),
    125: ("format_real", 4),
    126: ("text_length", 2),
    HOST_FILE_OPEN_TEXT: ("file_open_text", 2),
    HOST_FILE_WRITE_TEXT: ("file_write_utf8", 2),
    HOST_DECODE_BYTES: ("text_from_bytes", 1),
    HOST_ATOMIC_WRITE_TEXT: ("file_write_atomic_text", 2),
    HOST_ATOMIC_WRITE_BYTES: ("file_write_atomic_bytes", 2),
    HOST_ARGUMENT_TEXT: ("argument_text", 1),
    HOST_DIRECTORY_OPEN_TEXT: ("directory_open_text", 1),
    HOST_DIRECTORY_READ_TEXT: ("directory_read_text", 2),
    HOST_FILE_READ_LINE_TEXT: ("file_read_line_text", 2),
    HOST_STDIN_READ_LINE_TEXT: ("stdin_read_line_text", 1),
    HOST_FILE_INFO_TEXT: ("file_info_text", 2),
    HOST_PROCESS_RUN: ("process_run", 6),
    HOST_HTTP_OPEN: ("http_open", 6),
    HOST_HTTP_READ: ("http_read", 2),
    HOST_HTTP_CLOSE: ("http_close", 1),
    HOST_HTTP_HEADER: ("http_header", 2),
    HOST_PARSE_REAL_TEXT: ("parse_real_text", 2),
    HOST_APPEND_UTF8_BYTES: ("append_utf8_bytes", 2),
    HOST_DIRECTORY_CREATE_TEXT: ("directory_create_text", 1),
    HOST_FILE_UNLINK_TEXT: ("file_unlink_text", 1),
    HOST_FILE_REPLACE_TEXT: ("file_replace_text", 2),
    HOST_WORKING_DIRECTORY_TEXT: ("working_directory_text", 0),
}
HOST_SERVICE_IDS = {name: number for number, (name, _) in HOST_SERVICES.items()}
SYSTEM_ARITY = {number: arity for number, (_, arity) in HOST_SERVICES.items()}
NETWORK_SERVICES = frozenset((*range(32, 48), 100, 107, 119, 122))
GUI_SERVICES = frozenset((*range(48, 64), 101, 106, 108, 110, 113, 114, 123))
TERMINAL_INPUT_SERVICES = frozenset((26, 28))
THREAD_SERVICES = frozenset((*range(64, 100), 102, 103, 104, 105, 109))
DESTINATIONS = (BINARY.keys() | F64_BINARY.keys() | F64_MATH_BINARY.keys() | F64_UNARY
                | {"MOV", "NOT", "LEA", "SEA", "ADDR", "POP", "IN", "THOLD", "TDROP"})
ARITY = dict.fromkeys({"NOP", "RF", "FLUSH", "FRAME", "RET"}, 0)
ARITY.update(dict.fromkeys(JUMPS | OUTPUTS | TEXT_OPERATIONS
                          | {"ALLOC", "CALL", "CALLI", "PUSH", "POP", "IN", "EXIT", "HOST"}, 1))
ARITY.update(dict.fromkeys((DESTINATIONS - {"POP", "IN", "TDROP"}) | COMPARISONS.keys() | F64_COMPARISONS.keys(), 2))
ARITY.update(NCALL=2, FCALL=3, CHECKIDX=2, SLICE=5, CLEAR=2, SYS=1,
             TEQUAL=2, TCMP=2, TJOIN=2, TREPEAT=2, TFORMAT=3, TFOUT=3, TSTEP=2, TFIND=2, TCOUNT=2, TSTARTS=2, TENDS=2,
             TSLICE=3, TSPLIT=3, TSPLITWS=3, TSPLITLN=3, TSTRIP=2,
             TREPLACE=4, TSTRIDE=5, RSTEP=3, RLEN=1, BLOB=1, BSIZE=1, BGET=2)
DECIMAL = re.compile(r"[+-]?[0-9]+")
NATIVE_SYMBOL = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPTIONAL_FINAL_OPERAND = {"TFIND", "TSPLIT", "TSTRIP"}
_DEBUG_QUALIFIED_NAME = r"[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*"
_DEBUG_FUNCTION_NAME = re.compile(
    rf"(?:{_DEBUG_QUALIFIED_NAME}(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\.\$[A-Za-z_][A-Za-z0-9_]*)?"
    r"|\$[A-Za-z_][A-Za-z0-9_]*)"
)


def _debug_type_name(name):
    if re.fullmatch(_DEBUG_QUALIFIED_NAME, name):
        return True
    if "<" not in name:
        return False
    try:
        cpp_name_parts(name)
        return True
    except ValueError:
        return False


def _debug_function_name(name):
    if _DEBUG_FUNCTION_NAME.fullmatch(name):
        return True
    owner, *members = name.split(".")
    return _debug_type_name(owner) and all(
        re.fullmatch(r"\$?[A-Za-z_][A-Za-z0-9_]*", member)
        or NATIVE_SYMBOL.fullmatch(member.partition("<")[0]) and _debug_type_name(member)
        for member in members
    )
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


def legacy_host_id(token):
    if DECIMAL.fullmatch(token):
        service = number(token)
        if service in HOST_SERVICES:
            return service
    raise IRError("SYS requires a supported immediate service number")


@dataclass(frozen=True, slots=True)
class TextLiteral:
    value: str
    utf8: bytes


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
            count = len(tokens)
            expected = ARITY[name]
            maximum = expected + (name in _OPTIONAL_FINAL_OPERAND)
            if not expected <= count <= maximum:
                field_index = expected + 1
                if maximum > expected:
                    field_index = maximum + 1 if count > maximum else field_index
                    raise IRError(f"{name} expects {expected} or {maximum} operands, got {count}")
                raise IRError(f"{name} expects {expected} operand(s), got {count}")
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
            elif name == "FCALL":
                field_index = 3
                call = ForeignCall.from_operands(*tokens)
                if any(record.width > MEMORY_SIZE for record in call.records):
                    raise IRError("foreign record is larger than Y memory")
                if any(width > MEMORY_SIZE for width in call.fixed_sequence_widths):
                    raise IRError("foreign fixed-length sequence is larger than Y memory")
                if call.arity > MEMORY_SIZE:
                    raise IRError("FCALL argument count is outside the Y frame")
                args = [call]
            elif name in {"HOST", "SYS"}:
                field_index = 1
                if name == "SYS":
                    service = legacy_host_id(tokens[0])
                else:
                    service = HOST_SERVICE_IDS.get(tokens[0])
                    if service is None:
                        raise IRError(f"unknown host service {tokens[0]!r}")
                name = "HOST"
                args = [service]
            elif name in {"TEXT", "BLOB"}:
                field_index = 1
                try:
                    data = b"" if tokens[0] == "-" else bytes.fromhex(tokens[0])
                    args = [TextLiteral(data.decode("utf-8"), data) if name == "TEXT" else data]
                except ValueError as error:
                    kind = "UTF-8 bytes" if name == "TEXT" else "bytes"
                    raise IRError(f"{name} requires hexadecimal {kind} or '-' for an empty value") from error
            else:
                for field_index, token in enumerate(tokens, 1):
                    args.append(operand(token))
            if name in DESTINATIONS and not isinstance(args[0], Address):
                field_index = 1
                raise IRError(f"{name} requires a writable destination")
            if name == "CALL" and not isinstance(args[0], int):
                raise IRError("CALL requires an immediate displacement")
            if name == "ADDR" and not isinstance(args[1], Address):
                raise IRError("ADDR requires an address operand")
            if name in {"TFORMAT", "TFOUT"} and (type(args[2]) is not int or not 0 <= args[2] <= MEMORY_SIZE // 2):
                field_index = 3
                raise IRError(f"{name} requires an immediate argument count within Y memory")
            if name in BYTE_SPAN_OPERATIONS and not isinstance(args[0], Address):
                field_index = 1
                raise IRError(f"{name} requires the address of a byte span")
            if name == "CHECKIDX" and isinstance(args[1], int) and args[1] <= 0:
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
    kind: str = "int"
    length_slot: int | None = None
    readonly: bool = False


@dataclass(frozen=True, slots=True)
class DebugReference:
    slot: int
    kind: str = "int"
    readonly: bool = False


@dataclass(frozen=True, slots=True)
class DebugScalar:
    slot: int
    kind: str
    readonly: bool = False


@dataclass(frozen=True, slots=True)
class DebugObject:
    slot: int
    kind: str
    width: int
    shape: tuple[int, ...]
    fields: dict[str, "int | DebugArray | DebugScalar | DebugObject"]
    indirect: bool = False
    length_slot: int | None = None
    readonly: bool = False


@dataclass(frozen=True, slots=True)
class DebugBlock:
    start: int
    end: int
    depth: int
    variables: dict[str, int | DebugArray | DebugReference | DebugScalar | DebugObject]


def debug_variable_is_real(variable):
    return isinstance(variable, (DebugArray, DebugReference, DebugScalar)) and variable.kind == "real"


def debug_variable_fits_memory(variable, limit=MEMORY_SIZE):
    if isinstance(variable, int):
        return 0 <= variable < limit
    if isinstance(variable, (DebugReference, DebugScalar)):
        return 0 <= variable.slot < limit
    width = variable.width if isinstance(variable, DebugObject) else 1
    empty_object = width == 0 and not variable.indirect
    if not 0 <= variable.slot < limit + empty_object:
        return False
    if variable.length_slot is not None and (not variable.indirect or not 0 <= variable.length_slot < limit):
        return False
    if isinstance(variable, DebugArray) and not variable.shape and variable.length_slot is None:
        return False
    available = MEMORY_SIZE if variable.indirect else limit - variable.slot
    count = 1
    for dimension in variable.shape:
        if not 1 <= dimension <= MEMORY_SIZE // count:
            return False
        count *= dimension
    return 0 <= width <= available // count


def _debug_slot_fields(variable):
    if isinstance(variable, int):
        return [str(variable)]
    suffix = ["const"] if variable.readonly else []
    if isinstance(variable, DebugObject):
        fields = {name: _debug_slot_fields(entry) for name, entry in variable.fields.items()}
        layout = [variable.kind, variable.width, variable.shape, fields]
        length = [] if variable.length_slot is None else [f"length={variable.length_slot}"]
        return [str(variable.slot), "ref" if variable.indirect else "direct", *length, "object", layout, *suffix]
    if variable.kind != "int":
        suffix.insert(0, variable.kind)
    if isinstance(variable, DebugArray):
        mode = "ref" if variable.indirect else "direct"
        length = [] if variable.length_slot is None else [f"length={variable.length_slot}"]
        return [str(variable.slot), mode, *length, *map(str, variable.shape), *suffix]
    if isinstance(variable, DebugReference):
        return [str(variable.slot), "ref", *suffix]
    return [str(variable.slot), *suffix]


def _debug_slot_text(variable):
    return " ".join(part if isinstance(part, str) else json.dumps(part, separators=(",", ":"))
                    for part in _debug_slot_fields(variable))


def _debug_variable_line(scope, name, variable):
    if isinstance(variable, DebugObject):
        tag = "y-object"
    elif isinstance(variable, DebugArray):
        tag = "y-array"
    else:
        tag = "y-variable"
    return f"// {tag} {scope or '-'} {name} {_debug_slot_text(variable)}\n"


def format_native_headers(headers):
    return "".join(f"// y-native-header {language} {json.dumps(path)}\n" for language, path in headers)


def read_native_headers(text):
    headers = {"c": [], "cpp": []}
    if "// y-native-header" not in text:
        return headers
    for index, raw in enumerate(text.splitlines(), 1):
        pieces = raw.split(maxsplit=3)
        if pieces[:2] != ["//", "y-native-header"]:
            continue
        try:
            language, encoded = pieces[2:]
            path = json.loads(encoded)
            if language not in headers or not isinstance(path, str) or not path or any(
                    char in path for char in ("\0", "\r", "\n")):
                raise ValueError("invalid native header")
        except ValueError as error:
            raise IRError("invalid native header metadata", line=index, column=1) from error
        headers[language].append(path)
    return headers


def format_native_cpp_features(features):
    return "".join(f"// y-native-cpp-feature {feature}\n" for feature in sorted(features))


def read_native_cpp_features(text):
    features = set()
    if "// y-native-cpp-feature" not in text:
        return features
    for index, raw in enumerate(text.splitlines(), 1):
        words = raw.split()
        if words[:2] == ["//", "y-native-cpp-feature"]:
            if len(words) != 3 or words[2] not in CPP_FEATURE_MINIMUM:
                raise IRError("invalid C++ feature metadata", line=index, column=1)
            features.add(words[2])
    return features


_NATIVE_CONSTANT = re.compile(
    r"(c|cpp)\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s+(-?[0-9]{1,19}|text:(?:[0-9a-f]{2})*)", re.ASCII,
)


def parse_native_constant(spec):
    match = _NATIVE_CONSTANT.fullmatch(spec)
    if match is None:
        raise ValueError("expected a native language, constant name, and integer or UTF-8 text value")
    language, name, literal = match.groups()
    if language == "c" and "::" in name:
        raise ValueError("a C header constant name cannot have a namespace")
    if literal.startswith("text:"):
        value = bytes.fromhex(literal.removeprefix("text:"))
        try:
            value.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("native text constant is not valid UTF-8") from error
        return language, name, value
    value = int(literal)
    if not fits_i64(value):
        raise ValueError("native header constant is outside the signed 64-bit range")
    return language, name, value


def format_native_constant(language, name, value):
    literal = "text:" + value.hex() if isinstance(value, bytes) else str(value)
    return f"{language} {name} {literal}"


def format_native_constants(constants):
    return "".join(f"// y-native-constant {format_native_constant(*constant)}\n" for constant in constants)


def read_native_constants(text):
    constants = {"c": [], "cpp": []}
    if "// y-native-constant" not in text:
        return constants
    for index, raw in enumerate(text.splitlines(), 1):
        pieces = raw.split(maxsplit=2)
        if pieces[:2] != ["//", "y-native-constant"]:
            continue
        try:
            language, name, value = parse_native_constant(pieces[2] if len(pieces) == 3 else "")
        except ValueError as error:
            raise IRError(str(error), line=index, column=1) from error
        constants[language].append((name, value))
    return constants


def annotate_debug_symbols(text, symbols, variables, locations=None, blocks=None, *, source_files=()):
    sources = "".join(f"// y-source-file {json.dumps(path)}\n" for path in sorted(source_files))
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
    return sources + header + local_header + location_header + block_header + text


def read_debug_source_files(text):
    sources = set()
    for line, raw in enumerate(text.splitlines(), 1):
        marker = "// y-source-file "
        if not raw.startswith(marker):
            continue
        try:
            path = json.loads(raw[len(marker):])
            if not isinstance(path, str) or not path or "\0" in path:
                raise ValueError
        except (ValueError, RecursionError) as error:
            raise IRError("invalid debug source file annotation", line=line, column=1) from error
        sources.add(path)
    return sources


def read_debug_symbols(text, instruction_count):
    symbols = {}
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.strip().split()
        if fields[:2] != ["//", "y-symbol"]:
            continue
        if (len(fields) != 5
                or not _debug_function_name(fields[2])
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


def _read_debug_object(slot, layout, indirect, length_slot, readonly):
    if isinstance(layout, str):
        layout = json.loads(layout)
    if not isinstance(layout, list) or len(layout) != 4:
        raise ValueError
    kind, width, shape, fields = layout
    if (not isinstance(kind, str) or not _debug_type_name(kind)
            or type(width) is not int or not 0 <= width <= MEMORY_SIZE
            or not isinstance(shape, list) or any(type(size) is not int for size in shape)
            or not isinstance(fields, dict)):
        raise ValueError
    entries = {}
    for name, value in fields.items():
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
            raise ValueError
        entry = _read_debug_slot(value, allow_reference=False)
        if not debug_variable_fits_memory(entry, width):
            raise ValueError
        entries[name] = entry
    return DebugObject(slot, kind, width, tuple(shape), entries, indirect, length_slot, readonly)


def _read_debug_slot(fields, *, allow_reference):
    if not isinstance(fields, list) or not fields:
        raise ValueError
    raw_slot, *options = fields
    if not isinstance(raw_slot, str) or re.fullmatch(r"[0-9]{1,19}", raw_slot) is None:
        raise ValueError
    slot = int(raw_slot)
    readonly = bool(options and options[-1] == "const")
    if readonly:
        options.pop()
    kind = options.pop() if options and options[-1] in ("real", "bool", "callable", "text") else "int"
    if not options:
        return DebugScalar(slot, kind, readonly) if kind != "int" or readonly else slot
    mode, *shape = options
    indirect = mode == "ref"
    if not isinstance(mode, str) or mode not in {"direct", "ref"} or (indirect and not allow_reference):
        raise ValueError
    length_slot = None
    if shape and isinstance(shape[0], str) and shape[0].startswith("length="):
        length = shape.pop(0).removeprefix("length=")
        if not indirect or re.fullmatch(r"[0-9]{1,19}", length) is None:
            raise ValueError
        length_slot = int(length)
    if len(shape) == 2 and shape[0] == "object" and kind == "int":
        return _read_debug_object(slot, shape[1], indirect, length_slot, readonly)
    if not shape and length_slot is None:
        if not indirect or kind == "callable" and not readonly:
            raise ValueError
        return DebugReference(slot, kind, readonly)
    if kind == "callable":
        raise ValueError
    if any(not isinstance(size, str) or re.fullmatch(r"[0-9]{1,19}", size) is None for size in shape):
        raise ValueError
    return DebugArray(slot, tuple(map(int, shape)), indirect, kind, length_slot, readonly)


def read_debug_variables(text, symbols):
    variables = {}
    kinds = {"y-variable": (int, DebugReference, DebugScalar), "y-array": DebugArray, "y-object": DebugObject}
    for line, raw in enumerate(text.splitlines(), 1):
        fields = raw.split()
        if len(fields) < 2 or fields[0] != "//" or fields[1] not in kinds:
            continue
        tag = fields[1]
        if len(fields) < 5 or re.fullmatch(_DEBUG_QUALIFIED_NAME, fields[3]) is None:
            raise IRError("invalid debug variable annotation", line=line, column=1)
        scope, name = fields[2:4]
        try:
            variable = _read_debug_slot(fields[4:], allow_reference=True)
            if not isinstance(variable, kinds[tag]):
                raise ValueError
            if scope == "-" and ((isinstance(variable, DebugReference))
                                 or (getattr(variable, "indirect", False)
                                     and getattr(variable, "length_slot", None) is None)):
                raise ValueError
        except (ValueError, RecursionError) as error:
            subject = tag.removeprefix("y-")
            raise IRError(f"invalid debug {subject} annotation", line=line, column=1) from error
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
                    or any(re.fullmatch(r"[0-9]{1,19}", item) is None for item in fields[2:5])):
                raise ValueError
            start, end, depth = map(int, fields[2:5])
            name = fields[5]
            if not 0 <= start < end <= instruction_count or depth < 1:
                raise ValueError
            variable = _read_debug_slot(fields[6:], allow_reference=True)
            entries = groups.setdefault((start, end, depth), {})
            if name in entries or not debug_variable_fits_memory(variable):
                raise ValueError
            entries[name] = variable
        except (ValueError, RecursionError) as error:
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
    if name in {"RET", "CALLI"}:
        return True
    if name == "HOST":
        return args[0] in TERMINAL_INPUT_SERVICES
    if name in JUMPS:
        return static_target(name, args, 0) is None
    return may_write_pc(name, args) and static_target(name, args, 0) is None
