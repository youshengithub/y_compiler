"""Generate typed Y declarations for selected functions in C and C++ headers."""

from __future__ import annotations

from ast import literal_eval
from ctypes import (
    CDLL, CFUNCTYPE, POINTER, Structure, byref, c_char_p, c_int, c_longlong, c_uint, c_ulong, c_ulonglong, c_void_p,
)
from ctypes.util import find_library
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
from shutil import which
import subprocess
import sys

from .foreign import (
    AUTOMATIC_TEXT, BUFFER_COUNT_TYPES, LITERAL_TEXT_PARAMETERS, OWNED_BYTE_RESULT_PREFIXES, OWNED_TEXT_RESULTS,
    SCALARS, TEXT_RESULTS,
)
from .foreign_types import (
    BORROWED_TEXT_PAYLOADS, CALLBACK_REALS, C_COMPLEX_ELEMENTS, OWNED_TEXT_PAYLOADS, TEXT_RECORD_PAYLOADS,
    ForeignBitField, ForeignOwnedBytes, ForeignPointer, ForeignScalar,
    compact_native_names, cpp_name_parts, split_native_parts,
)
from .frontend.parser import _KEYWORDS
from .native import include_headers, macro_definitions
from .ir import I64_MAX, MEMORY_SIZE, REGISTERS, format_native_constant
from .pkg_config import split_defines


class _String(Structure):
    _fields_ = [("data", c_void_p), ("flags", c_uint)]


class _Cursor(Structure):
    _fields_ = [("kind", c_int), ("extra", c_int), ("data", c_void_p * 3)]


class _Type(Structure):
    _fields_ = [("kind", c_int), ("data", c_void_p * 2)]


class _UnsavedFile(Structure):
    _fields_ = [("name", c_char_p), ("contents", c_char_p), ("length", c_ulong)]


class _Location(Structure):
    _fields_ = [("data", c_void_p * 2), ("extra", c_uint)]


_Visitor = CFUNCTYPE(c_uint, _Cursor, _Cursor, c_void_p)
# Cursor and type values are part of the public clang-c/Index.h ABI.
_STRUCT, _UNION, _FIELD, _FUNCTION, _NAMESPACE, _LINKAGE, _BASE = 2, 3, 6, 8, 22, 23, 44
_ENUM_DECL, _ENUM_CONSTANT, _TYPEDEF, _TYPE_ALIAS = 5, 7, 20, 36
_METHOD, _CONSTRUCTOR, _DESTRUCTOR = 21, 24, 25
_VARIABLE, _DECL_REFERENCE = 9, 101
_UNEXPOSED_EXPRESSION, _STRING_LITERAL, _PAREN_EXPRESSION = 100, 109, 111
_CONSTANT_ARRAY = 112
_CLASSES = frozenset((_STRUCT, _UNION, 4))
_MEMBERS = frozenset((_METHOD, _CONSTRUCTOR, _DESTRUCTOR))
_TYPE_SCOPES = frozenset((_STRUCT, _UNION, 4, 5, _NAMESPACE, 31, 32))
_POINTER, _LVALUE, _RVALUE, _NO_PROTOTYPE, _PROTOTYPE = 101, 103, 104, 110, 111
_COMPLEX, _RECORD, _ENUM, _FIXED_ARRAY = 100, 105, 106, 112
_UNSIGNED_INTEGER_KINDS = frozenset(range(4, 13))
_SIGNED_INTEGER_KINDS = frozenset(range(13, 20))
_BREAK, _CONTINUE, _RECURSE = 0, 1, 2
_COMPONENT = r"[A-Za-z_][A-Za-z0-9_]*"
_SYMBOL = re.compile(rf"{_COMPONENT}(?:::{_COMPONENT})*(?:::~{_COMPONENT})?")
_CONSTANT_SYMBOL = re.compile(rf"{_COMPONENT}(?:::{_COMPONENT})*")
_PREFIX = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_PROBE_NAMESPACE = "yc_binding_probes"
_CPP_SIGNATURE = re.compile(r"[A-Za-z_][A-Za-z0-9_:<>,*&()\[\]+\- ]*")
_FUNCTION_POINTER = re.compile(r"\(\s*(?:[^()]+::\s*)?\*\s*\)")
_CPP_CONTAINER = re.compile(r"std::(array|vector|deque|span)<(.+)>")
_CPP_FUNCTOR = re.compile(r"std::(?:__1::)?function<.+>")
_CPP_STRING = re.compile(r"std::(basic_string|basic_string_view)<(.+)>")
_CPP_VALUE = re.compile(r"std::(optional|pair|tuple|variant|expected|complex|bitset|chrono::duration|chrono::time_point)<(.+)>")
_CPP_SMART_POINTER = re.compile(r"std::(unique_ptr|shared_ptr)<(.+)>")
_STD_NAMESPACE = re.compile(r"std::__(?:1|cxx11|ndk1)::")
_TEXT_UNITS = {"char": "std_string", "wchar_t": "std_wstring", "char8_t": "std_u8string",
               "char16_t": "std_u16string", "char32_t": "std_u32string"}
_C_STRING_TYPES = {"char": "cstr", "wchar_t": "wcstr"}
_TEXT_BINDINGS = frozenset(base + suffix for base in _TEXT_UNITS.values()
                           for suffix in ("", "_ref", "_mut", "_view", "_view_ref"))
_SCALAR_BINDINGS = (
    {native: y for y, native in SCALARS.items()}
    | {name: name for name in ("size_t", "ptrdiff_t", "intptr_t", "uintptr_t", "wchar_t", "wint_t")}
    | {"signed char": "i8", "unsigned char": "u8", "_Bool": "bool", "float": "real32",
       "double": "real", "void": "void", "void *": "ptr"}
)
_VARIADIC_TYPES = (set(SCALARS) | set(_SCALAR_BINDINGS.values())
                   | {"cstr", "wcstr", "auto_cstr", "auto_wcstr"}) - {"void", "monostate"}
_RESERVED_ARGUMENTS = _KEYWORDS | REGISTERS.keys() | {"import", "export", "as", "owner", "new_lease", "text"}


@dataclass(frozen=True)
class _NativeParameter:
    kind: str
    position: int | None
    name: str = ""


@dataclass
class _Types:
    prefix: str
    group: str
    pointers: dict = field(default_factory=dict)
    scalars: dict = field(default_factory=dict)
    records: dict = field(default_factory=dict)
    callbacks: dict = field(default_factory=dict)
    ownership_helpers: dict = field(default_factory=dict)
    owner_pointees: dict = field(default_factory=dict)
    value_shapes: dict = field(default_factory=dict)
    active_records: set = field(default_factory=set)

    def alias(self, category, index):
        return f"{self.prefix}_{category}_{self.group}_{index}"


def load_clang(library=None):
    library = library or os.environ.get("Y_LIBCLANG")
    if library is None:
        candidates = ("clang", "libclang", *(f"{name}-{version}" for version in range(24, 11, -1)
                                             for name in ("clang", "libclang")))
        library = next((path for name in candidates if (path := find_library(name))), None)
    if library is None:
        raise OSError("libclang could not be found; pass its library path with --libclang")
    clang = CDLL(os.fspath(library))
    signatures = {
        "getClangVersion": (_String, []),
        "createIndex": (c_void_p, [c_int, c_int]),
        "disposeIndex": (None, [c_void_p]),
        "parseTranslationUnit": (c_void_p,
                                 [c_void_p, c_char_p, POINTER(c_char_p), c_int, POINTER(_UnsavedFile), c_uint, c_uint]),
        "disposeTranslationUnit": (None, [c_void_p]),
        "getTranslationUnitCursor": (_Cursor, [c_void_p]),
        "visitChildren": (c_uint, [_Cursor, _Visitor, c_void_p]),
        "getCursorSpelling": (_String, [_Cursor]),
        "getCursorUSR": (_String, [_Cursor]),
        "getCursorReferenced": (_Cursor, [_Cursor]),
        "isCursorDefinition": (c_uint, [_Cursor]),
        "getCursorLocation": (_Location, [_Cursor]),
        "Location_isFromMainFile": (c_int, [_Location]),
        "getCursorSemanticParent": (_Cursor, [_Cursor]),
        "getCursorResultType": (_Type, [_Cursor]),
        "getCursorType": (_Type, [_Cursor]),
        "Cursor_getNumArguments": (c_int, [_Cursor]),
        "Cursor_getArgument": (_Cursor, [_Cursor, c_uint]),
        "Cursor_isVariadic": (c_uint, [_Cursor]),
        "getFunctionTypeCallingConv": (c_int, [_Type]),
        "getResultType": (_Type, [_Type]),
        "getNumArgTypes": (c_int, [_Type]),
        "getArgType": (_Type, [_Type, c_uint]),
        "isFunctionTypeVariadic": (c_uint, [_Type]),
        "getExceptionSpecificationType": (c_int, [_Type]),
        "getTypeSpelling": (_String, [_Type]),
        "getCanonicalType": (_Type, [_Type]),
        "getPointeeType": (_Type, [_Type]),
        "getTypeDeclaration": (_Cursor, [_Type]),
        "getElementType": (_Type, [_Type]),
        "getArrayElementType": (_Type, [_Type]),
        "getArraySize": (c_longlong, [_Type]),
        "getEnumDeclIntegerType": (_Type, [_Cursor]),
        "getEnumConstantDeclValue": (c_longlong, [_Cursor]),
        "getEnumConstantDeclUnsignedValue": (c_ulonglong, [_Cursor]),
        "Cursor_Evaluate": (c_void_p, [_Cursor]),
        "Cursor_getVarDeclInitializer": (_Cursor, [_Cursor]),
        "isConstQualifiedType": (c_uint, [_Type]),
        "isExpression": (c_uint, [c_int]),
        "EvalResult_getKind": (c_int, [c_void_p]),
        "EvalResult_getAsLongLong": (c_longlong, [c_void_p]),
        "EvalResult_getAsUnsigned": (c_ulonglong, [c_void_p]),
        "EvalResult_dispose": (None, [c_void_p]),
        "EnumDecl_isScoped": (c_uint, [_Cursor]),
        "Type_getSizeOf": (c_longlong, [_Type]),
        "Type_getTemplateArgumentAsType": (_Type, [_Type, c_uint]),
        "Cursor_isBitField": (c_uint, [_Cursor]),
        "getFieldDeclBitWidth": (c_int, [_Cursor]),
        "getCXXAccessSpecifier": (c_int, [_Cursor]),
        "CXXMethod_isConst": (c_uint, [_Cursor]),
        "CXXMethod_isStatic": (c_uint, [_Cursor]),
        "Type_getCXXRefQualifier": (c_int, [_Type]),
        "isConstQualifiedType": (c_uint, [_Type]),
        "isVolatileQualifiedType": (c_uint, [_Type]),
        "getCString": (c_char_p, [_String]),
        "disposeString": (None, [_String]),
        "getNumDiagnostics": (c_uint, [c_void_p]),
        "getDiagnostic": (c_void_p, [c_void_p, c_uint]),
        "getDiagnosticSeverity": (c_int, [c_void_p]),
        "formatDiagnostic": (_String, [c_void_p, c_uint]),
        "defaultDiagnosticDisplayOptions": (c_uint, []),
        "disposeDiagnostic": (None, [c_void_p]),
    }
    for name, (result, arguments) in signatures.items():
        try:
            function = getattr(clang, "clang_" + name)
        except AttributeError as error:
            raise OSError(f"{library} does not provide the libclang C API") from error
        function.argtypes = arguments
        function.restype = result
    return clang


def _text(clang, value):
    try:
        return (clang.clang_getCString(value) or b"").decode("utf-8", errors="replace")
    finally:
        clang.clang_disposeString(value)


def clang_version(clang):
    match = re.search(r"\bclang version (\d+(?:\.\d+)*)", _text(clang, clang.clang_getClangVersion()))
    return match[1] if match is not None else None


def clang_resource_dir(clang, resource_dir=None):
    resource_dir = resource_dir or os.environ.get("Y_CLANG_RESOURCE_DIR")
    if resource_dir is not None:
        path = Path(resource_dir).resolve()
        if not (path / "include" / "stddef.h").is_file():
            raise ValueError(f"Clang resource directory has no include/stddef.h: {path}")
        return path
    if (version := clang_version(clang)) is None:
        return None
    major = version.partition(".")[0]
    library = Path(os.fspath(clang._name))
    parents = [Path(sys.prefix) / "lib", Path("/usr/lib") / f"llvm-{major}" / "lib", Path("/usr/local/lib")]
    if library.is_absolute():
        parents.insert(0, library.parent)
    if os.name == "nt" and (program_files := os.environ.get("ProgramFiles")):
        parents.append(Path(program_files) / "LLVM" / "lib")
    if os.name == "nt":
        parents.append(Path(sys.prefix) / "Library" / "lib")
    for parent in parents:
        for name in dict.fromkeys((version, major)):
            candidate = parent / "clang" / name
            if (candidate / "include" / "stddef.h").is_file():
                return candidate.resolve()
    for executable in (f"clang-{major}", "clang"):
        if driver := which(executable):
            try:
                location = subprocess.run([driver, "-print-resource-dir"], check=True, capture_output=True,
                                          text=True, encoding="utf-8", timeout=4).stdout.strip()
            except (OSError, UnicodeError, subprocess.SubprocessError):
                continue
            candidate = Path(location)
            if candidate.name.partition(".")[0] == major and (candidate / "include" / "stddef.h").is_file():
                return candidate.resolve()
    return None


def _check_diagnostics(clang, unit, resource_dir):
    errors = []
    display = clang.clang_defaultDiagnosticDisplayOptions()
    for index in range(clang.clang_getNumDiagnostics(unit)):
        diagnostic = clang.clang_getDiagnostic(unit, index)
        try:
            if clang.clang_getDiagnosticSeverity(diagnostic) >= 3:
                errors.append(_text(clang, clang.clang_formatDiagnostic(diagnostic, display)))
        finally:
            clang.clang_disposeDiagnostic(diagnostic)
    if errors:
        if resource_dir is None and any(re.search(r"'(stddef|stdarg|stdbool|stdalign)\.h' file not found", error)
                                        for error in errors):
            errors.append("provide matching Clang builtin headers with --resource-dir or Y_CLANG_RESOURCE_DIR")
        elif resource_dir is not None:
            prefix = os.path.normcase(str(resource_dir / "include") + os.sep)
            missing_builtin = re.compile(r"(?:undeclared identifier|unknown (?:builtin|built-in)) ['\"]__builtin_")
            if any(os.path.normcase(error).startswith(prefix) and missing_builtin.search(error) for error in errors):
                version = clang_version(clang)
                label = f"Clang {version}" if version else "the loaded libclang"
                errors.append(f"use builtin headers matching {label} with --resource-dir or Y_CLANG_RESOURCE_DIR")
        raise ValueError("\n".join(errors))


def _qualified_name(clang, cursor):
    names = [_text(clang, clang.clang_getCursorSpelling(cursor))]
    parent = clang.clang_getCursorSemanticParent(cursor)
    while parent.kind in _TYPE_SCOPES:
        names.append(_text(clang, clang.clang_getCursorSpelling(parent)))
        parent = clang.clang_getCursorSemanticParent(parent)
    return "::".join(reversed(names)) if all(names) else ""


def _declarations(clang, unit, symbols, bulk, namespace, enum_names):
    selected = {symbol: {} for symbol in symbols}
    enums = dict.fromkeys(enum_names)

    @_Visitor
    def visit(cursor, _parent, _data):
        if cursor.kind in {_NAMESPACE, _LINKAGE}:
            return _RECURSE
        if cursor.kind in _CLASSES:
            scope = _qualified_name(clang, cursor)
            if scope and any(symbol.startswith(scope + "::") for symbol in (*symbols, *enum_names)):
                return _RECURSE
        if cursor.kind == _FUNCTION or cursor.kind in _MEMBERS and not bulk:
            name = _qualified_name(clang, cursor)
            if bulk:
                if (not name or namespace and not name.startswith(namespace + "::")
                        or not clang.clang_Location_isFromMainFile(clang.clang_getCursorLocation(cursor))):
                    return _CONTINUE
                selected.setdefault(name, {})
            if name not in selected:
                return _CONTINUE
            unique = _text(clang, clang.clang_getCursorUSR(cursor))
            selected[name].setdefault(unique, cursor)
        if enums and cursor.kind in {_ENUM_DECL, _TYPEDEF, _TYPE_ALIAS}:
            name = _qualified_name(clang, cursor)
            if name in enums and clang.clang_getCXXAccessSpecifier(cursor) in {0, 1}:
                if cursor.kind != _ENUM_DECL:
                    canonical = clang.clang_getCanonicalType(clang.clang_getCursorType(cursor))
                    cursor = clang.clang_getTypeDeclaration(canonical)
                if cursor.kind == _ENUM_DECL and clang.clang_isCursorDefinition(cursor):
                    enums[name] = cursor
        return _CONTINUE

    clang.clang_visitChildren(clang.clang_getTranslationUnitCursor(unit), visit, None)
    return selected, enums


def _enum_constants(clang, name, cursor):
    if cursor is None:
        raise ValueError(f"enum {name!r} was not defined in the header or is inaccessible")
    underlying = clang.clang_getCanonicalType(clang.clang_getEnumDeclIntegerType(cursor))
    size = clang.clang_Type_getSizeOf(underlying)
    if size not in {1, 2, 4, 8} or underlying.kind not in _SIGNED_INTEGER_KINDS | _UNSIGNED_INTEGER_KINDS | {3}:
        raise ValueError(f"enum {name!r} has an unsupported integer representation")
    values = []
    read = (clang.clang_getEnumConstantDeclValue if underlying.kind in _SIGNED_INTEGER_KINDS
            else clang.clang_getEnumConstantDeclUnsignedValue)

    @_Visitor
    def visit(member, _parent, _data):
        if member.kind == _ENUM_CONSTANT:
            label = _text(clang, clang.clang_getCursorSpelling(member))
            value = read(member)
            values.append((label, _as_y_integer(value)))
        return _CONTINUE

    clang.clang_visitChildren(cursor, visit, None)
    return values


def _as_y_integer(value):
    return value if value <= I64_MAX else value - (1 << 64)


def _probe_variables(clang, unit, names):
    result = {}

    @_Visitor
    def find_probe(cursor, _parent, _data):
        if not clang.clang_Location_isFromMainFile(clang.clang_getCursorLocation(cursor)):
            return _CONTINUE
        if cursor.kind in {_NAMESPACE, _VARIABLE}:
            name = _text(clang, clang.clang_getCursorSpelling(cursor))
            if cursor.kind == _NAMESPACE and name == _PROBE_NAMESPACE:
                return _RECURSE
            if cursor.kind == _VARIABLE and name in names:
                result[name] = cursor
        return _CONTINUE

    clang.clang_visitChildren(clang.clang_getTranslationUnitCursor(unit), find_probe, None)
    return result


def _probe_declarations(clang, variables, probes):
    selected = {}
    for name, (symbol, _) in probes.items():
        if name not in variables:
            continue
        referenced = []

        @_Visitor
        def find_reference(child, _parent, _data):
            if child.kind == _DECL_REFERENCE:
                function = clang.clang_getCursorReferenced(child)
                if function.kind in {_FUNCTION, _METHOD}:
                    referenced.append(function)
                    return _BREAK
            return _RECURSE

        clang.clang_visitChildren(variables[name], find_reference, None)
        if referenced:
            function = referenced[0]
            identity = _text(clang, clang.clang_getCursorUSR(function))
            selected.setdefault(symbol, {}).setdefault(identity, function)
    return selected


def _read_header_text(clang, cursor, name):
    expression = clang.clang_Cursor_getVarDeclInitializer(cursor)
    lengths = set()
    seen = set()
    while expression.kind in {_UNEXPOSED_EXPRESSION, _PAREN_EXPRESSION, _DECL_REFERENCE}:
        if expression.kind == _DECL_REFERENCE:
            variable = clang.clang_getCursorReferenced(expression)
            declared = clang.clang_getCursorType(variable)
            kind = clang.clang_getCanonicalType(declared)
            if variable.kind != _VARIABLE or kind.kind != _CONSTANT_ARRAY:
                break
            element = clang.clang_getArrayElementType(declared)
            const = clang.clang_isConstQualifiedType(kind) or clang.clang_isConstQualifiedType(element)
            unit = _text(clang, clang.clang_getTypeSpelling(clang.clang_getArrayElementType(kind)))
            identity = tuple(variable.data)
            if not const or unit.removeprefix("const ") not in {"char", "char8_t"} or identity in seen:
                break
            seen.add(identity)
            lengths.add(clang.clang_getArraySize(kind))
            expression = clang.clang_Cursor_getVarDeclInitializer(variable)
        else:
            children = []

            @_Visitor
            def expression_child(child, _parent, _data):
                if clang.clang_isExpression(child.kind):
                    children.append(child)
                return _CONTINUE

            clang.clang_visitChildren(expression, expression_child, None)
            if len(children) != 1:
                break
            expression = children[0]
    if expression.kind != _STRING_LITERAL:
        raise ValueError(f"constant {name!r} requires a string literal or a constant character array")
    literal = _text(clang, clang.clang_getCursorSpelling(expression)).removeprefix("u8")
    if not literal.startswith('"'):
        raise ValueError(f"constant {name!r} must use narrow UTF-8 characters")
    try:
        data = literal_eval("b" + literal)
        data.decode("utf-8")
    except (SyntaxError, ValueError) as error:
        raise ValueError(f"constant {name!r} is not valid UTF-8 text") from error
    if lengths and lengths != {len(data) + 1}:
        raise ValueError(f"constant {name!r} must have exactly the size of its string literal")
    return data


def _read_header_constant(clang, cursor, name):
    if cursor is None:
        raise ValueError(f"constant {name!r} was not declared in the header")
    kind = clang.clang_getCanonicalType(clang.clang_getCursorType(cursor))
    if kind.kind in {_POINTER, _CONSTANT_ARRAY}:
        return "text", _read_header_text(clang, cursor, name)
    if kind.kind == _ENUM:
        declaration = clang.clang_getTypeDeclaration(kind)
        kind = clang.clang_getCanonicalType(clang.clang_getEnumDeclIntegerType(declaration))
    integer = _SIGNED_INTEGER_KINDS | _UNSIGNED_INTEGER_KINDS | {3}
    if kind.kind not in integer or clang.clang_Type_getSizeOf(kind) not in {1, 2, 4, 8}:
        raise ValueError(f"constant {name!r} must be an integer, boolean, or integer enum up to 64 bits")
    result = clang.clang_Cursor_Evaluate(cursor)
    if not result:
        raise ValueError(f"constant {name!r} could not be evaluated at compile time")
    try:
        if clang.clang_EvalResult_getKind(result) != 1:  # CXEval_Int
            raise ValueError(f"constant {name!r} could not be evaluated as an integer")
        if kind.kind == 3:
            return "bool", "true" if clang.clang_EvalResult_getAsLongLong(result) else "false"
        read = (clang.clang_EvalResult_getAsLongLong if kind.kind in _SIGNED_INTEGER_KINDS
                else clang.clang_EvalResult_getAsUnsigned)
        return "int", str(_as_y_integer(read(result)))
    finally:
        clang.clang_EvalResult_dispose(result)


def _overload_signature(annotation):
    symbol, separator, signature = annotation.partition("=")
    symbol = compact_native_names(symbol.strip())
    signature = compact_native_names(signature.strip())
    result, parentheses, parameters = signature.partition("(")
    if not separator or not parentheses or not result or not _CPP_SIGNATURE.fullmatch(signature):
        raise ValueError("C++ overloads use SYMBOL=RESULT(PARAMETERS)")
    cpp_name_parts(symbol)
    split_native_parts(signature, ",")
    if not _FUNCTION_POINTER.search(signature):
        signature = f"{result.rstrip()} (*)({parameters}"
    return symbol, signature


def _unqualified(name):
    return name.removeprefix("const ").removesuffix(" const")


def _native_name(clang, kind, language):
    name = compact_native_names(_unqualified(_text(clang, clang.clang_getTypeSpelling(kind))))
    if language == "c":
        return name.replace("struct ", "struct:", 1) if name.startswith("struct ") else name
    for tag in ("struct ", "class ", "enum "):
        name = name.removeprefix(tag)
    declaration = clang.clang_getTypeDeclaration(kind)
    if declaration.kind in _TYPE_SCOPES or declaration.kind in {20, 36}:
        qualified = _qualified_name(clang, declaration)
        base, bracket, arguments = name.partition("<")
        if qualified and base.rpartition("::")[2] == qualified.rpartition("::")[2]:
            name = qualified + bracket + arguments
    return name


def _enum_type(clang, kind, canonical, language, types):
    declaration = clang.clang_getTypeDeclaration(canonical)
    if language == "cpp" and not clang.clang_EnumDecl_isScoped(declaration):
        raise ValueError("unscoped C++ enums need a wrapper using an integer type")
    name = _native_name(clang, kind, language)
    if language == "c" and name.startswith("enum "):
        name = "enum:" + name.removeprefix("enum ")
    underlying = clang.clang_getCanonicalType(clang.clang_getEnumDeclIntegerType(declaration))
    size = clang.clang_Type_getSizeOf(underlying)
    if size not in {1, 2, 4, 8} or underlying.kind not in _SIGNED_INTEGER_KINDS | _UNSIGNED_INTEGER_KINDS:
        raise ValueError(f"enum {name!r} has an unsupported integer representation")
    signed = underlying.kind in _SIGNED_INTEGER_KINDS
    scalar = ForeignScalar(f"{'i' if signed else 'u'}{size * 8}", name)
    scalar.validate_linkage(language)
    return types.scalars.setdefault(scalar, types.alias("scalar", len(types.scalars) + 1))


def _record_type(clang, kind, canonical, language, types):
    name = _native_name(clang, kind, language)
    declaration = clang.clang_getTypeDeclaration(canonical)
    if declaration.kind == _UNION:
        raise ValueError(f"union {name!r} needs an explicit binding")
    # The pointer type's name validator also covers native record names.
    ForeignPointer(name, False).validate_linkage(language)
    if name in types.records:
        return types.records[name][0]
    if name in types.active_records:
        raise ValueError(f"recursive by-value record {name!r}")
    fields = []
    has_bases = False

    @_Visitor
    def visit(cursor, _parent, _data):
        nonlocal has_bases
        if cursor.kind == _FIELD:
            fields.append(cursor)
        elif cursor.kind == _BASE:
            has_bases = True
        return _CONTINUE

    clang.clang_visitChildren(declaration, visit, None)
    if not fields or has_bases:
        raise ValueError(f"record {name!r} must have named fields and no base classes")
    types.active_records.add(name)
    layout = []
    try:
        for cursor in fields:
            member = _text(clang, clang.clang_getCursorSpelling(cursor))
            bit_field = clang.clang_Cursor_isBitField(cursor)
            if bit_field and not member:
                continue
            if not _PREFIX.fullmatch(member) and not re.fullmatch(r"_[A-Za-z0-9_]+", member):
                raise ValueError(f"record {name!r} has an unnamed or unsupported field")
            if language == "cpp" and clang.clang_getCXXAccessSpecifier(cursor) not in {0, 1}:
                raise ValueError(f"field {name}::{member} is not public")
            declared = clang.clang_getCursorType(cursor)
            element = clang.clang_getCanonicalType(declared)
            shape = ""
            if element.kind == _FIXED_ARRAY:
                count = clang.clang_getArraySize(element)
                if not 1 <= count <= 999_999_999:
                    raise ValueError(f"field {name}::{member} needs a positive fixed array length")
                declared = clang.clang_getArrayElementType(element)
                shape = f"[{count}]"
            try:
                if bit_field:
                    spelling = _unqualified(_text(clang, clang.clang_getTypeSpelling(element)))
                    scalar = _SCALAR_BINDINGS.get(spelling, "")
                    bits = clang.clang_getFieldDeclBitWidth(cursor)
                    width = 1 if scalar == "bool" else 8 * clang.clang_Type_getSizeOf(element)
                    if language == "cpp":
                        # Width beyond the type's value bits is padding in a C++ bit field.
                        bits = min(bits, width)
                    elif bits > width:
                        raise ValueError("bit field width exceeds its declared integer type")
                    definition = ForeignBitField(scalar, bits)
                    binding = f"bit_{definition.scalar}_{definition.bits}"
                else:
                    binding = _binding_type(clang, declared, language, types)
            except ValueError as error:
                raise ValueError(f"field {name}::{member}: {error}") from error
            if (binding.startswith(("object_", "std_vector_", "std_deque_", "std_span_", "unique_ptr_", "shared_ptr_"))
                    or binding == "void"
                    or binding in _TEXT_BINDINGS or _is_callback_binding(binding, types)):
                raise ValueError(f"field {name}::{member} needs a value type")
            layout.append(f"{binding} {member}{shape}")
    finally:
        types.active_records.remove(name)
    if not layout:
        raise ValueError(f"record {name!r} needs at least one named field")
    alias = types.alias("record", len(types.records) + 1)
    native = name.replace("struct:", "struct ", 1)
    types.records[name] = (alias, f"extern record value {alias}({', '.join(layout)}) as {native};")
    return alias


def _container_binding(clang, kind, canonical, types, mode=""):
    if canonical.kind != _RECORD:
        return None
    match = _CPP_CONTAINER.fullmatch(_standard_name(clang, canonical))
    if match is None:
        return None
    family, parameters = match.groups()
    arguments = tuple(argument.strip() for argument in split_native_parts(parameters, ","))
    if mode == "rvalue":
        raise ValueError(f"rvalue references to std::{family} need an explicit adapter")
    if family == "array":
        extent = arguments[-1].rstrip("uUlL")
        if len(arguments) != 2 or not re.fullmatch(r"[1-9][0-9]{0,8}", extent):
            raise ValueError("std::array binding requires a positive fixed length")
        size = "_" + extent
    elif family == "span":
        if mode not in {"", "ref_"} or len(arguments) not in {1, 2}:
            raise ValueError("std::span requires a by-value or const-reference parameter or result")
        extent = arguments[1].rstrip("uUlL") if len(arguments) == 2 else "std::dynamic_extent"
        if extent in {"std::dynamic_extent", "18446744073709551615"}:
            size = ""
        elif re.fullmatch(r"[1-9][0-9]{0,8}", extent):
            size = "_" + extent
        else:
            raise ValueError("std::span binding requires dynamic extent or a positive fixed length")
    else:
        size = ""
        allocator = arguments[1] if len(arguments) == 2 else ""
        if len(arguments) > 2 or allocator and allocator != f"std::allocator<{arguments[0]}>":
            raise ValueError(f"std::{family} with a custom allocator needs an explicit adapter")
    element = clang.clang_Type_getTemplateArgumentAsType(kind, 0)
    if not element.kind:
        element = clang.clang_Type_getTemplateArgumentAsType(canonical, 0)
    if not element.kind:
        raise ValueError(f"could not read the element type of std::{family}")
    binding = _binding_type(clang, element, "cpp", types)
    if (binding.startswith(("object_", "std_array_", "std_vector_", "std_deque_", "std_span_", "unique_ptr_", "shared_ptr_"))
            or binding == "void"
            or binding in _TEXT_BINDINGS or _text_shape(binding, types) or _owned_byte_shape(binding, types)
            or _is_callback_binding(binding, types)):
        raise ValueError(f"unsupported element type in std::{family}")
    if family == "span":
        readonly = clang.clang_isConstQualifiedType(clang.clang_getCanonicalType(element))
        mode += "in_" if readonly else "inout_"
    return f"std_{family}_{mode}{binding}{size}"


def _is_callback_binding(binding, types):
    return binding in types.callbacks.values() or binding.startswith("std_function_")


def _standard_name(clang, canonical):
    spelling = _unqualified(_text(clang, clang.clang_getTypeSpelling(canonical)))
    return _STD_NAMESPACE.sub("std::", spelling.removeprefix("class ").removeprefix("struct "))


def _text_binding(clang, canonical, mode=""):
    if canonical.kind != _RECORD or mode not in {"", "ref_", "mut_"}:
        return None
    match = _CPP_STRING.fullmatch(_standard_name(clang, canonical))
    if match is None:
        return None
    family, arguments = match.groups()
    unit, *other = (argument.strip() for argument in split_native_parts(arguments, ","))
    binding = _TEXT_UNITS.get(unit)
    if binding is None:
        raise ValueError(f"std::{family} has an unsupported character type")
    defaults = [f"std::char_traits<{unit}>"]
    if family == "basic_string":
        defaults.append(f"std::allocator<{unit}>")
    if other != defaults[:len(other)]:
        raise ValueError(f"std::{family} with custom traits or allocators needs an explicit binding")
    if family == "basic_string_view":
        if mode == "mut_":
            return None
        return binding + ("_view_ref" if mode else "_view")
    return binding + ("_" + mode.removesuffix("_") if mode else "")


def _text_shape(kind, types, payloads=TEXT_RECORD_PAYLOADS):
    layers = []
    while shape := types.value_shapes.get(kind):
        family, elements = shape
        layers.append((family, elements[1:]))
        kind = elements[0]
    return tuple(layers) if kind in payloads else ()


def _owned_byte_shape(kind, types):
    shape = types.value_shapes.get(kind)
    if shape is not None:
        family, elements = shape
        if family == "expected" and ForeignOwnedBytes.parse(elements[0]):
            return elements
    return None


def _value_binding(clang, kind, canonical, types, *, parameter=False):
    if canonical.kind != _RECORD:
        return None
    name = _standard_name(clang, canonical)
    if (match := _CPP_VALUE.fullmatch(name)) is None:
        return None
    name = compact_native_names(name)
    input_name = "input " + name
    if parameter and (previous := types.records.get(input_name)):
        return previous[0]
    if existing := types.records.get(name):
        if parameter and _owned_byte_shape(existing[0], types):
            raise ValueError("C++ expected byte records are supported as return values")
        if not parameter or not _text_shape(existing[0], types):
            return existing[0]
    family, arguments = match.groups()
    if family in {"complex", "bitset", "chrono::duration", "chrono::time_point"}:
        return _standard_value_record(clang, kind, canonical, types, family, arguments, name)
    declared = split_native_parts(arguments, ",")
    values = []
    has_text = False
    for index, spelling in enumerate(declared):
        element = clang.clang_Type_getTemplateArgumentAsType(kind, index)
        if not element.kind:
            element = clang.clang_Type_getTemplateArgumentAsType(canonical, index)
        if not element.kind:
            raise ValueError(f"could not read std::{family} element {spelling!r}")
        binding = _binding_type(clang, element, "cpp", types, parameter=parameter)
        owned = "owned_" + binding
        if bytes_result := ForeignOwnedBytes.parse(owned):
            if family != "expected" or index != 0 or bytes_result.sequence.reference:
                raise ValueError("owned bytes require a by-value success payload of std::expected")
            if parameter:
                raise ValueError("C++ expected byte records are supported as return values")
            values.append(bytes_result.signature())
            continue
        if _owned_byte_shape(binding, types):
            raise ValueError("std::expected returning owned bytes requires a single outer record")
        if owned in OWNED_TEXT_PAYLOADS or _text_shape(binding, types):
            if family not in {"optional", "expected"} or index != 0:
                raise ValueError("UTF-8 text can be a success payload of std::optional or std::expected")
            if owned in OWNED_TEXT_PAYLOADS:
                binding = "literal_" + binding if parameter else owned
                if parameter and binding not in BORROWED_TEXT_PAYLOADS:
                    raise ValueError("C++ text record parameters support std::string and std::string_view")
            values.append(binding)
            has_text = True
            continue
        if binding == "void" and family == "expected" and index == 0:
            values.append(binding)
            continue
        scalar = binding in _SCALAR_BINDINGS.values() and binding != "void"
        if not (scalar or binding in types.scalars.values() or binding in types.pointers.values()
                or any(binding == alias for alias, _ in types.records.values())):
            raise ValueError(f"std::{family} needs a scalar, pointer or value record for element {spelling!r}")
        values.append(binding)

    alias = types.alias("record", len(types.records) + 1)
    if family == "optional":
        declaration = f"extern optional {alias}({values[0]});"
    else:
        field_names = {"pair": ("first", "second"), "expected": ("value", "error")}.get(family)
        if field_names is None:
            field_names = tuple(f"item{index}" for index in range(len(values)))
        fields = ", ".join(f"{value} {field}" for value, field in zip(values, field_names, strict=True))
        if family == "pair":
            declaration = f"extern record value {alias}({fields}) as {name};"
        else:
            declaration = f"extern {family} {alias}({fields});"
    types.records[input_name if parameter and has_text else name] = alias, declaration
    if family in {"optional", "expected"}:
        types.value_shapes[alias] = family, tuple(values)
    return alias


def _standard_value_record(clang, kind, canonical, types, family, arguments, name):
    native = name
    if family == "bitset":
        extent = arguments.rstrip("uUlL")
        if not re.fullmatch(r"[1-9][0-9]{0,8}", extent) or int(extent) >= MEMORY_SIZE:
            raise ValueError("std::bitset binding requires a positive length within Y's memory capacity")
        layout = f"bool bits[{extent}]"
        native = f"std::bitset<{extent}>"
    else:
        index = 1 if family == "chrono::time_point" else 0
        element = clang.clang_Type_getTemplateArgumentAsType(kind, index)
        if not element.kind:
            element = clang.clang_Type_getTemplateArgumentAsType(canonical, index)
        if not element.kind:
            raise ValueError(f"could not read the value type of std::{family}")
        binding = _binding_type(clang, element, "cpp", types)
        if family == "complex":
            if binding not in {"real32", "real", "long_double"}:
                raise ValueError("std::complex requires a floating-point element type")
            layout = f"{binding} re, {binding} im"
        elif family == "chrono::duration":
            if binding not in _SCALAR_BINDINGS.values() or binding in {"bool", "ptr", "void"}:
                raise ValueError("std::chrono::duration requires a numeric scalar representation")
            layout = f"{binding} ticks"
        else:
            element_name = _standard_name(clang, clang.clang_getCanonicalType(element))
            if not element_name.startswith("std::chrono::duration<"):
                raise ValueError("std::chrono::time_point requires a supported duration")
            layout = f"{binding} sinceEpoch"
    alias = types.alias("record", len(types.records) + 1)
    types.records[name] = alias, f"extern record value {alias}({layout}) as {native};"
    return alias


def _smart_pointer_binding(clang, kind, canonical, types, mode=""):
    if canonical.kind != _RECORD or (match := _CPP_SMART_POINTER.fullmatch(_standard_name(clang, canonical))) is None:
        return None
    family, arguments = match.groups()
    element_name, *others = (part.strip() for part in split_native_parts(arguments, ","))
    custom_deleter = False
    if family == "unique_ptr":
        custom_deleter = bool(others) and [compact_native_names(part) for part in others] != [
            compact_native_names(f"std::default_delete<{element_name}>"),
        ]
        if mode and not custom_deleter:
            raise ValueError("references to std::unique_ptr require an explicit binding")
    elif mode == "rvalue":
        raise ValueError("rvalue references to std::shared_ptr require an explicit binding")
    element = clang.clang_Type_getTemplateArgumentAsType(kind, 0)
    if not element.kind:
        element = clang.clang_Type_getTemplateArgumentAsType(canonical, 0)
    if not element.kind:
        raise ValueError(f"could not read std::{family} element type")
    target = _native_name(clang, element, "cpp")
    if target == "void" or "[" in target:
        raise ValueError(f"std::{family} requires a non-array element type")
    readonly = bool(clang.clang_isConstQualifiedType(clang.clang_getCanonicalType(element)))
    alias = _pointer_alias(ForeignPointer(target, readonly), types)
    if custom_deleter:
        deleter = clang.clang_Type_getTemplateArgumentAsType(kind, 1)
        if not deleter.kind:
            deleter = clang.clang_Type_getTemplateArgumentAsType(canonical, 1)
        if not deleter.kind:
            raise ValueError("could not read the unique pointer's deleter type")
        qualified = target + (" const" if readonly else "")
        owner = f"std::unique_ptr<{qualified},{_native_name(clang, deleter, 'cpp')}>"
        owner_alias = _pointer_alias(ForeignPointer(owner, False), types)
        types.owner_pointees[owner_alias] = alias
        prefix = {"": "unique_ptr_owner", "ref_": "object_constref", "mut_": "object_ref",
                  "rvalue": "object_rref"}[mode]
        return f"{prefix}_{owner_alias}"
    return f"{family}_{mode}{alias}"


def _ownership_helpers(binding, types):
    family = "unique_ptr" if binding.startswith("unique_ptr_") else "shared_ptr"
    index = len(types.ownership_helpers) + 1
    release = types.alias("release", index)
    if binding.startswith("unique_ptr_owner_"):
        owner = binding.removeprefix("unique_ptr_owner_")
        name = next(pointer.name for pointer, alias in types.pointers.items() if alias == owner)
        pointee_alias = types.owner_pointees[owner]
    else:
        pointee_alias = binding.removeprefix(family + "_")
        pointee = next(pointer for pointer, alias in types.pointers.items() if alias == pointee_alias)
        if family == "unique_ptr":
            return [f"extern cpp void {release}({pointee_alias}) as delete {pointee.name};"]
        name = "std::shared_ptr<" + pointee.name + (" const>" if pointee.readonly else ">")
        owner = _pointer_alias(ForeignPointer(name, False), types)
    borrow = types.alias("borrow", index)
    return [
        f"extern cpp void {release}({owner}) as delete {name};",
        f"extern cpp {pointee_alias} {borrow}({owner}) as const_method {name}::get;",
    ]


def _callback_binding(clang, signature, language, types):
    if (signature.kind != _PROTOTYPE or clang.clang_isFunctionTypeVariadic(signature)
            or clang.clang_getFunctionTypeCallingConv(signature) != 1
            or clang.clang_getExceptionSpecificationType(signature) > 0):
        raise ValueError("callback requires a non-variadic prototype with the default calling convention")

    def scalar(kind, *, returned=False):
        binding = _binding_type(clang, kind, language, types)
        if binding == "void" and not returned:
            raise ValueError("callback parameters require scalar or pointer types")
        if (binding not in _SCALAR_BINDINGS.values() and binding not in types.pointers.values()
                and binding not in types.scalars.values()):
            raise ValueError("callbacks support scalar or pointer types")
        return binding

    result = scalar(clang.clang_getResultType(signature), returned=True)
    arguments = tuple(scalar(clang.clang_getArgType(signature, index))
                      for index in range(clang.clang_getNumArgTypes(signature)))
    return types.callbacks.setdefault((result, arguments), types.alias("callback", len(types.callbacks) + 1))


def _functor_binding(clang, kind, canonical, types, mode=""):
    spelling = _unqualified(_text(clang, clang.clang_getTypeSpelling(canonical)))
    if canonical.kind != _RECORD or not _CPP_FUNCTOR.fullmatch(spelling.removeprefix("class ").removeprefix("struct ")):
        return None
    if mode not in {"", "ref_"}:
        raise ValueError("std::function requires a value or const reference")
    signature = clang.clang_Type_getTemplateArgumentAsType(kind, 0)
    if not signature.kind:
        signature = clang.clang_Type_getTemplateArgumentAsType(canonical, 0)
    return "std_function_" + mode + _callback_binding(clang, signature, "cpp", types)


def _binding_type(clang, kind, language, types, *, parameter=False):
    spelling = _unqualified(_text(clang, clang.clang_getTypeSpelling(kind)))
    canonical = clang.clang_getCanonicalType(kind)
    const_void_pointer = spelling == "void *" and clang.clang_isConstQualifiedType(clang.clang_getPointeeType(canonical))
    if spelling in _SCALAR_BINDINGS and not const_void_pointer:
        return _SCALAR_BINDINGS[spelling]
    if canonical.kind == _RECORD:
        if language == "cpp":
            if binding := (_text_binding(clang, canonical)
                           or _value_binding(clang, kind, canonical, types, parameter=parameter)
                           or _smart_pointer_binding(clang, kind, canonical, types)
                           or _functor_binding(clang, kind, canonical, types)
                           or _container_binding(clang, kind, canonical, types)):
                return binding
        return _record_type(clang, kind, canonical, language, types)
    if canonical.kind == _COMPLEX and language == "c":
        element = clang.clang_getElementType(canonical)
        native = _unqualified(_text(clang, clang.clang_getTypeSpelling(element))) + " _Complex"
        binding = C_COMPLEX_ELEMENTS.get(native)
        if binding is None:
            raise ValueError(f"unsupported C complex type {spelling!r}")
        if native not in types.records:
            alias = types.alias("record", len(types.records) + 1)
            layout = f"{binding} re, {binding} im"
            types.records[native] = alias, f"extern record value {alias}({layout}) as {native};"
        return types.records[native][0]
    if canonical.kind == _ENUM:
        return _enum_type(clang, kind, canonical, language, types)
    if canonical.kind not in {_POINTER, _LVALUE, _RVALUE}:
        elementary = _unqualified(_text(clang, clang.clang_getTypeSpelling(canonical)))
        if elementary in _SCALAR_BINDINGS:
            return _SCALAR_BINDINGS[elementary]
        raise ValueError(f"unsupported value type {spelling!r}")

    pointee = clang.clang_getPointeeType(kind)
    if not pointee.kind:
        pointee = clang.clang_getPointeeType(canonical)
    canonical_pointee = clang.clang_getCanonicalType(pointee)
    if canonical_pointee.kind in {_NO_PROTOTYPE, _PROTOTYPE}:
        if canonical.kind != _POINTER:
            raise ValueError("references to functions require a manual binding")
        return _callback_binding(clang, canonical_pointee, language, types)
    readonly = bool(clang.clang_isConstQualifiedType(canonical_pointee))
    if canonical_pointee.kind == _POINTER:
        if canonical.kind == _RVALUE or (canonical.kind == _POINTER and not parameter):
            raise ValueError("returning pointer-to-pointer values and rvalue references to pointers need an explicit binding")
        binding = _binding_type(clang, pointee, language, types)
        if binding == "ptr":
            binding = _pointer_alias(ForeignPointer("void", False), types)
        if binding not in types.pointers.values():
            raise ValueError("references to callback pointers require an explicit binding")
        if canonical.kind == _LVALUE:
            return ("constref_" if readonly else "ref_") + binding
        return ("in_" if readonly else "inout_") + binding
    if language == "cpp" and canonical.kind in {_LVALUE, _RVALUE}:
        mode = "rvalue" if canonical.kind == _RVALUE else "ref_" if readonly else "mut_"
        if binding := (_text_binding(clang, canonical_pointee, mode)
                       or _smart_pointer_binding(clang, pointee, canonical_pointee, types, mode)
                       or _functor_binding(clang, pointee, canonical_pointee, types, mode)
                       or _container_binding(clang, pointee, canonical_pointee, types, mode)):
            return binding
        if binding := _value_binding(clang, pointee, canonical_pointee, types, parameter=parameter):
            if parameter and not readonly and _text_shape(binding, types):
                raise ValueError("C++ text records require a value or const-reference parameter")
            if canonical.kind == _RVALUE:
                raise ValueError("rvalue references to standard C++ value containers require a manual binding")
            return ("constref_" if readonly else "ref_") + binding
        if canonical.kind == _LVALUE:
            if canonical_pointee.kind == _ENUM:
                scalar = _enum_type(clang, pointee, canonical_pointee, language, types)
            else:
                names = (_unqualified(_text(clang, clang.clang_getTypeSpelling(candidate)))
                         for candidate in (pointee, canonical_pointee))
                scalar = next((_SCALAR_BINDINGS[name] for name in names if name in _SCALAR_BINDINGS), None)
            if scalar and scalar not in {"ptr", "void", "monostate"}:
                return ("constref_" if readonly else "ref_") + ("boolean" if scalar == "bool" else scalar)
    name = _native_name(clang, pointee, language)
    pointer = ForeignPointer(name, readonly)
    pointer.validate_linkage(language)
    # Reference constness belongs on the reference binding, so mutable and const
    # references to the same native type can share a pointee alias.
    alias = ForeignPointer(name, False) if canonical.kind in {_LVALUE, _RVALUE} else pointer
    binding = _pointer_alias(alias, types)
    if canonical.kind == _LVALUE:
        return ("object_constref_" if readonly else "object_ref_") + binding
    if canonical.kind == _RVALUE:
        if readonly:
            raise ValueError("const rvalue references require a manual binding")
        return "object_rref_" + binding
    return binding


def _pointer_alias(pointer, types):
    return types.pointers.setdefault(pointer, types.alias("pointer", len(types.pointers) + 1))


def _c_string_binding(clang, kind, position):
    canonical = clang.clang_getCanonicalType(kind)
    if canonical.kind == _POINTER:
        pointee = clang.clang_getPointeeType(kind)
        element = clang.clang_getPointeeType(canonical)
        if clang.clang_isConstQualifiedType(element):
            for candidate in (pointee, element):
                if candidate.kind:
                    name = _unqualified(_text(clang, clang.clang_getTypeSpelling(candidate)))
                    if name in _C_STRING_TYPES:
                        return _C_STRING_TYPES[name]
    raise ValueError(f"C string {position} requires const char* or const wchar_t*")


def _pointer_argument_type(clang, kind, language, types, mode, position):
    canonical = clang.clang_getCanonicalType(kind)
    if canonical.kind != _POINTER:
        raise ValueError(f"pointer argument {position} requires a pointer parameter")
    pointee = clang.clang_getPointeeType(kind)
    if not pointee.kind:
        pointee = clang.clang_getPointeeType(canonical)
    element = clang.clang_getCanonicalType(pointee)
    if clang.clang_isVolatileQualifiedType(element):
        raise ValueError(f"pointer argument {position} cannot copy volatile storage")
    readonly = bool(clang.clang_isConstQualifiedType(element))
    if readonly != (mode == "in"):
        required = "a const pointee" if mode == "in" else "a writable pointee"
        raise ValueError(f"pointer argument {position} in mode {mode} requires {required}")
    binding = _binding_type(clang, pointee, language, types)
    if _owned_byte_shape(binding, types):
        raise ValueError("C++ expected byte records are supported as return values")
    if _text_shape(binding, types):
        raise ValueError("C++ text records require a value or const-reference parameter")
    if binding == "ptr":
        binding = _pointer_alias(ForeignPointer("void", False), types)
    scalar = binding in _SCALAR_BINDINGS.values() and binding not in {"void", "monostate"}
    if not (scalar or binding in types.scalars.values() or binding in types.pointers.values()
            or any(binding == alias for alias, _ in types.records.values())):
        raise ValueError(f"pointer argument {position} requires a scalar, pointer or value record pointee")
    return binding


def _packed_argument(clang, cursor, language, types, position, count):
    argument = clang.clang_Cursor_getArgument(cursor, position - 1)
    kind = clang.clang_getCursorType(argument)
    canonical = clang.clang_getCanonicalType(kind)
    if canonical.kind == _POINTER:
        if position == count:
            raise ValueError(f"packed byte argument {position} requires an immediately following length argument")
        pointee = clang.clang_getCanonicalType(clang.clang_getPointeeType(canonical))
        mode = "in" if clang.clang_isConstQualifiedType(pointee) else "inout"
        element = _pointer_argument_type(clang, kind, language, types, mode, position)
        length_arg = clang.clang_Cursor_getArgument(cursor, position)
        length = _binding_type(clang, clang.clang_getCursorType(length_arg), language, types)
        if element != "u8" or length not in BUFFER_COUNT_TYPES:
            raise ValueError(f"packed byte argument {position} requires uint8_t* followed by an integer length")
        suffix = "" if length == "size_t" else f"_count_{length}"
        return f"packed_span_{mode}_u8{suffix}", True
    binding = _binding_type(clang, kind, language, types, parameter=True)
    if re.fullmatch(r"std_span_(?:ref_)?(?:in|inout)_u8(?:_[1-9][0-9]*)?", binding):
        return "packed_" + binding, False
    raise ValueError(f"packed byte argument {position} requires a uint8_t pointer and length or std::span<uint8_t>")


def _function_binding(clang, cursor, symbol, language, types, c_strings=(), pointer_arguments=None,
                      buffer_arguments=None, packed_arguments=(), extra=None, text_output=False, owned_text_result=False):
    signature = clang.clang_getCursorType(cursor)
    if signature.kind == _NO_PROTOTYPE:
        raise ValueError("declarations without a prototype require a manual binding")
    variadic = bool(clang.clang_Cursor_isVariadic(cursor))
    if variadic and extra is None:
        raise ValueError("variadic functions require --variadic with the extra argument types")
    if not variadic and extra is not None:
        raise ValueError("--variadic requires a variadic function")
    if clang.clang_getFunctionTypeCallingConv(signature) != 1:
        raise ValueError("non-default calling conventions require a manual binding")
    count = clang.clang_Cursor_getNumArguments(cursor)
    if variadic and (not count or cursor.kind in _MEMBERS):
        raise ValueError("variadic import requires a free function with at least one fixed argument")
    if positions := set(c_strings).difference({"return", *range(1, count + 1)}):
        raise ValueError(f"C string argument {min(positions)} exceeds the function's {count} arguments")
    pointer_arguments = pointer_arguments or {}
    buffer_arguments = buffer_arguments or {}
    if positions := pointer_arguments.keys() - set(range(1, count + 1)):
        raise ValueError(f"pointer argument {min(positions)} exceeds the function's {count} arguments")
    if positions := pointer_arguments.keys() & set(c_strings):
        raise ValueError(f"argument {min(positions)} has both a C string and pointer annotation")
    if positions := buffer_arguments.keys() - set(range(1, count)):
        raise ValueError(f"buffer argument {min(positions)} requires an immediately following length argument")
    consumed_lengths = {position + 1 for position in buffer_arguments}
    packed = {}
    if positions := set(packed_arguments) - set(range(1, count + 1)):
        raise ValueError(f"packed byte argument {min(positions)} exceeds the function's {count} arguments")
    for position in sorted(packed_arguments):
        binding, consumes_length = _packed_argument(clang, cursor, language, types, position, count)
        packed[position] = binding
        if consumes_length:
            consumed_lengths.add(position + 1)
    buffer_positions = buffer_arguments.keys() | packed.keys()
    conflicts = ((buffer_positions | consumed_lengths) & (pointer_arguments.keys() | set(c_strings))
                 | buffer_positions & consumed_lengths | buffer_arguments.keys() & packed.keys())
    if conflicts:
        raise ValueError(f"overlapping annotations at argument {min(conflicts)}")
    parameters = []
    for position in range(1, count + 1):
        if position in consumed_lengths:
            continue
        index = position - 1
        argument = clang.clang_Cursor_getArgument(cursor, index)
        kind = clang.clang_getCursorType(argument)
        if position in c_strings:
            binding = "auto_" + _c_string_binding(clang, kind, f"argument {position}")
        elif position in packed:
            binding = packed[position]
        elif mode := buffer_arguments.get(position):
            element = _pointer_argument_type(clang, kind, language, types, mode, position)
            length_arg = clang.clang_Cursor_getArgument(cursor, index + 1)
            length = _binding_type(clang, clang.clang_getCursorType(length_arg), language, types)
            if length not in BUFFER_COUNT_TYPES:
                raise ValueError(f"buffer argument {position} requires an integer length parameter")
            suffix = "" if length == "size_t" else f"_count_{length}"
            binding = f"array_{mode}_{element}{suffix}"
        elif mode := pointer_arguments.get(position):
            pointee = _pointer_argument_type(clang, kind, language, types, mode, position)
            binding = f"{mode}_{'boolean' if pointee == 'bool' else pointee}"
        else:
            binding = _binding_type(clang, kind, language, types, parameter=True)
            if binding in _TEXT_BINDINGS:
                binding = "auto_" + binding
            elif binding.startswith("unique_ptr_"):
                binding = "take_" + binding
        name = _text(clang, clang.clang_getCursorSpelling(argument))
        parameters.append(_NativeParameter(binding, position, name))
    if extra is not None:
        parameters.extend(_NativeParameter(kind, None) for kind in ("...", *extra))
    parameters = tuple(parameters)
    if cursor.kind in _MEMBERS and clang.clang_getCXXAccessSpecifier(cursor) != 1:
        raise ValueError("only public C++ members can be imported")
    if cursor.kind in {_CONSTRUCTOR, _DESTRUCTOR}:
        if "return" in c_strings or text_output or owned_text_result:
            raise ValueError("a constructor or destructor cannot return text")
        owner = symbol.rpartition("::")[0]
        receiver = _pointer_alias(ForeignPointer(owner, False), types)
        if cursor.kind == _CONSTRUCTOR:
            return receiver, parameters, f"new {owner}"
        return "void", (_NativeParameter(receiver, None),), f"delete {owner}"
    kind = clang.clang_getCursorResultType(cursor)
    if ("return" in c_strings
            or (text_output or owned_text_result) and clang.clang_getCanonicalType(kind).kind == _POINTER):
        returned = _c_string_binding(clang, kind, "result")
    else:
        returned = _binding_type(clang, kind, language, types)
    if text_output:
        if returned not in TEXT_RESULTS:
            raise ValueError("--text-output requires a C string or C++ string result")
        returned = "auto_" + returned
    elif owned_text_result:
        owned = "owned_" + returned
        if owned not in OWNED_TEXT_RESULTS:
            raise ValueError("--owned-text-result requires a UTF-8 C string or C++ string result")
        returned = owned
    if _is_callback_binding(returned, types):
        raise ValueError("functions returning callbacks require a manual binding")
    if returned.startswith(("shared_ptr_ref_", "shared_ptr_mut_")):
        raise ValueError("functions returning references to std::shared_ptr require an explicit binding")
    if returned.startswith(("unique_ptr_", "shared_ptr_")) and returned not in types.ownership_helpers:
        types.ownership_helpers[returned] = _ownership_helpers(returned, types)
    if returned.startswith("object_rref_"):
        raise ValueError("rvalue reference results require a manual binding")
    if cursor.kind == _METHOD and not clang.clang_CXXMethod_isStatic(cursor):
        readonly = bool(clang.clang_CXXMethod_isConst(cursor))
        owner = "::".join(split_native_parts(symbol, "::")[:-1])
        receiver = _pointer_alias(ForeignPointer(owner, readonly), types)
        operation = "const_method" if readonly else "method"
        ref_qualifier = ("", " &", " &&")[clang.clang_Type_getCXXRefQualifier(signature)]
        return returned, (_NativeParameter(receiver, None), *parameters), f"{operation} {symbol}{ref_qualifier}"
    return returned, parameters, symbol


def _pointer_modes(annotations, label):
    bindings = {}
    for annotation in annotations:
        identity, _, mode = annotation.rpartition("=")
        name, _, position = identity.rpartition(":")
        if not name or mode not in {"in", "out", "inout"} or not re.fullmatch(r"[1-9][0-9]*", position):
            raise ValueError(f"{label} annotations use SYMBOL:NUMBER=in, SYMBOL:NUMBER=out or SYMBOL:NUMBER=inout")
        arguments = bindings.setdefault(compact_native_names(name), {})
        if arguments.setdefault(int(position), mode) != mode:
            raise ValueError(f"conflicting {label} annotations for {name} argument {position}")
    return bindings


def _public_export_names(annotations):
    names = {}
    aliases = set()
    for annotation in annotations:
        symbol, separator, alias = annotation.rpartition("=")
        symbol = compact_native_names(symbol).strip()
        if not separator or not symbol or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", alias):
            raise ValueError("exports use SYMBOL=NAME with a Y function name")
        if symbol in names or alias in aliases:
            raise ValueError(f"duplicate public binding name or symbol in {annotation!r}")
        names[symbol] = alias
        aliases.add(alias)
    return names


def _status_results(annotations, exports):
    results = {}
    for annotation in annotations:
        symbol, separator, value = annotation.partition("=")
        symbol = compact_native_names(symbol).strip()
        value = value.strip() if separator else "0"
        if not symbol or not re.fullmatch(r"[+-]?[0-9]+", value):
            raise ValueError("status results use SYMBOL or SYMBOL=SUCCESS_CODE")
        success = int(value)
        if not -(1 << 63) <= success < 1 << 63:
            raise ValueError("a success code must fit in a Y int")
        if symbol not in exports:
            raise ValueError(f"status result {symbol!r} requires a public --export")
        if results.setdefault(symbol, success) != success:
            raise ValueError(f"conflicting success codes for {symbol}")
    return results


@dataclass(frozen=True)
class _PresetArgument:
    kind: str
    literal: str = ""


def _preset_arguments(values, discards, exports):
    bindings = {}

    def add(identity, value):
        name, _, position = identity.rpartition(":")
        name = compact_native_names(name).strip()
        if not name or not re.fullmatch(r"[1-9][0-9]*", position):
            raise ValueError("argument values use SYMBOL:POSITION=VALUE and discarded outputs use SYMBOL:POSITION")
        if name not in exports:
            raise ValueError(f"argument preset for {name!r} requires a public binding")
        options = bindings.setdefault(name, {})
        if options.setdefault(int(position), value) != value:
            raise ValueError(f"conflicting presets for {name!r} argument {position}")

    for annotation in values:
        identity, separator, value = annotation.partition("=")
        value = value.strip()
        if separator and value in {"false", "true"}:
            preset = _PresetArgument("bool", value)
        elif separator and re.fullmatch(r"[+-]?(?:[0-9]+|0[xX][0-9a-fA-F]+|0[bB][01]+)", value):
            number = int(value, 0 if value.lstrip("+-").lower().startswith(("0x", "0b")) else 10)
            if not -I64_MAX - 1 <= number <= I64_MAX:
                raise ValueError("a fixed integer argument must fit in a Y int")
            preset = _PresetArgument("int", str(number))
        elif (separator and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value)
              and math.isfinite(number := float(value))):
            preset = _PresetArgument("real", repr(number))
        else:
            raise ValueError("argument values require a finite number or boolean")
        add(identity, preset)
    for annotation in discards:
        add(annotation, _PresetArgument("discard"))
    return bindings


@dataclass(frozen=True)
class _ResourcePlan:
    name: str
    acquire: str
    factory: str
    release: str
    output: int | None
    methods: dict[str, str]
    release_status: bool
    release_on_error: bool
    receiver: str | None


def _resource_plans(resources, exports, language):
    if resources and language != "c":
        raise ValueError("resource recipes currently require a C header")
    plans = []
    used = set()
    release_symbols = set()
    for name, fields in resources.items():
        acquire = fields["acquire"]
        release = fields["release"]
        methods = fields.get("methods", {})
        output = fields.get("output")
        release_on_error = fields.get("release_on_error", False)
        receiver = fields.get("receiver")
        method = fields.get("method")
        if (name in exports.values() or not re.fullmatch(_COMPONENT, name)
                or not all(re.fullmatch(_COMPONENT, symbol) for symbol in (acquire, release, *methods))):
            raise ValueError(f"resource {name!r} requires distinct Y and C identifiers")
        if receiver is None:
            if acquire not in exports or method is not None:
                raise ValueError(f"resource {name!r} requires a public export for {acquire!r}")
            factory = exports[acquire]
        else:
            if (receiver not in resources or acquire in exports or method is None or output == 1
                    or method in {"init", "close", "owner"} or not re.fullmatch(_COMPONENT, method)):
                raise ValueError(f"resource {name!r} needs a receiver class and public method instead of a free export")
            factory = method
        if (len(set(methods.values())) != len(methods)
                or any(alias in {"init", "close", "owner"} or not re.fullmatch(_COMPONENT, alias)
                       for alias in methods.values())):
            raise ValueError(f"resource {name!r} requires distinct public method names")
        members = {acquire, *methods}
        if (used & members or acquire in methods or release in members or release in exports
                or exports.keys() & methods.keys()):
            raise ValueError(f"resource {name!r} has conflicting native symbols")
        if release_on_error and output is None:
            raise ValueError(f"resource {name!r} needs an output argument for release_on_error")
        plans.append(_ResourcePlan(name, acquire, factory, release, output, methods,
                                   fields.get("release_status", False), release_on_error, receiver))
        used.update(members)
        release_symbols.add(release)
    if conflicts := used & release_symbols:
        raise ValueError(f"resource release {min(conflicts)!r} is already used to acquire or access a resource")
    method_names = {plan.name: set(plan.methods.values()) for plan in plans}
    for plan in plans:
        if plan.receiver is not None:
            names = method_names[plan.receiver]
            if plan.factory in names:
                raise ValueError(f"resource {plan.receiver!r} already has a method {plan.factory!r}")
            names.add(plan.factory)
    ordered = []
    while plans:
        receivers = {plan.receiver for plan in plans}
        ready = [plan for plan in plans if plan.name not in receivers]
        if not ready:
            raise ValueError("resource acquisition methods contain a receiver cycle")
        ordered.extend(ready)
        plans = [plan for plan in plans if plan.name in receivers]
    return ordered


def _public_binding_type(kind, types):
    kind = next((scalar.scalar for scalar, alias in types.scalars.items() if alias == kind), kind)
    if kind == "void":
        return "void"
    if kind in CALLBACK_REALS:
        return "real"
    if kind == "bool":
        return "bool"
    if kind in SCALARS and kind not in {"ptr", "f32", "f64", "monostate"}:
        return "int"
    if kind in BORROWED_TEXT_PAYLOADS or AUTOMATIC_TEXT.get(kind) in LITERAL_TEXT_PARAMETERS:
        return "text"
    if kind.startswith(("packed_span_", "packed_std_span_")):
        return "byte_views::Span"
    raise ValueError(f"a public wrapper needs an explicit Y interface for {kind!r}")


@dataclass(frozen=True)
class _PublicShape:
    module: str
    payload: str | "_PublicShape"

    @property
    def payload_type(self):
        return self.payload.name if isinstance(self.payload, _PublicShape) else self.payload

    @property
    def name(self):
        if self.module == "options":
            return f"options::Option<{self.payload_type}>"
        return "result::Status" if self.payload_type == "void" else f"result::Result<{self.payload_type}>"

    @property
    def imports(self):
        inner = self.payload.imports if isinstance(self.payload, _PublicShape) else set()
        return {self.module, *inner}


def _public_shape(kind, types):
    shape = types.value_shapes.get(kind)
    if shape is None:
        return None
    family, elements = shape
    payload = _public_shape(elements[0], types) or _public_binding_type(elements[0], types)
    if not isinstance(payload, _PublicShape) and payload not in {"int", "bool", "real", "text", "void"}:
        raise ValueError(f"std::{family} public wrappers require scalar values or nested optional and expected values")
    if family == "optional":
        return _PublicShape("options", payload)
    if _public_binding_type(elements[1], types) != "int":
        raise ValueError("std::expected public wrappers require an integer or enumeration error code")
    return _PublicShape("result", payload)


def _encode_public_value(shape, value, output):
    test = "is_some" if shape.module == "options" else "is_ok"
    statements = [f"{output}.present = {value}.{test}();"]
    if isinstance(shape.payload, _PublicShape):
        item = f"{output.replace('.', '_')}_item"
        nested = _encode_public_value(shape.payload, item, f"{output}.value")
        statements.extend((f"if ({output}.present) {{", f"    auto {item} = {value}.value();",
                           *("    " + line for line in nested), "}"))
    elif shape.payload != "void":
        statements.append(f"if ({output}.present) {{ {output}.value = {value}.value(); }}")
    if shape.module == "result":
        statements.append(f"if (!{output}.present) {{ {output}.error = {value}.error().code; }}")
    return statements


def _decode_public_value(shape, source, wrappers=()):
    def returned(expression):
        for wrapper in reversed(wrappers):
            expression = f"{wrapper}({expression})"
        return f"return {expression};"

    if not isinstance(shape, _PublicShape):
        return [returned(source)]
    if shape.module == "options":
        wrapper = "options::some"
        failure = f"options::none<{shape.payload_type}>()"
    else:
        wrapper = "result::ok"
        failure = (f"result::failure({source}.error)" if shape.payload_type == "void" else
                   f"result::err<{shape.payload_type}>({source}.error)")
    if shape.payload_type == "void":
        success = [returned("result::success()")]
    else:
        success = _decode_public_value(shape.payload, f"{source}.value", (*wrappers, wrapper))
    return [f"if ({source}.present) {{", *("    " + line for line in success), "}", returned(failure)]


def _decode_public_text(layers, types):
    families = [family for family, _ in layers]
    if len(families) != len(set(families)):
        raise ValueError("a public text return supports one optional and one expected layer")
    optional = "optional" in families
    payload = "strings::OptionalText" if optional else "strings::OwnedText"
    adopt = "strings::adopt_optional" if optional else "strings::adopt"
    statements = []
    source = "native_result"
    for family, errors in layers:
        if family == "optional":
            failure = f"{adopt}(0)"
        else:
            if _public_binding_type(errors[0], types) != "int":
                raise ValueError("std::expected public wrappers require an integer or enumeration error code")
            failure = f"result::err<{payload}>({source}.error)"
        statements.append(f"if (!{source}.present) {{ return {failure}; }}")
        source += ".value"
    return f"result::Result<{payload}>", [*statements, f"return {adopt}({source});"]


def _public_arguments(parameters, types, *, extract_output=False, presets=None):
    declaration = []
    native_arguments = []
    statements = []
    imports = set()
    output = None
    positions = {parameter.position for parameter in parameters}
    presets = presets or {}
    if unused := presets.keys() - positions:
        raise ValueError(f"argument preset {min(unused)} cannot be applied to this public binding")
    native_names = {parameter.name for parameter in parameters if _PREFIX.fullmatch(parameter.name)
                    and parameter.name not in _RESERVED_ARGUMENTS
                    and not parameter.name.startswith(("native_", "ignored_output"))}
    names = set()
    for index, parameter in enumerate(parameters, 1):
        position, kind = parameter.position, parameter.kind
        if preset := presets.get(position):
            if preset.kind == "discard":
                if not kind.startswith("out_"):
                    raise ValueError(f"discarded argument {position} requires an output pointer")
                element = kind.removeprefix("out_")
                scalar = ("int" if _resource_pointer(element, types) is not None else
                          _public_binding_type("bool" if element == "boolean" else element, types))
                if scalar not in {"int", "bool", "real"}:
                    raise ValueError(f"discarded argument {position} requires a scalar or pointer output")
                statements.append(f"{scalar} ignored_output{index};")
                native_arguments.append(f"&ignored_output{index}")
            else:
                if _public_binding_type(kind, types) != preset.kind:
                    raise ValueError(f"argument {position} does not accept a fixed {preset.kind} value")
                native_arguments.append(preset.literal)
            continue
        if extract_output and kind.startswith("out_"):
            if output is not None:
                raise ValueError("a public status result supports one scalar output parameter")
            output = kind.removeprefix("out_")
            native_arguments.append("&native_output")
            continue
        argument = parameter.name
        if argument not in native_names or argument in names:
            argument = f"argument{position or index}"
            while argument in native_names or argument in names:
                argument += "_"
        names.add(argument)
        record = kind.removeprefix("constref_")
        shape = _public_shape(record, types)
        if shape is None:
            declaration.append(f"{_public_binding_type(kind, types)} {argument}")
            native_arguments.append(argument)
            continue
        imports.update(shape.imports)
        declaration.append(f"{shape.name} {argument}")
        native = f"native_argument{index}"
        native_arguments.append(native)
        statements.append(f"{record} {native};")
        statements.extend(_encode_public_value(shape, argument, native))
    return declaration, native_arguments, statements, imports, output


def _pin_resource(pin, unpin, error):
    return ["auto native_lease = owner;", f"auto native_receiver = {pin}(native_lease);",
            f'if (native_receiver == 0) {{ return {error}(-1, "native resource is closed"); }}',
            f"defer {unpin}(native_lease);"]


def _public_wrapper(alias, binding, result, parameters, types, status_success=None, *, receiver=None, presets=None):
    declaration, native_arguments, statements, imports, output = _public_arguments(
        parameters, types, extract_output=status_success is not None, presets=presets)
    if receiver is not None:
        native_arguments.insert(0, "native_receiver")
    call = f"{binding}({', '.join(native_arguments)})"
    if status_success is not None:
        if _public_binding_type(result, types) != "int":
            raise ValueError("a public status result requires an integer or enumeration return code")
        if output is not None:
            output = _public_binding_type("bool" if output == "boolean" else output, types)
            if output not in {"bool", "int", "real"}:
                raise ValueError("a public status result needs a scalar output parameter")
            statements.insert(0, f"{output} native_output;")
        imports.add("result")
        returned = "result::Status" if output is None else f"result::Result<{output}>"
        error = "result::failure" if output is None else f"result::err<{output}>"
        success = "result::success()" if output is None else "result::ok(native_output)"
        statements.extend((f"auto native_status = {call};",
                           f"if (native_status != {status_success}) {{ return {error}(native_status); }}",
                           f"return {success};"))
    elif result in OWNED_TEXT_RESULTS:
        imports.update(("result", "strings"))
        returned = "result::Result<strings::OwnedText>"
        statements.append(f"return strings::adopt({call});")
    elif result.startswith(OWNED_BYTE_RESULT_PREFIXES):
        imports.update(("result", "byte_views"))
        returned = "result::Result<byte_views::Buffer>"
        statements.append(f"return byte_views::adopt({call});")
    elif byte_shape := _owned_byte_shape(result.removeprefix("constref_").removeprefix("ref_"), types):
        if _public_binding_type(byte_shape[1], types) != "int":
            raise ValueError("std::expected public wrappers require an integer or enumeration error code")
        imports.update(("result", "byte_views"))
        returned = "result::Result<byte_views::Buffer>"
        statements.extend((f"auto native_result = {call};",
                           "if (!native_result.present) { return result::err<byte_views::Buffer>(native_result.error); }",
                           "return byte_views::adopt(native_result.value);"))
    elif layers := _text_shape(result.removeprefix("constref_").removeprefix("ref_"), types, OWNED_TEXT_PAYLOADS):
        imports.update(("result", "strings"))
        returned, decoded = _decode_public_text(layers, types)
        statements.extend((f"auto native_result = {call};", *decoded))
    elif shape := _public_shape(result, types):
        returned = shape.name
        imports.update(shape.imports)
        statements.append(f"auto native_result = {call};")
        statements.extend(_decode_public_value(shape, "native_result"))
    else:
        returned = _public_binding_type(result, types)
        if receiver is None:
            statements.append(f"{call};" if returned == "void" else f"return {call};")
        elif returned == "void":
            returned = "result::Status"
            statements.extend((f"{call};", "return result::success();"))
        else:
            returned = f"result::Result<{returned}>"
            statements.append(f"return result::ok({call});")
    visibility = "export "
    qualification = ""
    if receiver is not None:
        pin, unpin, readonly = receiver
        imports.add("result")
        error = ("result::failure_with" if returned == "result::Status" else
                 "result::err_with" + returned.removeprefix("result::Result"))
        statements[:0] = _pin_resource(pin, unpin, error)
        visibility = ""
        qualification = " const" if readonly else ""
    body = "\n".join(f"    {line}" for line in statements)
    return f"{visibility}{returned} {alias}({', '.join(declaration)}){qualification} {{\n{body}\n}}", imports


def _resource_pointer(kind, types):
    if kind == "ptr":
        return ForeignPointer("void", False)
    return next((pointer for pointer, alias in types.pointers.items() if alias == kind), None)


def _resource_label(prefix, name, labels):
    label = f"{prefix}_resource_{name}"
    while label in labels:
        label += "_"
    labels.add(label)
    return label


def _resource_binding(plan, functions, status_codes, types, names, presets, *, parent=None, child_methods=()):
    acquire, acquire_type, parameters = functions[plan.acquire]
    release, release_type, release_parameters = functions[plan.release]
    key, pin, unpin, close, adopt = names
    error = f"result::err_with<{plan.name}>"
    qualification = ""
    visibility = "export "
    initial = []
    if parent is not None:
        receiver = _resource_pointer(parameters[0].kind, types) if parameters else None
        if receiver is None or receiver.name != parent.name:
            raise ValueError("the first acquisition parameter must match the receiver resource pointer type")
        parameters = parameters[1:]
        qualification = " const" if receiver.readonly else ""
        visibility = ""
        initial = _pin_resource(pin, unpin, error)
    declare, arguments, statements, imports, output = _public_arguments(
        parameters, types, extract_output=plan.output is not None, presets=presets.get(plan.acquire))
    if parent is not None:
        arguments.insert(0, "native_receiver")
    imports.add("result")
    call = f"{acquire}({', '.join(arguments)})"
    if plan.output is None:
        if plan.acquire in status_codes:
            raise ValueError("pointer-returning acquisition does not have a status code")
        output = acquire_type
        statements.append(f"auto native_output = {call};")
    else:
        if _public_binding_type(acquire_type, types) != "int":
            raise ValueError("acquisition through an output argument requires an integer status code")
        cleanup = f"if (native_output != 0) {{ {release}(native_output); }} " if plan.release_on_error else ""
        statements.insert(0, "int native_output = 0;")
        statements.extend((f"auto native_status = {call};",
                           f"if (native_status != {status_codes.get(plan.acquire, 0)}) {{ "
                           f'{cleanup}return {error}(native_status, "could not acquire native resource"); }}'))
    pointer = _resource_pointer(output, types)
    if pointer is None or pointer.readonly:
        raise ValueError("acquisition needs a writable C pointer as its result or output argument")
    if len(release_parameters) != 1 or _resource_pointer(release_parameters[0].kind, types) != pointer:
        raise ValueError("release must take the same C pointer type as its only parameter")
    if release_type != ("c_int" if plan.release_status else "void"):
        expected = "int" if plan.release_status else "void (or set release_status for an int result)"
        raise ValueError(f"release must return {expected}")
    operation = "owned_by_status" if plan.release_status else "owned_by"
    adopt_signature = f"{output}, i64" if parent is not None else output
    adopt_arguments = "native_output, native_lease" if parent is not None else "native_output"
    definition = f"extern c i64 {adopt}({adopt_signature}) as {operation} {plan.release};"
    statements.extend((f"auto new_lease = {adopt}({adopt_arguments});",
                       f'if (new_lease == 0) {{ return {error}(-1, "could not acquire native resource"); }}',
                       f"return result::ok({plan.name}({key}(new_lease)));"))
    body = "\n".join(f"    {line}" for line in (*initial, *statements))
    factory = (f"{visibility}result::Result<{plan.name}> {plan.factory}({', '.join(declare)})"
               f"{qualification} {{\n{body}\n}}")
    methods = [f"export class {plan.name} {{", "    private int owner;",
               f"    void init({key} lease) {{ owner = lease.handle; }}",
               f"    void close() {{ {close}(owner); owner = 0; }}"]
    for symbol, name in plan.methods.items():
        label, returned, arguments = functions[symbol]
        receiver = _resource_pointer(arguments[0].kind, types) if arguments else None
        if receiver is None or receiver.name != pointer.name:
            raise ValueError(f"{symbol}: the first method parameter must match the resource pointer type")
        method, used = _public_wrapper(name, label, returned, arguments[1:], types,
                                       status_codes.get(symbol), receiver=(pin, unpin, receiver.readonly),
                                       presets=presets.get(symbol))
        imports.update(used)
        methods.extend("    " + line for line in method.splitlines())
    for method in child_methods:
        methods.extend("    " + line for line in method.splitlines())
    methods.append("};")
    return definition, "\n".join(methods), factory, imports


def generate_bindings(header, language, symbols=(), *, library=None, output=None, include_dirs=(), cpp_standard="17",
                      prefix="ffi", definitions=(), resource_dir=None, bulk=False, namespace=None, skip_unsupported=False,
                      warning=None, package_cflags=(), target=None, sysroot=None, enum_names=(), c_strings=(),
                      pointer_args=(), buffer_args=(), packed_args=(), variadics=(), overloads=(), compile_flags=(),
                      native_standard=None,
                      text_outputs=(), include_as=None, owned_text_results=(), exports=(), status_results=(),
                      resources=None, argument_values=(), discard_outputs=(), constant_names=()):
    header = os.fspath(header)
    if include_as is not None:
        if not re.fullmatch(r"<[^<>\r\n]+>", include_as):
            raise ValueError("include_as requires a header in angle brackets")
        include_headers((include_as,), None)
    system_header = header.startswith("<")
    if not system_header:
        header = Path(header).resolve(strict=True)
    symbols = tuple(compact_native_names(symbol) for symbol in symbols)
    constant_names = tuple(dict.fromkeys(compact_native_names(name) for name in constant_names))
    if any(not _CONSTANT_SYMBOL.fullmatch(name) or language == "c" and "::" in name for name in constant_names):
        raise ValueError("constant names must be C or C++ identifiers, qualified with :: when needed")
    public = _public_export_names(exports)
    resource_plans = _resource_plans(resources or {}, public, language)
    acquires = {plan.acquire for plan in resource_plans}
    resource_methods = {symbol for plan in resource_plans for symbol in plan.methods}
    resource_symbols = tuple(dict.fromkeys(symbol for plan in resource_plans
                                           for symbol in (plan.acquire, plan.release, *plan.methods)))
    public_symbols = public.keys() | resource_methods | acquires
    status_codes = _status_results(status_results, public_symbols)
    presets = _preset_arguments(argument_values, discard_outputs, public_symbols)
    if not bulk:
        symbols += (*public, *resource_symbols)
    if overloads and language != "cpp":
        raise ValueError("overload selection requires a C++ header")
    explicit = {}
    for annotation in overloads:
        name, signature = _overload_signature(annotation)
        explicit.setdefault(name, []).append(signature)
    symbols = tuple(dict.fromkeys((*symbols, *explicit)))
    if not (symbols or bulk or enum_names or constant_names):
        raise ValueError("select functions, enums, or constants from the header")
    text_arguments = {}
    for annotation in c_strings:
        name, separator, position = annotation.rpartition(":")
        if not separator or not name or (position != "return" and not re.fullmatch(r"[1-9][0-9]*", position)):
            raise ValueError("C string annotations use SYMBOL:NUMBER or SYMBOL:return")
        text_arguments.setdefault(compact_native_names(name), set()).add(position if position == "return" else int(position))
    pointer_arguments = _pointer_modes(pointer_args, "pointer")
    for symbol, options in presets.items():
        for position, preset in options.items():
            if preset.kind == "discard":
                modes = pointer_arguments.setdefault(symbol, {})
                if modes.setdefault(position, "out") != "out":
                    raise ValueError(f"discarded argument {position} of {symbol!r} requires out mode")
    for plan in resource_plans:
        if plan.output is not None:
            if plan.output in presets.get(plan.acquire, {}):
                raise ValueError(f"resource {plan.name!r} cannot preset its output argument {plan.output}")
            modes = pointer_arguments.setdefault(plan.acquire, {})
            if modes.setdefault(plan.output, "out") != "out":
                raise ValueError(f"resource {plan.name!r} needs an out pointer at argument {plan.output}")
    buffer_arguments = _pointer_modes(buffer_args, "buffer")
    packed_arguments = {}
    for annotation in packed_args:
        name, separator, position = annotation.rpartition(":")
        if not separator or not name or not re.fullmatch(r"[1-9][0-9]*", position):
            raise ValueError("packed byte annotations use SYMBOL:NUMBER")
        packed_arguments.setdefault(compact_native_names(name), set()).add(int(position))
    text_outputs = {compact_native_names(symbol) for symbol in text_outputs}
    owned_text_results = {compact_native_names(symbol) for symbol in owned_text_results}
    if conflicts := text_outputs & owned_text_results:
        raise ValueError(f"choose one text result mode for {min(conflicts)!r}")
    extra_arguments = {}
    for annotation in variadics:
        name, separator, raw = annotation.partition("=")
        name = compact_native_names(name).strip()
        if not separator or not name:
            raise ValueError("variadic annotations use SYMBOL=TYPE,TYPE")
        extras = tuple(kind.strip() for kind in raw.split(",")) if raw.strip() else ()
        if unsupported := set(extras) - _VARIADIC_TYPES:
            raise ValueError(f"unsupported variadic argument type {min(unsupported)!r}")
        if extra_arguments.setdefault(name, extras) != extras:
            raise ValueError(f"conflicting variadic annotations for {name}")
    probes = {}
    for symbol in symbols:
        if symbol in explicit:
            for signature in explicit[symbol]:
                probes[f"probe_{len(probes)}"] = symbol, f"static_cast<{signature}>(&{symbol})"
        elif language == "cpp" and "<" in symbol:
            cpp_name_parts(symbol)
            probes[f"probe_{len(probes)}"] = symbol, f"&{symbol}"
        elif not _SYMBOL.fullmatch(symbol) or language == "c" and "::" in symbol:
            raise ValueError("symbols must be C or C++ function names, qualified with :: when needed")
    constant_probes = {f"yc_constant_probe_{index}": name for index, name in enumerate(constant_names)}
    if any(not _SYMBOL.fullmatch(name) or "~" in name or language == "c" and "::" in name for name in enum_names):
        raise ValueError("enum names must be C or C++ identifiers, qualified with :: when needed")
    if bulk and (symbols or system_header):
        raise ValueError("bulk import requires a local header and no explicit symbols")
    if namespace and (not bulk or language != "cpp" or not _SYMBOL.fullmatch(namespace) or "~" in namespace):
        raise ValueError("a namespace filter requires bulk import of a C++ header")
    if not _PREFIX.fullmatch(prefix):
        raise ValueError("the binding prefix must be a Y identifier")

    unsaved = None
    needs_wrapper = system_header or (not bulk and (probes or constant_probes))
    source = b"yc_bindings_input" if needs_wrapper else header.as_posix().encode("utf-8")
    if system_header or probes or constant_probes:
        if bulk:
            header_source = header.read_bytes()
        else:
            directive, = include_headers((header,), None)
            header_source = directive.encode("utf-8")
        if language == "cpp" and (probes or constant_probes):
            lines = [f"namespace {_PROBE_NAMESPACE} {{"]
            lines.extend(f"auto {name} = {expression};" for name, (_, expression) in probes.items())
            lines.extend(f"constexpr auto {probe} = ({name});" for probe, name in constant_probes.items())
            lines.append("}")
        else:
            lines = [f"__extension__ static __auto_type {probe} = ({name});"
                     for probe, name in constant_probes.items()]
        contents = header_source + ("\n" + "\n".join(lines) + "\n").encode("utf-8")
        unsaved = _UnsavedFile(source, contents, len(contents))
    clang = load_clang(library)
    resource_dir = clang_resource_dir(clang, resource_dir)
    standard = native_standard or ("c11" if language == "c" else f"c++{cpp_standard}")
    flags = ["-x", "c" if language == "c" else "c++", f"-std={standard}"]
    if target is not None:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", target):
            raise ValueError(f"invalid Clang target triple {target!r}")
        flags.append("--target=" + target)
    if sysroot is not None:
        root = Path(sysroot).resolve()
        if not root.is_dir():
            raise ValueError(f"Clang sysroot is not a directory: {root}")
        flags.append("--sysroot=" + os.fspath(root))
    if resource_dir is not None:
        flags.extend(("-resource-dir", os.fspath(resource_dir)))
    for directory in include_dirs:
        flags.extend(("-I", os.fspath(directory)))
    flags.extend(compile_flags)
    package_defines, package_cflags = split_defines(package_cflags)
    flags.extend(package_cflags)
    flags.extend("-D" + definition for definition in macro_definitions((*package_defines, *definitions)))
    arguments = (c_char_p * len(flags))(*(flag.encode("utf-8") for flag in flags))
    index = clang.clang_createIndex(0, 0)
    unit = None
    definitions = []
    constants = []
    wrappers = []
    resource_functions = {}
    standard_imports = set()
    labels = set(public.values()) | {plan.name for plan in resource_plans}
    type_prefixes = tuple(f"{prefix}_{part}_" for part in ("pointer", "record", "scalar", "callback", "release", "borrow"))
    named = symbols or enum_names or constant_names
    group_name = named[0] if named else header.stem
    group = re.sub(r"[^A-Za-z0-9_]+", "_", group_name.replace("~", "destroy_"))
    types = _Types(prefix, group)
    try:
        unit = clang.clang_parseTranslationUnit(index, source, arguments, len(arguments),
                                               byref(unsaved) if unsaved is not None else None,
                                               int(unsaved is not None), 0)
        if not unit:
            raise ValueError(f"libclang could not parse {header}")
        _check_diagnostics(clang, unit, resource_dir)
        selected, enums = _declarations(clang, unit, symbols, bulk, namespace, enum_names)
        names = probes.keys() | constant_probes.keys()
        probe_variables = _probe_variables(clang, unit, names) if names else {}
        if probes:
            selected.update(_probe_declarations(clang, probe_variables, probes))
        if unused := text_arguments.keys() - selected.keys():
            raise ValueError(f"select the annotated C string function {min(unused)!r} with --symbol or --all")
        if unused := text_outputs - selected.keys():
            raise ValueError(f"select the annotated text output function {min(unused)!r} with --symbol or --all")
        if unused := owned_text_results - selected.keys():
            raise ValueError(f"select the annotated owned text function {min(unused)!r} with --symbol or --all")
        if unused := public.keys() - selected.keys():
            raise ValueError(f"public binding {min(unused)!r} was not selected")
        if unused := set(resource_symbols) - selected.keys():
            raise ValueError(f"resource function {min(unused)!r} was not selected")
        if unused := pointer_arguments.keys() - selected.keys():
            raise ValueError(f"select the annotated pointer function {min(unused)!r} with --symbol or --all")
        if unused := buffer_arguments.keys() - selected.keys():
            raise ValueError(f"select the annotated buffer function {min(unused)!r} with --symbol or --all")
        if unused := packed_arguments.keys() - selected.keys():
            raise ValueError(f"select the annotated packed byte function {min(unused)!r} with --symbol or --all")
        if unused := extra_arguments.keys() - selected.keys():
            raise ValueError(f"select the annotated variadic function {min(unused)!r} with --symbol or --all")
        for name, cursor in enums.items():
            for member, value in _enum_constants(clang, name, cursor):
                if not re.fullmatch(_COMPONENT, member):
                    raise ValueError(f"enum member {name}::{member} needs a Y identifier")
                label = f"{prefix}_{name.replace('::', '_')}_{member}"
                while label in labels or label.startswith(type_prefixes):
                    label = prefix + "_enum_" + label.removeprefix(prefix + "_")
                labels.add(label)
                constants.append(f"const int {label} = {value};")
        for probe, name in constant_probes.items():
            kind, value = _read_header_constant(clang, probe_variables.get(probe), name)
            label = f"{prefix}_{name.replace('::', '_')}"
            while label in labels or label.startswith(type_prefixes):
                label = prefix + "_constant_" + label.removeprefix(prefix + "_")
            labels.add(label)
            if kind == "text":
                expected = value
                value = "u8" + json.dumps(value.decode("utf-8"), ensure_ascii=False)
            else:
                expected = int(value == "true") if kind == "bool" else int(value)
            constants.append("#native_constant " + format_native_constant(language, name, expected))
            constants.append(f"const {kind} {label} = {value};")
        for symbol, overloads in selected.items():
            if not overloads:
                raise ValueError(f"function {symbol!r} was not declared in the header")
            alias = public.get(symbol)
            if alias is not None and len(overloads) != 1:
                raise ValueError(f"select one overload of {symbol!r} to export as {alias!r}")
            label_part = (re.sub(r"[^A-Za-z0-9_]+", "_", symbol).rstrip("_") if "<" in symbol else
                          symbol.replace("::", "_").replace("~", "destroy_"))
            base = f"{prefix}_{label_part}"
            for position, cursor in enumerate(overloads.values(), 1):
                current = (_Types(types.prefix, types.group, types.pointers.copy(), types.scalars.copy(),
                                  types.records.copy(), types.callbacks.copy(), types.ownership_helpers.copy(),
                                  types.owner_pointees.copy(), types.value_shapes.copy())
                           if skip_unsupported else types)
                try:
                    result, parameters, target = _function_binding(
                        clang, cursor, symbol, language, current, c_strings=text_arguments.get(symbol, ()),
                        pointer_arguments=pointer_arguments.get(symbol), buffer_arguments=buffer_arguments.get(symbol),
                        packed_arguments=packed_arguments.get(symbol, ()), extra=extra_arguments.get(symbol),
                        text_output=symbol in text_outputs, owned_text_result=symbol in owned_text_results)
                except ValueError as error:
                    if not skip_unsupported or alias is not None or symbol in resource_symbols:
                        raise ValueError(f"{symbol}: {error}") from error
                    if warning is not None:
                        warning(f"skipped {symbol}: {error}")
                    continue
                types = current
                if alias is not None and (bytes_result := ForeignOwnedBytes.parse("owned_" + result)):
                    result = bytes_result.signature()
                label = base if len(overloads) == 1 else f"{base}_{position}"
                while label in labels or label.startswith(type_prefixes):
                    label = prefix + "_fn_" + label.removeprefix(prefix + "_")
                labels.add(label)
                kinds = ", ".join(parameter.kind for parameter in parameters)
                definitions.append(f"extern {language} {result} {label}({kinds}) as {target};")
                if symbol in resource_symbols:
                    resource_functions[symbol] = label, result, parameters
                if any(parameter.kind.startswith("packed_") for parameter in parameters):
                    standard_imports.add("byte_views")
                if alias is not None and symbol not in acquires:
                    try:
                        wrapper, imports = _public_wrapper(alias, label, result, parameters, types,
                                                           status_codes.get(symbol), presets=presets.get(symbol))
                    except ValueError as error:
                        raise ValueError(f"{symbol}: {error}") from error
                    wrappers.append(wrapper)
                    standard_imports.update(imports)
    finally:
        if unit:
            clang.clang_disposeTranslationUnit(unit)
        clang.clang_disposeIndex(index)
    if resource_plans:
        key, pin, unpin, close = (_resource_label(prefix, name, labels) for name in ("key", "pin", "unpin", "close"))
        definitions.extend((f"extern c i64 {pin}(i64) as y_resource_pin;",
                            f"extern c void {unpin}(i64) as y_resource_unpin;",
                            f"extern c void {close}(i64) as y_resource_close;"))
        wrappers.append(f"class {key} {{ int handle; void init(int value) {{ handle = value; }} }};")
        pointers = {}
        child_methods = {plan.name: [] for plan in resource_plans}
        for plan in resource_plans:
            _, returned, parameters = resource_functions[plan.acquire]
            kind = (returned if plan.output is None else
                    next(parameter.kind for parameter in parameters if parameter.position == plan.output).removeprefix("out_"))
            pointer = _resource_pointer(kind, types)
            if pointer is None or pointer.readonly:
                raise ValueError(f"resource {plan.name}: acquisition needs a writable C pointer as its result or output argument")
            pointers[plan.name] = pointer
        for plan in resource_plans:
            adopt = _resource_label(prefix, f"adopt_{plan.name}", labels)
            try:
                definition, owner, factory, imports = _resource_binding(
                    plan, resource_functions, status_codes, types, (key, pin, unpin, close, adopt), presets,
                    parent=pointers.get(plan.receiver), child_methods=child_methods[plan.name])
            except ValueError as error:
                raise ValueError(f"resource {plan.name}: {error}") from error
            definitions.append(definition)
            wrappers.append(owner)
            if plan.receiver is None:
                wrappers.append(factory)
            else:
                child_methods[plan.receiver].append(factory)
            standard_imports.update(imports)
    if not (definitions or constants):
        raise ValueError("no supported declarations were selected in the header")
    if include_as is not None:
        include = f"#include {language} {include_as}"
    elif system_header:
        include = f"#include {language} {header}"
    else:
        try:
            location = Path(os.path.relpath(header, Path(output).resolve().parent)) if output else header
        except ValueError:
            location = header
        path = location.as_posix()
        if any(character in path for character in ('"', "\r", "\n")):
            raise ValueError("native header paths cannot contain quotes or line breaks")
        include = f'#include {language} "{path}"'
    aliases = [
        f"extern pointer {alias} as {'const ' if pointer.readonly else ''}{pointer.name.replace('struct:', 'struct ', 1)};"
        for pointer, alias in types.pointers.items()
    ]
    scalars = [f"extern scalar {alias}({scalar.scalar}) as {scalar.native_type};"
               for scalar, alias in types.scalars.items()]
    callbacks = [f"extern callback {alias}({', '.join(arguments)}) returns {result};"
                 for (result, arguments), alias in types.callbacks.items()]
    records = [declaration for _, declaration in types.records.values()]
    helpers = [declaration for entries in types.ownership_helpers.values() for declaration in entries]
    imports = [f"import std.{module} as {alias};"
               for module, alias in (("result", "result"), ("text", "strings"), ("option", "options"),
                                     ("bytes", "byte_views")) if alias in standard_imports]
    if imports:
        imports.append("")
    public_code = ("", *wrappers) if wrappers else ()
    return "\n".join([include, "", *imports, *constants, *aliases, *scalars, *callbacks, *records,
                      *helpers, *definitions, *public_code, ""])
