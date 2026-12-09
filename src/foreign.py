"""Signatures shared by Y source declarations and foreign-call IR."""

from dataclasses import dataclass, replace
import json
import re

from .foreign_types import (
    BORROWED_TEXT_PAYLOADS, CALLBACK_REALS, ForeignArray, ForeignBitField, ForeignBuffer, ForeignCallback,
    ForeignPointer, ForeignRecord, ForeignReference,
    ForeignScalar, ForeignContainer, ForeignObjectReference, ForeignOwnedBytes, ForeignSharedPointer, ForeignUniquePointer,
    OBJECT_REFERENCE_MODES, OWNED_BYTE_RESULT_PREFIXES, OWNED_TEXT_PAYLOADS, SHARED_POINTER_MODES, TEXT_RECORD_PAYLOADS,
    IDENTIFIER, NATIVE_NAME, compact_native_names, cpp_name_parts, split_native_parts, text_record_payload,
)


SCALARS = {f"{sign}{bits}": f"{prefix}int{bits}_t"
           for sign, prefix in (("i", ""), ("u", "u")) for bits in (8, 16, 32, 64)}
BUFFER_COUNT_TYPES = frozenset((*SCALARS, "short", "ushort", "c_int", "c_uint", "long", "ulong",
                                "llong", "ullong", "size_t", "ptrdiff_t", "intptr_t", "uintptr_t"))
SCALARS.update(ptr="void *", bool="bool", char="char", monostate="std::monostate")
SCALARS.update(short="short", ushort="unsigned short", c_int="int", c_uint="unsigned int",
               long="long", ulong="unsigned long", llong="long long", ullong="unsigned long long",
               size_t="size_t", ptrdiff_t="ptrdiff_t",
               intptr_t="intptr_t", uintptr_t="uintptr_t", wchar_t="wchar_t", wint_t="wint_t")
_CODE_UNITS = frozenset(("char8_t", "char16_t", "char32_t"))
CPP_FEATURE_MINIMUM = {"std::span": 20, "std::u8string": 20, "char8_t": 20, "std::expected": 23}
SCALARS.update((kind, kind) for kind in _CODE_UNITS)
_PLATFORM_BOUNDS = {
    "short": ("SHRT_MIN", "SHRT_MAX"), "c_int": ("INT_MIN", "INT_MAX"), "long": ("LONG_MIN", "LONG_MAX"),
    "llong": ("LLONG_MIN", "LLONG_MAX"),
    "ptrdiff_t": ("PTRDIFF_MIN", "PTRDIFF_MAX"), "intptr_t": ("INTPTR_MIN", "INTPTR_MAX"),
    "wchar_t": ("WCHAR_MIN", "WCHAR_MAX"), "wint_t": ("WINT_MIN", "WINT_MAX"),
    "char8_t": ("0", "UINT8_MAX"), "char16_t": ("0", "UINT_LEAST16_MAX"),
    "char32_t": ("0", "UINT_LEAST32_MAX"),
}
_UNSIGNED_PLATFORM_MAX = {
    "ushort": "USHRT_MAX", "c_uint": "UINT_MAX", "ulong": "ULONG_MAX", "ullong": "ULLONG_MAX", "size_t": "SIZE_MAX",
    "uintptr_t": "UINTPTR_MAX",
}
FLOATS = {"f32": "float", "f64": "double"}
SCALARS.update(FLOATS)
SCALARS["long_double"] = "long double"
_CPP_OWNING_TEXT = {"std_string": "std::string", "std_wstring": "std::wstring",
                    "std_u8string": "std::u8string", "std_u16string": "std::u16string",
                    "std_u32string": "std::u32string"}
_CPP_STRINGS = _CPP_OWNING_TEXT | {kind + "_ref": f"const {native} &"
                                 for kind, native in _CPP_OWNING_TEXT.items()}
MUTABLE_TEXT = {kind + "_mut": f"{native} &" for kind, native in _CPP_OWNING_TEXT.items()}
_CPP_STRINGS |= MUTABLE_TEXT
_CPP_VIEWS = {kind + "_view": native + "_view" for kind, native in _CPP_OWNING_TEXT.items()}
_CPP_VIEW_REFS = {kind + "_ref": f"const {native} &" for kind, native in _CPP_VIEWS.items()}
_FIXED_TEXT_UNITS = {"std_u8string": ("text", "char8_t", 1), "std_u16string": ("utf16", "char16_t", 2),
                     "std_u32string": ("utf32", "char32_t", 4)}
_CPP_TEXT_TYPES = _CPP_STRINGS | _CPP_VIEWS | _CPP_VIEW_REFS
_C_TEXT_RESULTS = {"cstr": "const char *", "cstr_mut": "char *",
                   "wcstr": "const wchar_t *", "wcstr_mut": "wchar_t *"}
_WIDE_TEXT = frozenset(("wcstr", "wcstr_mut", "wide_span", "std_wstring", "std_wstring_ref",
                       "std_wstring_view", "std_wstring_view_ref"))
TEXT_RESULTS = _C_TEXT_RESULTS | _CPP_TEXT_TYPES
OWNED_TEXT_RESULTS = {
    **{f"owned_{kind}": kind for kind in ("cstr", "cstr_mut")},
    **{kind: kind.removeprefix("owned_") for kind in OWNED_TEXT_PAYLOADS},
}
TEXT_PARAMETERS = {"cstr": ("const char *",), "utf8": ("const char *", "size_t"),
                   "wcstr": ("const wchar_t *",), "wide_span": ("const wchar_t *", "size_t"),
                   **{kind: (native,) for kind, native in _CPP_TEXT_TYPES.items()}}
LITERAL_TEXT_PARAMETERS = {
    f"literal_{kind}": kind for kind in ("cstr", "utf8", "std_string", "std_string_ref", "std_string_view",
                                        "std_string_view_ref")
}
RESULTS = SCALARS | TEXT_RESULTS | {owned: TEXT_RESULTS[kind] for owned, kind in OWNED_TEXT_RESULTS.items()}
RESULTS["void"] = "void"
SPANS = {"cells_in": "const int64_t *", "cells_out": "int64_t *"}
PACKED_BYTE_TYPE = "std.bytes::Span"
AUTOMATIC_TEXT = {f"auto_{kind}": kind for kind in TEXT_PARAMETERS}
AUTOMATIC_TEXT.update((f"auto_{kind}", literal) for literal, kind in LITERAL_TEXT_PARAMETERS.items())
TEXT_PARAMETERS.update((literal, TEXT_PARAMETERS[kind]) for literal, kind in LITERAL_TEXT_PARAMETERS.items())
MEMORY_PARAMETERS = SPANS.keys() | TEXT_PARAMETERS.keys()
AUTOMATIC_TEXT_RESULTS = {f"auto_{kind}": kind for kind in TEXT_RESULTS}
METHODS = frozenset(("method", "const_method"))
_CONVERSIONS = frozenset(("convert", "const_convert"))
_FIELD_OPERATIONS = frozenset(("get_field", "set_field"))
MEMBER_OPERATIONS = METHODS | _CONVERSIONS | _FIELD_OPERATIONS
_OBJECT_OPERATIONS = MEMBER_OPERATIONS | {"new", "delete"}
_GETTERS = frozenset(("get", "get_field"))
_VARIABLE_OPERATIONS = _GETTERS | {"set", "set_field"}
_RESOURCE_ADOPTIONS = {"owned_by": "void", "owned_by_status": "int"}
_RESOURCE_FUNCTIONS = frozenset(("y_resource_pin", "y_resource_unpin", "y_resource_close"))
_MEMBER_REFERENCES = {"lvalue": "&", "rvalue": "&&"}
_CPP_OPERATOR_TOKENS = (
    "[]", "()", "->", "->*", ",", "+", "-", "*", "/", "%", "^", "&", "|", "~", "!", "=",
    "<", ">", "+=", "-=", "*=", "/=", "%=", "^=", "&=", "|=", "<<", ">>", "<<=", ">>=",
    "==", "!=", "<=", ">=", "<=>", "&&", "||", "++", "--",
)
_CPP_OPERATORS = frozenset("operator" + token for token in _CPP_OPERATOR_TOKENS)
# The source normalizer encodes logical tokens before removing whitespace.
_SOURCE_OPERATOR_TOKENS = {"&&": "~and~", "||": "~or~"}
_OPERATOR_PATTERN = "|".join(re.escape(_SOURCE_OPERATOR_TOKENS.get(token, token))
                             for token in sorted(_CPP_OPERATOR_TOKENS, key=len, reverse=True))
_FOREIGN_SYMBOL = rf"(?:(?:{NATIVE_NAME}::)?operator(?:{_OPERATOR_PATTERN})|{NATIVE_NAME})"

_DECLARATION = re.compile(
    rf"extern\s+(c|cpp)\s+({IDENTIFIER})\s+({IDENTIFIER}(?:::{IDENTIFIER})*)\s*"
    rf"\(([^()]*)\)(?:\s*as\s+(?:(new|method|const_method|convert|const_convert|delete|get|set|get_field|set_field"
    rf"|owned_by|owned_by_status)\s+)?"
    rf"({_FOREIGN_SYMBOL})(?:\s*(&&?|~and~))?)?\s*;"
)
_PARAMETER = re.compile(rf"({IDENTIFIER})(?:\s+({IDENTIFIER}))?")
_C_SYMBOL = re.compile(IDENTIFIER)
_NAMED_TYPES = (ForeignPointer, ForeignRecord, ForeignScalar)
_NATIVE_HANDLES = (ForeignObjectReference, ForeignSharedPointer, ForeignUniquePointer)
_POINTER_MODES = frozenset(("in", "out", "inout"))
_REFERENCE_MODES = _POINTER_MODES | {"ref", "constref"}
REAL_BINDINGS = CALLBACK_REALS | {
    f"{mode}_{kind}": f"{mode}_{native}"
    for mode in _REFERENCE_MODES for kind, native in (CALLBACK_REALS | {"real32": "real32"}).items()
}
_BOOLEAN_REFERENCES = {f"{mode}_boolean": f"{mode}_bool" for mode in _REFERENCE_MODES}
REAL_RESULTS = frozenset((*CALLBACK_REALS, *(f"{mode}_{kind}" for mode in ("ref", "constref")
                                          for kind in CALLBACK_REALS)))
BOOLEAN_RESULTS = frozenset(("bool", "ref_bool", "constref_bool", "ref_boolean", "constref_boolean"))


def cpp_symbol_parts(symbol):
    owner, _, member = symbol.rpartition("::")
    if member in _CPP_OPERATORS:
        return (*cpp_name_parts(owner), member) if owner else (member,)
    return cpp_name_parts(symbol)


def signature_type(kind):
    return kind if isinstance(kind, str) else kind.signature()


def _text_binding_kind(kind):
    return OWNED_TEXT_RESULTS.get(kind, LITERAL_TEXT_PARAMETERS.get(kind, kind))


def text_base(kind):
    if not isinstance(kind, str):
        return None
    kind = _text_binding_kind(kind)
    if kind in MUTABLE_TEXT:
        return kind.removesuffix("_mut")
    return kind.removesuffix("_ref").removesuffix("_view")


def text_encoding(kind):
    fixed = _FIXED_TEXT_UNITS.get(text_base(kind))
    return fixed[0] if fixed is not None else "wide" if kind in _WIDE_TEXT or kind == "std_wstring_mut" else "text"


def _container_native_type(kind):
    element = native_type(kind.element)
    extent = f", {kind.length}" if kind.length is not None else ""
    return f"std::{kind.template}<{element}{extent}>"


def native_type(kind):
    if isinstance(kind, ForeignBitField):
        kind = kind.scalar
    if isinstance(kind, (*_NAMED_TYPES, *_NATIVE_HANDLES)):
        return kind.native_type
    if isinstance(kind, ForeignCallback):
        parameters = ", ".join(map(native_type, kind.parameters))
        if kind.is_functor:
            value = f"std::function<{native_type(kind.result)}({parameters})>"
            return value + " const &" if kind.mode == "std_function_ref" else value
        return f"{native_type(kind.result)} (*)({parameters or 'void'})"
    if isinstance(kind, ForeignReference):
        const = " const" if kind.readonly else ""
        declarator = "&" if kind.is_cpp else "*"
        return f"{native_type(kind.target)}{const} {declarator}"
    if isinstance(kind, ForeignBuffer):
        const = " const" if kind.readonly else ""
        if kind.cpp_span:
            extent = "" if kind.length is None else f", {kind.length}"
            reference = " const &" if kind.reference else ""
            return f"std::span<{native_type(kind.element)}{const}{extent}>{reference}"
        return f"{native_type(kind.element)}{const} *"
    if isinstance(kind, ForeignContainer):
        container = _container_native_type(kind)
        if kind.writable:
            return f"{container} &"
        return f"const {container} &" if kind.reference else container
    if isinstance(kind, ForeignOwnedBytes):
        return kind.native_type
    if kind in BORROWED_TEXT_PAYLOADS:
        return BORROWED_TEXT_PAYLOADS[kind]
    return RESULTS[CALLBACK_REALS.get(kind, kind)]


def _sequence_element(name, foreign_types):
    element = foreign_types.get(name, name)
    if isinstance(element, str):
        if element.startswith("scalar["):
            return ForeignScalar.from_token(element)
        if element.startswith("record["):
            return ForeignRecord.from_token(element, SCALARS)
        if element.startswith("pointer["):
            return ForeignPointer.from_token(element)
        if element == "real":
            return "f64"
    if isinstance(element, _NAMED_TYPES) or element in SCALARS or element == "real32":
        return element
    return None


def _container_type(token, foreign_types):
    if not token.startswith(("std_array_", "std_vector_", "std_deque_")):
        return None
    family, _, suffix = token.removeprefix("std_").partition("_")
    length = None
    if family == "array":
        suffix, _, extent = suffix.rpartition("_")
        if not re.fullmatch(r"[1-9][0-9]{0,8}", extent):
            return None
        length = int(extent)
    mode, _, element_name = suffix.partition("_")
    if mode not in {"ref", "mut"}:
        mode, element_name = "value", suffix
    if (element := _sequence_element(element_name, foreign_types)) is not None:
        return ForeignContainer(element, mode, length, family)
    return None


def _buffer_type(token, foreign_types):
    packed = token.startswith("packed_")
    if packed:
        token = token.removeprefix("packed_")
    cpp_span = token.startswith("std_span_")
    reference = token.startswith("std_span_ref_")
    prefix = "std_span_ref_" if reference else "std_span_" if cpp_span else "span_"
    if not token.startswith(prefix):
        return None
    mode, _, element_name = token.removeprefix(prefix).partition("_")
    if mode not in _POINTER_MODES:
        return None
    count_type = "size_t"
    if not cpp_span and _sequence_element(element_name, foreign_types) is None:
        name, separator, count = element_name.rpartition("_count_")
        if separator and count in BUFFER_COUNT_TYPES:
            element_name, count_type = name, count
    length = None
    if cpp_span and element_name not in foreign_types:
        name, _, extent = element_name.rpartition("_")
        if re.fullmatch(r"[1-9][0-9]{0,8}", extent):
            element_name = name
            length = int(extent)
    element = _sequence_element(element_name, foreign_types)
    if packed and element != "u8":
        return None
    return ForeignBuffer(mode, element, cpp_span, length, reference, count_type, packed) if element is not None else None


def _sequence_storage_type(declared, kind, value_records):
    if declared.startswith("std_span_"):
        _, _, element = declared.removeprefix("std_span_").removeprefix("ref_").partition("_")
        if kind.length is not None:
            element = element.rpartition("_")[0]
    elif declared.startswith("array_"):
        _, _, element = declared.removeprefix("array_").partition("_")
        if isinstance(kind, ForeignBuffer) and kind.count_type != "size_t":
            element = element.rpartition("_count_")[0]
    else:
        element = declared.removeprefix(f"std_{kind.template}_")
        if kind.length is not None:
            element = element.rpartition("_")[0]
        element = element.removeprefix("ref_").removeprefix("mut_")
    if isinstance(kind.element, ForeignRecord):
        if element not in value_records:
            raise ValueError("native record sequences require an extern record value declaration")
        return element
    if element in CALLBACK_REALS:
        return "real"
    return "bool" if element == "bool" else "int"


def parse_signature_type(token):
    if token.startswith(OWNED_BYTE_RESULT_PREFIXES):
        if owned := ForeignOwnedBytes.parse(token):
            return owned
        raise ValueError("owned byte results require std::vector<uint8_t> or std::span of uint8_t")
    if token.startswith("record["):
        return ForeignRecord.from_token(token, SCALARS)
    if token.startswith(("callback[", "std_function[", "std_function_ref[")):
        return ForeignCallback.from_token(token, SCALARS)
    if token.startswith("pointer["):
        return ForeignPointer.from_token(token)
    if token.startswith(("unique_ptr[", "take_unique_ptr[", "unique_ptr_owner[", "take_unique_ptr_owner[")):
        return ForeignUniquePointer.from_token(token)
    if token.partition("[")[0] in OBJECT_REFERENCE_MODES:
        return ForeignObjectReference.from_token(token)
    if token.partition("[")[0] in SHARED_POINTER_MODES:
        return ForeignSharedPointer.from_token(token)
    if token.startswith("scalar["):
        return ForeignScalar.from_token(token)
    if container := _container_type(token, {}):
        return container
    if buffer := _buffer_type(token, {}):
        return buffer
    mode, separator, scalar = token.partition("_")
    if separator and mode in _REFERENCE_MODES:
        if scalar in SCALARS or scalar == "real32":
            return ForeignReference(mode, scalar)
        if scalar.startswith("pointer["):
            return ForeignReference(mode, ForeignPointer.from_token(scalar))
        if scalar.startswith("scalar["):
            return ForeignReference(mode, ForeignScalar.from_token(scalar))
        if scalar.startswith("record["):
            return ForeignReference(mode, ForeignRecord.from_token(scalar, SCALARS))
    return token


def reference_target(kind):
    if isinstance(kind, (ForeignReference, *_NATIVE_HANDLES)):
        return kind.target
    if isinstance(kind, (ForeignBuffer, ForeignContainer)):
        return kind.element
    return kind


def _record_text(kind):
    if isinstance(kind, (ForeignBuffer, ForeignContainer)):
        kind = kind.element
    kind = reference_target(kind)
    return text_record_payload(kind) if isinstance(kind, ForeignRecord) else None


def _record_bytes(kind):
    if isinstance(kind, (ForeignContainer, ForeignBuffer)):
        kind = kind.element
    kind = reference_target(kind)
    return kind.owned_byte_payload if isinstance(kind, ForeignRecord) else None


def parameter_width(kind):
    if isinstance(kind, ForeignBuffer) and kind.packed:
        return 1
    return 2 if kind in MEMORY_PARAMETERS or isinstance(kind, (ForeignBuffer, ForeignContainer)) else 1


@dataclass(frozen=True)
class ForeignCall:
    language: str
    symbol: str
    result: (str | ForeignPointer | ForeignRecord | ForeignReference | ForeignScalar | ForeignContainer | ForeignBuffer
             | ForeignObjectReference | ForeignSharedPointer | ForeignUniquePointer)
    parameters: tuple[str | ForeignPointer | ForeignRecord | ForeignCallback | ForeignReference
                      | ForeignScalar | ForeignBuffer | ForeignContainer | ForeignObjectReference | ForeignSharedPointer
                      | ForeignUniquePointer, ...]
    operation: str = ""
    variadic_start: int | None = None
    member_ref: str = ""

    @property
    def has_receiver(self):
        return self.operation in MEMBER_OPERATIONS or self.operation == "delete"

    @property
    def overloaded_operator(self):
        return self.symbol.rpartition("::")[2] in _CPP_OPERATORS

    @property
    def is_conversion(self):
        return self.operation in _CONVERSIONS

    @property
    def accesses_variable(self):
        return self.operation in _VARIABLE_OPERATIONS

    @property
    def reads_variable(self):
        return self.operation in _GETTERS

    @property
    def adopts_resource(self):
        return self.operation in _RESOURCE_ADOPTIONS

    @property
    def uses_resource(self):
        return self.adopts_resource or (self.language == "c" and self.symbol in _RESOURCE_FUNCTIONS)

    @property
    def text_result(self):
        return self.result in TEXT_RESULTS

    @property
    def owned_text_result(self):
        return self.result in OWNED_TEXT_RESULTS

    @property
    def owned_byte_result(self):
        return isinstance(self.result, ForeignOwnedBytes)

    @property
    def byte_result_type(self):
        return self.result if self.owned_byte_result else _record_bytes(self.result)

    @property
    def record_owned_text_result(self):
        payload = _record_text(self.result)
        return payload if payload in OWNED_TEXT_PAYLOADS else None

    @property
    def borrows_literal_text(self):
        return any(kind in LITERAL_TEXT_PARAMETERS or _record_text(kind) in BORROWED_TEXT_PAYLOADS
                   for kind in self.parameters)

    @property
    def uses_text(self):
        return (self.text_result or self.owned_text_result or self.record_owned_text_result is not None
                or self.borrows_literal_text
                or any(kind in TEXT_PARAMETERS for kind in self.parameters))

    @property
    def has_mutable_text(self):
        return any(kind in MUTABLE_TEXT for kind in self.parameters)

    @property
    def array_result(self):
        result = self.result
        return result if isinstance(result, (ForeignContainer, ForeignBuffer)) and result.length is not None else None

    @property
    def sequence_result(self):
        return isinstance(self.result, ForeignContainer) or isinstance(self.result, ForeignBuffer) and self.result.cpp_span

    @property
    def uses_cpp_spans(self):
        owned = self.byte_result_type
        result = owned.sequence if owned else self.result
        return any(isinstance(kind, ForeignBuffer) and kind.cpp_span for kind in (result, *self.parameters))

    @property
    def uses_cpp_utf8(self):
        return any(text_base(kind) == "std_u8string"
                   for kind in (self.result, *self.parameters, self.record_owned_text_result))

    @property
    def uses_cpp_expected(self):
        return any(layout.expected for record in self.records for layout in record.nested_records())

    @property
    def code_units(self):
        return _CODE_UNITS.intersection(kind.name if isinstance(kind, ForeignPointer) else kind
                                         for kind in self.value_types())

    @property
    def container_templates(self):
        owned = self.byte_result_type
        result = owned.sequence if owned else self.result
        return {kind.template for kind in (result, *self.parameters) if isinstance(kind, ForeignContainer)}

    @property
    def fixed_sequence_widths(self):
        return tuple(kind.length * getattr(kind.element, "width", 1) for kind in (self.result, *self.parameters)
                     if isinstance(kind, (ForeignContainer, ForeignBuffer)) and kind.length is not None)

    @property
    def has_mutable_containers(self):
        return any(isinstance(kind, ForeignContainer) and kind.writable for kind in self.parameters)

    @property
    def resizable_templates(self):
        return {kind.template for kind in self.parameters
                if isinstance(kind, ForeignContainer) and kind.writable and kind.length is None}

    @property
    def uses_real32_cells(self):
        if any(reference_target(kind) == "real32" for kind in (self.result, *self.parameters)):
            return True
        if any(isinstance(kind, (ForeignBuffer, ForeignContainer)) and kind.element == "real32"
               for kind in (self.result, *self.parameters)):
            return True
        return any((kind.item if isinstance(kind, ForeignArray) else kind) == "real32"
                   for record in self.records for layout in record.nested_records() for kind, _ in layout.fields)

    @property
    def sized_result(self):
        return self.text_result or self.sequence_result

    @property
    def records(self):
        return tuple(dict.fromkeys(kind for kind in map(reference_target, (self.result, *self.parameters))
                                   if isinstance(kind, ForeignRecord)))

    @property
    def record_result(self):
        result = self.result.target if isinstance(self.result, ForeignReference) else self.result
        return result if isinstance(result, ForeignRecord) else None

    @property
    def pointers(self):
        types = map(reference_target, (self.result, *self.parameters, *self.callback_types()))
        return tuple(dict.fromkeys(kind for kind in types
                                   if isinstance(kind, ForeignPointer)))

    @property
    def named_scalars(self):
        return tuple(dict.fromkeys(kind for kind in self.value_types() if isinstance(kind, ForeignScalar)))

    def value_types(self):
        yield from map(reference_target, (self.result, *self.parameters, *self.callback_types()))
        for record in self.records:
            for layout in record.nested_records():
                for kind, _ in layout.fields:
                    yield kind.item if isinstance(kind, ForeignArray) else kind

    def callback_types(self):
        for parameter in self.parameters:
            if isinstance(parameter, ForeignCallback):
                yield parameter.result
                yield from parameter.parameters

    @property
    def has_callbacks(self):
        return any(isinstance(kind, ForeignCallback) for kind in self.parameters)

    @property
    def has_callback_functors(self):
        return any(isinstance(kind, ForeignCallback) and kind.is_functor for kind in self.parameters)

    @property
    def has_buffers(self):
        return any(isinstance(kind, ForeignBuffer) for kind in self.parameters)

    @property
    def has_packed_buffers(self):
        return any(isinstance(kind, ForeignBuffer) and kind.packed for kind in self.parameters)

    @property
    def arity(self):
        return (sum(map(parameter_width, self.parameters)) + 2 * self.sized_result
                + (self.record_result is not None))

    def parameter_slots(self):
        slot = 0
        for kind in self.parameters:
            yield slot, kind
            slot += parameter_width(kind)

    @classmethod
    def from_operands(cls, linkage, symbol, signature):
        symbol = symbol.replace("%20", " ")
        signature = signature.replace("%20", " ")
        language, separator, operation = linkage.partition(".")
        operation, qualifier_separator, member_ref = operation.partition(".")
        if language not in {"c", "cpp"}:
            raise ValueError("foreign linkage must be c or cpp")
        operations = (_VARIABLE_OPERATIONS | _OBJECT_OPERATIONS if language == "cpp" else
                      {"get", "set", *_RESOURCE_ADOPTIONS})
        if separator and operation not in operations:
            raise ValueError(f"unsupported foreign linkage {linkage!r}")
        if qualifier_separator and (operation not in METHODS | _CONVERSIONS or member_ref not in _MEMBER_REFERENCES):
            raise ValueError("C++ reference qualifiers require a member function")
        if language == "c" and not _C_SYMBOL.fullmatch(symbol):
            raise ValueError(f"invalid c foreign symbol {symbol!r}")
        symbol_parts = cpp_symbol_parts(symbol) if language == "cpp" else (symbol,)
        if operation in {"new", "delete"} | _CONVERSIONS and symbol_parts[-1] in _CPP_OPERATORS:
            raise ValueError(f"C++ {operation} bindings require a class type")
        if operation in _VARIABLE_OPERATIONS and symbol_parts[-1] in _CPP_OPERATORS:
            raise ValueError("foreign variable bindings require a variable name")
        result_token, *parameter_tokens = split_native_parts(signature, ",")
        variadic_start = None
        if "..." in parameter_tokens:
            variadic_start = parameter_tokens.index("...")
            if variadic_start == 0 or parameter_tokens.count("...") != 1 or operation:
                raise ValueError("variadic bindings require one ellipsis after a fixed parameter of a free function")
            parameter_tokens.pop(variadic_start)
        result, *parameters = map(parse_signature_type, (result_token, *parameter_tokens))
        if isinstance(result, ForeignUniquePointer) and result.taking:
            raise ValueError("take_unique_ptr bindings are only valid as parameters")
        if isinstance(result, ForeignObjectReference) and result.rvalue:
            raise ValueError("object_rref bindings are only valid as parameters")
        if isinstance(result, ForeignSharedPointer) and result.mode != "shared_ptr":
            raise ValueError("std::shared_ptr results use shared_ptr without a reference qualifier")
        if isinstance(result, ForeignBuffer) and result.packed:
            raise ValueError("packed byte spans can only be borrowed as parameters")
        if isinstance(result, ForeignOwnedBytes) and language != "cpp":
            raise ValueError("owned byte sequences require C++ linkage")
        if _record_text(result) in BORROWED_TEXT_PAYLOADS:
            raise ValueError("C++ text records must return an owned text payload")
        if isinstance(result, (ForeignBuffer, ForeignContainer)) and _record_text(result):
            raise ValueError("arrays of C++ records containing text require a custom binding")
        if isinstance(result, (ForeignBuffer, ForeignContainer)) and _record_bytes(result):
            raise ValueError("arrays of C++ records containing owned bytes require a custom binding")
        cpp_span_result = isinstance(result, ForeignBuffer) and result.cpp_span
        if isinstance(result, ForeignReference) and (language != "cpp" or not result.is_cpp):
            raise ValueError("foreign reference results require cpp linkage and ref or constref")
        if (not cpp_span_result and not isinstance(result, (*_NAMED_TYPES, *_NATIVE_HANDLES,
                                                           ForeignReference, ForeignContainer, ForeignOwnedBytes))
                and result not in RESULTS):
            raise ValueError(f"unsupported foreign return type {result!r}")
        for kind in parameters:
            if _record_bytes(kind):
                raise ValueError("C++ expected byte records are supported as return values")
            if payload := _record_text(kind):
                if payload in OWNED_TEXT_PAYLOADS:
                    raise ValueError("C++ text parameters must borrow their text payload")
                if not (isinstance(kind, ForeignRecord)
                        or isinstance(kind, ForeignReference) and kind.mode == "constref"):
                    raise ValueError("C++ text records require a value or const-reference parameter")
            if isinstance(kind, ForeignReference) and kind.is_cpp and language != "cpp":
                raise ValueError("ref and constref foreign parameters require C++ linkage")
            if isinstance(kind, ForeignCallback) and kind.is_functor and language != "cpp":
                raise ValueError("std::function parameters require C++ linkage")
            if isinstance(kind, ForeignUniquePointer) and (not kind.taking or language != "cpp"):
                raise ValueError("owning pointer parameters require C++ linkage and take_unique_ptr")
            if (not isinstance(kind, (*_NAMED_TYPES, *_NATIVE_HANDLES, ForeignCallback, ForeignReference,
                                      ForeignBuffer, ForeignContainer))
                    and kind not in SCALARS and kind not in MEMORY_PARAMETERS):
                raise ValueError(f"unsupported foreign parameter type {kind!r}")
        if language == "c" and any(_text_binding_kind(kind) in _CPP_TEXT_TYPES
                                   for kind in (result, *parameters)):
            raise ValueError("C++ string types require C++ linkage")
        if language == "c" and isinstance(result, ForeignUniquePointer):
            raise ValueError("std::unique_ptr results require C++ linkage")
        if language == "c" and any(isinstance(kind, ForeignObjectReference) for kind in (result, *parameters)):
            raise ValueError("object reference bindings require C++ linkage")
        if language == "c" and any(isinstance(kind, ForeignSharedPointer) for kind in (result, *parameters)):
            raise ValueError("std::shared_ptr bindings require C++ linkage")
        if language == "c" and (container := next((kind for kind in (result, *parameters)
                                                   if isinstance(kind, ForeignContainer)), None)):
            raise ValueError(f"std::{container.template} bindings require C++ linkage")
        if language == "c" and any(isinstance(kind, ForeignBuffer) and kind.cpp_span
                                  for kind in (result, *parameters)):
            raise ValueError("std::span bindings require C++ linkage")
        if variadic_start is not None and any(
                _text_binding_kind(kind) in _CPP_TEXT_TYPES
                or (language == "cpp" and isinstance(kind, (ForeignRecord, ForeignScalar)))
                or kind == "monostate"
                or (isinstance(kind, ForeignReference) and kind.is_cpp) or isinstance(kind, ForeignContainer)
                or (isinstance(kind, ForeignBuffer) and kind.cpp_span)
                or (isinstance(kind, ForeignCallback) and kind.is_functor)
                or isinstance(kind, _NATIVE_HANDLES)
                for kind in parameters[variadic_start:]):
            raise ValueError("C++ variadic arguments must use scalar or C-compatible text and buffer types")
        if operation in MEMBER_OPERATIONS:
            conversion = operation in _CONVERSIONS
            category = "conversion" if conversion else "method" if operation in METHODS else "field"
            if len(symbol_parts) == 1 and not conversion:
                raise ValueError(f"C++ {category} bindings need a class-qualified member name")
            if not parameters or not (parameters[0] == "ptr" or isinstance(parameters[0], ForeignPointer)):
                raise ValueError(f"C++ {category} bindings need a ptr receiver as the first parameter")
            if conversion and (len(parameters) != 1 or result == "void"):
                raise ValueError("C++ conversion bindings take only a receiver and return a value")
            if isinstance(parameters[0], ForeignPointer):
                owner = symbol if conversion else "::".join(symbol_parts[:-1])
                writable = operation in {"method", "set_field", "convert"}
                if parameters[0].name != owner or (writable and parameters[0].readonly):
                    raise ValueError(f"typed C++ {category} receiver must match the class and const qualification")
        if operation == "new" and not (result == "ptr" or
                                       (isinstance(result, ForeignPointer) and result.name == symbol)):
            raise ValueError("C++ new bindings must return ptr")
        if operation == "delete":
            receiver = parameters[0] if len(parameters) == 1 else None
            if result != "void" or not (receiver == "ptr" or
                                        (isinstance(receiver, ForeignPointer) and receiver.name == symbol)):
                raise ValueError("C++ delete bindings need a single ptr parameter and a void result")
        if operation in _RESOURCE_ADOPTIONS:
            pointer = parameters[0] if len(parameters) == 1 or len(parameters) == 2 and parameters[1] == "i64" else None
            if result != "i64" or not (pointer == "ptr" or isinstance(pointer, ForeignPointer) and not pointer.readonly):
                raise ValueError("C resource adoption needs a writable pointer, optional parent handle and i64 result")
        if operation in _VARIABLE_OPERATIONS:
            values = parameters[int(operation in _FIELD_OPERATIONS):]
            reads = operation in _GETTERS
            if reads and (values or result == "void"):
                raise ValueError("foreign variable getters take no arguments and return a value")
            if not reads and (len(values) != 1 or result != "void"):
                raise ValueError("foreign variable setters take one value and return void")
            kind = result if reads else _text_binding_kind(values[0])
            supported_text = language == "cpp" and (kind in _CPP_OWNING_TEXT or reads and kind in _CPP_VIEWS)
            if not (isinstance(kind, _NAMED_TYPES) or kind in SCALARS or supported_text):
                raise ValueError("foreign variable bindings require a scalar, pointer, record, or supported C++ string type")
        call = cls(language, symbol, result, tuple(parameters), operation, variadic_start, member_ref)
        if language == "c":
            value_types = tuple(call.value_types())
            if "monostate" in value_types:
                raise ValueError("std::monostate bindings require C++ linkage")
            if "char8_t" in call.code_units:
                raise ValueError("char8_t bindings require C++20")
        for kind in map(reference_target, (call.result, *call.parameters, *call.callback_types())):
            if isinstance(kind, _NAMED_TYPES):
                kind.validate_linkage(language)
        return call

    def instruction(self):
        parameters = list(map(signature_type, self.parameters))
        if self.variadic_start is not None:
            parameters.insert(self.variadic_start, "...")
        signature = ",".join((signature_type(self.result), *parameters))
        linkage = f"{self.language}.{self.operation}" if self.operation else self.language
        if self.member_ref:
            linkage += f".{self.member_ref}"
        # Keep each foreign operand a single IR token even inside a C++ template type.
        return f"FCALL {linkage} {self.symbol.replace(' ', '%20')} {signature.replace(' ', '%20')}\n"


def cpp_binding_features(calls):
    features = set()
    for call in calls:
        if call.language != "cpp":
            continue
        if call.uses_cpp_spans:
            features.add("std::span")
        if call.uses_cpp_utf8:
            features.add("std::u8string")
        if "char8_t" in call.code_units:
            features.add("char8_t")
        if call.uses_cpp_expected:
            features.add("std::expected")
    return features


def _resolve_declared_type(kind, foreign_types):
    if kind in foreign_types:
        return foreign_types[kind]
    for mode in ("std_function_ref", "std_function"):
        if kind.startswith(mode + "_"):
            callback = foreign_types.get(kind[len(mode) + 1:])
            if isinstance(callback, ForeignCallback):
                return replace(callback, mode=mode)
            raise ValueError("std::function parameters require a declared foreign callback alias")
    for prefix in ("unique_ptr_owner_", "take_unique_ptr_owner_", "unique_ptr_", "take_unique_ptr_"):
        if kind.startswith(prefix):
            target = foreign_types.get(kind.removeprefix(prefix))
            taking = prefix.startswith("take_")
            if isinstance(target, ForeignPointer):
                return ForeignUniquePointer(target, taking=taking, preserve_owner=prefix.endswith("_owner_"))
            position = "parameters" if taking else "results"
            raise ValueError(f"std::unique_ptr {position} require a declared foreign pointer alias")
    for mode in OBJECT_REFERENCE_MODES:
        if kind.startswith(mode + "_"):
            target = foreign_types.get(kind[len(mode) + 1:])
            if isinstance(target, ForeignPointer):
                return ForeignObjectReference(mode, target)
            raise ValueError("C++ object references require a declared foreign pointer alias")
    for mode in SHARED_POINTER_MODES:
        if kind.startswith(mode + "_"):
            target = foreign_types.get(kind[len(mode) + 1:])
            if isinstance(target, ForeignPointer):
                return ForeignSharedPointer(mode, target)
            raise ValueError("std::shared_ptr bindings require a declared foreign pointer alias")
    if container := _container_type(kind, foreign_types):
        return container
    if buffer := _buffer_type(kind, foreign_types):
        return buffer
    mode, separator, scalar = kind.partition("_")
    if separator and mode in _REFERENCE_MODES and isinstance(target := foreign_types.get(scalar), _NAMED_TYPES):
        return ForeignReference(mode, target)
    return kind


def _array_binding(kind, foreign_types):
    if kind.startswith("array_") and kind not in foreign_types:
        mode, _, element = kind[6:].partition("_")
        if mode in _POINTER_MODES and element:
            return mode, element
    return None


def _native_binding_type(kind, foreign_types):
    if kind in AUTOMATIC_TEXT and kind not in foreign_types:
        return AUTOMATIC_TEXT[kind]
    if array := _array_binding(kind, foreign_types):
        mode, element = array
        kind = f"span_{mode}_{'f64' if element == 'real' else element}"
    if kind in REAL_BINDINGS:
        return REAL_BINDINGS[kind]
    if kind in _BOOLEAN_REFERENCES:
        return _BOOLEAN_REFERENCES[kind]
    return signature_type(_resolve_declared_type(kind, foreign_types))


@dataclass(frozen=True)
class ForeignArrayArgument:
    element_type: str
    terminated: bool = False
    writable: bool = False
    length: int | None = None
    cpp_span: bool = False
    literal_text: bool = False


@dataclass(frozen=True)
class ForeignRecordArgument:
    name: str
    reference: bool
    readonly: bool = False


@dataclass(frozen=True)
class ForeignBinding:
    name: str
    call: ForeignCall
    return_type: str
    argument_types: tuple[str | ForeignCallback | ForeignArrayArgument | ForeignRecordArgument | ForeignReference, ...]
    narrow_arguments: tuple[int, ...]
    widen_result: bool
    return_dimensions: tuple[int, ...] = ()
    return_record: bool = False
    argument_names: tuple[str, ...] = ()

    @property
    def arity(self):
        return len(self.argument_types)

    @property
    def has_derived_arguments(self):
        return any(isinstance(kind, (ForeignArrayArgument, ForeignRecordArgument, ForeignReference))
                   for kind in self.argument_types)

    @property
    def result_slots(self):
        return 2 if self.return_dimensions else int(self.return_record)

    def instructions(self):
        arguments = "".join(f"F64TOF32 ${slot} ${slot}\n" for slot in self.narrow_arguments)
        result = "F32TOF64 EAX EAX\n" if self.widen_result else ""
        return arguments + self.call.instruction() + result


def _value_record_alias(declared, native, value_records):
    if isinstance(native, ForeignRecord):
        return declared if declared in value_records else None
    if isinstance(native, ForeignReference) and isinstance(native.target, ForeignRecord):
        _, _, alias = declared.partition("_")
        return alias if alias in value_records else None
    return None


def parse_declaration(text, foreign_types=None, value_records=()):
    match = _DECLARATION.fullmatch(compact_native_names(text))
    if match is None:
        raise ValueError("expected extern c or extern cpp declaration with a return type and parameters")
    language, result, name, raw_parameters, operation, symbol, member_ref = match.groups()
    if language == "c" and "::" in name:
        raise ValueError("qualified foreign declarations require extern cpp")
    if symbol is not None:
        symbol = symbol.replace("~and~", "&&").replace("~or~", "||")
    kinds = []
    names = set()
    labels = []
    if raw_parameters.strip():
        for raw in raw_parameters.split(","):
            raw = raw.strip()
            if raw == "...":
                kinds.append(raw)
                continue
            parameter = _PARAMETER.fullmatch(raw)
            if parameter is None:
                raise ValueError("expected a foreign parameter type and optional name")
            kind, label = parameter.groups()
            if label is not None:
                if label in names:
                    raise ValueError(f"duplicate foreign parameter {label!r}")
                names.add(label)
            kinds.append(kind)
            labels.append(label)
    linkage = f"{language}.{operation}" if operation else language
    if member_ref:
        linkage += ".lvalue" if member_ref == "&" else ".rvalue"
    foreign_types = foreign_types or {}
    automatic_result = AUTOMATIC_TEXT_RESULTS.get(result) if result not in foreign_types else None
    if result in AUTOMATIC_TEXT and result not in foreign_types and automatic_result is None:
        raise ValueError(f"{result} is a foreign parameter type")
    native_result = automatic_result or _native_binding_type(result, foreign_types)
    signature = ",".join((native_result, *(_native_binding_type(kind, foreign_types) for kind in kinds)))
    call = ForeignCall.from_operands(linkage, symbol or name, signature)
    argument_types = []
    narrow_arguments = []
    physical_slots = 0
    for declared, native in zip((kind for kind in kinds if kind != "..."), call.parameters, strict=True):
        slot = physical_slots
        width = parameter_width(native)
        physical_slots += width
        if declared in AUTOMATIC_TEXT and declared not in foreign_types:
            writable = native in MUTABLE_TEXT
            argument_types.append(ForeignArrayArgument("int", terminated=True, writable=writable,
                                                       literal_text=native in LITERAL_TEXT_PARAMETERS))
            continue
        if _array_binding(declared, foreign_types):
            element_type = _sequence_storage_type(declared, native, value_records)
            argument_types.append(ForeignArrayArgument(element_type, writable=not native.readonly))
            continue
        if isinstance(native, ForeignBuffer) and native.packed:
            argument_types.append(ForeignRecordArgument(PACKED_BYTE_TYPE, False))
            continue
        if isinstance(native, ForeignContainer):
            element_type = _sequence_storage_type(declared, native, value_records)
            argument_types.append(ForeignArrayArgument(element_type, writable=native.writable,
                                                      length=native.length))
            continue
        if isinstance(native, ForeignBuffer) and native.cpp_span:
            element_type = _sequence_storage_type(declared, native, value_records)
            argument_types.append(ForeignArrayArgument(element_type, writable=not native.readonly,
                                                      length=native.length, cpp_span=True))
            continue
        record = _value_record_alias(declared, native, value_records)
        if record is not None:
            reference = isinstance(native, ForeignReference)
            argument_types.append(ForeignRecordArgument(record, reference, reference and native.readonly))
            continue
        typed = declared in REAL_BINDINGS
        if declared == "real32":
            narrow_arguments.append(slot)
        if isinstance(native, ForeignCallback) and (native.uses_real or native.is_functor):
            argument_types.append(native)
        elif isinstance(native, ForeignUniquePointer):
            argument_types.append(ForeignReference("ref", native.target))
        elif isinstance(native, ForeignReference) and (
                typed or declared in _BOOLEAN_REFERENCES or isinstance(native.target, ForeignPointer)):
            argument_types.append(native)
        else:
            argument_types.append("real" if typed else "int")
        argument_types.extend(["int"] * (width - 1))
    return_dimensions = ()
    return_record = _value_record_alias(result, call.result, value_records)
    if (array := call.array_result) is not None:
        return_type = _sequence_storage_type(result, array, value_records)
        return_dimensions = (array.length,)
    elif return_record:
        return_type = return_record
    elif result in REAL_RESULTS:
        return_type = "real"
    elif result in BOOLEAN_RESULTS:
        return_type = "bool"
    else:
        return_type = "void" if result == "void" else "int"
    if automatic_result:
        argument_types.append(ForeignArrayArgument("int", terminated=True, writable=True))
    elif call.sequence_result and not return_dimensions:
        element_type = _sequence_storage_type(result, call.result, value_records)
        argument_types.append(ForeignArrayArgument(element_type, writable=True))
    elif not return_dimensions and not return_record:
        argument_types.extend(["int"] * (call.arity - physical_slots))
    named = tuple(labels) if len(labels) == len(argument_types) and all(labels) else ()
    return ForeignBinding(name, call, return_type, tuple(argument_types), tuple(narrow_arguments), result == "real32",
                          return_dimensions=return_dimensions, return_record=bool(return_record), argument_names=named)


def native_parameters(call):
    types = []
    for kind in call.parameters[int(call.has_receiver):call.variadic_start]:
        if kind in SPANS:
            types.extend((SPANS[kind], "size_t"))
        elif isinstance(kind, ForeignBuffer) and not kind.cpp_span:
            types.extend((native_type(kind), native_type(kind.count_type)))
        elif kind in TEXT_PARAMETERS:
            types.extend(TEXT_PARAMETERS[kind])
        else:
            types.append(native_type(kind))
    if call.variadic_start is not None:
        types.append("...")
    return ", ".join(types) or ("void" if call.language == "c" else "")


def native_declaration(call):
    *namespaces, name = call.symbol.split("::")
    parameters = native_parameters(call)
    declaration = f"extern {native_type(call.result)} {name}({parameters});"
    for namespace in reversed(namespaces):
        declaration = f"namespace {namespace} {{ {declaration} }}"
    return declaration


def cpp_object_expression(call, arguments):
    if call.operation == "new":
        return f"new ::{call.symbol}({arguments})"
    if call.operation == "delete":
        qualified = ("const " if isinstance(call.parameters[0], ForeignPointer) and call.parameters[0].readonly else "")
        return f"delete reinterpret_cast<{qualified}::{call.symbol} *>(static_cast<uintptr_t>(args[0]))"
    conversion = call.is_conversion
    owner = call.symbol if conversion else "::".join(cpp_symbol_parts(call.symbol)[:-1])
    const = call.operation in {"const_method", "const_convert", "get_field"}
    receiver = f"reinterpret_cast<{'const ' if const else ''}::{owner} *>(static_cast<uintptr_t>(args[0]))"
    if call.operation in _FIELD_OPERATIONS:
        target = f"({receiver}->*(&::{call.symbol}))"
        return target if call.reads_variable else f"{target} = {arguments}"
    result_type = native_type(call.result)
    signature = f"{result_type} ({owner}::*)({native_parameters(call)})"
    if const:
        signature += " const"
    if call.member_ref:
        signature += f" {_MEMBER_REFERENCES[call.member_ref]}"
    method = f"{owner}::operator {result_type}" if conversion else call.symbol
    member = f"static_cast<{signature}>(&::{method})"
    if call.member_ref == "rvalue":
        return f"(std::move(*{receiver}).*{member})({arguments})"
    return f"({receiver}->*{member})({arguments})"


def scalar_argument(kind, argument, suffix, setup):
    if isinstance(kind, ForeignBitField):
        kind = kind.scalar
    if kind == "monostate":
        return "std::monostate{}"
    if isinstance(kind, ForeignPointer):
        return f"({native_type(kind)})(uintptr_t){argument}"
    if isinstance(kind, ForeignScalar):
        return f"({native_type(kind)}){argument}"
    if kind == "real32":
        return f"y_float32_from_cell({argument})"
    long_double = kind == "long_double"
    if long_double or kind == "real":
        kind = "f64"
    if kind in FLOATS:
        bits = f"bits_{suffix}"
        converted = f"fp_{suffix}"
        setup.extend((
            f"uint{kind[1:]}_t {bits} = (uint{kind[1:]}_t){argument};",
            f"{FLOATS[kind]} {converted};",
            f"memcpy(&{converted}, &{bits}, sizeof {bits});",
        ))
        return f"(long double){converted}" if long_double else converted
    cast = "(void *)(uintptr_t)" if kind == "ptr" else f"({SCALARS[kind]})"
    return cast + argument


def scalar_limits(kind):
    if isinstance(kind, ForeignBitField):
        if kind.scalar == "char":
            signed = 1 << (kind.bits - 1)
            return f"(CHAR_MIN < 0 ? {-signed} : 0)", f"(CHAR_MIN < 0 ? {signed - 1} : {2 * signed - 1})"
        if kind.bits == 64:
            return None
        magnitude = 1 << (kind.bits - int(kind.signed))
        return -magnitude if kind.signed else 0, magnitude - 1
    if isinstance(kind, ForeignScalar):
        kind = kind.scalar
    if (isinstance(kind, ForeignPointer) or kind in {"i64", "u64", "ptr", "f64"}
            or kind in CALLBACK_REALS or kind in TEXT_RECORD_PAYLOADS):
        return None
    if kind == "bool":
        return "0", "1"
    if kind == "monostate":
        return "0", "0"
    if kind == "char":
        return "CHAR_MIN", "CHAR_MAX"
    if kind in _PLATFORM_BOUNDS:
        return _PLATFORM_BOUNDS[kind]
    unsigned = kind.startswith("u") or kind == "f32"
    macro = f"{'U' if unsigned else ''}INT{kind[1:]}"
    return "0" if unsigned else macro + "_MIN", macro + "_MAX"


def scalar_range_test(kind, cell):
    if isinstance(kind, str) and kind in _UNSIGNED_PLATFORM_MAX:
        maximum = _UNSIGNED_PLATFORM_MAX[kind]
        return f"(uint64_t)({cell}) > (uint64_t){maximum}"
    if bounds := scalar_limits(kind):
        minimum, maximum = bounds
        return f"{cell} < {minimum} || {cell} > {maximum}"
    return None


def scalar_result(kind, expression, destination, suffix):
    if isinstance(kind, ForeignBitField):
        kind = kind.scalar
    if kind == "monostate":
        return [f"(void)({expression});", f"{destination} = 0;"]
    if isinstance(kind, ForeignUniquePointer):
        if kind.preserve_owner:
            return scalar_result(kind.target, f"new {kind.native_type}({expression})", destination, suffix)
        return scalar_result(kind.target, f"({expression}).release()", destination, suffix)
    if isinstance(kind, ForeignObjectReference):
        return scalar_result(kind.target, f"std::addressof({expression})", destination, suffix)
    if isinstance(kind, ForeignSharedPointer):
        return scalar_result("ptr", f"new {kind.value_type}({expression})", destination, suffix)
    if isinstance(kind, ForeignScalar):
        expression = f"({SCALARS[kind.scalar]})({expression})"
        kind = kind.scalar
    if kind == "real32":
        return [f"{destination} = y_float32_to_cell({expression});"]
    if kind == "long_double":
        expression = f"(double)({expression})"
        kind = "f64"
    if kind == "real":
        kind = "f64"
    bits = f"result_bits_{suffix}"
    if isinstance(kind, ForeignPointer) or kind in {"ptr", "u64"} or kind in _UNSIGNED_PLATFORM_MAX:
        cast = "(uintptr_t)" if isinstance(kind, ForeignPointer) or kind == "ptr" else "(uint64_t)"
        return [f"uint64_t {bits} = {cast}({expression});",
                f"memcpy(&({destination}), &{bits}, sizeof {bits});"]
    if kind in FLOATS:
        returned = f"returned_{suffix}"
        return [
            f"{FLOATS[kind]} {returned} = {expression};",
            f"uint{kind[1:]}_t {bits};",
            f"memcpy(&{bits}, &{returned}, sizeof {bits});",
            f"{destination} = {bits};" if kind == "f32" else
            f"memcpy(&({destination}), &{bits}, sizeof {bits});",
        ]
    return [f"{destination} = {expression};"]


def record_operations(kind, emit, *, optional, variant, member="", offset="0", depth=0, native_members=False):
    """Walk the native members and their cell offsets, emitting loops for arrays."""
    if isinstance(kind, ForeignRecord):
        if kind.optional:
            payload = kind.fields[1][0]

            def visit_payload(path):
                return record_operations(payload, emit, optional=optional, variant=variant, member=path,
                                         offset=f"{offset} + 1", depth=depth, native_members=native_members)

            return optional(kind, member, offset, visit_payload)
        if kind.variant or kind.expected:
            alternatives = []
            displacement = 1
            for index, (field_kind, name) in enumerate(kind.fields[1:]):
                if native_members and kind.expected_void and index == 0:
                    alternatives.append([])
                    displacement += 1
                    continue
                if not native_members:
                    path = f"{member}.{name}"
                elif kind.expected:
                    path = f"{member}.{'value' if index == 0 else 'error'}()"
                else:
                    path = f"std::get<{index}>({member})"
                alternatives.append(record_operations(field_kind, emit, optional=optional, variant=variant,
                                                      member=path, offset=f"{offset} + {displacement}",
                                                      depth=depth, native_members=native_members))
                displacement += getattr(field_kind, "width", 1)
            return variant(kind, member, offset, alternatives)
        if native_members and kind.duration:
            return emit(kind.fields[0][0], member, offset, duration_type=kind.native_type)
        if native_members and kind.time_point:
            duration = kind.fields[0][0]
            return emit(duration.fields[0][0], member, offset, duration_type=duration.native_type,
                        time_point_type=kind.native_type)
        if native_members and kind.bitset:
            return record_operations(kind.fields[0][0], emit, optional=optional, variant=variant, member=member,
                                     offset=offset, depth=depth, native_members=True)
        lines = []
        displacement = 0
        for index, (field_kind, name) in enumerate(kind.fields):
            field_offset = f"{offset} + {displacement}"
            if native_members and kind.complex:
                component = "real" if index == 0 else "imag"
                lines.extend(emit(field_kind, f"{member}.{component}", field_offset, accessor=True))
            elif native_members and kind.c_complex:
                lines.extend(emit(field_kind, member, field_offset, complex_component=index))
            else:
                path = f"std::get<{index}>({member})" if native_members and kind.tuple_like else f"{member}.{name}"
                lines.extend(record_operations(field_kind, emit, optional=optional, variant=variant, member=path,
                                               offset=field_offset, depth=depth, native_members=native_members))
            displacement += getattr(field_kind, "width", 1)
        return lines
    if isinstance(kind, ForeignArray):
        index = f"y_ffi_item_{depth}"
        stride = getattr(kind.item, "width", 1)
        lines = record_operations(kind.item, emit, optional=optional, variant=variant, member=f"{member}[{index}]",
                                  offset=f"{offset} + {index} * {stride}", depth=depth + 1,
                                  native_members=native_members)
        if not lines:
            return []
        return [f"for (int64_t {index} = 0; {index} < {kind.count}; ++{index}) {{",
                *("    " + line for line in lines), "}"]
    return emit(kind, member, offset)


def variant_switch(discriminant, alternatives):
    cases = []
    for index, lines in enumerate(alternatives):
        if lines:
            cases.extend((f"case {index}: {{", *("    " + line for line in lines), "    break;", "}"))
    return [f"switch ({discriminant}) {{", *("    " + line for line in cases), "}"] if cases else []


def copy_record_from_cells(record, native, base, *, text=None, cleanup=()):
    def set_member(kind, field, offset, *, accessor=False, duration_type=None, time_point_type=None,
                   complex_component=None):
        if kind in BORROWED_TEXT_PAYLOADS:
            if text is None:
                raise ValueError("C++ text argument requires a borrowed text slot")
            native = BORROWED_TEXT_PAYLOADS[kind]
            return [
                f"if (y_ffi_borrow_text(memory[{base} + {offset}], 0, &{text}) != 1)"
                f" {{ {' '.join(cleanup)} return -1; }}",
                f"{field} = {native}(static_cast<const char *>({text}.data), {text}.size);",
            ]
        lines = []
        value = scalar_argument(kind, f"memory[{base} + {offset}]", "field", lines)
        if duration_type is not None:
            value = f"{duration_type}{{{value}}}"
        if time_point_type is not None:
            value = f"{time_point_type}{{{value}}}"
        if complex_component is not None:
            # ISO C stores the real and imaginary components as two consecutive elements.
            lines.extend((
                f"{native_type(kind)} component = {value};",
                f"memcpy((unsigned char *)&({field}) + {complex_component} * sizeof(component), "
                "&component, sizeof(component));",
            ))
        else:
            lines.append(f"{field}({value});" if accessor else f"{field} = {value};")
        return ["{", *("    " + line for line in lines), "}"] if len(lines) > 1 else lines

    def fill_optional(kind, field, offset, visit_payload):
        return [
            f"if (memory[{base} + {offset}]) {{",
            f"    {field}.emplace();",
            *("    " + line for line in visit_payload(f"{field}.value()")),
            "} else {",
            f"    {field}.reset();",
            "}",
        ]

    def fill_variant(kind, field, offset, alternatives):
        if kind.expected:
            error_type = native_type(kind.fields[2][0])
            initialize = [f"{field} = {kind.native_type}{{}};",
                          f"{field} = std::unexpected<{error_type}>{{{error_type}{{}}}};"]
            return variant_switch(f"!memory[{base} + {offset}]", (
                [init, *lines] for init, lines in zip(initialize, alternatives, strict=True)
            ))
        return variant_switch(f"memory[{base} + {offset}]", (
            [f"{field}.emplace<{index}>();", *lines] for index, lines in enumerate(alternatives)
        ))

    return record_operations(record, set_member, optional=fill_optional, variant=fill_variant,
                             member=native, native_members=True)


def _owned_cpp_text(value, kind):
    data = f"{value}.data()"
    if text_base(kind) == "std_u8string":
        data = f"reinterpret_cast<const char *>({data})"
    return f"y_owned_text_from_utf8({data}, {value}.size())"


def copy_record_to_cells(record, native, base):
    def read_member(kind, field, offset, *, accessor=False, duration_type=None, time_point_type=None,
                    complex_component=None):
        if kind in OWNED_TEXT_PAYLOADS:
            return [f"memory[{base} + {offset}] = {_owned_cpp_text(field, kind)};"]
        if isinstance(kind, ForeignOwnedBytes):
            return [f"memory[{base} + {offset}] = y_buffer_from_bytes({field}.data(), {field}.size());"]
        if accessor:
            field += "()"
        if time_point_type is not None:
            field += ".time_since_epoch()"
        if duration_type is not None:
            field += ".count()"
        lines = []
        if complex_component is not None:
            lines.extend((
                f"{native_type(kind)} component;",
                f"memcpy(&component, (const unsigned char *)&({field}) + {complex_component} * sizeof(component), "
                "sizeof(component));",
            ))
            field = "component"
        lines.extend(scalar_result(kind, field, f"memory[{base} + {offset}]", "field"))
        return ["{", *("    " + line for line in lines), "}"] if len(lines) > 1 else lines

    def copy_optional(kind, field, offset, visit_payload):
        return [
            f"memory[{base} + {offset}] = {field}.has_value();",
            f"if ({field}.has_value()) {{",
            *("    " + line for line in visit_payload(f"{field}.value()")),
            "} else {",
            f"    memset(memory + {base} + {offset} + 1, 0, {kind.width - 1} * sizeof(*memory));",
            "}",
        ]

    def copy_variant(kind, field, offset, alternatives):
        discriminant = f"memory[{base} + {offset}]"
        if kind.expected:
            state = f"{field}.has_value()"
            active = "!" + discriminant
        else:
            state = f"{field}.valueless_by_exception() ? -1 : (int64_t){field}.index()"
            active = discriminant
        return [
            f"{discriminant} = {state};",
            f"memset(memory + {base} + {offset} + 1, 0, {kind.width - 1} * sizeof(*memory));",
            *variant_switch(active, alternatives),
        ]

    return record_operations(record, read_member, optional=copy_optional, variant=copy_variant,
                             member=native, native_members=True)


def named_type_assertions(call):
    lines = []
    for kind in call.named_scalars:
        native = kind.native_type
        width = f"sizeof({native}) == sizeof({SCALARS[kind.scalar]})"
        sign = f"((({native})-1 < ({native})0) == {int(kind.scalar.startswith('i'))})"
        message = f'"Y foreign scalar representation mismatch for {native} ({kind.scalar})"'
        if call.language == "cpp":
            integer = f"(std::is_integral_v<{native}> && !std::is_same_v<{native}, bool>)"
            enumeration = f"(std::is_enum_v<{native}> && !std::is_convertible_v<{native}, int>)"
            lines.append(f"static_assert(({integer} || {enumeration}) && {width} && {sign}, {message});")
        else:
            # Integer promotion works for C enum types even when _Generic matches their names separately.
            integer = f"((({native})2 | ({native})1) == 3)"
            lines.append(f"_Static_assert({integer} && {width} && {sign}, {message});")
    layouts = dict.fromkeys(layout for record in call.records for layout in record.nested_records())
    for record in layouts:
        native = record.native_type
        if record.c_complex:
            continue
        if record.optional:
            element = native_type(record.fields[1][0])
            lines.append(f'static_assert(std::is_same_v<{native}::value_type, {element}>,'
                         f' "Y foreign std::optional element type mismatch for {native}");')
            continue
        if record.complex:
            element = native_type(record.fields[0][0])
            lines.append(f'static_assert(std::is_same_v<{native}::value_type, {element}>,'
                         f' "Y foreign std::complex element type mismatch for {native}");')
            continue
        if record.duration:
            representation = native_type(record.fields[0][0])
            rep = f"{native}::rep"
            same_type = f"std::is_same_v<{rep}, {representation}>"
            same_integer = (f"std::is_integral_v<{rep}> && std::is_integral_v<{representation}> && "
                            f"!std::is_same_v<{rep}, bool> && !std::is_same_v<{representation}, bool> && "
                            f"sizeof({rep}) == sizeof({representation}) && "
                            f"std::is_signed_v<{rep}> == std::is_signed_v<{representation}>")
            lines.append(f'static_assert({same_type} || ({same_integer}),'
                         f' "Y foreign std::chrono::duration representation mismatch for {native}");')
            continue
        if record.time_point:
            duration = native_type(record.fields[0][0])
            lines.append(f'static_assert(std::is_same_v<{native}::duration, {duration}>,'
                         f' "Y foreign std::chrono::time_point duration mismatch for {native}");')
            continue
        if record.bitset:
            extent = record.fields[0][0].count
            lines.append(f'static_assert({native}{{}}.size() == {extent},'
                         f' "Y foreign std::bitset length mismatch for {native}");')
            continue
        if record.tuple_like:
            lines.append(f'static_assert(std::tuple_size_v<{native}> == {len(record.fields)},'
                         f' "Y foreign tuple arity mismatch for {native}");')
            for index, (kind, field) in enumerate(record.fields):
                lines.append(f'static_assert(std::is_same_v<std::tuple_element_t<{index}, {native}>, {native_type(kind)}>,'
                             f' "Y foreign tuple field type mismatch for {native}.{field}");')
            continue
        if record.variant:
            lines.append(f'static_assert(std::variant_size_v<{native}> == {len(record.fields) - 1},'
                         f' "Y foreign variant arity mismatch for {native}");')
            for index, (kind, field) in enumerate(record.fields[1:]):
                lines.append(f'static_assert(std::is_same_v<std::variant_alternative_t<{index}, {native}>, '
                             f'{native_type(kind)}>, "Y foreign variant field type mismatch for {native}.{field}");')
            continue
        if record.expected:
            for member, (kind, _) in zip(("value_type", "error_type"), record.fields[1:], strict=True):
                payload = "void" if member == "value_type" and record.expected_void else native_type(kind)
                lines.append(f'static_assert(std::is_same_v<{native}::{member}, {payload}>,'
                             f' "Y foreign std::expected payload type mismatch for {native}::{member}");')
            continue
        if call.language == "cpp":
            lines.append(f'static_assert(std::is_aggregate_v<{native}> &&'
                         f' std::is_trivially_copyable_v<{native}>,'
                         f' "Y foreign record {native} must be a trivially copyable aggregate");')
        for kind, field in record.fields:
            access = f"(({native} *)0)->{field}"
            if isinstance(kind, ForeignArray):
                item = native_type(kind.item)
                expected = f"std::array<{item}, {kind.count}>" if kind.standard else f"{item}[{kind.count}]"
                pointer = f"{item} (*)[{kind.count}]"
            else:
                expected = native_type(kind)
                pointer = f"{expected} *"
            message = f'"Y foreign record field type mismatch for {native}.{field}"'
            if call.language == "cpp":
                lines.append(f"static_assert(std::is_same_v<decltype({access}), {expected}>, {message});")
            elif not isinstance(kind, ForeignBitField):
                lines.append(f"_Static_assert(_Generic(&{access}, {pointer}: 1, default: 0), {message});")
            if isinstance(kind, ForeignBitField):
                assert_name = "static_assert" if call.language == "cpp" else "_Static_assert"
                lines.append(f"{assert_name}(sizeof({expected}) >= {(kind.bits + 7) // 8}, {message});")
    return lines


def variable_type_assertion(call, target):
    reading = call.reads_variable
    kind = native_type(call.result if reading else call.parameters[-1])
    message = f'"Y foreign variable type or const qualification mismatch for {call.symbol}"'
    if call.language == "cpp":
        actual = f"decltype({target})"
        if reading:
            actual = f"std::remove_const_t<{actual}>"
        member = f"std::is_member_object_pointer_v<decltype(&{target})> && " if call.operation in _FIELD_OPERATIONS else ""
        return f"static_assert({member}std::is_same_v<{actual}, {kind}>, {message});"
    if reading:
        return f"_Static_assert(_Generic(({target}), {kind}: 1, default: 0), {message});"
    return f"_Static_assert(_Generic(&{target}, {kind} *: 1, default: 0), {message});"


def callback_trampoline(kind, name):
    arguments = [f"{native_type(field)} arg_{index}" for index, field in enumerate(kind.parameters)]
    code = []
    if kind.is_functor:
        key = "key"
        arguments.insert(0, "const void *key")
    else:
        key = f"&{name}_key"
        code.append(f"static char {name}_key;")
    parameters = ", ".join(arguments) or "void"
    code.append(f"static {native_type(kind.result)} {name}({parameters}) {{")
    body = []
    if kind.parameters:
        body.append(f"int64_t cells[{len(kind.parameters)}];")
        for index, field in enumerate(kind.parameters):
            if field == "real32":
                body.append(f"cells[{index}] = y_ffi_callback_widen(arg_{index});")
            else:
                body.extend(scalar_result(CALLBACK_REALS.get(field, field), f"arg_{index}",
                                          f"cells[{index}]", str(index)))
        context = f"cells, {len(kind.parameters)}"
    else:
        context = "NULL, 0"
    expression = f"y_ffi_invoke_callback({key}, {context})"
    if kind.is_functor:
        body.extend(("int64_t callback_result;",
                     f"if (!y_ffi_try_invoke_callback({key}, {context}, &callback_result))",
                     '    throw std::logic_error("Y callback is inactive on this thread");'))
        expression = "callback_result"
    if kind.result == "void":
        body.append(f"(void){expression};")
    elif kind.result == "real32":
        body.append(f"return y_ffi_callback_narrow({expression});")
    else:
        body.append(f"int64_t result = {expression};")
        returned = CALLBACK_REALS.get(kind.result, kind.result)
        if condition := scalar_range_test(returned, "result"):
            body.append(f"if ({condition}) y_ffi_bad_callback_result({key});")
        converted = scalar_argument(returned, "result", "callback", body)
        body.append(f"return {converted};")
    code.extend("    " + line for line in body)
    return [*code, "}"]


def callback_functor(kind, name, setup):
    value_type = native_type(kind).removesuffix(" const &")
    formals = ", ".join(f"{native_type(field)} arg_{index}" for index, field in enumerate(kind.parameters))
    actuals = ", ".join(("key.get()", *(f"arg_{index}" for index in range(len(kind.parameters)))))
    setup.extend((f"auto {name}_key = std::make_shared<char>();",
                  f"{value_type} {name} = [key = {name}_key]({formals}) {{",
                  f"    return {name}_invoke({actuals});",
                  "};"))
    return f"{name}_key.get()"


def copy_elements_from_cells(element, array, address, count):
    target = f"{array}[cell]"
    if isinstance(element, ForeignRecord):
        lines = copy_record_from_cells(element, target, f"{address} + cell * {element.width}")
    else:
        lines = []
        value = scalar_argument(element, f"memory[{address} + cell]", "element", lines)
        lines.append(f"{target} = {value};")
    return [f"for (size_t cell = 0; cell < {count}; ++cell) {{",
            *("    " + line for line in lines), "}"]


def copy_elements_to_cells(element, array, address, count):
    value = f"{array}[cell]"
    if isinstance(element, ForeignRecord):
        lines = copy_record_to_cells(element, value, f"{address} + cell * {element.width}")
    else:
        lines = scalar_result(element, value, f"memory[{address} + cell]", "element")
    return [f"for (size_t cell = 0; cell < {count}; ++cell) {{",
            *("    " + line for line in lines), "}"]


def container_argument(kind, index, setup, references):
    name = f"container_value_{index}"
    address = f"container_address_{index}"
    count = f"container_count_{index}"
    value_type = _container_native_type(kind)
    setup.extend((f"const int64_t {address} = args[{index}];",
                  f"const size_t {count} = (size_t)args[{index + 1}];"))
    if kind.length is None:
        setup.append(f"{value_type} {name};")
        initialize, value, address_of = f"{name}.resize({count});", name, f"&{name}"
    else:
        setup.append(f"std::unique_ptr<{value_type}> {name};")
        initialize = f"{name} = std::make_unique<{value_type}>();"
        value, address_of = f"(*{name})", f"{name}.get()"
    copy = [initialize, *copy_elements_from_cells(kind.element, value, address, count)]
    if not kind.reference:
        setup.extend(copy)
        return f"std::move({value})"
    pointer = f"container_ref_{index}"
    setup.append(f"{value_type} *{pointer} = nullptr;")
    for previous, prior in references:
        if kind.shares_storage_with(prior):
            setup.append(f"if ({address} == container_address_{previous} && {count} == container_count_{previous})"
                         f" {pointer} = container_ref_{previous};")
    references.append((index, kind))
    setup.extend((f"if (!{pointer}) {{", *("    " + line for line in copy), f"    {pointer} = {address_of};", "}"))
    return f"*{pointer}"


def container_writeback(kind, index):
    value = f"(*container_ref_{index})"
    return copy_elements_to_cells(kind.element, value, f"container_address_{index}", f"container_count_{index}")


def copy_sequence_result(kind, expression):
    copy = copy_elements_to_cells(kind.element, "returned", "output_base", "returned.size()")
    return [
        f"const auto &returned = {expression};",
        "if (returned.size() > output_capacity) {",
        "    *result = -2;",
        "} else {",
        *("    " + line for line in copy),
        "    *result = (int64_t)returned.size();",
        "}",
    ]


def mutable_text_argument(kind, index, name, objects, result_checks, writeback, cleanup, earlier):
    base = text_base(kind)
    reference = f"text_ref_{index}"
    capacity = f"(size_t)args[{index + 1}]"
    objects.append(f"auto *{reference} = &{name};")
    for previous, previous_kind in earlier:
        if previous_kind == kind:
            objects.append(f"if (args[{index}] == args[{previous}] && args[{index + 1}] == args[{previous + 1}])"
                           f" {reference} = text_ref_{previous};")
    earlier.append((index, kind))
    slots = f"text_slots_{index}"
    staged = f"text_output_{index}"
    length = f"text_length_{index}"
    data = f"{reference}->data()"
    if base == "std_u8string":
        data = f"reinterpret_cast<const char *>({data})"
    size = f"{reference}->size()"
    decode = f"y_ffi_decode_{text_encoding(kind)}"
    release = " ".join(cleanup)
    result_checks.extend((
        f"const size_t {slots} = {size} < {capacity} ? {size} + 1 : {capacity};",
        f"std::unique_ptr<int64_t[]> {staged}(new (std::nothrow) int64_t[{slots}]);",
        f"if (!{staged}) {{ {release} return -7; }}",
        f"int64_t {length} = {size} ? {decode}({data}, {size}, {staged}.get(), {slots} - 1) : 0;",
        f"if ({length} < 0) {{ {release} return {length} == -1 ? -5 : {length} == -2 ? -6 : -7; }}",
        f"for (int64_t i = 0; i < {length}; ++i) {{",
        f"    if (!{staged}[i]) {{ {release} return -5; }}",
        "}",
        f"{staged}[{length}] = 0;",
    ))
    writeback.append(f"memcpy(memory + args[{index}], {staged}.get(), ((size_t){length} + 1) * sizeof(int64_t));")
    return f"*{reference}"


def native_wrapper(call, wrapper, *, from_header=False):
    if call.adopts_resource:
        kind = call.parameters[0]
        pointer = native_type(kind)
        expected = f"{_RESOURCE_ADOPTIONS[call.operation]} (*)({pointer})"
        release = f"{wrapper}_release"
        parent = "args[1]" if len(call.parameters) == 2 else "0"
        return [f'_Static_assert(_Generic(&{call.symbol}, {expected}: 1, default: 0), '
                f'"Y foreign release signature mismatch for {call.symbol}");',
                f"static void {release}(void *value) {{ (void){call.symbol}(({pointer})value); }}",
                f"static int {wrapper}(int64_t *memory, const int64_t *args, int64_t *result) {{",
                f"    *result = y_resource_adopt((void *)(uintptr_t)(uint64_t)args[0], {release}, {parent});",
                "    return 1;", "}"]
    arguments = []
    setup = []
    objects = []
    trampolines = []
    callback_setup = []
    callback_objects = []
    references = []
    buffers = []
    containers = []
    mutable_texts = []
    result_checks = []
    writeback = []
    transfers = []
    direct_text_count = sum(kind in TEXT_PARAMETERS for kind in call.parameters)
    text_count = direct_text_count + sum(_record_text(kind) in BORROWED_TEXT_PAYLOADS for kind in call.parameters)
    buffer_count = sum(isinstance(kind, ForeignBuffer) and not kind.packed for kind in call.parameters)
    packed_count = sum(isinstance(kind, ForeignBuffer) and kind.packed for kind in call.parameters)
    packed_index = 0
    cleanup = []
    if text_count:
        setup.append(f"YForeignText texts[{text_count}] = {{0}};")
        if direct_text_count:
            setup.append("int conversion;")
        release_texts = f"y_ffi_release_texts(texts, {text_count});"
        cleanup.append(release_texts)
    if buffer_count and call.language == "c":
        setup.append(f"void *owned_buffers[{buffer_count}] = {{0}};")
        cleanup.append(f"for (size_t i = 0; i < {buffer_count}; ++i) free(owned_buffers[i]);")
    if packed_count:
        zero = "{}" if call.language == "cpp" else "{0}"
        setup.append(f"YForeignBytes packed_buffers[{packed_count}] = {zero};")
        cleanup.append(f"y_release_foreign_bytes(packed_buffers, {packed_count});")
    if call.has_callbacks:
        condition = "if (callbacks_active) " if call.has_callback_functors else ""
        cleanup.insert(0, condition + "y_ffi_pop_callbacks(&callbacks[0]);")
    text_index = 0
    for index, kind in call.parameter_slots():
        if index == 0 and call.has_receiver:
            continue
        argument = f"args[{index}]"
        record_text = None
        if _record_text(kind) in BORROWED_TEXT_PAYLOADS:
            record_text = f"texts[{text_index}]"
            text_index += 1
        if isinstance(kind, ForeignRecord):
            name = f"record_{index}"
            initial = "{}" if call.language == "cpp" else "{0}"
            objects.append(f"{kind.native_type} {name} = {initial};")
            objects.extend(copy_record_from_cells(kind, name, argument, text=record_text, cleanup=cleanup))
            arguments.append(f"std::move({name})" if record_text else name)
        elif isinstance(kind, ForeignObjectReference):
            reference = f"*reinterpret_cast<{kind.pointer_type}>(static_cast<uintptr_t>({argument}))"
            arguments.append(f"std::move({reference})" if kind.rvalue else reference)
        elif isinstance(kind, ForeignSharedPointer):
            pointer = f"shared_pointer_{index}"
            const = "" if kind.writable else "const "
            objects.append(f"auto {pointer} = reinterpret_cast<{const}{kind.value_type} *>"
                           f"(static_cast<uintptr_t>({argument}));")
            if kind.writable:
                arguments.append(f"*{pointer}")
            else:
                empty = f"empty_shared_pointer_{index}"
                objects.append(f"const {kind.value_type} {empty}{{}};")
                arguments.append(f"{pointer} ? *{pointer} : {empty}")
        elif isinstance(kind, ForeignCallback):
            name = f"{wrapper}_cb_{index}"
            slot = len(callback_setup)
            if kind.is_functor:
                trampolines.extend(callback_trampoline(kind, name + "_invoke"))
                key = callback_functor(kind, name, callback_objects)
            else:
                trampolines.extend(callback_trampoline(kind, name))
                key = f"&{name}_key"
            callback_setup.append(f"y_ffi_push_callback(&callbacks[{slot}], {key}, memory, {argument});")
            arguments.append(name)
        elif isinstance(kind, ForeignUniquePointer):
            owner = f"transferred_{index}"
            address = f"transfer_address_{index}"
            holder_type = f"std::unique_ptr<{kind.native_type}>" if kind.preserve_owner else kind.native_type
            objects.extend((f"const int64_t {address} = {argument};", f"{holder_type} {owner};"))
            pointer = scalar_argument(kind.target, f"memory[{address}]", str(index), objects)
            transfers.extend((f"{owner}.reset({pointer});", f"memory[{address}] = 0;"))
            value = f"*{owner}" if kind.preserve_owner else owner
            arguments.append(f"std::move({value})")
        elif isinstance(kind, ForeignReference):
            target_kind = kind.target
            native = native_type(target_kind)
            initial = "{}" if call.language == "cpp" else "{0}"
            pointer = f"ref_ptr_{index}"
            address = f"ref_address_{index}"
            objects.append(f"const int64_t {address} = {argument};")
            objects.extend((f"{native} ref_value_{index} = {initial};",
                            f"{native} *{pointer} = &ref_value_{index};"))
            for previous, previous_kind in references:
                if previous_kind == target_kind:
                    objects.append(f"if ({address} == ref_address_{previous}) {pointer} = ref_ptr_{previous};")
            references.append((index, target_kind))
            if isinstance(target_kind, ForeignRecord):
                if kind.reads_initial:
                    objects.extend(copy_record_from_cells(target_kind, f"(*{pointer})", address,
                                                          text=record_text, cleanup=cleanup))
                if not kind.readonly:
                    writeback.extend(copy_record_to_cells(target_kind, f"(*{pointer})", address))
            else:
                if kind.reads_initial:
                    value = scalar_argument(target_kind, f"memory[{address}]", f"ref_{index}", objects)
                    objects.append(f"*{pointer} = {value};")
                if not kind.readonly:
                    writeback.extend(scalar_result(target_kind, f"*{pointer}", f"memory[{address}]", f"ref_{index}"))
            arguments.append(f"*{pointer}" if kind.is_cpp else pointer)
        elif isinstance(kind, ForeignBuffer) and kind.packed:
            bound = f"packed_buffers[{packed_index}]"
            packed_index += 1
            status = f"packed_status_{index}"
            objects.append(f"const int {status} = y_borrow_foreign_bytes(memory + {argument}, "
                           f"{int(not kind.readonly)}, &{bound});")
            objects.append(f"if ({status} != 1) {{ {' '.join(cleanup)} return {status} < 0 ? -9 : -8; }}")
            element = native_type(kind.element)
            qualifier = "const " if kind.readonly else ""
            pointer, count = f"({qualifier}{element} *){bound}.data", f"{bound}.size"
            if kind.reference:
                view = f"span_view_{index}"
                objects.append(f"{native_type(replace(kind, reference=False))} {view}({pointer}, {count});")
                arguments.append(view)
            elif kind.cpp_span:
                arguments.append(f"{native_type(kind)}({pointer}, {count})")
            else:
                arguments.extend((pointer, f"({native_type(kind.count_type)}){count}"))
        elif isinstance(kind, ForeignBuffer):
            native = native_type(kind.element)
            address = f"buffer_address_{index}"
            count = f"buffer_count_{index}"
            pointer = f"buffer_{index}"
            objects.extend((f"const int64_t {address} = {argument};",
                            f"const size_t {count} = (size_t)args[{index + 1}];",
                            f"{native} *{pointer} = NULL;"))
            for previous, previous_kind in buffers:
                if previous_kind == kind.element:
                    objects.append(f"if ({address} == buffer_address_{previous}"
                                   f" && {count} == buffer_count_{previous}) {pointer} = buffer_{previous};")
            if call.language == "cpp":
                owner = f"owned_buffer_{index}"
                objects.extend((f"std::unique_ptr<{native}[]> {owner};",
                                f"if (!{pointer}) {{",
                                f"    {owner}.reset(new (std::nothrow) {native}[{count} ? {count} : 1]{{}});",
                                f"    {pointer} = {owner}.get();", "}"))
            else:
                owner = f"owned_buffers[{len(buffers)}]"
                objects.extend((f"if (!{pointer}) {{",
                                f"    {owner} = calloc({count} ? {count} : 1, sizeof({native}));",
                                f"    {pointer} = {owner};", "}"))
            buffers.append((index, kind.element))
            objects.append(f"if (!{pointer}) {{ {' '.join(cleanup)} return -3; }}")
            if kind.reads_initial:
                objects.extend(copy_elements_from_cells(kind.element, pointer, address, count))
            if not kind.readonly:
                writeback.extend(copy_elements_to_cells(kind.element, pointer, address, count))
            if kind.reference:
                view = f"span_view_{index}"
                objects.append(f"{native_type(replace(kind, reference=False))} {view}({pointer}, {count});")
                arguments.append(view)
            elif kind.cpp_span:
                arguments.append(f"{native_type(kind)}({pointer}, {count})")
            else:
                arguments.extend((pointer, f"({native_type(kind.count_type)}){count}"))
        elif isinstance(kind, ForeignContainer):
            arguments.append(container_argument(kind, index, objects, containers))
            if kind.writable:
                if kind.length is None:
                    result_checks.append(f"if (container_ref_{index}->size() != container_count_{index})"
                                         f" {{ {' '.join(cleanup)} return -4; }}")
                writeback.extend(container_writeback(kind, index))
        elif kind in SPANS:
            arguments.extend((f"memory + {argument}", f"(size_t)args[{index + 1}]"))
        elif kind in TEXT_PARAMETERS:
            literal = kind in LITERAL_TEXT_PARAMETERS
            kind = LITERAL_TEXT_PARAMETERS.get(kind, kind)
            text = f"texts[{text_index}]"
            text_index += 1
            reject_nul = int(kind in {"cstr", "wcstr"})
            encoding = text_encoding(kind)
            encode = f"y_ffi_encode_{encoding}"
            pointer = f"(const {'wchar_t' if encoding == 'wide' else 'char'} *){text}.data"
            count = f"(size_t)args[{index + 1}]"
            if kind in MUTABLE_TEXT:
                capacity, count = count, f"text_input_{index}"
                setup.extend((
                    f"if (!{capacity}) {{ {release_texts} return -6; }}",
                    f"size_t {count} = 0;",
                    f"while ({count} < {capacity} && memory[{argument} + {count}]) ++{count};",
                ))
            encode_input = f"conversion = {encode}(memory + {argument}, {count}, {reject_nul}, &{text});"
            if literal:
                setup.append(f"if (args[{index + 1}] == -1) "
                             f"conversion = y_ffi_borrow_text({argument}, {reject_nul}, &{text});")
                encode_input = "else " + encode_input
            setup.extend((encode_input, f"if (conversion != 1) {{ {release_texts} return conversion; }}"))
            base = text_base(kind)
            view_type = _CPP_VIEWS.get(kind.removesuffix("_ref"))
            size = f"{text}.size"
            if base in _FIXED_TEXT_UNITS:
                _, unit, _ = _FIXED_TEXT_UNITS[base]
                name = f"text_value_{index}"
                native = _CPP_OWNING_TEXT[base]
                objects.extend((f"{native} {name}({text}.size, {unit}{{}});",
                                f"memcpy({name}.data(), {text}.data, {text}.size * sizeof({unit}));"))
                if view_type:
                    pointer, size = f"{name}.data()", f"{name}.size()"
                elif kind not in MUTABLE_TEXT:
                    arguments.append(name if kind.endswith("_ref") else f"std::move({name})")
            elif kind in _CPP_STRINGS:
                name = f"text_value_{index}"
                native = _CPP_OWNING_TEXT[base]
                objects.append(f"{native} {name}({pointer}, {text}.size);")
                if kind not in MUTABLE_TEXT:
                    arguments.append(name if kind.endswith("_ref") else f"std::move({name})")
            elif not view_type:
                arguments.append(pointer)
                if kind in {"utf8", "wide_span"}:
                    arguments.append(f"{text}.size")
            if view_type:
                if kind in _CPP_VIEW_REFS:
                    name = f"text_view_{index}"
                    objects.append(f"{view_type} {name}({pointer}, {size});")
                    arguments.append(name)
                else:
                    arguments.append(f"{view_type}({pointer}, {size})")
            if kind in MUTABLE_TEXT:
                arguments.append(mutable_text_argument(kind, index, name, objects, result_checks, writeback,
                                                       cleanup, mutable_texts))
        else:
            arguments.append(scalar_argument(kind, argument, str(index), setup))
    if callback_setup:
        setup.append(f"YForeignCallbackScope callbacks[{len(callback_setup)}];")
        if callback_objects:
            setup.append("bool callbacks_active = false;")
            objects[:0] = [*callback_objects, *callback_setup, "callbacks_active = true;"]
        else:
            setup.extend(callback_setup)
    record = call.record_result
    if call.sized_result:
        setup.extend((f"const int64_t output_base = args[{call.arity - 2}];",
                      f"const size_t output_capacity = (size_t)args[{call.arity - 1}];"))
    elif record:
        setup.append(f"const int64_t output_base = args[{call.arity - 1}];")
    target = "::" + call.symbol if call.language == "cpp" else call.symbol
    expected = f"{native_type(call.result)} (*)({native_parameters(call)})"
    arguments = ", ".join(arguments)
    if call.operation == "get":
        expression = target
    elif call.operation == "set":
        expression = f"{target} = {arguments}"
    elif call.operation:
        expression = cpp_object_expression(call, arguments)
    else:
        if from_header and call.language == "cpp":
            target = f"static_cast<{expected}>(&{target})"
        expression = f"{target}({arguments})"
    objects.extend(transfers)
    if (result_checks or writeback) and call.result != "void":
        objects.append(f"{native_type(call.result)} native_value = {expression};")
        objects.extend(result_checks)
        if not call.owned_text_result:
            objects.extend(writeback)
            writeback = []
        expression = "native_value"
        result_checks = []
    if call.result == "void":
        body = [f"{expression};", *result_checks, *writeback, "*result = 0;"]
    elif call.owned_text_result:
        kind = OWNED_TEXT_RESULTS[call.result]
        body = [f"{TEXT_RESULTS[kind]} returned = {expression};"]
        if kind in _C_TEXT_RESULTS:
            body.append("*result = returned ? y_owned_text_from_utf8(returned, strlen(returned)) : -1;")
        else:
            body.append(f"*result = {_owned_cpp_text('returned', kind)};")
        if writeback:
            body.extend(("if (*result >= 0) {", *("    " + line for line in writeback), "}"))
    elif call.owned_byte_result:
        body = [f"{native_type(call.result)} returned = {expression};",
                "*result = y_buffer_from_bytes(returned.data(), returned.size());"]
    elif call.text_result:
        output = "memory + output_base, output_capacity"
        body = [f"{TEXT_RESULTS[call.result]} returned = {expression};"]
        encoding = text_encoding(call.result)
        decode = f"y_ffi_decode_{encoding}"
        if call.result in _C_TEXT_RESULTS:
            length = "wcslen" if encoding == "wide" else "strlen"
            body.append(f"*result = returned ? {decode}(returned, {length}(returned), {output}) : -1;")
        else:
            data = "returned.data()"
            if text_base(call.result) == "std_u8string":
                data = f"reinterpret_cast<const char *>({data})"
            body.append(f"*result = returned.empty() ? 0 :"
                        f" {decode}({data}, returned.size(), {output});")
    elif record:
        body = [f"{native_type(call.result)} returned = {expression};"]
        body.extend(copy_record_to_cells(record, "returned", "output_base"))
        body.append(f"*result = {record.width};")
    elif call.sequence_result:
        body = copy_sequence_result(call.result, expression)
    elif isinstance(call.result, ForeignReference):
        body = scalar_result(call.result.target, expression, "*result", "0")
    else:
        body = scalar_result(call.result, expression, "*result", "0")
    body = [*objects, *body, *cleanup, "return 1;"]
    params = "int64_t *memory, const int64_t *args, int64_t *result"
    lines = [*named_type_assertions(call), *trampolines]
    if call.accesses_variable:
        lines.append(variable_type_assertion(call, target))
    if call.language == "cpp":
        signature = f'extern "C" int {wrapper}({params})'
        return [
            *lines, signature + " {", *("    " + line for line in setup), "    try {",
            *("        " + line for line in body),
            "    } catch (const std::exception &error) {",
            f'        y_ffi_save_exception("{call.symbol}", error.what());',
            "    } catch (...) {",
            f'        y_ffi_save_exception("{call.symbol}", "");',
            "    }", *("    " + line for line in cleanup), "    return 0;", "}",
        ]
    signature = f"static int {wrapper}({params})"
    if from_header and not call.accesses_variable:
        lines.append(f'_Static_assert(_Generic(&{target}, {expected}: 1, default: 0), '
                     f'"Y foreign signature mismatch for {call.symbol}");')
    return [*lines, signature + " {", *("    " + line for line in [*setup, *body]), "}"]


def located_native_wrapper(call, wrapper, *, from_header, location=None):
    lines = native_wrapper(call, wrapper, from_header=from_header)
    if location is None:
        return lines
    path, line = location
    source = json.dumps(path.replace("\\", "/"), ensure_ascii=False)
    located = [f"#line {line} {source}", lines[0]]
    for statement in lines[1:]:
        located.extend((f"#line {line}", statement))
    return [*located, '#line 1 "Y generated native adapter"']


def emit_cpp_imports(imports, headers=(), locations=None, *, constant_checks=()):
    lines = ["#include <stddef.h>", "#include <stdint.h>", "#include <string.h>", "#include <wchar.h>",
             "#include <cstdio>", "#include <exception>"]
    if any(call.uses_text for call in imports):
        lines.append('#include "native_foreign_text.h"')
    if any(call.has_packed_buffers or call.byte_result_type for call in imports):
        lines.append('#include "native_foreign_buffer.h"')
    if any(call.has_callbacks for call in imports):
        lines.extend(('#include "native_foreign_callback.h"', '#include <limits.h>'))
    if any(call.uses_real32_cells for call in imports):
        lines.append('#include "native_foreign_numeric.h"')
    containers = set().union(*(call.container_templates for call in imports))
    uses_arrays = "array" in containers
    uses_functors = any(call.has_callback_functors for call in imports)
    takes_ownership = any(isinstance(kind, ForeignUniquePointer) for call in imports for kind in call.parameters)
    uses_shared_pointers = any(isinstance(kind, ForeignSharedPointer)
                               for call in imports for kind in (call.result, *call.parameters))
    if uses_functors:
        lines.extend(('#include <functional>', '#include <stdexcept>'))
    if uses_arrays or uses_functors or takes_ownership or uses_shared_pointers or any(
            call.has_buffers or call.has_mutable_text or isinstance(call.result, _NATIVE_HANDLES) for call in imports):
        lines.append('#include <memory>')
    if any(call.has_buffers or call.has_mutable_text for call in imports):
        lines.append('#include <new>')
    if any(isinstance(kind, ForeignArray) and kind.standard
           for call in imports for record in call.records for layout in record.nested_records()
           for kind, field in layout.fields):
        containers.add("array")
    lines.extend(f"#include <{name}>" for name in sorted(containers))
    if any(call.uses_cpp_spans for call in imports):
        lines.append('#include <span>')
    if any(layout.optional for call in imports for record in call.records for layout in record.nested_records()):
        lines.append('#include <optional>')
    if any(call.uses_cpp_expected for call in imports):
        lines.append('#include <expected>')
    if any(layout.tuple_like for call in imports for record in call.records for layout in record.nested_records()):
        lines.append('#include <tuple>')
    if (any("monostate" in call.value_types() for call in imports)
            or any(layout.variant for call in imports for record in call.records for layout in record.nested_records())):
        lines.append('#include <variant>')
    if any(layout.complex for call in imports for record in call.records for layout in record.nested_records()):
        lines.append('#include <complex>')
    if any(layout.duration or layout.time_point
           for call in imports for record in call.records for layout in record.nested_records()):
        lines.append('#include <chrono>')
    if any(layout.bitset for call in imports for record in call.records for layout in record.nested_records()):
        lines.append('#include <bitset>')
    fixed_units = {text_base(kind) for call in imports for kind in (call.result, *call.parameters)
                   if text_base(kind) in _FIXED_TEXT_UNITS}
    text_kinds = {_text_binding_kind(kind)
                  for call in imports for kind in (call.result, *call.parameters) if isinstance(kind, str)}
    if fixed_units or text_kinds & _CPP_STRINGS.keys():
        lines.append('#include <string>')
    if containers or takes_ownership or any(call.member_ref == "rvalue"
                          or any(isinstance(kind, ForeignObjectReference) and kind.rvalue for kind in call.parameters)
                          or any(_text_binding_kind(kind) in _CPP_STRINGS
                                 for kind in call.parameters) for call in imports):
        lines.append('#include <utility>')
    if text_kinds & (_CPP_VIEWS.keys() | _CPP_VIEW_REFS.keys()):
        lines.append('#include <string_view>')
    if any(call.records or call.named_scalars or call.accesses_variable for call in imports):
        lines.append('#include <type_traits>')
    for base in sorted(fixed_units):
        _, unit, size = _FIXED_TEXT_UNITS[base]
        lines.append(f'static_assert(sizeof({unit}) == {size}, "Y foreign text requires fixed-size C++ code units");')
    lines.extend([
        *headers,
        *constant_checks,
        "",
        "static thread_local char y_ffi_exception_message[768];",
        'extern "C" const char *y_ffi_cpp_exception(void) { return y_ffi_exception_message; }',
        "static void y_ffi_save_exception(const char *symbol, const char *detail) noexcept {",
        "    std::snprintf(y_ffi_exception_message, sizeof(y_ffi_exception_message),",
        '                  "C++ foreign function threw an exception in %.200s%s%.500s",',
        '                  symbol, *detail ? ": " : "", detail);',
        "    for (char *byte = y_ffi_exception_message; *byte; ++byte) {",
        "        if ((unsigned char)*byte < 32 || *byte == 127) *byte = ' ';",
        "    }",
        "}",
        "",
    ])
    if not headers:
        lines.extend(native_declaration(call) for call in imports)
    for call, wrapper in imports.items():
        location = locations.get(call) if locations is not None else None
        lines.extend(located_native_wrapper(call, wrapper, from_header=bool(headers), location=location))
    return "\n".join([*lines, ""])
