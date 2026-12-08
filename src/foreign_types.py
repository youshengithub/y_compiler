"""Named types used at the foreign-call boundary."""

from __future__ import annotations

from dataclasses import dataclass, field
import re


IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
NATIVE_NAME = r"[A-Za-z_](?:[A-Za-z0-9_:<>,+*\- ]*[A-Za-z0-9_>])?"
_MULTIWORD_TYPES = frozenset((
    "signed char", "unsigned char", "short int", "signed short", "signed short int", "unsigned short",
    "unsigned short int", "signed int", "unsigned int", "long int", "signed long", "signed long int",
    "unsigned long", "unsigned long int", "long long", "long long int", "signed long long",
    "signed long long int", "unsigned long long", "unsigned long long int", "long double",
))
_DECLARATION = re.compile(
    rf"extern\s+record\s+(?:(value)\s+)?({IDENTIFIER})\s*\(([^()]*)\)\s*as\s+"
    rf"(?:(struct)\s+)?({NATIVE_NAME})\s*;"
)
_FIELD = re.compile(rf"({IDENTIFIER})\s+({IDENTIFIER})(?:\s*\[([0-9]{{1,9}})\])?")
_FIELD_NAME = re.compile(IDENTIFIER)
_ARRAY_COUNT = re.compile(r"[0-9]{1,9}")
_TEMPLATE_INTEGER = re.compile(r"[+\-]?(?:0[0-7]*|[1-9][0-9]*|0[xX][0-9a-fA-F]+)")
_CHRONO_DURATIONS = frozenset("std::chrono::" + unit for unit in (
    "nanoseconds", "microseconds", "milliseconds", "seconds", "minutes", "hours",
    "days", "weeks", "months", "years",
))
_CHRONO_CLOCK_POINTS = frozenset(
    f"std::chrono::{clock}::time_point" for clock in ("system_clock", "steady_clock", "high_resolution_clock")
)
C_COMPLEX_ELEMENTS = {"float _Complex": "real32", "double _Complex": "real",
                      "long double _Complex": "long_double"}
_MAX_RECORD_DEPTH = 48
OWNED_BYTE_RESULT_PREFIXES = ("owned_std_vector_", "owned_std_span_")
_OWNED_VECTOR = re.compile(r"owned_std_vector_(?:(ref|mut)_)?u8")
_OWNED_SPAN = re.compile(r"owned_std_span_(?:(ref)_)?(in|inout)_u8(?:_([1-9][0-9]{0,8}))?")
OWNED_TEXT_PAYLOADS = {
    "owned_std_string": "std::string",
    "owned_std_string_view": "std::string_view",
    "owned_std_u8string": "std::u8string",
    "owned_std_u8string_view": "std::u8string_view",
}
BORROWED_TEXT_PAYLOADS = {
    "literal_std_string": "std::string",
    "literal_std_string_view": "std::string_view",
}
TEXT_RECORD_PAYLOADS = OWNED_TEXT_PAYLOADS | BORROWED_TEXT_PAYLOADS
_CALLBACK = re.compile(rf"extern\s+callback\s+({IDENTIFIER})\s*\(([^()]*)\)\s*returns\s+({IDENTIFIER})\s*;")
_POINTER = re.compile(rf"extern\s+pointer\s+({IDENTIFIER})\s+as\s+(?:(const)\s+)?(?:(struct)\s+)?({NATIVE_NAME})\s*;")
_POINTER_TOKEN = re.compile(rf"pointer\[(?:(const)/)?((?:struct:)?{NATIVE_NAME})\]")
_INTEGER = r"[iu](?:8|16|32|64)"
_SCALAR = re.compile(rf"extern\s+scalar\s+({IDENTIFIER})\s*\(\s*({_INTEGER})\s*\)"
                     rf"\s*as\s+(?:(enum)\s+)?({NATIVE_NAME})\s*;")
_SCALAR_TOKEN = re.compile(rf"scalar\[({_INTEGER})/((?:enum:)?{NATIVE_NAME})\]")
_BIT_FIELD = re.compile(r"bit_([a-zA-Z0-9_]+)_([1-9][0-9]?)")
_BIT_TOKEN = re.compile(r"bits\[([a-zA-Z0-9_]+)/([1-9][0-9]?)\]")
_SIGNED_BIT_TYPES = frozenset(("i8", "i16", "i32", "i64", "short", "c_int", "long", "llong"))
_UNSIGNED_BIT_TYPES = frozenset(("u8", "u16", "u32", "u64", "ushort", "c_uint", "ulong", "ullong", "bool"))
_OPTIONAL = re.compile(rf"extern\s+optional\s+({IDENTIFIER})\s*\(\s*({IDENTIFIER})\s*\)\s*;")
_INDEXED_RECORD = re.compile(rf"extern\s+(tuple|variant|expected)\s+({IDENTIFIER})\s*\(([^()]*)\)\s*;")


def split_native_parts(text, separator):
    pairs = {"[": "]", "<": ">", "(": ")"}
    stack = []
    start = 0
    parts = []
    for index, char in enumerate(text):
        if char in "<>" and stack and stack[-1] == ")":
            continue
        if char in pairs:
            stack.append(pairs[char])
            if len(stack) > _MAX_RECORD_DEPTH * 2:
                raise ValueError("foreign signature nested too deeply")
        elif char in "]>)":
            if not stack or stack.pop() != char:
                raise ValueError("invalid foreign signature nesting")
        elif index >= start and not stack and text.startswith(separator, index):
            parts.append(text[start:index])
            start = index + len(separator)
    if stack:
        raise ValueError("unclosed foreign signature")
    return (*parts, text[start:])


def cpp_name_parts(text):
    parts = split_native_parts(text, "::")
    for part in parts:
        name, brackets, arguments = part.partition("<")
        if not _FIELD_NAME.fullmatch(name):
            raise ValueError(f"invalid C++ name {text!r}")
        if brackets:
            if not arguments.endswith(">"):
                raise ValueError(f"invalid C++ template name {text!r}")
            arguments = arguments[:-1]
            if arguments:
                for argument in split_native_parts(arguments, ","):
                    argument = argument.strip()
                    while argument.endswith("*"):
                        argument = argument[:-1].strip().removeprefix("const ").removesuffix(" const")
                    argument = argument.removeprefix("const ").removesuffix(" const")
                    if argument not in _MULTIWORD_TYPES and not _TEMPLATE_INTEGER.fullmatch(argument):
                        cpp_name_parts(argument)
    return parts


def compact_native_names(text):
    return re.sub(r"\s*(::|[<>,])\s*", r"\1", re.sub(r"\s+", " ", text))


def _validate_native_name(name, tag):
    if name not in _MULTIWORD_TYPES:
        cpp_name_parts(name.removeprefix(tag))


def _signature_kind(kind):
    return kind if isinstance(kind, str) else kind.signature()


@dataclass(frozen=True)
class ForeignBitField:
    scalar: str
    bits: int

    def __post_init__(self):
        if self.scalar not in _SIGNED_BIT_TYPES | _UNSIGNED_BIT_TYPES | {"char"} or not 1 <= self.bits <= 64:
            raise ValueError("foreign bit fields require a supported integer type and a width from 1 to 64")
        if self.scalar == "bool" and self.bits != 1:
            raise ValueError("boolean bit fields require a value width of one")
        if self.scalar == "char" and self.bits > 8:
            raise ValueError("char bit fields require a value width of at most eight")

    @property
    def signed(self):
        return self.scalar in _SIGNED_BIT_TYPES

    def signature(self):
        return f"bits[{self.scalar}/{self.bits}]"


@dataclass(frozen=True)
class ForeignArray:
    item: str | ForeignRecord | ForeignPointer | ForeignScalar
    count: int
    standard: bool = False

    def __post_init__(self):
        if self.count < 1:
            raise ValueError("foreign array field size must be positive")

    @property
    def width(self):
        return self.count * getattr(self.item, "width", 1)

    @property
    def depth(self):
        return 1 + getattr(self.item, "depth", 0)

    def signature(self):
        prefix = "std_array" if self.standard else "array"
        return f"{prefix}[{_signature_kind(self.item)}/{self.count}]"


@dataclass(frozen=True)
class ForeignRecord:
    name: str
    fields: tuple[tuple[str | ForeignRecord | ForeignPointer | ForeignScalar | ForeignArray | ForeignBitField, str], ...]
    width: int = field(init=False, compare=False)
    depth: int = field(init=False, compare=False)

    def __post_init__(self):
        if self.c_complex:
            element = C_COMPLEX_ELEMENTS[self.name]
            if tuple(kind for kind, _ in self.fields) != (element, element):
                raise ValueError(f"{self.name} requires two {element} fields")
        else:
            _validate_native_name(self.name, "struct:")
        if not self.fields:
            raise ValueError("foreign records need named fields")
        if self.optional and (len(self.fields) != 2 or self.fields[0] != ("bool", "present")
                              or self.fields[1][1] != "value" or isinstance(self.fields[1][0], ForeignArray)):
            raise ValueError("std::optional records require bool present and one value field")
        if self.tuple_like and any(isinstance(kind, ForeignArray) for kind, _ in self.fields):
            raise ValueError("std::tuple and std::pair require value fields")
        if self.name.startswith("std::pair<") and len(self.fields) != 2:
            raise ValueError("std::pair requires two fields")
        if self.variant and (len(self.fields) < 2 or self.fields[0] != ("i64", "index")
                             or any(isinstance(kind, ForeignArray) for kind, _ in self.fields[1:])):
            raise ValueError("std::variant records require i64 index and one or more value fields")
        if self.expected and (len(self.fields) != 3 or self.fields[0] != ("bool", "present")
                              or any(isinstance(kind, ForeignArray) for kind, _ in self.fields[1:])):
            raise ValueError("std::expected records require bool present, a value field and an error field")
        if self.expected_void and self.fields[1][0] != "monostate":
            raise ValueError("std::expected<void, E> requires an empty success field")
        if self.complex and (len(self.fields) != 2 or self.fields[0][0] != self.fields[1][0]
                             or self.fields[0][0] not in {"real", "real32", "f64", "f32", "long_double"}):
            raise ValueError("std::complex requires two fields of the same floating-point type")
        if self.duration and (len(self.fields) != 1 or not isinstance(self.fields[0][0], (str, ForeignScalar))
                              or self.fields[0][0] in {"bool", "ptr", "monostate"}):
            raise ValueError("std::chrono::duration requires one numeric field")
        if self.time_point and (len(self.fields) != 1 or not isinstance(self.fields[0][0], ForeignRecord)
                                or not self.fields[0][0].duration):
            raise ValueError("std::chrono::time_point requires one duration field")
        if self.bitset:
            field_type = self.fields[0][0]
            if (len(self.fields) != 1 or not isinstance(field_type, ForeignArray)
                    or field_type.item != "bool" or field_type.standard):
                raise ValueError("std::bitset requires one fixed bool array field")
        names = set()
        for index, (kind, name) in enumerate(self.fields):
            if name in names:
                raise ValueError(f"duplicate foreign record field {name!r}")
            names.add(name)
            item = kind.item if isinstance(kind, ForeignArray) else kind
            if (text_record_payload(item) and
                    (isinstance(kind, ForeignArray) or index != 1 or not (self.optional or self.expected))):
                raise ValueError("UTF-8 text is only supported in the success payload of std::optional or std::expected")
            if isinstance(item, ForeignOwnedBytes) and (
                    isinstance(kind, ForeignArray) or not self.expected or index != 1 or item.sequence.reference):
                raise ValueError("owned byte records require a by-value success payload of std::expected")
            if isinstance(item, ForeignRecord) and item.owned_byte_payload is not None:
                raise ValueError("std::expected returning owned bytes requires a single outer record")
        depth = 1 + max(getattr(kind, "depth", 0) for kind, _ in self.fields)
        if depth > _MAX_RECORD_DEPTH:
            raise ValueError("foreign record nested too deeply")
        object.__setattr__(self, "width", sum(getattr(kind, "width", 1) for kind, _ in self.fields))
        object.__setattr__(self, "depth", depth)

    @property
    def native_type(self):
        return self.name.replace("struct:", "struct ", 1)

    @property
    def optional(self):
        return self.name.startswith("std::optional<")

    @property
    def tuple_like(self):
        return self.name.startswith(("std::tuple<", "std::pair<"))

    @property
    def variant(self):
        return self.name.startswith("std::variant<")

    @property
    def expected(self):
        return self.name.startswith("std::expected<")

    @property
    def expected_void(self):
        return self.name.startswith("std::expected<void,")

    @property
    def owned_byte_payload(self):
        payload = self.fields[1][0] if self.expected else None
        return payload if isinstance(payload, ForeignOwnedBytes) else None

    @property
    def complex(self):
        return self.name.startswith("std::complex<")

    @property
    def c_complex(self):
        return self.name in C_COMPLEX_ELEMENTS

    @property
    def duration(self):
        return self.name in _CHRONO_DURATIONS or self.name.startswith("std::chrono::duration<")

    @property
    def time_point(self):
        return self.name in _CHRONO_CLOCK_POINTS or self.name.startswith("std::chrono::time_point<")

    @property
    def bitset(self):
        return self.name.startswith("std::bitset<")

    def signature(self):
        fields = "".join(f"/{_signature_kind(kind)}:{field}" for kind, field in self.fields)
        return f"record[{self.name}{fields}]"

    @classmethod
    def from_token(cls, token, scalars):
        if not token.startswith("record[") or not token.endswith("]"):
            raise ValueError("malformed foreign record signature")
        name, *layout = split_native_parts(token[7:-1], "/")
        scalars = set(scalars) | CALLBACK_REALS.keys() | TEXT_RECORD_PAYLOADS.keys()
        fields = []
        for part in layout:
            kind, separator, member = part.rpartition(":")
            if not separator or not _FIELD_NAME.fullmatch(member):
                raise ValueError("malformed foreign record field")
            fields.append((_parse_field_kind(kind, scalars), member))
        return cls(name, tuple(fields))

    def validate_linkage(self, language):
        if self.optional and language != "cpp":
            raise ValueError("std::optional bindings require C++ linkage")
        if self.tuple_like and language != "cpp":
            raise ValueError("std::tuple and std::pair bindings require C++ linkage")
        if self.variant and language != "cpp":
            raise ValueError("std::variant bindings require C++ linkage")
        if self.expected and language != "cpp":
            raise ValueError("std::expected bindings require C++ linkage")
        if self.complex and language != "cpp":
            raise ValueError("std::complex bindings require C++ linkage")
        if self.duration and language != "cpp":
            raise ValueError("std::chrono::duration bindings require C++ linkage")
        if self.time_point and language != "cpp":
            raise ValueError("std::chrono::time_point bindings require C++ linkage")
        if self.bitset and language != "cpp":
            raise ValueError("std::bitset bindings require C++ linkage")
        if self.c_complex and language != "c":
            raise ValueError("C complex bindings require C linkage")
        if language == "c" and not self.c_complex and not _FIELD_NAME.fullmatch(self.name.removeprefix("struct:")):
            raise ValueError("C record types must use an unqualified typedef or struct tag")
        if language == "cpp" and self.name.startswith("struct:"):
            raise ValueError("C++ record bindings use a type name without a struct tag")
        for kind, _ in self.fields:
            if isinstance(kind, ForeignArray):
                if kind.standard and language != "cpp":
                    raise ValueError("std::array record fields require C++ linkage")
                kind = kind.item
            if isinstance(kind, (ForeignRecord, ForeignPointer, ForeignScalar)):
                kind.validate_linkage(language)

    def nested_records(self):
        yield self
        for kind, _ in self.fields:
            if isinstance(kind, ForeignArray):
                kind = kind.item
            if isinstance(kind, ForeignRecord):
                yield from kind.nested_records()


def text_record_payload(kind):
    while isinstance(kind, ForeignRecord) and (kind.optional or kind.expected):
        kind = kind.fields[1][0]
    return kind if isinstance(kind, str) and kind in TEXT_RECORD_PAYLOADS else None


@dataclass(frozen=True)
class ForeignPointer:
    name: str
    readonly: bool

    def __post_init__(self):
        _validate_native_name(self.name, "struct:")

    @property
    def native_type(self):
        name = self.name.replace("struct:", "struct ", 1)
        return f"{name}{' const' if self.readonly else ''} *"

    def signature(self):
        prefix = "const/" if self.readonly else ""
        return f"pointer[{prefix}{self.name}]"

    def validate_linkage(self, language):
        if (language == "c" and self.name not in _MULTIWORD_TYPES
                and not _FIELD_NAME.fullmatch(self.name.removeprefix("struct:"))):
            raise ValueError("C pointer types must use an unqualified typedef or struct tag")
        if language == "cpp" and self.name.startswith("struct:"):
            raise ValueError("C++ pointer bindings use a type name without a struct tag")

    @classmethod
    def from_token(cls, token):
        match = _POINTER_TOKEN.fullmatch(token)
        if match is None:
            raise ValueError("malformed foreign pointer signature")
        readonly, name = match.groups()
        return cls(name, bool(readonly))


OBJECT_REFERENCE_MODES = frozenset(("object_ref", "object_constref", "object_rref"))


@dataclass(frozen=True)
class ForeignObjectReference:
    mode: str
    target: ForeignPointer

    def __post_init__(self):
        if self.mode not in OBJECT_REFERENCE_MODES:
            raise ValueError("unknown C++ object reference kind")
        if self.target.name == "void":
            raise ValueError("C++ object references require a non-void pointee")
        if self.target.readonly and self.mode != "object_constref":
            raise ValueError("a const C++ pointer cannot supply a writable object reference")

    @property
    def rvalue(self):
        return self.mode == "object_rref"

    @property
    def pointer_type(self):
        const = " const" if self.mode == "object_constref" else ""
        return f"{self.target.name}{const} *"

    @property
    def native_type(self):
        return self.pointer_type.removesuffix("*") + ("&&" if self.rvalue else "&")

    def signature(self):
        return f"{self.mode}[{self.target.signature()}]"

    @classmethod
    def from_token(cls, token):
        mode, _, target = token.partition("[")
        if not target.endswith("]"):
            raise ValueError("malformed C++ object reference signature")
        return cls(mode, ForeignPointer.from_token(target[:-1]))


@dataclass(frozen=True)
class ForeignUniquePointer:
    target: ForeignPointer
    taking: bool = False
    preserve_owner: bool = False

    def __post_init__(self):
        if self.preserve_owner and (self.target.readonly or not self.target.name.startswith("std::unique_ptr<")):
            raise ValueError("a preserved unique pointer requires its exact writable std::unique_ptr type")

    @property
    def native_type(self):
        if self.preserve_owner:
            return self.target.name
        qualifier = " const" if self.target.readonly else ""
        return f"std::unique_ptr<{self.target.name}{qualifier}>"

    def signature(self):
        prefix = "take_unique_ptr" if self.taking else "unique_ptr"
        if self.preserve_owner:
            prefix += "_owner"
        return f"{prefix}[{self.target.signature()}]"

    @classmethod
    def from_token(cls, token):
        prefix, separator, pointer = token.partition("[")
        modes = {"unique_ptr", "take_unique_ptr", "unique_ptr_owner", "take_unique_ptr_owner"}
        if prefix not in modes or not separator or not pointer.endswith("]"):
            raise ValueError("malformed foreign std::unique_ptr signature")
        return cls(ForeignPointer.from_token(pointer[:-1]), taking=prefix.startswith("take_"),
                   preserve_owner=prefix.endswith("_owner"))


SHARED_POINTER_MODES = ("shared_ptr_ref", "shared_ptr_mut", "shared_ptr")


@dataclass(frozen=True)
class ForeignSharedPointer:
    mode: str
    target: ForeignPointer

    @property
    def writable(self):
        return self.mode == "shared_ptr_mut"

    @property
    def value_type(self):
        qualifier = " const" if self.target.readonly else ""
        return f"std::shared_ptr<{self.target.name}{qualifier}>"

    @property
    def native_type(self):
        suffix = {"shared_ptr": "", "shared_ptr_ref": " const &", "shared_ptr_mut": " &"}
        return self.value_type + suffix[self.mode]

    def signature(self):
        return f"{self.mode}[{self.target.signature()}]"

    @classmethod
    def from_token(cls, token):
        mode, _, target = token.partition("[")
        if mode not in SHARED_POINTER_MODES or not target.endswith("]"):
            raise ValueError("malformed C++ shared pointer signature")
        return cls(mode, ForeignPointer.from_token(target[:-1]))


@dataclass(frozen=True)
class ForeignScalar:
    scalar: str
    name: str

    def __post_init__(self):
        _validate_native_name(self.name, "enum:")

    @property
    def native_type(self):
        return self.name.replace("enum:", "enum ", 1)

    def signature(self):
        return f"scalar[{self.scalar}/{self.name}]"

    def validate_linkage(self, language):
        if language == "c" and not _FIELD_NAME.fullmatch(self.name.removeprefix("enum:")):
            raise ValueError("C scalar bindings use an unqualified typedef or enum tag")
        if language == "cpp" and self.name.startswith("enum:"):
            raise ValueError("C++ scalar bindings use a type name without an enum tag")

    @classmethod
    def from_token(cls, token):
        match = _SCALAR_TOKEN.fullmatch(token)
        if match is None:
            raise ValueError("malformed foreign scalar signature")
        return cls(*match.groups())


CALLBACK_REALS = {"real": "f64", "real32": "f32", "long_double": "long_double"}


@dataclass(frozen=True)
class ForeignCallback:
    result: str | ForeignPointer | ForeignScalar
    parameters: tuple[str | ForeignPointer | ForeignScalar, ...]
    mode: str = "callback"

    def signature(self):
        return self.mode + "[" + "/".join(map(_signature_kind, (self.result, *self.parameters))) + "]"

    @property
    def is_functor(self):
        return self.mode != "callback"

    @property
    def uses_real(self):
        return any(kind in CALLBACK_REALS for kind in (self.result, *self.parameters))

    @classmethod
    def from_token(cls, token, scalars):
        mode, separator, fields = token.partition("[")
        if mode not in {"callback", "std_function", "std_function_ref"} or not separator or not fields.endswith("]"):
            raise ValueError("malformed foreign callback signature")
        returned, *arguments = split_native_parts(fields[:-1], "/")
        callback_scalars = set(scalars) | CALLBACK_REALS.keys()
        result = "void" if returned == "void" else _parse_scalar_kind(returned, callback_scalars)
        if result is None:
            raise ValueError(f"unsupported foreign callback return type {returned!r}")
        parameters = tuple(_parse_scalar_kind(kind, callback_scalars) for kind in arguments)
        if None in parameters:
            raise ValueError("foreign callback parameters must have scalar or pointer types")
        return cls(result, parameters, mode)


@dataclass(frozen=True)
class ForeignReference:
    mode: str
    target: str | ForeignPointer | ForeignRecord | ForeignScalar

    @property
    def is_cpp(self):
        return self.mode in {"ref", "constref"}

    @property
    def readonly(self):
        return self.mode in {"in", "constref"}

    @property
    def reads_initial(self):
        return self.mode != "out"

    @property
    def width(self):
        return getattr(self.target, "width", 1)

    def signature(self):
        return f"{self.mode}_{_signature_kind(self.target)}"


@dataclass(frozen=True)
class ForeignBuffer:
    mode: str
    element: str | ForeignPointer | ForeignScalar | ForeignRecord
    cpp_span: bool = False
    length: int | None = None
    reference: bool = False
    count_type: str = "size_t"
    packed: bool = False

    @property
    def readonly(self):
        return self.mode == "in"

    @property
    def reads_initial(self):
        return self.mode != "out"

    def signature(self):
        prefix = "std_span_ref" if self.reference else "std_span" if self.cpp_span else "span"
        if self.packed:
            prefix = "packed_" + prefix
        extent = "" if self.length is None else f"_{self.length}"
        count = "" if self.count_type == "size_t" else f"_count_{self.count_type}"
        return f"{prefix}_{self.mode}_{_signature_kind(self.element)}{extent}{count}"


@dataclass(frozen=True)
class ForeignContainer:
    element: str | ForeignPointer | ForeignScalar | ForeignRecord
    mode: str = "value"
    length: int | None = None
    family: str = "vector"

    @property
    def reference(self):
        return self.mode != "value"

    @property
    def writable(self):
        return self.mode == "mut"

    @property
    def template(self):
        return "array" if self.length is not None else self.family

    def shares_storage_with(self, other):
        return self.template == other.template and self.length == other.length and self.element == other.element

    def signature(self):
        mode = f"{self.mode}_" if self.reference else ""
        extent = "" if self.length is None else f"_{self.length}"
        return f"std_{self.template}_{mode}{_signature_kind(self.element)}{extent}"


@dataclass(frozen=True)
class ForeignOwnedBytes:
    sequence: ForeignBuffer | ForeignContainer

    def __post_init__(self):
        sequence = self.sequence
        vector = isinstance(sequence, ForeignContainer) and sequence.template == "vector"
        span = isinstance(sequence, ForeignBuffer) and sequence.cpp_span and not sequence.packed
        if not ((vector or span) and sequence.element == "u8"):
            raise ValueError("owned byte results require std::vector<uint8_t> or std::span of uint8_t")

    def signature(self):
        return "owned_" + self.sequence.signature()

    @property
    def native_type(self):
        sequence = self.sequence
        if isinstance(sequence, ForeignBuffer):
            element = "const uint8_t" if sequence.readonly else "uint8_t"
            extent = "" if sequence.length is None else f", {sequence.length}"
            reference = " const &" if sequence.reference else ""
            return f"std::span<{element}{extent}>{reference}"
        reference = " &" if sequence.writable else " const &" if sequence.reference else ""
        return "std::vector<uint8_t>" + reference

    @classmethod
    def parse(cls, token):
        if match := _OWNED_VECTOR.fullmatch(token):
            return cls(ForeignContainer("u8", mode=match[1] or "value"))
        if match := _OWNED_SPAN.fullmatch(token):
            return cls(ForeignBuffer(match[2], "u8", cpp_span=True,
                                     length=int(match[3]) if match[3] else None, reference=bool(match[1])))
        return None


def _parse_scalar_kind(token, scalars):
    if token in scalars:
        return token
    if token.startswith("pointer["):
        return ForeignPointer.from_token(token)
    if token.startswith("scalar["):
        return ForeignScalar.from_token(token)
    return None


def _parse_field_kind(token, scalars, *, allow_array=True):
    if kind := _parse_scalar_kind(token, scalars):
        return kind
    if owned := ForeignOwnedBytes.parse(token):
        return owned
    if allow_array and (bits := _BIT_TOKEN.fullmatch(token)):
        return ForeignBitField(bits[1], int(bits[2]))
    if token.startswith("record["):
        return ForeignRecord.from_token(token, scalars)
    if allow_array and token.startswith(("array[", "std_array[")) and token.endswith("]"):
        form, _, shape = token.partition("[")
        item, separator, count = shape[:-1].rpartition("/")
        if separator and _ARRAY_COUNT.fullmatch(count):
            return ForeignArray(_parse_field_kind(item, scalars, allow_array=False), int(count), form == "std_array")
    raise ValueError(f"unsupported foreign record field type {token!r}")


def _record_fields(declarations, scalars, aliases):
    scalars = set(scalars) | CALLBACK_REALS.keys()
    fields = []
    for declaration in declarations.split(","):
        field = _FIELD.fullmatch(declaration.strip())
        if field is None:
            raise ValueError("foreign records need named fields with optional fixed array sizes")
        kind, name, count = field.groups()
        if (bits := _BIT_FIELD.fullmatch(kind)) and kind not in aliases:
            if count is not None:
                raise ValueError("foreign bit fields cannot be arrays")
            fields.append((ForeignBitField(bits[1], int(bits[2])), name))
            continue
        if kind.startswith("std_array_") and kind not in aliases:
            element, _, extent = kind.removeprefix("std_array_").rpartition("_")
            item = element if element in scalars else aliases.get(element)
            if count is not None or not _ARRAY_COUNT.fullmatch(extent) or not isinstance(
                    item, (str, ForeignRecord, ForeignPointer, ForeignScalar)):
                raise ValueError("std::array record fields need a scalar or record element and a fixed positive length")
            fields.append((ForeignArray(item, int(extent), standard=True), name))
            continue
        if owned := ForeignOwnedBytes.parse(kind):
            kind = owned
        elif kind not in scalars:
            resolved = aliases.get(kind)
            if not isinstance(resolved, (ForeignRecord, ForeignPointer, ForeignScalar)):
                raise ValueError(f"unsupported foreign record field type {kind!r}")
            kind = resolved
        fields.append((ForeignArray(kind, int(count)) if count is not None else kind, name))
    return tuple(fields)


def parse_record_declaration(text, scalars, aliases):
    match = _DECLARATION.fullmatch(compact_native_names(text))
    if match is None:
        raise ValueError("expected extern record alias(type field, ...) as NativeType")
    value, alias, declarations, tag, native = match.groups()
    return alias, ForeignRecord(f"struct:{native}" if tag else native,
                                _record_fields(declarations, scalars, aliases)), bool(value)


def _cpp_value_type(kind, scalars):
    if isinstance(kind, (ForeignRecord, ForeignPointer, ForeignScalar, ForeignOwnedBytes)):
        return kind.native_type
    if isinstance(kind, str):
        return TEXT_RECORD_PAYLOADS.get(kind) or scalars.get(CALLBACK_REALS.get(kind, kind))
    return None


def parse_optional_declaration(text, scalars, aliases, value_records):
    match = _OPTIONAL.fullmatch(text)
    if match is None:
        raise ValueError("expected extern optional alias(element_type)")
    alias, declared = match.groups()
    kind = aliases.get(declared, declared)
    if isinstance(kind, ForeignRecord) and declared not in value_records:
        raise ValueError("optional records require an extern record value declaration")
    native = _cpp_value_type(kind, scalars)
    if not native:
        raise ValueError(f"unsupported std::optional element type {declared!r}")
    optional = ForeignRecord(f"std::optional<{native}>", (("bool", "present"), (kind, "value")))
    optional.validate_linkage("cpp")
    return alias, optional


def parse_indexed_record_declaration(text, scalars, aliases):
    match = _INDEXED_RECORD.fullmatch(text)
    if match is None:
        raise ValueError("expected extern tuple, variant or expected with named value fields")
    form, alias, declarations = match.groups()
    fields = _record_fields(
        declarations, scalars.keys() | {"void"} | TEXT_RECORD_PAYLOADS.keys() if form == "expected" else scalars,
        aliases,
    )
    types = []
    for index, (kind, name) in enumerate(fields):
        native = "void" if form == "expected" and index == 0 and kind == "void" else _cpp_value_type(kind, scalars)
        if not native:
            raise ValueError(f"unsupported std::{form} element type for field {name!r}")
        types.append(native)
    if form == "variant":
        fields = (("i64", "index"), *fields)
    if form == "expected":
        fields = (("bool", "present"), *fields)
        if types[0] == "void":
            fields = (fields[0], ("monostate", fields[1][1]), *fields[2:])
    layout = ForeignRecord(f"std::{form}<{','.join(types)}>", fields)
    layout.validate_linkage("cpp")
    return alias, layout


def parse_callback_declaration(text, scalars, aliases):
    match = _CALLBACK.fullmatch(text)
    if match is None:
        raise ValueError("expected extern callback alias(type, ...) returns type")
    alias, arguments, result = match.groups()
    kinds = [kind.strip() for kind in arguments.split(",")] if arguments.strip() else []
    types = (_signature_kind(aliases.get(kind, kind)) for kind in (result, *kinds))
    callback = ForeignCallback.from_token("callback[" + "/".join(types) + "]", scalars)
    return alias, callback


def parse_pointer_declaration(text):
    match = _POINTER.fullmatch(compact_native_names(text))
    if match is None:
        raise ValueError("expected extern pointer alias as [const] NativeType")
    alias, readonly, tag, native = match.groups()
    return alias, ForeignPointer(f"struct:{native}" if tag else native, bool(readonly))


def parse_scalar_declaration(text):
    match = _SCALAR.fullmatch(compact_native_names(text))
    if match is None:
        raise ValueError("expected extern scalar alias(integer_type) as NativeType")
    alias, scalar, tag, native = match.groups()
    return alias, ForeignScalar(scalar, f"enum:{native}" if tag else native)
