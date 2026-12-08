from bisect import bisect_right
from collections import defaultdict, deque
from contextlib import contextmanager, nullcontext
from copy import copy
from dataclasses import dataclass, field, replace
from functools import lru_cache
from hashlib import sha256
from itertools import accumulate, chain, product
from math import prod
from pathlib import Path
import re
from types import MappingProxyType
from ..foreign import (
    ForeignArrayArgument, ForeignRecordArgument, MEMORY_PARAMETERS, PACKED_BYTE_TYPE, REAL_BINDINGS, RESULTS, SCALARS,
    cpp_binding_features, parse_declaration, parse_signature_type,
)
from ..foreign_types import (
    BORROWED_TEXT_PAYLOADS, CALLBACK_REALS, ForeignArray, ForeignBitField, ForeignCallback, ForeignRecord,
    ForeignReference, parse_callback_declaration,
    parse_indexed_record_declaration, parse_optional_declaration, parse_pointer_declaration,
    parse_record_declaration, parse_scalar_declaration,
)
from ..ir import (
    DebugArray, DebugBlock, DebugObject, DebugReference, DebugScalar, I64_MAX, I64_MIN, MEMORY_SIZE, REGISTERS,
    debug_variable_fits_memory,
)
from ..text_format import FORMAT_TAGS, format_argument_slots
from .tokens import *
from .preprocessor import Preprocesser
from . import codegen, generics, inference, overloads
from .call_layout import (
    DefaultParameters, NamedArgumentError, NamedCall, bind_named_arguments, has_named_arguments, ordered_arguments,
    parameter_names,
)
from .float_literals import decimal_float_bits, float_literal_bits
from .integer_literals import integer_literal, normalize_subscripts
from .text_literals import decode_text_literal

_KEYWORDS = frozenset((
    "struct", "class", "void", "in", "asm", "if", "do", "while", "for",
    "out", "outnum", "else", "elseif", "elif", "func", "return",
    "continue", "break", "switch", "case", "default", "auto", "real", "bool", "true", "false",
    "namespace", "public", "private", "using", "generator", "yield", "let", "guard", "discard", "must_use",
))
_RESERVED = {"TOKEN": _KEYWORDS, "VAR": _KEYWORDS | {"int", "double"}, "SCOPED_TOKEN": frozenset()}
_CAPTURE_GROUP = {
    "CONST", "REGS", "REF_TYPE", "TYPE", "STRING", "UTF8_LITERAL", "RETURN_ARRAY_TYPE", "FIELD_NAME", "SLICE_NAME", "SCOPED_NAME",
    "ACCESS_LEVEL", "BOOLEAN_LITERAL",
}
_NO_MATCH = object()
_GRAMMAR_CHOICE = re.compile(r"<([^<>]*)>")
_BINARY_OPERATORS = {
    "|": ("OR", 1), "^": ("XOR", 2), "&": ("AND", 3),
    "+": ("ADD", 4), "-": ("SUB", 4),
    "*": ("MUL", 5), "/": ("DIV", 5), "%": ("MOD", 5),
}
_TEXT_SELECTOR_PATTERNS = {
    "TEXT_INDEX": "receiver[index]", "TEXT_SECTION": "receiver[lower:upper]",
    "TEXT_STRIDE": "receiver[lower:upper:step]",
}
_FOREIGN_REAL_TYPE = r"real(?:32)?|long_double"
_POSSIBLE_TYPED_SCALAR = re.compile(
    rf"\b(?:{_FOREIGN_REAL_TYPE}|bool|text|true|false|const|optional|tuple|pair|variant|expected|to_real|to_int|real_bits|real_from_bits)\b|"
    rf'\bu8"|"""|"\s*[+\[]|\bstd_function_|_(?:{_FOREIGN_REAL_TYPE}|bool|boolean)(?:\b|_[0-9]+\b)|[0-9]\.|\.[0-9]|[0-9][eE][+-]?[0-9]'
)
_FOREIGN_TYPED_SCALAR = re.compile(
    rf"(?:^extern\s+(?:c|cpp)\s+|[(,]\s*)"
    rf"(?:std_function_|(?:[a-z]+_)*(?:{_FOREIGN_REAL_TYPE}|bool|boolean)(?:\b|_[0-9]+\b))"
)
_FOREIGN_SCALAR_FIELD = re.compile(rf"\b(?:{_FOREIGN_REAL_TYPE}|bool|std_array_(?:{_FOREIGN_REAL_TYPE}|bool)_[0-9]+)\b")
_FOREIGN_TYPE_NODES = frozenset(
    ("FOREIGN_RECORD", "FOREIGN_OPTIONAL", "FOREIGN_TUPLE", "FOREIGN_VARIANT", "FOREIGN_EXPECTED",
     "FOREIGN_CALLBACK", "FOREIGN_POINTER", "FOREIGN_SCALAR")
)
_DECLARATION_NODES = _FOREIGN_TYPE_NODES | {
    "DIM", "LET", "FUNC", "STRUCTURE", "TYPE_ALIAS", "EXTERN", "FOREIGN", "METHOD_IMPLEMENTATION", "GENERATOR",
}
_TEMPLATE_DECLARATIONS = {"TEMPLATE_ALIAS", "TEMPLATE_STRUCTURE", "TEMPLATE_FUNCTION"}
_REAL_COMPARISONS = {"==": "FEQUAL", "!=": "FEQUAL", "<": "FLESS", ">": "FGREATER",
                     "<=": "FLE", ">=": "FGE"}
_SURFACE_EXPRESSIONS = frozenset((
    "ADD", "ARRIDX", "CALL", "COLLECTION_SLICE", "DIV", "EMPTY_COLLECTION", "INTERPOLATED_TEXT", "MUL",
    "JUDGE", "MEMBERSHIP", "RESULT_ACCESS", "TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE", "VAR",
))


_CONTROL_ERRORS = {
    "BREAK": "break requires a loop or switch",
    "CONTINUE": "continue requires a loop",
    "RETURN": "return requires a function or method",
}
_RETURN_DISCOVERY_IGNORED = frozenset((
    "ASM", "BREAK", "COND", "CONTINUE", "DECR", "DEFER", "EQUAL", "INCR", "OUTNUM", "PRINT",
))
_RETURN_DISCOVERY_CONTROL = frozenset(("CASELIST", "DO", "ELIF", "FOR", "IF", "SWITCH", "WHILE"))
_MODULE_COMPONENTS = frozenset(("MODULE_IMPORT", "MODULE_EXPORT", "MODULE_REEXPORT", "MODULE_EXTENSION"))
MODULE_REFERENCE_NODES = frozenset((
    "SCOPED_NAME", "SCOPED_TOKEN", "VAR", "RETURN_ARRAY_TYPE", "GENERIC_TYPE", "TEMPLATE_SPEC",
))
_OPTIONAL_SYNTAX = (
    (("auto[",), frozenset(("DESTRUCTURE",))),
    (("let ",), frozenset(("LET",))),
    (("guard",), frozenset(("GUARD",))),
    (("assert ",), frozenset(("ASSERT",))),
    (("...",), frozenset(("VARIADIC_PARAMETER", "SPREAD_ARGUMENT"))),
    (("discard",), frozenset(("DISCARD",))),
    (("using",), frozenset(("TYPE_ALIAS", "TEMPLATE_ALIAS", "USING_RESOURCE"))),
    (("<",), frozenset(("GENERIC_TYPE", "TEMPLATE_FUNCTION", "TEMPLATE_STRUCTURE"))),
    (("::",), frozenset(("SCOPED_NAME", "SCOPED_TOKEN"))),
    (("public", "private"), frozenset(("MEMBER_VISIBILITY",))),
    (("namespace",), frozenset(("NAMESPACE",))),
    (("ref",), frozenset(("REF_TYPE",))),
    (("const ref",), frozenset(("CONST_REF_TYPE",))),
    (("const",), frozenset(("CONST_SLICE_TYPE", "CONST_METHOD"))),
    (("borrow",), frozenset(("BORROW_RETURN_TYPE", "BORROW_PARAMETERS"))),
    (("optional",), frozenset(("FOREIGN_OPTIONAL",))),
    (("tuple",), frozenset(("FOREIGN_TUPLE",))),
    (("variant",), frozenset(("FOREIGN_VARIANT",))),
    (("expected",), frozenset(("FOREIGN_EXPECTED",))),
    (("true", "false"), frozenset(("BOOLEAN_LITERAL",))),
    (('u8"', '"""'), frozenset(("UTF8_LITERAL",))),
    (('b"',), frozenset(("BYTE_LITERAL",))),
    (("import",), frozenset(("MODULE_IMPORT",))),
    (("use extension",), frozenset(("MODULE_EXTENSION",))),
    (("export",), frozenset(("MODULE_EXPORT", "MODULE_REEXPORT"))),
    (("try",), frozenset(("TRY_CATCH",))),
    (("?",), frozenset(("TRY_RESULT",))),
)
_OPTIONAL_COMPONENTS = frozenset().union(*(names for _, names in _OPTIONAL_SYNTAX))


class ModuleReference(str):
    """A parsed operand whose scoped names can be resolved against imports."""

    __slots__ = ()


def _mark_module_reference(name):
    return ModuleReference(name) if "::" in name else name


class SemanticError(ValueError):
    def __init__(self, message, offset):
        super().__init__(message)
        self.offset = offset


class CompilationCancelled(Exception):
    """Stop analysis when the editor buffer has changed."""


def check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise CompilationCancelled


@dataclass(frozen=True, slots=True)
class ParameterType:
    name: str
    dimensions: tuple[int, ...] = ()
    reference: bool = False
    callback: ForeignCallback | None = None
    foreign_array: bool = False
    terminated_text: bool = False
    literal_text: bool = False
    writable_array: bool = False
    array_length: int | None = None
    typed_record: bool = False
    slice: bool = False
    typed_reference: bool = False
    readonly: bool = False
    cpp_span: bool = False
    function_target: str | None = None

    @property
    def slots(self):
        return 2 if self.slice else 1

    @property
    def fixed_array(self):
        return self.reference and bool(self.dimensions)

    @property
    def object_value(self):
        return not (self.reference or self.dimensions or self.foreign_array or self.slice
                    or self.name in inference.SCALAR_TYPES | {"void"})


@dataclass(slots=True)
class _DeferredLayout:
    expression: ASTNode
    scope: inference.TypeScope
    element_type: str | None
    target: inference.TypeVariable
    dependency: inference.TypeVariable
    statement_index: int
    loop_element: bool = False
    list_projection: bool = False
    method_anchor: tuple[str, int | None] | None = None
    assumed_methods: frozenset[tuple[str, int | None]] = frozenset()


class _MethodArgumentPending(inference.LayoutPending):
    def __init__(self, pending, method_anchor):
        super().__init__(pending.dependency)
        self.method_anchor = method_anchor


@dataclass(frozen=True, slots=True)
class _CleanupAction:
    code: str
    resource: y_token | None = None


class _CleanupScope(list):
    text_head = None


@dataclass(frozen=True, slots=True)
class _YieldConsumer:
    area: varea
    body: ASTNode
    bindings: tuple[ASTNode, ...]
    kind: str
    value_slot: str
    index_slot: str | None
    cleanup_depth: int
    stop: str
    controls: dict
    active_generators: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ResultHandler:
    layout: y_token
    destination: str
    label: str
    cleanup_depth: int
    scope: varea
    checkpoint: tuple[str, str]
    borrow_origins: set[y_token] = field(default_factory=set)


@lru_cache(maxsize=256)
def _regex_matcher(pattern, match_at_cursor):
    if match_at_cursor:
        # The built-in grammar anchors each regex to the current source suffix.
        anchor = len(pattern) - len(pattern.lstrip("("))
        if pattern.startswith("^", anchor):
            pattern = pattern[:anchor] + pattern[anchor + 1:]
        return re.compile(pattern).match
    return re.compile(pattern).search


def _rule_parts(rule):
    while rule:
        prefix = rule[0]
        if prefix in "@$":
            closing = rule.find(prefix, 1)
            if closing < 0:
                yield None, None, rule
                return
            part = rule[1:closing]
            yield prefix, part, rule
            rule = rule[closing + 1:]
        else:
            closing = rule.find("$")
            keyword = rule if closing < 0 else rule[:closing]
            yield "literal", keyword, rule
            rule = rule[len(keyword):]


class _ParseState:
    def __init__(self, source, components, cancelled=None, *, module_syntax=False, qualify_reference=None,
                 track_parse_matches=False):
        self.source = source
        self.components = components
        self.cancelled = cancelled
        self.qualify_reference = qualify_reference
        self.track_parse_matches = track_parse_matches
        self.memo = {}
        self.expressions = {}
        # A rule requiring a missing spelling cannot match the built-in grammar.
        self.unavailable = frozenset().union(
            *(names for spellings, names in _OPTIONAL_SYNTAX if not any(marker in source for marker in spellings))
        )
        if not module_syntax:
            self.unavailable |= _MODULE_COMPONENTS
        self.fail_position = 0
        self.fail_rule = ""
        self.fail_name = ""

    def syntax_match(self, kind, rule):
        return SyntaxMatch(kind, rule) if self.track_parse_matches else None

    def _implicit_selector_value(self, value, offset, reason):
        return ASTNode("CONST", "", [value], [], value, offset, syntax_match=self.syntax_match("implicit", reason))

    def expression(self, start, minimum=1):
        """Consume infix operators by precedence, with left associativity."""
        key = start, minimum
        cached = self.expressions.get(key)
        if cached is not None:
            return cached
        failure = False, start, [], []
        self.expressions[key] = failure
        source = self.source
        matched, end, left, operands = self.components["UNARY"]._recognize(self, start)
        if not matched and source.startswith('"', start):
            matched, end, left, operands = self.components["STRING"]._recognize(self, start)
            if matched and (minimum > 1 or source.startswith(("+", "*", "["), end)):
                left = [replace(left[0], name="TEXT_LITERAL")]
            else:
                matched = False
        if not matched:
            return failure

        while source.startswith("[", end):
            selector = self._text_selector(left[0], end)
            if selector is None:
                break
            item, end = selector
            left, operands = [item], item.oplist
        while end < len(source):
            operator = source[end]
            candidate = _BINARY_OPERATORS.get(operator)
            if candidate is None:
                break
            opcode, precedence = candidate
            if precedence < minimum:
                break
            matched, right_end, right, args = self.expression(end + 1, precedence + 1)
            if not matched and operator == "/" and source.startswith('"', end + 1):
                matched, right_end, right, args = self.components["STRING"]._recognize(self, end + 1)
            if not matched:
                break
            operands = operands + args
            left = [ASTNode(
                name=opcode, rule=f"${left[0].name}${operator}${right[0].name}$",
                oplist=operands, children=[left, right], source=source[start:right_end], offset=start,
                syntax_match=SyntaxMatch("expression", f"{operator} · precedence {precedence} · left associative")
                if self.track_parse_matches else None,
            )]
            end = right_end
        result = True, end, left, operands
        self.expressions[key] = result
        return result

    def _text_selector(self, receiver, start):
        source = self.source
        matched, end, lower, _ = self.expression(start + 1)
        if matched and source.startswith("]", end):
            name, indices = "TEXT_INDEX", lower
        elif source.startswith(":", end if matched else start + 1):
            colon = end if matched else start + 1
            upper_found, upper_end, upper, _ = self.expression(colon + 1)
            end = upper_end if upper_found else colon + 1
            name = "TEXT_SECTION"
            indices = [lower[0] if matched else self._implicit_selector_value("0", start, "Omitted lower bound"),
                       upper[0] if upper_found else self._implicit_selector_value(str(I64_MAX), colon,
                                                                                  "Omitted upper bound")]
            if source.startswith(":", end):
                separator = end
                stride_found, stride_end, stride, _ = self.expression(separator + 1)
                end = stride_end if stride_found else separator + 1
                name = "TEXT_STRIDE"
                omitted = str(int(not matched) | (int(not upper_found) << 1))
                indices.extend([stride[0] if stride_found else self._implicit_selector_value("1", separator,
                                                                                               "Omitted step"),
                                self._implicit_selector_value(omitted, separator, "Slice omission flags")])
            if not source.startswith("]", end):
                return None
        else:
            return None
        end += 1
        parts = [receiver, *indices]
        node = ASTNode(name, "", [operand for part in parts for operand in part.oplist],
                       [[part] for part in parts], source[receiver.offset:end], receiver.offset,
                       syntax_match=self.syntax_match("selector", _TEXT_SELECTOR_PATTERNS[name]))
        return node, end


class Compoment:
    def __init__(self, name_, config_, repeat_, no_start, is_keywords, components=None,
                 *, expression=False, match_at_cursor=False, rule_matches=None):
        self.configs = config_
        self.rule_matches = rule_matches
        self._rules = {
            rule: tuple((kind, _regex_matcher(part, True) if kind == "@" and match_at_cursor else part, remaining)
                        for kind, part, remaining in _rule_parts(rule))
            for rule in config_
        }
        self._literal_starts = {}
        self._optional = {
            rule: _OPTIONAL_COMPONENTS.intersection(part for kind, part, _ in items if kind == "$")
            for rule, items in self._rules.items()
        } if match_at_cursor else {}
        self.name = name_
        self.repeat = repeat_
        self.no_start = no_start
        self.is_keywords = is_keywords
        self.expression = expression
        self.match_at_cursor = match_at_cursor
        self.components = components if components is not None else {}

    def HandleR(self, rule, text):
        state = _ParseState(text, self.components)
        success, end, operands, children = self._match_rule(rule, state, 0)
        return success, text[end:], operands, children

    def _match_rule(self, rule, state, cursor):
        start = cursor
        source = state.source
        operands = []
        children = []
        qualify = state.qualify_reference
        if qualify is not None and self.name not in MODULE_REFERENCE_NODES:
            qualify = None
        for kind, part, remaining in self._rules[rule]:
            if kind == "@":
                if self.match_at_cursor:
                    match = part(source, cursor)
                    base = 0
                else:
                    match = _regex_matcher(part, False)(source[cursor:])
                    base = cursor
                if match is None:
                    break
                end = base + match.end()
                if self.name in _RESERVED:
                    token = source[cursor:end]
                    if token in _RESERVED[self.name]:
                        return False, start, operands, children
                    token = normalize_subscripts(token) if "[" in token else token
                    operands.append(qualify(token) if qualify is not None else token)
                elif self.name in _CAPTURE_GROUP:
                    token = match.group()
                    if self.name == "STRING":
                        token = re.sub(r'\\(["\\])', r'\1', token[1:-1])
                    elif self.name == "BOOLEAN_LITERAL":
                        token = "1" if token == "true" else "0"
                    elif self.name == "RETURN_ARRAY_TYPE":
                        token = normalize_subscripts(token)
                    elif self.name == "CONST" and not token.removeprefix("-").isdigit():
                        token = str(integer_literal(token))
                    operands.append(qualify(token) if qualify is not None else token)
                cursor = end
            elif kind == "$":
                success, cursor, code, arguments = state.components[part]._recognize(state, cursor)
                if not success:
                    break
                operands.extend(arguments)
                children.append(code)
            elif kind is None:
                return False, start, operands, children
            elif source.startswith(part, cursor):
                cursor += len(part)
            else:
                break
        else:
            if self.name in {"GENERIC_TYPE", "TEMPLATE_SPEC"}:
                spelling = source[start:cursor]
                operands = [qualify(spelling) if qualify is not None else spelling]
            elif self.name == "CASE_VALUE" and rule == "$GENERIC_IDENTIFIER$":
                operands = [source[start:cursor]]
            elif self.name == "RETURN_ARRAY_TYPE" and rule.startswith("$GENERIC_TYPE$"):
                spelling = normalize_subscripts(source[start:cursor])
                operands = [qualify(spelling) if qualify is not None else spelling]
            return True, cursor, operands, children

        if cursor > state.fail_position:
            state.fail_position = cursor
            state.fail_rule = remaining
            state.fail_name = self.name
        return False, start, operands, children

    def Rrcognize(self, text):
        state = _ParseState(text, self.components)
        success, end, code, operands = self._recognize(state, 0)
        return success, text[end:], code, operands

    def _recognize(self, state, cursor):
        if self.expression:
            matched, end, children, operands = state.expression(cursor)
            if not matched:
                return False, cursor, [], []
            node = ASTNode(
                name=self.name, rule=f"${children[0].name}$", oplist=operands,
                children=[children], source=state.source[cursor:end], offset=cursor,
                syntax_match=state.syntax_match("expression", "Delegated to the precedence parser"),
            )
            return True, end, [node], operands
        success = False
        result = []
        operands = []
        alternatives = state.memo.get(self)
        if alternatives is None:
            alternatives = tuple(
                (rule, {}, self._literal_starts.get(rule)) for rule in self._rules
                if state.unavailable.isdisjoint(self._optional.get(rule, ()))
            )
            state.memo[self] = alternatives
        while True:
            best = None
            for rule, cache, starts in alternatives:
                cached = cache.get(cursor)
                if cached is _NO_MATCH:
                    continue
                if cached is None:
                    # An in-progress attempt also fails on immediate re-entry.
                    cache[cursor] = _NO_MATCH
                    if starts and not state.source.startswith(starts, cursor):
                        continue
                    matched, end, arguments, children = self._match_rule(rule, state, cursor)
                    if not matched:
                        continue
                    cached = end, arguments, children
                    cache[cursor] = cached
                end, arguments, children = cached
                if best is None or end > best[0]:
                    best = end, arguments, children, rule

            if best is None:
                return success, cursor, result, operands
            end, operands, children, rule = best
            success = True
            syntax_match = self.rule_matches[rule] if self.rule_matches is not None else None
            if self.name == "CALL" and rule == "$SCOPED_TOKEN$.$CALL$":
                rule = "$TOKEN$.$CALL$"
            node = ASTNode(name=self.name, rule=rule, oplist=operands,
                           children=children, source=state.source[cursor:end], offset=cursor, syntax_match=syntax_match)
            result.append(node)
            if not self.repeat or cursor == end:
                return success, end, result, operands
            cursor = end
            check_cancelled(state.cancelled)


def _index_literal_starts(components):
    """Find rules that must begin with one of a set of complete literal fragments."""
    def rule_starts(parts, active):
        if not parts:
            return None
        kind, fragment, _ = parts[0]
        if kind == "literal" and fragment:
            return (fragment,)
        if kind == "$" and fragment in components:
            return component_starts(fragment, active)
        return None

    @lru_cache(maxsize=None)
    def component_starts(name, active):
        component = components[name]
        if name in active or component.expression:
            return None
        prefixes = {}
        for parts in component._rules.values():
            first = rule_starts(parts, active | {name})
            if first is None:
                return None
            prefixes.update(dict.fromkeys(first))
        return tuple(prefixes) or None

    for name, component in components.items():
        active = frozenset({name})
        component._literal_starts = {rule: starts for rule, parts in component._rules.items()
                                     if (starts := rule_starts(parts, active)) is not None}


@lru_cache(maxsize=8)
def _grammar_components(contents, built_in, track_parse_matches=False):
    components = {}
    shared = MappingProxyType(components)
    for line_number, line in enumerate(contents.splitlines(keepends=True), 1):
        line = line.replace(" ", "")
        if not line.strip():
            continue
        declaration, _, attributes = line.rpartition(":")
        if not declaration:
            declaration, attributes = line, ""
        name, _, alternatives = declaration.partition(":")
        rules = alternatives.split("#")
        if not rules[-1]:
            rules.pop()
        alternatives = [Compiler.revise_config(rule) for rule in rules]
        configs = tuple(chain.from_iterable(alternatives))
        matches = None
        if track_parse_matches:
            matches = {}
            for alternative, expansions in enumerate(alternatives, 1):
                for expansion, rule in enumerate(expansions, 1):
                    matches.setdefault(rule, SyntaxMatch("grammar", rule, name, line_number, alternative, expansion))
        components[name] = Compoment(name, configs, "REPEAT" in attributes, "NO_START" in attributes,
                                    "IS_KEYWORDS" in attributes, shared, expression="EXPRESSION" in attributes,
                                    match_at_cursor=built_in, rule_matches=matches)
    if built_in:
        _index_literal_starts(components)
    return shared


class Compiler:
    def __init__(self, *, trace=True, track_statements=False, track_blocks=False, track_declarations=False,
                 track_overloads=False, track_parse_matches=False,
                 cancelled=None, entry=None, entry_source=None, track_unsafe=False):
        self._track_statements = track_statements
        self._track_blocks = track_blocks
        self._track_unsafe = track_unsafe
        self.track_parse_matches = track_parse_matches
        self._source_register_uses = 0
        self._blocks = {}
        self.inferred_declarations = {} if track_declarations else None
        self.selected_overloads = defaultdict(set) if track_overloads else None
        self.syntax_diagnostic = ""
        self.syntax_position = None
        self.components = {}
        self.grammar_identity = None
        self.trace = trace
        self.cancelled = cancelled
        self._module_scopes = {}
        self._module_exports = frozenset()
        self._overloads = {}
        self._overload_targets = frozenset()
        self._call_names = frozenset()
        self._packed_byte_type = None
        self._integer_range_type = None
        self._list_type = None
        self._dict_type = None
        self._record_list_type = None
        self._text_record_list_type = None
        self._owned_record_type = None
        self._list_dict_type = None
        self._text_list_type = None
        self._text_dict_type = None
        self._text_groups_type = None
        self._set_types = ()
        self._owned_text_type = None
        self._path_type = None
        self._data_classes = frozenset()
        self._generators = {}
        self._active_generators = set()
        self._standard_println = None
        self._standard_calls = {}
        self.entry = entry
        self._entry_source = entry_source
        self._function_arity = {}
        self._function_types = {}
        self._inference_checks = inference.InferenceChecks()
        self._call_sites = []
        self._deferred = [_CleanupScope()]
        self._text_origins = {}
        self._specializations = None

    def _trace(self, *values):
        print(*values, file=None if self.trace is True else self.trace)

    def ana2(self, text, codes=(), *, module_syntax=False, qualify_reference=None):
        if module_syntax and qualify_reference is None:
            qualify_reference = _mark_module_reference
        state = _ParseState(text, self.components, self.cancelled, module_syntax=module_syntax,
                            qualify_reference=qualify_reference, track_parse_matches=self.track_parse_matches)
        self.syntax_diagnostic = ""
        self.syntax_position = None
        length = len(text)
        result = list(codes)
        cursor = 0

        while cursor != length:
            check_cancelled(self.cancelled)
            if self.trace is not None:
                progress = 100 - 100 * (length - cursor) / length
                self._trace(f"解析进度:{progress:.2f}%")

            for sentence in self.components.values():
                if sentence.no_start:
                    continue
                matched, end, statements, _ = sentence._recognize(state, cursor)
                if matched and end > cursor:
                    cursor = end
                    result.extend(statements)
                    break
            else:
                fail_pos = self.syntax_position = state.fail_position
                context_start = max(0, fail_pos - 20)
                context = text[context_start:fail_pos + 30]
                pointer_offset = fail_pos - context_start
                snippet = text[cursor:cursor + 50]
                if length - cursor > 50:
                    snippet += "..."

                self.syntax_diagnostic = "\n".join((
                    f"  位置: 字符 {fail_pos}/{length}",
                    f"  上下文: ...{context}...",
                    f"           {' '*pointer_offset}^ 此处失败",
                    f"  最后尝试的非终结符: {state.fail_name}",
                    f"  最后尝试的规则: {state.fail_rule}",
                    f"  当前待解析: {snippet}",
                    "=" * 60,
                ))
                if self.trace is not None:
                    self._trace(f"\n{'='*60}\n编译错误!\n{self.syntax_diagnostic}\n")
                return False, result

        return True, result

    @staticmethod
    def revise_config(original_str):
        alternatives = [match[1].split("|") for match in _GRAMMAR_CHOICE.finditer(original_str)]
        rules = []
        for combination in product(*alternatives):
            choices = iter(combination)
            rules.append(_GRAMMAR_CHOICE.sub(lambda _: next(choices), original_str))
        return rules

    def construct_componets(self, file_path):
        path = Path(file_path).resolve()
        built_in = path == Path(__file__).with_name("grammar.txt").resolve()
        grammar = path.read_text(encoding="utf-8-sig")
        self.grammar_identity = built_in, sha256(grammar.encode("utf-8")).digest()
        self.components = _grammar_components(grammar, built_in, self.track_parse_matches)
        if self.trace is not None:
            for name, component in self.components.items():
                self._trace(name, list(component.configs))
    def Complie_file(self, text, *, on_syntax=None):
        state,codelists=self.ana2(text)
        if on_syntax is not None:
            on_syntax(state, codelists)
        if not state:
            return False,""
        return self.compile_statements(text, codelists)

    def compile_statements(self, text, codelists, *, module_scopes=None, module_exports=None, packed_byte_type=None,
                           integer_range_type=None, list_type=None, dict_type=None, record_list_type=None,
                           list_dict_type=None, text_list_type=None,
                           text_dict_type=None, text_groups_type=None, set_types=(), owned_text_type=None, path_type=None,
                           standard_println=None, standard_calls=None, extension_routes=None):
        self._module_scopes = module_scopes or {}
        self._module_exports = module_exports or frozenset()
        self._packed_byte_type = packed_byte_type
        self._integer_range_type = integer_range_type
        self._list_type = list_type
        self._dict_type = dict_type
        self._record_list_type = record_list_type
        self._text_record_list_type = None
        self._owned_record_type = None
        if record_list_type is not None:
            collections = record_list_type.rpartition("::")[0]
            self._text_record_list_type = f"{collections}::TextRecordList"
            self._owned_record_type = f"{collections}::OwnedRecord"
        self._list_dict_type = list_dict_type
        self._text_list_type = text_list_type
        self._text_dict_type = text_dict_type
        self._text_groups_type = text_groups_type
        self._set_types = set_types
        self._owned_text_type = owned_text_type
        self._path_type = path_type
        self._standard_println = standard_println
        self._standard_calls = standard_calls or {}
        self._extension_routes = extension_routes or {}
        self._extension_offsets = tuple(sorted(self._extension_routes)) if any(self._extension_routes.values()) else ()
        self._must_use_offsets = set()
        self._variadic_offsets = set()
        if "must_use" in text or "..." in text:
            codelists = [self._normalize_parameters(statement) for statement in codelists]
        if re.search(r"\?[.\[(]", text):
            codelists = [self._lower_chained_tries(statement) for statement in codelists]
        codelists = [self._expand_data_class(statement) for statement in self._namespace_declarations(codelists)]
        self._data_classes = frozenset(
            node.oplist[0] for statement in codelists
            if (node := self._statement_declaration(statement)).name == "STRUCTURE"
            and node.rule.startswith("data$EMPTY$class")
        )
        self._generators = {}
        symbols = set()
        for statement in codelists:
            node = self._statement_declaration(statement)
            if node.name == "GENERATOR":
                name = node.oplist[1]
                if name in self._generators:
                    raise SemanticError(f"duplicate generator {name!r}", node.offset)
                self._generators[name] = node
                self._validate_generator(node)
            elif node.name in {"FUNC", "TEMPLATE_FUNCTION", "EXTERN"}:
                symbols.add(node.oplist[1].partition("<")[0])
        if conflict := next((name for name in self._generators if name in symbols), None):
            raise SemanticError(f"generator {conflict!r} conflicts with a function", self._generators[conflict].offset)
        codelists = [statement for statement in codelists if self._statement_declaration(statement).name != "GENERATOR"]
        configured_entry = self.entry
        if configured_entry is None and self._entry_source is not None:
            self.entry = self._implicit_entry(codelists)
        try:
            specializations = generics.prepare(codelists, _KEYWORDS | inference.SCALAR_TYPES,
                                               self._parameter_declarations, self._linked_items, self._module_scopes)
            self._specializations = specializations if specializations.templates or specializations.methods else None
            while True:
                try:
                    check_cancelled(self.cancelled)
                    materialized = specializations.materialized_statements()
                    if self._specializations is not None:
                        specializations.index_positions()
                    return self._compile_prepared(text, materialized)
                except generics.DeclarationNeeded as request:
                    specializations.include_declaration(request)
                except generics.SpecializationNeeded as request:
                    specializations.include_inferred(request)
                except generics.MethodNeeded as request:
                    specializations.include_method(request)
                except generics.DefaultArgumentsNeeded:
                    continue
        except generics.TypeExpansionError as error:
            raise SemanticError(str(error), error.offset) from error
        finally:
            self._specializations = None
            self.entry = configured_entry

    def _normalize_parameters(self, node):
        if node.name == "VARIADIC_PARAMETER":
            self._variadic_offsets.add(node.offset)
            kind, identifier = [part for part in inference.expression_children(node) if part.name != "EMPTY"]
            name = identifier.oplist[0]
            if "[" in name or name in REGISTERS:
                raise SemanticError("a variadic parameter needs a plain name", identifier.offset)
            declared = replace(identifier, name="SLICE_NAME", oplist=[name+"[]"])
            return replace(node, name="DIM", rule="$CONST_SLICE_TYPE$$EMPTY$$SLICE_NAME$",
                           oplist=[kind.oplist[0], name+"[]"], children=[[kind], [declared]])
        rule = node.rule
        children = node.children
        if node.name in {"FUNC", "TEMPLATE_FUNCTION"} and rule.startswith("must_use$EMPTY$"):
            self._must_use_offsets.add(node.offset)
            rule = rule.removeprefix("must_use$EMPTY$")
            children = children[1:]
        return replace(node, rule=rule, children=[[self._normalize_parameters(child) for child in group]
                                                 for group in children])

    def _implicit_entry(self, statements):
        declarations = [next(inference.expression_children(statement)) if statement.name == "SENTENCE" else statement
                        for statement in statements]
        names = (child for node in declarations if node.name == "FUNC" and node.oplist[1] == "main"
                 for child in inference.expression_children(node) if child.name == "FUNCNAME")
        if not any(self._entry_source(name.offset) for name in names):
            return None
        allowed = _DECLARATION_NODES | _TEMPLATE_DECLARATIONS
        for node in declarations:
            if node.name not in allowed:
                return None
            if node.name in {"DIM", "LET"}:
                parts = list(inference.expression_children(node))
                while parts:
                    part = parts.pop()
                    if part.name == "CALL" and part.oplist[0] == "main":
                        return None
                    parts.extend(inference.expression_children(part))
        return "main"

    def _compile_prepared(self, text, codelists):
        try:
            codelists, overload_groups = overloads.rename_functions(
                codelists, self._parameter_declarations, self._parameter_type,
                self._module_scopes, self._module_exports, self.entry,
            )
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        typed_scalars = self._uses_typed_scalars(text, codelists)
        collect_returns = re.search(r"\bauto\s+[A-Za-z][A-Za-z0-9_]*[<(]", text) is not None
        if not typed_scalars and not collect_returns:
            with codegen.compilation_context():
                return True, self.real_compile(codelists, overload_groups=overload_groups)
        trace = self.trace
        try:
            self.trace = None
            with codegen.compilation_context():
                self.real_compile(codelists, typed_scalars=typed_scalars, collect_returns=collect_returns,
                                  overload_groups=overload_groups)
            returns = {label: inference.resolved_type(kind) for label, kind in self._function_types.items()}
        finally:
            self.trace = trace
        with codegen.compilation_context():
            return True, self.real_compile(codelists, typed_scalars=typed_scalars, known_returns=returns,
                                           overload_groups=overload_groups)

    def _expect_expression_type(self, expression, target, *, fallback=False):
        if self._specializations is None:
            return
        node = inference.unwrap_value(expression)
        if node.name == "TERNARY":
            _, first, second = inference.expression_children(node)
            for branch in (first, second):
                self._expect_expression_type(branch, target, fallback=fallback)
            return
        if node.name == "ARRAY_LITERAL" and target.dimensions:
            element_type = inference.InferredType(target.storage_name, target.dimensions[1:])
            for element in inference.array_literal_elements(node):
                self._expect_expression_type(element, element_type, fallback=fallback)
            return
        if node.name in inference.NUMERIC_OPERATIONS or node.name in inference.INTEGER_ONLY_OPERATIONS:
            expected_scalar = inference.resolved_type(target.name)
            if (expected_scalar in ("int", "real") and not target.aggregate and target.function_target is None
                    and (expected_scalar == "int" or node.name in inference.NUMERIC_OPERATIONS)):
                for operand in inference.expression_children(node):
                    self._expect_expression_type(operand, target, fallback=fallback)
            return
        if node.name == "TRY_RESULT":
            target = generics.ExpectedResultPayload(target)
            node = next(inference.expression_children(node))
        if node.name == "RESULT_ACCESS":
            last = node.children[-1][-1]
            node = next(inference.expression_children(last))
        if node.name in {"CALL", "RESULT_METHOD"}:
            key = self._statement_index, node.offset
            if fallback:
                self._expected_calls.setdefault(key, target)
            else:
                self._expected_calls[key] = target

    def _infer_contextual_items(self, items, infer, expected_type):
        types = []
        pending = []
        for index, item in enumerate(items):
            try:
                types.append(infer(item))
            except ValueError as error:
                if generics.unresolved_type_arguments(error) is None:
                    raise
                pending.append((index, error))
                types.append(None)
        if pending:
            known_types = [(index, item, kind) for index, (item, kind) in enumerate(zip(items, types, strict=True), 1)
                           if kind is not None]
            if not known_types:
                raise pending[0][1]
            known = expected_type(known_types)
            kind = inference.resolved_type(known.name)
            if isinstance(kind, inference.TypeVariable):
                raise inference.LayoutPending(kind)
            if isinstance(kind, inference.InferredType):
                known = kind
            if known.borrowed or known.is_slice or known.storage_name == "void":
                raise pending[0][1]
            for index, _ in pending:
                self._expect_expression_type(items[index], known, fallback=True)
                types[index] = infer(items[index])
        return types

    def _default_call_target(self, node, area):
        if default := self._standard_calls.get(node.offset):
            target, legacy = default
            name = node.oplist[0]
            if name != target.rsplit("::", 1)[1]:
                return name
            label = inference.qualified_function(name, area, self._call_names)
            symbol = area.find_token(name)
            if self._specializations is not None and self._specializations.call_template(name, area.namespace)[1]:
                return name
            if label == legacy and (symbol is None or symbol.kind == token_type.function):
                return target
            if symbol is None and area.find_type(name) is None and label not in self._call_names:
                return target
        return node.oplist[0]

    def _resolve_call(self, node, area, infer):
        if (target := self._default_call_target(node, area)) != node.oplist[0]:
            node = replace(node, oplist=[target, *node.oplist[1:]])
        if (node.rule != "$TOKEN$.$CALL$" and inference.indirect_function(node, area) is None
                and inference.qualified_function(node.oplist[0], area, self._generators) in self._generators):
            raise SemanticError("use a generator call directly as the source of a for-in loop", node.offset)
        namespace = self._list_type.rpartition("::")[0] if self._list_type else None
        if namespace is not None and target in {f"{namespace}::list", f"{namespace}::sorted", f"{namespace}::dict"}:
            values = inference.call_arguments(node, self._linked_items)
            parameter = "entries" if target.endswith("::dict") else "values"
            source = self._standard_collection_argument(values, parameter)
            if source is not None and inference.is_empty_array_literal(source):
                node = replace(node, oplist=[f"{target}<int>", *node.oplist[1:]])
            elif target == f"{namespace}::list" and len(values) == 1:
                actual = self._collection_source_type(values[0], infer)
                kind = inference.resolved_type(actual.name)
                if (not isinstance(kind, inference.TypeVariable) and (actual.dimensions or actual.is_slice)
                        and actual.storage_name not in NUMERIC_TYPES | {"text"}):
                    factory = ("text_records" if self._specializations is not None
                               and self._specializations.text_record(actual.storage_name, node.offset) else "records")
                    target = f"{namespace}::{factory}"
                    node = replace(node, oplist=[target, *node.oplist[1:]])
        elif namespace is not None and target == f"{namespace}::zip" and self._specializations is not None:
            arguments = inference.call_arguments(node, self._linked_items)
            if len(arguments) == 2:
                sources = tuple(self._collection_source_type(value, infer) for value in arguments)
                if (all(source.dimensions or source.is_slice for source in sources)
                        and any(self._specializations.text_record(source.storage_name, node.offset)
                                for source in sources)):
                    node = replace(node, oplist=[f"{namespace}::zip_text_arrays", *node.oplist[1:]])
                    return self._resolve_generic_call(node, area,
                                                      lambda value: self._collection_source_type(value, infer))
        generic = template = None
        if self._specializations is not None and node.rule != "$TOKEN$.$CALL$":
            base, opening, arguments = node.oplist[0].partition("<")
            ordinary = inference.qualified_function(base, area, self._call_names)
            if ordinary in self._call_names:
                generic, template = self._specializations.call_template(base, area.namespace)
                if (template is not None and template.function and generic != ordinary
                        and inference.qualified_function(base, area, (ordinary, generic)) == generic
                        and inference.indirect_function(node, area, collect_returns=self._collect_returns) is None):
                    node = replace(node, oplist=[generic + opening + arguments, *node.oplist[1:]])
        if self._overloads and inference.indirect_function(node, area, collect_returns=self._collect_returns) is None:
            name = inference.qualified_function(node.oplist[0], area, self._call_names)
            if candidates := self._overloads.get(name):
                fallback = (template is not None and template.function and name == generic and not node.packed_variadic)
                label = self._select_overload(name, candidates, node, area, infer, allow_no_match=fallback)
                if label is not None and node.oplist[0] != label:
                    node = replace(node, oplist=[label, *node.oplist[1:]])
        return self._resolve_generic_call(node, area, infer)

    @staticmethod
    def _standard_collection_argument(arguments, parameter):
        for index, argument in enumerate(arguments):
            if argument.name == "NAMED_ARGUMENT":
                if argument.children[0][0].source == parameter:
                    return inference.unwrap_value(argument.children[-1][0])
            elif index == 0:
                return inference.unwrap_value(argument)
        return None

    @staticmethod
    def _collection_source_type(argument, infer):
        if argument.name == "NAMED_ARGUMENT":
            argument = tuple(inference.expression_children(argument))[-1]
        return infer(inference.contextual_text_literals(argument))

    def _select_overload(self, name, candidates, node, area, infer, *, readonly=None, parameters=None,
                         allow_no_match=False):
        arguments = inference.call_arguments(node, self._linked_items)
        expectations = self._expected_calls.copy() if allow_no_match else None

        def expect_argument(argument, kind):
            self._expect_expression_type(argument, inference.InferredType(kind), fallback=True)

        def infer_argument(argument):
            try:
                return infer(argument)
            except SemanticError as error:
                raise inference.InferenceError(str(error), error.offset) from error

        try:
            label = overloads.choose(name, candidates, arguments, parameters or self._declared_parameters,
                                     self._parameter_names, self._overload_defaults, area.namespace.partition("::")[0],
                                     node.offset, infer_argument, self._same_function_signature,
                                     owner=class_owner(area), readonly=readonly,
                                     expect_argument=expect_argument if self._specializations is not None else None,
                                     allow_no_match=allow_no_match)
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        if label is None:
            self._expected_calls = expectations
            return None
        self._record_function_selection(node, self._overload_targets[label].declaration)
        return label

    def _record_function_selection(self, node, declaration):
        if self.selected_overloads is not None and node.offset is not None and not self._collect_returns:
            spelling = node.source.partition("(")[0].partition("<")[0]
            if word := re.search(r"[A-Za-z][A-Za-z0-9_]*$", spelling):
                self.selected_overloads[node.offset + word.start()].add(declaration)

    def _resolve_generic_call(self, node, area, infer):
        name = node.oplist[0]
        plan = self._specializations
        if plan is None or inference.indirect_function(node, area, collect_returns=self._collect_returns) is not None:
            return node
        label = inference.qualified_function(name, area, self._function_types)
        base, explicit, options = name.partition("<")
        generic_name, template = plan.call_template(base, area.namespace)
        use_template = label not in self._function_types
        if not use_template and template is not None and template.function and generic_name == label:
            signature = self._declared_parameters.get(label, ())
            use_template = not overloads.matches_signature(
                inference.call_arguments(node, self._linked_items), signature, self._parameter_names.get(label, ()),
                self._default_parameters.get(label), node.offset, infer, self._same_function_signature,
            )
        if use_template and label not in plan.layouts:
            if template is not None and (template.function or inference.constructor_class(
                    node, area, self._function_types) is None):
                if template.node.name == "TEMPLATE_ALIAS":
                    raise SemanticError(f"generic type alias {generic_name!r} requires explicit type arguments", node.offset)
                arguments = inference.call_arguments(node, self._linked_items)
                declaration = template.node if template.function else generics.constructor_declaration(template.node)
                parameters = self._parameter_declarations(declaration) if declaration is not None else ()
                category = "function" if template.function else "type"
                bindings = (plan.explicit_arguments(generic_name, category, template, options, area.namespace, node.offset)
                            if explicit else None)
                label = plan.deduce(generic_name, template, parameters, arguments,
                                    infer, node.offset, collect_returns=self._collect_returns,
                                    infer_default=lambda expression, scope: self._infer_generic_default(expression, scope, area),
                                    explicit=bindings,
                                    expected=self._expected_calls.get((self._statement_index, node.offset)))
                if label not in (self._function_types if template.function else plan.layouts):
                    raise generics.SpecializationNeeded(label, self._statement_index, node.offset,
                                                       function=template.function)
                if template.function and generic_name in self._overloads and self.selected_overloads is not None:
                    declarator = next(child for child in inference.expression_children(template.node)
                                      if child.name in {"FUNCNAME", "TEMPLATE_SPEC"})
                    self._record_function_selection(node, declarator.offset)
                node = replace(node, oplist=[label, *node.oplist[1:]])
        if label in plan.layouts and area.find_type(label) is None:
            raise generics.DeclarationNeeded(label, self._statement_index, node.offset)
        plan.require_function(label, self._statement_index, node.offset)
        self._use_generic_defaults(label, node)
        result = inference.resolved_type(self._function_types.get(label))
        if isinstance(result, inference.InferredType):
            kind = result.storage_name
            if kind in plan.layouts and area.find_type(kind) is None:
                raise generics.DeclarationNeeded(kind, self._statement_index, node.offset)
        return node

    def _resolve_method(self, owner, method, node, area, *, readonly=False):
        label = f"{owner}.{method}"
        plan = self._specializations
        generic = plan.methods.get(label) if plan is not None else None
        fallback = False
        # The variadic lowering has already packed inputs for this ordinary signature.
        if generic is not None and label not in self._variadic_parameters:
            template, visibility = generic
            fallback = ((not readonly or "$CONST_METHOD$" in template.node.rule)
                        and (visibility.name != "MEMBER_VISIBILITY" or visibility.oplist[0] != "private"
                             or class_owner(area) == owner))

        def infer(expression):
            return self._infer_at_scope(expression, area, None)

        if candidates := self._overloads.get(label):
            selected = self._select_overload(label, candidates, node, area, infer, readonly=readonly,
                                             allow_no_match=fallback)
            if selected is not None:
                if selected in self._class_method_defaults:
                    self._use_generic_defaults(selected, node)
                return selected
        elif "<" not in method and label in self._function_types:
            if not fallback:
                if label in self._class_method_defaults:
                    self._use_generic_defaults(label, node)
                if generic is not None:
                    self._record_method_selection(node, self._method_declarations.get(label))
                return label
            private = self._inference_checks.private_methods.get(label)
            available = ((not readonly or label in self._inference_checks.const_methods)
                         and (private is None or private == class_owner(area)))
            if available:
                method_anchor = (label, node.offset)
                try:
                    if overloads.matches_signature(
                            inference.call_arguments(node, self._linked_items), self._declared_parameters[label],
                            self._parameter_names[label], self._overload_defaults.get(label),
                            node.offset, infer, self._same_function_signature, direct=True,
                            assume_pending=method_anchor in self._method_anchors):
                        if label in self._class_method_defaults:
                            self._use_generic_defaults(label, node)
                        self._record_method_selection(node, self._method_declarations.get(label))
                        return label
                except _MethodArgumentPending:
                    raise
                except inference.LayoutPending as pending:
                    if self._collect_returns:
                        raise _MethodArgumentPending(pending, method_anchor) from pending
                    raise
        if plan is not None:
            return self._resolve_generic_method(owner, method, node, area)
        return label

    def _record_method_selection(self, node, declaration):
        if self.selected_overloads is None or self._collect_returns or declaration is None:
            return
        while node.rule == "$TOKEN$.$CALL$":
            node = node.children[1][0]
        target = next(inference.expression_children(node), None)
        if (target is not None and target.offset is not None and node.offset is not None
                and target.offset >= node.offset and node.source.startswith(target.source, target.offset - node.offset)):
            self.selected_overloads[target.offset].add(declaration)

    def _resolve_generic_method(self, owner, method, node, area):
        plan = self._specializations
        name, explicit, options = method.partition("<")
        label = f"{owner}.{name}"
        entry = plan.methods.get(label)
        if entry is None:
            if explicit:
                raise SemanticError(f"unknown generic method {label!r}", node.offset)
            return label
        template, _ = entry
        bindings = plan.explicit_arguments(label, "method", template, options, area.namespace, node.offset) if explicit else {}
        if len(bindings) == len(template.parameters):
            label = f"{label}<{','.join(bindings.values())}>"
        else:
            arguments = inference.call_arguments(node, self._linked_items)
            declarations = self._parameter_declarations(template.node)
            label = plan.deduce(
                label, template, declarations, arguments, lambda expression: self._infer_at_scope(expression, area, None),
                node.offset, collect_returns=self._collect_returns,
                infer_default=lambda expression, scope: self._infer_generic_default(expression, scope, area, owner),
                explicit=bindings, expected=self._expected_calls.get((self._statement_index, node.offset)),
            )
        if label not in self._function_types:
            source_scope = area.scopes[0][0] if isinstance(area, inference.TypeScope) else area
            frame = source_scope.find_top_father()
            enclosing = (f"{frame.father.name}.{frame.name}" if frame.father is not None and frame.father.is_structure
                         else frame.name)
            raise generics.MethodNeeded(owner, label, enclosing, self._statement_index, node.offset)
        self._use_generic_defaults(label, node)
        if self.selected_overloads is not None and not self._collect_returns:
            declarator = next(child for child in inference.expression_children(template.node)
                              if child.name in {"FUNCNAME", "TEMPLATE_SPEC"})
            self._record_method_selection(node, declarator.offset)
        return label

    def _deferred_defaults(self, label):
        if (defaults := self._class_method_defaults.get(label)) is not None:
            return defaults
        if self._specializations is not None:
            return self._specializations.default_arguments.get(label)
        return None

    def _use_generic_defaults(self, label, node):
        if (defaults := self._deferred_defaults(label)) is None:
            return
        arguments = inference.call_arguments(node, self._linked_items)
        if has_named_arguments(arguments):
            names = parameter_names(defaults.parameters)
            try:
                bound = bind_named_arguments(arguments, names, defaults.required, node.offset)
            except NamedArgumentError as error:
                raise SemanticError(str(error), error.offset) from error
            provided = tuple(index for index, _ in bound)
        else:
            provided = range(len(arguments))
        if defaults.request(provided):
            raise generics.DefaultArgumentsNeeded

    def _infer_generic_default(self, expression, parameters, caller, owner=None):
        caller = caller if isinstance(caller, inference.TypeScope) else inference.TypeScope(caller)
        scope = inference.TypeScope(parameters)
        scope.scopes.extend(caller.scopes[-1:])
        if owner is not None and (layout := scope.find_type(owner)) is not None:
            members = varea(None, name=owner)
            members.is_structure = True
            members.structure_layout = layout
            for field in layout.vars:
                members.append_var(copy(field))
            scope.scopes.insert(1, (members, members.binding_revision, layout))
            scope.receiver = owner
        checks = inference.InferenceChecks(
            typed_scalars=True, collect_returns=self._collect_returns,
            packed_byte_type=self._packed_byte_type, integer_range_type=self._integer_range_type,
            list_type=self._list_type, dict_type=self._dict_type,
            record_list_type=self._record_list_type, text_record_list_type=self._text_record_list_type,
            list_dict_type=self._list_dict_type,
            concrete_collection_types=(self._text_list_type, self._text_dict_type, self._text_groups_type, *self._set_types),
            private_methods=self._inference_checks.private_methods, const_methods=self._inference_checks.const_methods,
            resolve_call=self._resolve_call, resolve_method=self._resolve_method,
            expect_arguments=self._expect_call_arguments, same_function_signature=self._same_function_signature,
            infer_contextual_items=self._infer_contextual_items,
            lower_surface_expression=self._lower_surface_expression,
            data_classes=self._data_classes,
        )
        if expression.offset in self._active_generic_defaults:
            raise generics.TypeExpansionError("cannot infer a recursive generic default argument", expression.offset)
        self._active_generic_defaults.add(expression.offset)
        # Different specializations may infer this same source expression in one caller.
        expected_calls, self._expected_calls = self._expected_calls, {}
        try:
            actual = inference.infer_expression(expression, scope, self._function_types,
                                              self._flatten_method_call, self._linked_items, checks)
        except inference.InferenceError as error:
            if isinstance(error.__cause__, generics.TypeExpansionError):
                raise error.__cause__
            raise
        finally:
            self._expected_calls = expected_calls
            self._active_generic_defaults.remove(expression.offset)
        if self._collect_returns:
            self._inference_checks.numeric_types.extend(checks.numeric_types)
            if isinstance(kind := inference.resolved_type(actual.name), inference.TypeVariable):
                raise inference.LayoutPending(kind)
        return actual

    def _namespace_declarations(self, declarations, namespace=""):
        for statement in declarations:
            node = next(inference.expression_children(statement)) if statement.name == "SENTENCE" else statement
            if node.name == "NAMESPACE":
                name = node.oplist[0]
                if "[" in name:
                    raise SemanticError("namespace names must be identifiers", node.offset)
                body = next(child for child in inference.expression_children(node) if child.name == "AREA")
                yield from self._namespace_declarations(inference.expression_children(body), namespace + name + "::")
            elif not namespace:
                yield statement
            elif node.name not in {"AREA_S", "AREA_E"}:
                if ((node.name == "FOREIGN" or node.name in _FOREIGN_TYPE_NODES)
                        and self._module_scopes.get(node.offset) == namespace.removesuffix("::")):
                    yield node
                    continue
                if node.name not in {"DIM", "LET", "FUNC", "GENERATOR", "STRUCTURE", "TYPE_ALIAS", "TEMPLATE_ALIAS",
                                     "TEMPLATE_STRUCTURE", "TEMPLATE_FUNCTION"}:
                    raise SemanticError("a namespace may contain variables, functions, types, and nested namespaces",
                                        node.offset)
                index = 1 if node.name in {"DIM", "FUNC", "GENERATOR", "TEMPLATE_FUNCTION"} else 0
                operands = node.oplist.copy()
                label = operands[index] = namespace + operands[index]
                declarator = "TOKEN" if node.name == "LET" else "FUNCNAME"
                children = [[replace(child, oplist=[label]) if child.name == declarator else child
                             for child in group] for group in node.children]
                yield replace(node, oplist=operands, children=children)

    @staticmethod
    def _statement_declaration(statement):
        return next(inference.expression_children(statement)) if statement.name == "SENTENCE" else statement

    @classmethod
    def _lower_chained_tries(cls, node):
        children = [[cls._lower_chained_tries(child) for child in group] for group in node.children]
        lowered = replace(node, children=children)
        if node.name != "RESULT_ACCESS":
            return lowered
        head, *segments = inference.expression_children(lowered)
        path = []
        for segment in segments:
            step = next(inference.expression_children(segment)) if segment.name == "RESULT_PATH" else segment
            if step.name != "RESULT_UNWRAP":
                path.append(segment)
                continue
            if path:
                head = replace(node, children=[[head], path])
            head = ASTNode("TRY_RESULT", "$VALUE$?", head.oplist, [[head]], node.source, step.offset)
            path = []
        return replace(node, children=[[head], path]) if path else head

    def _expand_data_class(self, statement):
        node = self._statement_declaration(statement)
        if node.name != "STRUCTURE" or not node.rule.startswith("data$EMPTY$class"):
            return statement
        body = next(child for child in inference.expression_children(node) if child.name == "AREA")
        fields = []
        for member in inference.expression_children(body):
            if member.name in {"AREA_S", "AREA_E"}:
                continue
            field = self._statement_declaration(member)
            if (field.name != "DIM" or field.rule != "$TYPE$$EMPTY$$TOKEN$"
                    or field.oplist[0] not in SCALAR_TYPES or "[" in field.oplist[1]):
                raise SemanticError("data class fields must be scalar declarations without initializers", field.offset)
            fields.append(tuple(field.oplist[:2]))
        names = [name for _, name in fields]
        if len(set(names)) != len(names) or any(name in REGISTERS or name == "this" for name in names):
            raise SemanticError("data class fields need distinct names", node.offset)
        name = node.oplist[0].rsplit("::", 1)[-1]
        parameters = ",".join(f"{kind} {field}" for kind, field in fields)
        initialize = "".join(f"this.{field}={field};" for _, field in fields)
        compare = "".join(f"if(this.{field}!=other.{field}){{return false;}}" for _, field in fields)
        display = ", ".join(f"{field}={{this.{field}}}" for _, field in fields)
        defaults = ",".join(f"{kind} {field}=this.{field}" for kind, field in fields)
        text_fields = [field for kind, field in fields if kind == "text"]
        copied = name if not text_fields else f'borrow({",".join(["this", *text_fields])}) {name}'
        methods = (f'void init({parameters}){{{initialize}}}'
                   f'bool equals(const ref {name} other)const{{{compare}return true;}}'
                   f'void print()const{{println(f"{name}({display})");}}'
                   f'{copied} copy({defaults})const{{return {name}({",".join(names)});}}')
        source = Preprocesser().normalize_code("{" + methods + "}")
        state = _ParseState(source, self.components, self.cancelled)
        valid, end, generated, _ = self.components["AREA"]._recognize(state, 0)
        if not valid or end != len(source):
            raise SemanticError("could not generate data class methods", node.offset)

        def anchor(child):
            if child.name == "SENTENCE" and child.rule == "$CALL$;":
                call, = inference.expression_children(child)
                if call.oplist[0] == "println":
                    value, = inference.call_arguments(call, self._linked_items)
                    rendered = self._interpolation_format(inference.unwrap_value(value), output=True)
                    child = replace(child, rule="$FORMAT_HANDLE$;", children=[[rendered]])
            return replace(child, offset=node.offset,
                           children=[[anchor(part) for part in group] for group in child.children])

        expanded = replace(body, children=[*body.children[:-1],
                                            [anchor(child) for child in inference.expression_children(generated[0])
                                             if child.name == "SENTENCE"], body.children[-1]])
        return replace(node, children=[[expanded if child is body else child for child in group]
                                       for group in node.children])

    @staticmethod
    def _uses_typed_scalars(text, nodes):
        if _POSSIBLE_TYPED_SCALAR.search(text) is None:
            return False
        pending = list(nodes)
        while pending:
            node = pending.pop()
            if node.name in {"REAL_LITERAL", "BOOLEAN_LITERAL", "UTF8_LITERAL", "TEXT_LITERAL", "TEXT_INDEX", "TEXT_SECTION",
                             "TEXT_STRIDE",
                             "CONST_SLICE_TYPE", "CONST_METHOD", "CONST_REF_TYPE",
                             "FOREIGN_OPTIONAL", "FOREIGN_TUPLE", "FOREIGN_VARIANT", "FOREIGN_EXPECTED"} or (
                    node.name in {"TYPE", "RETURN_ARRAY_TYPE"}
                    and node.oplist[0].partition("[")[0] in {"real", "bool", "text"}):
                return True
            if node.name == "FOREIGN" and _FOREIGN_TYPED_SCALAR.search(node.source.partition(")")[0]):
                return True
            if node.name in {"FOREIGN_CALLBACK", "FOREIGN_RECORD"} and _FOREIGN_SCALAR_FIELD.search(node.source):
                return True
            if node.name == "FOREIGN_RECORD" and any(name in node.source for name in
                                                    ("std::optional<", "std::tuple<", "std::pair<", "std::variant<",
                                                     "std::expected<")):
                return True
            if node.name == "CALL" and inference.real_cast_name(node, {}):
                return True
            pending.extend(inference.expression_children(node))
        return False
    def cut_str(self,i,limits=50):
        if(len(i)<limits): return i
        else: return i[:limits]+"..."
    @staticmethod
    def _flatten_method_call(node):
        root, child_group = node[3]
        child = child_group[0]
        if child[1] != "$TOKEN$.$CALL$":
            operands = [node.oplist[0], *child.oplist]
            return replace(node, oplist=operands) if operands != node.oplist else node
        receiver = [node[2][0]]
        while child[1] == "$TOKEN$.$CALL$":
            receiver.append(child[2][0])
            child = child[3][1][0]
        return ASTNode(
            name="CALL", rule=node[1], oplist=[".".join(receiver), *child[2]],
            children=[root, [child]], source=node[4], offset=getattr(node, "offset", None),
        )

    @staticmethod
    def _mark_statement(code, offset):
        lines = code.splitlines(keepends=True)
        for index, line in enumerate(lines):
            if line.partition("//")[0].strip():
                if "// yc-source " not in line:
                    lines[index] = line.removesuffix("\n") + f"// yc-source {offset}\n"
                break
        return "".join(lines)

    @staticmethod
    def _linked_items(nodes):
        while nodes:
            first, *remaining = nodes[0][3]
            yield from first
            nodes = remaining[0] if remaining else []

    def _parameter_declarations(self, node):
        parameters = next((group[0] for group in node[3] if group and group[0][0] == "PAR"), None)
        return list(self._linked_items(parameters[3][0])) if parameters is not None else []

    def _parameter_count(self, node):
        return len(self._parameter_declarations(node))

    def _external_arity(self, node, offset):
        if self.area_tree.father is not None:
            raise SemanticError("extern declarations must appear at file scope", offset)
        if node[2][0] != "int":
            raise SemanticError("extern return type must be int", offset)
        declarations = self._parameter_declarations(node)
        for declaration in declarations:
            kind, name, *_ = declaration[2]
            if kind != "int" or "[" in name or "=" in declaration[1]:
                raise SemanticError("extern parameters must be scalar int without initializers",
                                    getattr(declaration, "offset", offset))
        return len(declarations)

    def _index_foreign_bindings(self, nodes):
        scopes = defaultdict(lambda: ({}, set()))
        bindings = defaultdict(list)
        ordinary = set()
        for node in nodes:
            if node.name == "SENTENCE":
                node = next(inference.expression_children(node))
            if node.name in {"FUNC", "EXTERN"}:
                ordinary.add(node.oplist[1])
            if node.name not in _FOREIGN_TYPE_NODES and node.name != "FOREIGN":
                continue
            namespace = self._module_scopes.get(node.offset, "")
            foreign_types, value_records = scopes[namespace]
            if node.name in _FOREIGN_TYPE_NODES:
                self._register_foreign_type(node.source, node.offset, node.name.removeprefix("FOREIGN_").lower(),
                                            foreign_types, value_records, namespace)
                continue
            try:
                binding = parse_declaration(node.source, foreign_types, value_records)
                if any(width > MEMORY_SIZE for width in binding.call.fixed_sequence_widths):
                    raise ValueError("foreign fixed-length sequence is larger than Y memory")
            except ValueError as error:
                raise SemanticError(str(error), node.offset) from error
            name = binding.name
            if name in _KEYWORDS or any(not part[0].isalpha() for part in name.split("::")):
                raise SemanticError(f"invalid Y function name {name!r}", node.offset)
            result = binding.return_type
            parameters = tuple(self._foreign_parameter(argument, node.offset) for argument in binding.argument_types)
            if namespace:
                name = f"{namespace}::{name}"
                if result in value_records:
                    result = f"{namespace}::{result}"
                parameters = tuple(replace(parameter, name=f"{namespace}::{parameter.name}")
                                   if parameter.name in value_records else parameter for parameter in parameters)
                binding = replace(binding, name=name, return_type=result)
            bindings[name].append((node, binding, parameters, namespace))

        for name, declarations in bindings.items():
            if name in self._overloads:
                raise SemanticError(f"duplicate function marker @{name}", declarations[0][0].offset)
            overloaded = len(declarations) > 1
            if overloaded and (name in ordinary or any(binding.call.language != "cpp"
                                                       for _, binding, _, _ in declarations)):
                raise SemanticError(f"duplicate function marker @{name}", declarations[1][0].offset)
            candidates = []
            signatures = set()
            for index, (node, binding, parameters, namespace) in enumerate(declarations, 1):
                label = name
                if overloaded:
                    if parameters in signatures:
                        raise SemanticError(f"C++ overloads for {name!r} have the same Y parameter types; "
                                            "give them distinct names with 'as'", node.offset)
                    signatures.add(parameters)
                    scope, separator, short_name = name.rpartition("::")
                    label = f"{scope}{separator}_yc_cpp_overload_{short_name}_{index}"
                    source_name = binding.name.removeprefix(f"{namespace}::") if namespace else binding.name
                    position = node.offset + max(0, node.source.partition("(")[0].rfind(source_name))
                    candidates.append(overloads.Overload(label, namespace, False, position, False, ""))
                    binding = replace(binding, name=label)
                self._foreign_bindings[node.offset] = binding
                result = binding.return_type
                if binding.result_slots:
                    result = inference.InferredType(result, binding.return_dimensions)
                    self._aggregate_functions[label] = result
                self._function_types[label] = result
                self._declared_parameters[label] = parameters
                if binding.argument_names:
                    self._parameter_names[label] = binding.argument_names
                if (overloaded or self._inference_checks.typed_scalars or self._specializations is not None
                        or binding.has_derived_arguments):
                    self._function_parameters[label] = parameters
            if candidates:
                self._overloads[name] = tuple(candidates)

    def native_cpp_features(self):
        return cpp_binding_features(binding.call for binding in self._foreign_bindings.values())

    def _foreign_definition(self, offset):
        if self.area_tree.father is not None:
            raise SemanticError("extern declarations must appear at file scope", offset)
        binding = self._foreign_bindings[offset]
        name = binding.name
        self._register_function(name, binding.arity, offset)
        body = binding.instructions()
        if self._track_statements and offset is not None:
            body = self._mark_statement(body, offset)
        result_type = binding.return_type
        adapter = ""
        if binding.result_slots:
            result_type = self._aggregate_functions[name].declared_name
            helper = name + ".$native_result"
            adapter = codegen._function_code(helper, body)
            input_slots = binding.call.arity - binding.result_slots
            arguments = "".join(f"PUSH ${slot}\n" for slot in range(1, input_slots + 1))
            arguments += "PUSH $0\n"
            if binding.return_dimensions:
                arguments += f"PUSH {binding.return_dimensions[0]}\n"
            body = codegen._call_code(helper, arguments) + "MOV EAX $0\n"
        _, self.area_tree = codegen.Complie("FUNCNAME", "", [name], [], self.area_tree)
        definition, self.area_tree = codegen.Complie("FUNC", "", [result_type, name], ["", body], self.area_tree)
        return definition + adapter

    def _foreign_parameter(self, argument, offset):
        if isinstance(argument, ForeignCallback):
            return ParameterType("int", callback=argument)
        if isinstance(argument, ForeignArrayArgument):
            return ParameterType(argument.element_type, foreign_array=True, terminated_text=argument.terminated,
                                 writable_array=argument.writable, array_length=argument.length,
                                 cpp_span=argument.cpp_span, literal_text=argument.literal_text)
        if isinstance(argument, ForeignRecordArgument):
            kind = argument.name
            if kind == PACKED_BYTE_TYPE:
                if self._packed_byte_type is None:
                    raise SemanticError("packed byte arguments require import std.bytes", offset)
                kind = self._packed_byte_type
            return ParameterType(kind, reference=argument.reference, typed_record=True,
                                 readonly=argument.readonly)
        if isinstance(argument, ForeignReference):
            kind = "int"
            if argument.target in {"f64", "f32", "real32", "long_double"}:
                kind = "real"
            elif argument.target == "bool":
                kind = "bool"
            return ParameterType(kind, reference=True, typed_reference=True, readonly=argument.readonly)
        return ParameterType(argument)

    def _register_function(self, label, arity, offset):
        if label in self._function_arity:
            raise SemanticError(f"duplicate function marker @{label}", offset)
        self._function_arity[label] = arity

    @staticmethod
    def _visible_member(node):
        return next(child for child in inference.expression_children(node) if child.name in {"DIM", "FUNC"})

    def _index_function_types(self, nodes, owner=""):
        for node in nodes:
            if node.name == "SENTENCE":
                node = next(inference.expression_children(node))
            if node.name == "MEMBER_VISIBILITY":
                private = node.oplist[0] == "private"
                node = self._visible_member(node)
                if owner and private and node.name == "FUNC":
                    self._inference_checks.private_methods[owner + node.oplist[1]] = owner.removesuffix(".")
            if node.name in {"FUNC", "EXTERN"}:
                returned, name = node.oplist[:2]
                label = f"{owner}{name}"
                if owner and self._specializations is not None:
                    deferred = self._specializations.class_method_defaults.get((owner.removesuffix("."), node.offset))
                    if deferred is not None:
                        self._class_method_defaults[label] = deferred
                if owner and "<" not in name and self.selected_overloads is not None:
                    declarator = next((child for child in inference.expression_children(node)
                                       if child.name == "FUNCNAME"), None)
                    if declarator is not None:
                        self._method_declarations[label] = declarator.offset
                if node.offset in self._must_use_offsets:
                    if returned == "void":
                        raise SemanticError("must_use requires a return value", node.offset)
                    self._must_use_functions.add(label)
                if "$CONST_METHOD$" in node.rule:
                    if not owner:
                        raise SemanticError("const methods require a class receiver", node.offset)
                    self._inference_checks.const_methods.add(label)
                kind = inference.TypeVariable(label, node.offset) if returned == "auto" else returned
                if isinstance(kind, inference.TypeVariable):
                    kind.bound = self._known_returns.get(label)
                elif node.name == "FUNC" and returned not in inference.SCALAR_TYPES | {"void"}:
                    base, shape, _ = returned.partition("[")
                    target = self._parameter_callable(base)
                    if target is not None and shape:
                        raise SemanticError("a function value return type cannot be an array", node.offset)
                    kind = (inference.InferredType("int", function_target=target) if target is not None
                            else self._aggregate_result_type(returned, node.offset))
                self._function_types.setdefault(label, kind)
                result = inference.resolved_type(kind)
                if isinstance(result, inference.InferredType) and result.aggregate:
                    self._aggregate_functions[label] = result
                declarations = self._parameter_declarations(node)
                variadic = [index for index, parameter in enumerate(declarations)
                            if parameter.offset in self._variadic_offsets]
                if variadic:
                    if variadic != [len(declarations)-1] or any("=" in item.rule for item in declarations):
                        raise SemanticError("one variadic parameter must follow all required parameters", node.offset)
                    self._variadic_parameters[label] = variadic[0], declarations[-1].oplist[0]
                if "$BORROW_RETURN_TYPE$" in node.rule:
                    self._index_borrow_return(node, label, owner, returned, declarations)
                parameters = tuple(map(self._parameter_type, declarations))
                self._declared_parameters[label] = parameters
                self._parameter_names[label] = parameter_names(declarations)
                if node.name == "FUNC":
                    self._index_default_arguments(label, declarations, parameters)
                if (self._emit_typed_scalars or self._specializations is not None or label in self._overload_targets
                        or any(parameter.reference or parameter.object_value or parameter.slice
                               or parameter.name == "text" for parameter in parameters)):
                    self._function_parameters[label] = parameters
                if node.name == "FUNC":
                    body = next(child for child in inference.expression_children(node) if child.name == "AREA")
                    self._index_function_types(inference.expression_children(body))
            elif node.name == "STRUCTURE":
                area = next(child for child in inference.expression_children(node) if child.name == "AREA")
                self._index_function_types(inference.expression_children(area), node.oplist[0] + ".")
            elif node.name == "METHOD_IMPLEMENTATION":
                self._index_function_types(inference.expression_children(node), node.oplist[0] + ".")
            elif node.name in {"AREA", "IF", "ELIF", "FOR", "WHILE", "DO", "SWITCH", "CASELIST", "TRY_CATCH"}:
                self._index_function_types(inference.expression_children(node))

    def _index_borrow_return(self, node, label, owner, returned, declarations):
        annotation = next(child for child in inference.expression_children(node) if child.name == "BORROW_RETURN_TYPE")
        inputs = next((child for child in inference.expression_children(annotation)
                       if child.name == "BORROW_PARAMETERS"), None)
        if returned in {"void", "auto"}:
            raise SemanticError("borrow requires an explicit value return type", annotation.offset)
        if inputs is None:
            if not owner:
                raise SemanticError("a free function uses borrow(parameter) to name the source of its return value",
                                    annotation.offset)
            self._inference_checks.borrowing_methods.add(label)
            return
        names = inputs.source[1:-1].split(",")
        parameters = {parameter.oplist[1].partition("[")[0]: (index, parameter)
                      for index, parameter in enumerate(declarations)}
        indices = []
        for name in names:
            if name == "this" and owner:
                if label in self._inference_checks.borrowing_methods:
                    raise SemanticError("duplicate borrowed receiver", inputs.offset)
                self._inference_checks.borrowing_methods.add(label)
                continue
            if name not in parameters:
                raise SemanticError(f"unknown borrowed return parameter {name!r}", inputs.offset)
            index, parameter = parameters[name]
            generated_copy = owner.removesuffix(".") in self._data_classes and label == f"{owner}copy"
            if "=" in parameter.rule and not generated_copy:
                raise SemanticError(f"borrowed return parameter {name!r} requires an explicit argument", inputs.offset)
            if index in indices:
                raise SemanticError(f"duplicate borrowed return parameter {name!r}", inputs.offset)
            indices.append(index)
        if indices:
            self._inference_checks.borrowing_arguments[label] = tuple(indices)

    @staticmethod
    def _aggregate_result_type(declared, offset):
        name, *shape = y_token.trans_token(declared)
        try:
            dimensions = tuple(map(int, shape))
        except ValueError as error:
            raise SemanticError("return array dimensions must be positive integers", offset) from error
        if any(length <= 0 for length in dimensions):
            raise SemanticError("return array dimensions must be positive integers", offset)
        if name in {"auto", "void"}:
            raise SemanticError("array return types require an explicit element type", offset)
        return inference.InferredType(name, dimensions)

    def _parameter_type(self, parameter):
        target = self._parameter_callable(parameter.oplist[0])
        if parameter.rule.endswith("$SLICE_NAME$"):
            if target is not None:
                raise SemanticError("a function value parameter cannot be a slice", parameter.offset)
            return ParameterType(parameter.oplist[0], slice=True,
                                 readonly=parameter.rule.startswith("$CONST_SLICE_TYPE$"))
        try:
            dimensions = tuple(map(int, y_token.trans_token(parameter.oplist[1])[1:]))
        except ValueError as error:
            raise SemanticError("parameter array dimensions must be positive integers", parameter.offset) from error
        reference = parameter.rule.startswith(REFERENCE_RULES)
        if target is not None:
            if dimensions:
                raise SemanticError("a function value parameter requires scalar storage", parameter.offset)
            return ParameterType("int", reference=reference, typed_reference=reference, function_target=target,
                                 readonly=parameter.rule.startswith("$CONST_REF_TYPE$"))
        return ParameterType(parameter.oplist[0], dimensions, reference, typed_reference=reference,
                             readonly=parameter.rule.startswith("$CONST_REF_TYPE$"))

    def _parameter_callable(self, kind):
        if self._specializations is not None:
            return self._specializations.callable_targets.get(kind)
        return None

    def _index_default_arguments(self, label, declarations, parameters):
        defaults = self._deferred_defaults(label)
        class_method = label in self._class_method_defaults
        if defaults is None:
            first = next((index for index, parameter in enumerate(declarations) if "=" in parameter.rule), None)
            optional = zip(declarations[first:], parameters[first:]) if first is not None else ()
        elif class_method:
            first = min(defaults.used, default=None)
            optional = zip(defaults.parameters[defaults.required:], parameters[defaults.required:])
        else:
            # A named call may supply optional parameters after one that it omits.
            # Their initializers can disappear while their physical slots remain.
            first = min(defaults.used, default=None)
            optional = ((defaults.parameters[index], parameters[index]) for index in sorted(defaults.used))
        if first is None and not class_method:
            return
        for parameter, declared in optional:
            name = parameter.oplist[1]
            if "=" not in parameter.rule:
                raise SemanticError("parameters with defaults must come after required parameters", parameter.offset)
            initializer = parameter.rule.rpartition("=")[2]
            has_value = initializer == "$VALUE$" or (declared.name == "text" and initializer == "$STRING$")
            if declared.name not in inference.SCALAR_TYPES or "[" in name or not has_value:
                raise SemanticError("default arguments require scalar parameters", parameter.offset)
        slots = tuple(accumulate((parameter.slots for parameter in parameters), initial=0))
        if first is not None:
            layout = DefaultParameters(first, slots)
            self._default_parameters[label] = layout
            self._overload_defaults[label] = layout
        if class_method:
            # Rank candidates using their declared arity even before an omitted expression
            # has been selected and emitted.
            self._overload_defaults[label] = DefaultParameters(defaults.required, slots)

    def _infer_declaration(self, node):
        offset = node.offset
        automatic = node.oplist[0].split()[-1] == "auto"
        if codegen.in_parameters() or node.rule.startswith(REFERENCE_RULES):
            message = ("auto requires a variable initializer; declare parameter types explicitly" if automatic
                       else "array literal initializers require variable storage")
            raise SemanticError(message, offset)
        if "=" not in node.rule:
            raise SemanticError("auto requires an initializer", offset)
        try:
            expression = node.children[-1][0]
            result = self._infer_expression(expression, element_type=node.oplist[0])
            if result.is_slice and not automatic:
                raise ValueError("use auto to declare a slice view")
            if result.borrowed:
                raise ValueError("cannot infer the length of a borrowed array; select an element")
            dimensions = tuple(map(int, y_token.trans_token(node.oplist[1])[1:]))
            fixed_dimensions = bool(dimensions) or (not automatic and expression.name != "ARRAY_LITERAL")
            pending = self._collect_returns and isinstance(inference.resolved_type(result.name), inference.TypeVariable)
            if fixed_dimensions and not pending and dimensions != result.dimensions:
                raise inference.InferenceError(
                    f"declared dimensions {dimensions} do not match the initializer dimensions {result.dimensions}",
                    expression.offset,
                )
            if not automatic and not self._collect_returns:
                self._inference_checks.match(node.oplist[0], result.name,
                                             "initializer must match the declared element type", expression.offset)
            return result
        except ValueError as error:
            raise SemanticError(str(error), getattr(error, "offset", offset)) from error

    def _reference_initializer(self, node):
        frame = self.area_tree.find_top_father()
        if frame.father is None or frame.is_structure or codegen.in_parameters():
            raise SemanticError("reference aliases must be local to a function or method", node.offset)
        target = inference.unwrap_value(node.children[-1][0])
        if target.name not in {"VAR", "ARRIDX"} or target.oplist[0] in REGISTERS:
            raise SemanticError("a reference alias needs an existing variable, field, or array element", target.offset)
        actual = self._value_type(target)
        if actual.readonly and not node.rule.startswith("$CONST_REF_TYPE$"):
            raise SemanticError("cannot make a writable reference to a read-only value", target.offset)
        if actual.borrowed or actual.is_slice:
            raise SemanticError("select an element before making a reference to a borrowed array or slice", target.offset)
        kind, name = node.oplist[:2]
        try:
            dimensions = tuple(map(int, y_token.trans_token(name)[1:]))
        except ValueError as error:
            raise SemanticError("reference dimensions must be positive integers", node.offset) from error
        pending = self._collect_returns and isinstance(inference.resolved_type(actual.name), inference.TypeVariable)
        if (dimensions or kind != "auto") and not pending and dimensions != actual.dimensions:
            raise SemanticError(
                f"declared dimensions {dimensions} do not match the referenced dimensions {actual.dimensions}",
                target.offset,
            )
        if kind != "auto" and not self._collect_returns:
            callable_target = self._parameter_callable(kind)
            if callable_target is not None or actual.function_target is not None:
                if (callable_target is None or actual.function_target is None
                        or not self._same_function_signature(callable_target, actual.function_target)):
                    raise SemanticError("reference requires a function value with a matching signature", target.offset)
                kind = "int"
            try:
                self._inference_checks.match(kind, actual.name, "reference must match the declared type", target.offset)
            except inference.InferenceError as error:
                raise SemanticError(str(error), error.offset) from error
        address = replace(target, name="INFERRED_ADDRESS")
        return actual, [] if self._collect_returns else [[address]]

    def _infer_expression(self, expression, *, element_type=None, collection_receiver=False):
        node = inference.unwrap_value(expression)
        node = self._lower_text_access(node, self.area_tree)
        if node.name not in {"TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE"}:
            node = self._lower_collection_access(node, self.area_tree)
        resource = self._managed_receiver(node.oplist[0]) if collection_receiver and node.name == "VAR" else None
        if (resource is None or resource.name != node.oplist[0]
                or resource.type.partition("<")[0] not in (self._list_type, self._dict_type,
                                                            self._record_list_type, self._text_record_list_type,
                                                            self._list_dict_type,
                                                            self._text_list_type, self._text_dict_type,
                                                            self._text_groups_type, *self._set_types)):
            self._check_managed_operand(node)
        try:
            return self._infer_at_scope(expression, self.area_tree, element_type)
        except inference.LayoutPending as pending:
            anchor = pending.method_anchor if isinstance(pending, _MethodArgumentPending) else None
            return self._defer_layout(expression, element_type, pending.dependency, method_anchor=anchor)

    def _infer_at_scope(self, expression, scope, element_type):
        if expression.name == "ARRAY_LITERAL" and element_type == "text":
            expression = inference.contextual_text_literals(expression)
        if expression.name == "ARRAY_LITERAL" and element_type in {"real", "bool"}:
            return inference.infer_array_literal(
                expression, lambda child: self._infer_at_scope(child, scope, None),
                self._inference_checks, element_type=element_type,
            )
        return inference.infer_expression(expression, scope, self._function_types,
                                          self._flatten_method_call, self._linked_items, self._inference_checks)

    def _defer_layout(self, expression, element_type, dependency, *, loop_element=False, list_projection=False,
                      method_anchor=None):
        variable = inference.TypeVariable("deferred expression", expression.offset)
        self._pending_layouts.append(_DeferredLayout(expression, inference.TypeScope(self.area_tree), element_type,
                                                    variable, dependency, self._statement_index, loop_element,
                                                    list_projection, method_anchor))
        return inference.InferredType(variable)

    def _settle_pending_layouts(self):
        waiting = defaultdict(list)
        ready = deque()

        def schedule(task):
            dependency = inference.resolved_type(task.dependency)
            if isinstance(dependency, inference.TypeVariable):
                waiting[dependency].append(task)
            else:
                ready.append(task)

        def can_anchor(task):
            site = task.method_anchor
            if site is None or site in task.assumed_methods:
                return False
            returned = inference.resolved_type(self._function_types[site[0]])
            return isinstance(returned, (str, inference.InferredType)) and returned != "void"

        def choose_anchor(blocked):
            candidates = [task for task in blocked if can_anchor(task)]
            if len(candidates) < 2:
                return candidates[0] if candidates else None
            # Prefer the site inside the cycle. A caller outside it may become
            # eligible for the generic method once the cycle's type is known.
            dependencies = defaultdict(set)

            def record_dependencies(target, inputs):
                result = inference.resolved_type(target)
                if isinstance(result, inference.TypeVariable):
                    for operand in inputs:
                        dependency = inference.resolved_type(operand)
                        if isinstance(dependency, inference.TypeVariable):
                            dependencies[result].add(dependency)

            for task in blocked:
                record_dependencies(task.target, (task.dependency,))
            for numeric in self._inference_checks.numeric_types:
                record_dependencies(numeric.result, numeric.operands)
            for task in candidates:
                target = inference.resolved_type(task.target)
                pending = [inference.resolved_type(task.dependency)]
                seen = set()
                while pending:
                    dependency = pending.pop()
                    if dependency is target:
                        return task
                    if isinstance(dependency, inference.TypeVariable) and dependency not in seen:
                        seen.add(dependency)
                        pending.extend(dependencies.get(dependency, ()))
            return candidates[0]

        for task in self._pending_layouts:
            schedule(task)
        while ready or waiting:
            while ready:
                task = ready.popleft()
                self._statement_index = task.statement_index
                self._method_anchors = task.assumed_methods
                try:
                    actual = self._infer_at_scope(task.expression, task.scope, task.element_type)
                    if actual.borrowed:
                        raise ValueError("cannot infer the length of a borrowed array; select an element")
                    if task.loop_element:
                        if ((actual.storage_name == "text" and not actual.aggregate)
                                or inference.is_value_of_type(actual, self._packed_byte_type)
                                or inference.is_value_of_type(actual, self._integer_range_type)):
                            actual = inference.InferredType("int")
                        elif item_type := self._list_element_type(actual):
                            actual = inference.InferredType(item_type)
                        else:
                            if not actual.dimensions and not actual.is_slice:
                                raise ValueError("array loop requires an array with a known length")
                            actual = inference.InferredType(actual.name, actual.dimensions[1:])
                    if task.list_projection:
                        kind = inference.resolved_type(actual.name)
                        if isinstance(kind, inference.TypeVariable):
                            raise inference.LayoutPending(kind)
                        constructor = self._comprehension_constructor(actual, task.expression)
                        actual = self._infer_at_scope(constructor, task.scope, None)
                    target = inference.resolved_type(task.target)
                    given = inference.resolved_type(actual.signature())
                    inference.unify_types(target, given, same_function_signature=self._same_function_signature)
                except inference.LayoutPending as dependency:
                    task.dependency = dependency.dependency
                    task.method_anchor = (dependency.method_anchor
                                          if isinstance(dependency, _MethodArgumentPending) else None)
                    schedule(task)
                except ValueError as error:
                    raise SemanticError(str(error), getattr(error, "offset", task.expression.offset)) from error
                else:
                    for changed in {target, given}:
                        if isinstance(changed, inference.TypeVariable):
                            for blocked in waiting.pop(changed, ()):
                                schedule(blocked)
                finally:
                    self._method_anchors = frozenset()
            if waiting:
                self._inference_checks.settle_known_numeric_types()
                blocked = list(chain.from_iterable(waiting.values()))
                waiting.clear()
                for task in blocked:
                    schedule(task)
                if not ready:
                    # Try the ordinary return as a cycle anchor only after forward types have settled.
                    anchor = choose_anchor(blocked)
                    if anchor is None:
                        raise SemanticError("cannot infer the expression's object or array layout",
                                            blocked[0].expression.offset)
                    dependency = inference.resolved_type(anchor.dependency)
                    queue = waiting[dependency]
                    queue.remove(anchor)
                    if not queue:
                        del waiting[dependency]
                    anchor.assumed_methods |= {anchor.method_anchor}
                    ready.append(anchor)

    def _value_type(self, expression, *, read=True, collection_receiver=False):
        try:
            value = self._infer_expression(expression, collection_receiver=collection_receiver)
            if read and not self._collect_returns:
                self._check_borrow_use(value, self.area_tree, expression.offset)
            return value
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error

    @staticmethod
    def _check_borrow_use(value, area, offset):
        if not value.borrow_origins:
            return
        if isinstance(area, inference.TypeScope):
            scopes = {scope for scope, _, _ in area.scopes}
        else:
            scopes = set()
            while area is not None:
                scopes.add(area)
                area = area.father
        for origin in sorted(value.borrow_origins, key=lambda token: token.id):
            if origin.declaration_scope not in scopes:
                name = getattr(origin, "borrow_name", origin.name)
                raise SemanticError(f"borrowed view from {name!r} has left its owner's scope", offset)

    def _note_borrow_assignment(self, destination, expression):
        if self._collect_returns:
            return
        operand = inference.unwrap_value(destination).oplist[0]
        root = operand.partition(".")[0].partition("[")[0]
        target = self.area_tree.find_token(root)
        if target is None or target.kind != token_type.variable:
            return
        if target.type in inference.SCALAR_TYPES - {"text"}:
            return
        value = self._value_type(expression)
        origins = value.borrow_origins
        if origins and (target.frame_area.father is None or target.frame_area.is_structure or target.is_param_ref):
            origin = min(origins, key=lambda token: token.id)
            raise SemanticError(f"cannot store a local view borrowed from {origin.name!r} in {operand!r}",
                                destination.offset)
        if root == operand and target.declaration_scope is self.area_tree:
            target.borrow_origins = origins
        else:
            target.borrow_origins |= origins

    def _check_borrow_return(self, value, offset):
        if value.borrow_origins and not self._collect_returns:
            origin = min(value.borrow_origins, key=lambda token: token.id)
            name = getattr(origin, "borrow_name", origin.name)
            raise SemanticError(f"cannot return a view borrowed from the local resource {name!r}", offset)

    def _text_result(self, area):
        result = inference.InferredType("text")
        if self._collect_returns:
            return result
        if isinstance(area, inference.TypeScope):
            area = area.scopes[0][0]
        origin = self._text_origins.get(area)
        if origin is None:
            origin = y_token(name="computed text")
            origin.declaration_scope = area
            self._text_origins[area] = origin
        return inference.with_borrow_origins(result, {origin})

    def _convert_scalar_value(self, expression, lowered, expected):
        if expected not in inference.SCALAR_TYPES:
            return lowered
        literal = inference.unwrap_value(expression)
        if expected == "text" and literal.name == "STRING":
            return self._compile_text_literal(literal)
        actual = self._value_type(expression)
        if error := inference.scalar_value_error(expected, actual):
            raise SemanticError(error, expression.offset)
        if expected == "bool" and actual.storage_name != "bool":
            return codegen.boolean_expression(
                self.area_tree, expression.oplist, lowered, real=actual.storage_name == "real",
            )
        if expected == "real" and actual.storage_name != "real":
            return codegen.value_into_eax(self.area_tree, expression.oplist, lowered) + "I2F EAX EAX\n"
        return lowered

    def _scalar_storage(self, node, code_list, inferred, controls):
        name = node.name
        if (name == "DIM" and node.rule.endswith("=$VALUE$") and not node.rule.startswith(REFERENCE_RULES)
                and not (inferred and inferred.aggregate)):
            expression = node.children[-1][0]
            expected = inferred.storage_name if inferred is not None else node.oplist[0]
            code_list[-1] = self._convert_scalar_value(expression, code_list[-1], expected)
        elif name in {"EQUAL", "INCR", "DECR"}:
            destination = node.children[0][0]
            if destination.name in {"VAR", "ARRIDX"}:
                target = self._value_type(destination, read=name != "EQUAL")
                if not target.aggregate:
                    if (target.storage_name in {"bool", "text"}
                            and (name != "EQUAL" or node.rule.partition("=")[0][-1:] in "+-*/%")):
                        raise SemanticError("arithmetic assignment requires an int or real destination", destination.offset)
                    if name == "EQUAL":
                        expression = node.children[-1][0]
                        code_list[-1] = self._convert_scalar_value(expression, code_list[-1], target.storage_name)
                    return target.storage_name == "real"
        elif name == "RETURN":
            expected = controls["DECLARED_RETURN_TYPE"]
            if expected == "auto":
                expected = inference.resolved_type(controls["INFER_RETURN"].variable)
            if expected in inference.SCALAR_TYPES:
                expression = next((child for child in inference.expression_children(node)
                                   if child.name in {"VALUE", "STRING"}), None)
                if expression is not None:
                    code_list[-1] = self._convert_scalar_value(expression, code_list[-1], expected)
                elif expected in {"bool", "text"}:
                    raise SemanticError(f"a {expected} return requires a value", node.offset)
        elif name == "tARG" and node.children:
            expression = node.children[0][0]
            expected = self._argument_types.get(id(expression))
            if (expected is not None and expected.function_target is None
                    and not (expected.fixed_array or expected.foreign_array or expected.slice)):
                kind = expected.name
                if expected.callback is not None:
                    self._check_typed_callback_argument(expression, expected.callback)
                elif expected.dimensions:
                    actual = self._value_type(expression)
                    if error := inference.array_value_error(kind, actual):
                        raise SemanticError(error, expression.offset)
                elif expected.reference:
                    if not expected.typed_reference:
                        self._check_real_reference_argument(expression, kind)
                else:
                    code_list[0] = self._convert_scalar_value(expression, code_list[0], kind)
        return False

    def _fixed_array_argument(self, expression, expected):
        operand = inference.unwrap_value(expression)
        if operand.name == "GETP":
            target = next(inference.expression_children(operand))
        elif expected.readonly and operand.name in {"VAR", "ARRIDX"}:
            target = operand
        elif expected.readonly:
            raise SemanticError("read-only array reference requires an existing array", expression.offset)
        else:
            raise SemanticError("pass a fixed-length array reference with &", expression.offset)
        actual = self._value_type(target)
        if actual.readonly and not expected.readonly:
            raise SemanticError("cannot pass a read-only view as a writable array reference", target.offset)
        if actual.borrowed or not actual.dimensions:
            raise SemanticError("array reference requires an array with a known length", target.offset)
        if actual.dimensions != expected.dimensions:
            raise SemanticError(f"array reference requires dimensions {expected.dimensions}, got {actual.dimensions}",
                                target.offset)
        try:
            self._inference_checks.match(expected.name, actual.name, "array reference requires the same element type",
                                         target.offset)
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        return self._initializer_node(target, actual)

    def _record_reference_argument(self, expression, expected):
        operand = inference.unwrap_value(expression)
        message = f"argument requires the address of an object of type {expected.name}"
        if operand.name == "GETP":
            target = next(inference.expression_children(operand))
        elif expected.readonly:
            message = f"argument requires an object of type {expected.name}"
            target = expression
        else:
            raise SemanticError(message, expression.offset)
        actual = self._value_type(target)
        if actual.readonly and not expected.readonly:
            raise SemanticError("cannot pass a read-only value as a writable reference", target.offset)
        if actual.storage_name != expected.name or actual.dimensions or actual.is_slice:
            raise SemanticError(message, expression.offset)
        return self._initializer_node(target, actual)

    def _array_argument(self, expression, expected):
        expression = self._contextual_empty_slice(expression, expected)
        native_boolean = expected.foreign_array and expected.name == "bool"
        if expected.literal_text and inference.unwrap_value(expression).name == "STRING":
            expression = inference.contextual_text_literals(expression)
        try:
            actual = self._infer_expression(expression, element_type=None if native_boolean else expected.name)
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        if expected.literal_text and actual.storage_name == "text" and not actual.aggregate:
            return expression, (-1, False)
        if actual.borrowed or (not actual.dimensions and not actual.is_slice):
            message = ("slice argument requires an array with a known length" if expected.slice
                       else "native array argument requires an array with a known length")
            raise SemanticError(message, expression.offset)
        if expected.slice and not actual.is_slice and len(actual.dimensions) != 1:
            raise SemanticError("slice argument requires a one-dimensional array", expression.offset)
        if actual.readonly and (expected.writable_array or (expected.slice and not expected.readonly)):
            raise SemanticError("cannot pass a read-only view to a writable parameter", expression.offset)
        if expected.writable_array and actual.source is None and not actual.is_slice:
            raise SemanticError("native writable sequence requires a writable fixed-length array", expression.offset)
        if (expected.array_length is not None and not actual.is_slice
                and prod(actual.dimensions) != expected.array_length):
            kind = "std::span" if expected.cpp_span else "std::array"
            raise SemanticError(f"native {kind} argument requires {expected.array_length} elements", expression.offset)
        if expected.terminated_text and not actual.is_slice and len(actual.dimensions) != 1:
            raise SemanticError("native text argument requires a one-dimensional array", expression.offset)
        if not (native_boolean and actual.storage_name in {"int", "double"}):
            try:
                message = ("slice argument has the wrong element type" if expected.slice
                           else "native array argument has the wrong element type")
                self._inference_checks.match(expected.name, actual.name, message, expression.offset)
            except inference.InferenceError as error:
                raise SemanticError(str(error), error.offset) from error
        if expression.name == "STRING":
            text = self._decoded_text_literal(expression) if expected.terminated_text else expression.oplist[0]
            length = len(text.partition("\0")[0]) if expected.terminated_text else len(text) + 1
            return self._string_argument_node(replace(expression, oplist=[text])), (length, False)
        length = (codegen.slice_length(self.area_tree, actual.slice_token) if actual.is_slice
                  else prod(actual.dimensions))
        scan_text = expected.terminated_text and not expected.writable_array
        return self._initializer_node(expression, actual), (length, scan_text)

    @staticmethod
    def _string_argument_node(expression):
        return ASTNode("STRING_ARGUMENT", expression.rule, expression.oplist, expression.children,
                       expression.source, expression.offset)

    def _check_real_reference_argument(self, expression, expected):
        operand = inference.unwrap_value(expression)
        message = f"argument requires the address of a value of type {expected}"
        if operand.name == "GETP":
            target = next(inference.expression_children(operand))
            token = self.area_tree.find_token(target.oplist[0])
            if token is None or token.kind != token_type.function:
                actual = self._value_type(target)
                if expected == "real" or actual.storage_name == "real":
                    if expected == actual.storage_name and not actual.aggregate:
                        return
                    raise SemanticError(message, expression.offset)
            if expected != "real":
                return
        if expected == "real" or self._value_type(expression).storage_name == "real":
            raise SemanticError(message, expression.offset)

    def _typed_reference_argument(self, expression, expected):
        operand = inference.unwrap_value(expression)
        kind = expected.name
        target = None
        message = f"argument requires the address of a value of type {kind}"
        if expected.readonly:
            message = f"read-only reference requires an existing value of type {kind}"
        if operand.name == "GETP":
            target = next(inference.expression_children(operand))
        elif expected.readonly and operand.name in {"VAR", "ARRIDX"} and operand.oplist[0] not in REGISTERS:
            target = operand
        if target is None:
            if expected.readonly or kind == "bool" or expected.function_target is not None:
                raise SemanticError(message, expression.offset)
            # The integer ABI has always allowed an address saved in a cell.
            if self._emit_typed_scalars:
                self._check_real_reference_argument(expression, kind)
            return expression
        try:
            actual = self._infer_expression(target)
        except ValueError as error:
            raise SemanticError(message, expression.offset) from error
        compatible = (kind == actual.storage_name or {kind, actual.storage_name} == {"int", "double"})
        if actual.readonly and not expected.readonly:
            raise SemanticError("cannot pass a read-only value as a writable reference", target.offset)
        if actual.dimensions or actual.is_slice or not compatible:
            raise SemanticError(message, expression.offset)
        if expected.function_target is not None or actual.function_target is not None:
            if (expected.function_target is None or actual.function_target is None
                    or not self._same_function_signature(expected.function_target, actual.function_target)):
                raise SemanticError("reference requires a function value with a matching signature", target.offset)
        return replace(target, name="INFERRED_ADDRESS") if expected.readonly else expression

    @staticmethod
    def _callback_cell_type(kind, callback):
        if kind in CALLBACK_REALS:
            return "real"
        if kind == "void" or kind == "bool" and callback.is_functor:
            return kind
        return "int"

    def _specialize_callback_argument(self, expression, callback):
        plan = self._specializations
        if plan is None:
            return expression
        operand = inference.unwrap_value(expression)
        if operand.name != "GETP" or operand.rule not in {"&$VAR$", "&$SCOPED_NAME$"}:
            return expression
        name = operand.oplist[0]
        selected = self.area_tree.find_token(name)
        if selected is not None and selected.kind != token_type.function:
            return expression
        if inference.addressed_function(operand, self.area_tree, self._function_types) is not None:
            return expression
        generic, template = plan.call_template(name, self.area_tree.namespace)
        if template is None or not template.function:
            return expression
        declarations = self._parameter_declarations(template.node)
        if len(declarations) != len(callback.parameters):
            raise SemanticError(f"callback {generic!r} must take {len(callback.parameters)} arguments, "
                                f"got {len(declarations)}", expression.offset)
        for index, declaration in enumerate(declarations, 1):
            if declaration.rule.startswith(REFERENCE_RULES) or "[" in declaration.oplist[1]:
                raise SemanticError(f"callback {generic!r} parameter {index} must be a scalar", expression.offset)
        arguments = {id(declaration): inference.InferredType(self._callback_cell_type(kind, callback))
                     for declaration, kind in zip(declarations, callback.parameters, strict=True)}
        expected = inference.InferredType(self._callback_cell_type(callback.result, callback))
        label = plan.deduce(generic, template, declarations, declarations, lambda argument: arguments[id(argument)],
                            operand.offset, collect_returns=False, expected=expected)
        if label not in self._function_types:
            raise generics.SpecializationNeeded(label, self._statement_index, operand.offset)
        plan.require_function(label, self._statement_index, operand.offset)
        return replace(operand, rule="&$GENERIC_TYPE$", oplist=[label])

    def _check_typed_callback_argument(self, expression, callback):
        label = self._value_type(expression).function_target
        if label is None:
            raise SemanticError("pass a function address with & for a typed callback, or use an inferred function value",
                                expression.offset)
        actual = self._declared_parameters.get(label)
        if actual is None or "." in label:
            raise SemanticError(f"typed callback requires a declared Y function, got {label!r}", expression.offset)
        if len(actual) != len(callback.parameters):
            raise SemanticError(f"callback {label!r} must take {len(callback.parameters)} arguments, got {len(actual)}",
                                expression.offset)
        for index, (parameter, kind) in enumerate(zip(actual, callback.parameters), 1):
            expected = self._callback_cell_type(kind, callback)
            if (parameter.reference or parameter.dimensions or parameter.foreign_array or parameter.slice
                    or parameter.function_target is not None
                    or not self._callback_type_matches(parameter.name, expected)):
                raise SemanticError(f"callback {label!r} parameter {index} must be {expected}", expression.offset)
        returned = inference.resolved_type(self._function_types[label])
        expected = self._callback_cell_type(callback.result, callback)
        if not self._callback_type_matches(returned, expected):
            raise SemanticError(f"callback {label!r} must return {expected}", expression.offset)

    @staticmethod
    def _callback_type_matches(given, expected):
        return given == expected or (expected == "int" and given == "double")

    def _check_real_indices(self, node, indices=()):
        def check(kind, offset):
            if kind == "real":
                raise SemanticError("array indices require integers; use to_int for a real value", offset)
            if kind == "text":
                raise SemanticError("array indices require integers", offset)

        for _, *compact in y_token.trans_var(node.oplist[0]):
            for name in compact:
                variable = self.area_tree.find_token(name)
                if variable is not None:
                    check(variable.type, node.offset)
        for index in indices:
            check(self._value_type(index).storage_name, index.offset)

    def _record_typed_arguments(self, node, label=None, *, from_result=False):
        try:
            if label is None:
                label = inference.call_label(node, self.area_tree, self._function_types, self._inference_checks)
            self._inference_checks.check_method_access(label, self.area_tree, node.offset)
        except ValueError as error:
            raise SemanticError(str(error), node.offset) from error
        indirect = from_result or inference.indirect_function(node, self.area_tree) is not None
        arguments = inference.call_arguments(node, self._linked_items)
        if has_named_arguments(arguments):
            if indirect:
                raise SemanticError("function values require positional arguments", node.offset)
            parameters = self._declared_parameters.get(label, ())
            bound = self._bind_named_arguments(label, arguments, node.offset)
            self._expect_call_arguments(label, arguments, node.offset)
            for index, operand in bound:
                self._argument_types[id(operand)] = parameters[index]
            return label
        parameters = (self._declared_parameters if indirect else self._function_parameters).get(label)
        if parameters is not None:
            if indirect and len(arguments) != len(parameters):
                name = label if from_result else node.oplist[0]
                raise SemanticError(f"function value {name!r} expects {len(parameters)} arguments, "
                                    f"got {len(arguments)}", node.offset)
            self._expect_call_arguments(label, arguments, node.offset)
            for operand, kind in zip(arguments, parameters):
                self._argument_types[id(operand)] = kind
        return label

    def _check_function_assignment(self, node, target):
        if node.rule not in {"$VAR$=$VALUE$", "$ARRIDX$=$VALUE$"}:
            raise SemanticError("function values require assignment from a matching function", node.offset)
        _, expression = inference.expression_children(node)
        self._check_function_value(expression, target, assignment=True)

    def _check_function_value(self, expression, target, *, assignment=False, returning=False):
        source = self._value_type(expression).function_target
        if source is None or not self._same_function_signature(target, source):
            if assignment:
                message = "assigned function does not match the function value's signature"
            else:
                context = "return" if returning else "argument"
                message = f"{context} requires a function value with a matching signature"
            raise SemanticError(message, expression.offset)
        self._allow_typed_function_address(expression)

    def _allow_typed_function_address(self, expression):
        node = inference.unwrap_value(expression)
        if node.name == "GETP":
            self._typed_function_addresses.add((self._statement_index, node.offset))
        elif node.name == "TERNARY":
            _, *branches = inference.expression_children(node)
            for branch in branches:
                self._allow_typed_function_address(branch)

    def _same_function_signature(self, target, source):
        pending = [(target, source)]
        compared = set()
        while pending:
            target, source = pending.pop()
            if (target, source) in compared:
                continue
            compared.add((target, source))
            first = self._declared_parameters.get(target)
            second = self._declared_parameters.get(source)
            if first is None or second is None or len(first) != len(second):
                return False
            for left, right in zip(first, second, strict=True):
                if left == right:
                    continue
                if (not left.function_target or not right.function_target
                        or replace(left, function_target=None) != replace(right, function_target=None)):
                    return False
                pending.append((left.function_target, right.function_target))
            results = tuple(inference.resolved_type(self._function_types[label]) for label in (target, source))
            if results[0] == results[1] or (self._collect_returns and any(
                isinstance(result, inference.TypeVariable) for result in results
            )):
                continue
            if not all(isinstance(result, inference.InferredType) and result.function_target for result in results):
                return False
            pending.append(tuple(result.function_target for result in results))
        return True

    def _record_inferred_declaration(self, node, inferred, declarator="TOKEN"):
        token = next((child for child in inference.expression_children(node) if child.name == declarator), None)
        self._record_inferred_binding(token, inferred)

    def _record_inferred_binding(self, token, inferred):
        if token is None or token.offset is None:
            return
        label = inferred.declared_name
        if inferred.is_slice:
            label = ("const " if inferred.readonly else "") + label + "[]"
        if (target := inferred.function_target) and target in self._declared_parameters:
            returned = inference.resolved_type(self._function_types[target])
            if isinstance(returned, str):
                kinds = []
                for parameter in self._declared_parameters[target]:
                    qualifiers = ("const " if parameter.readonly else "") + ("ref " if parameter.reference else "")
                    shape = "[]" if parameter.slice else "".join(f"[{size}]" for size in parameter.dimensions)
                    kinds.append(qualifiers + parameter.name + shape)
                label = f"fn({', '.join(kinds)}) -> {returned}"
        name = token.source.partition("[")[0].partition("<")[0]
        self.inferred_declarations.setdefault((token.offset, name), set()).add(label)

    def _bind_named_arguments(self, label, arguments, offset):
        names = self._parameter_names.get(label)
        if names is None:
            raise SemanticError("named arguments require a function declaration with parameter names", offset)
        defaults = self._default_parameters.get(label)
        required = defaults.required if defaults is not None else len(names)
        try:
            return bind_named_arguments(arguments, names, required, offset)
        except NamedArgumentError as error:
            raise SemanticError(str(error), error.offset) from error

    def _named_call_layout(self, label, arguments, offset):
        bound = self._bind_named_arguments(label, arguments, offset)
        indices = tuple(index for index, _ in bound)
        layout = self._default_parameters.get(label)
        defaults = None if layout is None else (layout.supplied(indices), 0)
        return NamedCall(indices, tuple(kind.slots for kind in self._declared_parameters[label])), defaults

    def _expect_call_arguments(self, label, arguments, offset):
        if has_named_arguments(arguments):
            bound = self._bind_named_arguments(label, arguments, offset)
            arguments = ordered_arguments(bound, len(self._parameter_names[label]))
        parameters = self._function_parameters.get(label, ())
        if self._specializations is not None:
            for argument, parameter in zip(arguments, parameters):
                if argument is not None and not (parameter.reference or parameter.foreign_array or parameter.slice
                                                 or parameter.dimensions):
                    self._expect_expression_type(argument, inference.InferredType(parameter.name))
        if not any((parameter.name == "text" and not parameter.reference)
                   or (parameter.slice and not parameter.foreign_array) for parameter in parameters):
            return arguments
        return tuple(self._contextual_call_argument(argument, parameters[index])
                     if argument is not None and index < len(parameters) else argument
                     for index, argument in enumerate(arguments))

    def _contextual_call_argument(self, argument, parameter):
        argument = self._contextual_empty_slice(argument, parameter)
        if parameter.name == "text" and not parameter.reference:
            return inference.contextual_text_literals(argument)
        return argument

    def _contextual_empty_slice(self, argument, parameter):
        if parameter.slice and not parameter.foreign_array and inference.is_empty_array_literal(argument):
            return self._empty_slice(argument, parameter.name, readonly=parameter.readonly)
        return argument

    def _lower_scalar_expression(self, node, code_list, inferred):
        name, rule = node.name, node.rule
        if name == "NOT":
            operand = next(inference.expression_children(node))
            if self._emit_typed_scalars and self._value_type(operand).storage_name == "text":
                raise SemanticError("a text value cannot be used as a condition", operand.offset)
            condition = inference.unwrap_value(operand)
            while condition.name == "NOT":
                condition = inference.unwrap_value(next(inference.expression_children(condition)))
            if (condition.name == "PREDICATE_VALUE"
                    or self._emit_typed_scalars and self._value_type(operand).storage_name == "bool"):
                return codegen.boolean_expression(self.area_tree, operand.oplist, code_list[0], invert=True)
            return None
        if name == "TERNARY":
            if inferred.storage_name == "real":
                _, first, second = inference.expression_children(node)
                code_list[1] = self._convert_scalar_value(first, code_list[1], "real")
                code_list[2] = self._convert_scalar_value(second, code_list[2], "real")
            return None
        if name in {"DEREF", "SETP"}:
            expression = next(inference.expression_children(node))
            operand = self._value_type(expression)
            if operand.readonly and name == "SETP":
                raise SemanticError("cannot write through a read-only view", expression.offset)
            if operand.storage_name in {"real", "text"}:
                raise SemanticError("dereference requires an integer address", expression.offset)
            return None
        if name in {"OUTNUM", "PRINT", "SWITCH"}:
            expression = node.children[0][0]
            value = self._value_type(expression)
            if value.storage_name == "text" and not value.aggregate:
                if name != "PRINT":
                    raise SemanticError("use out to write a text value", expression.offset)
                return codegen.value_into_eax(self.area_tree, expression.oplist, code_list[0]) + "TOUT EAX\n"
            if value.storage_name != "real" or value.aggregate:
                return None
            if name != "OUTNUM":
                message = "switch requires an integer selector" if name == "SWITCH" else "out requires an integer character"
                raise SemanticError(message, expression.offset)
            return codegen.value_into_eax(self.area_tree, expression.oplist, code_list[0]) + "OUTF64 EAX\n"
        relation = rule.removeprefix("$OP$").removesuffix("$OP$") if name == "JUDGE" else ""
        if name in inference.NUMERIC_OPERATIONS or name in inference.INTEGER_ONLY_OPERATIONS:
            opcode, reverse = "F" + name, False
        elif relation in _REAL_COMPARISONS:
            opcode, reverse = _REAL_COMPARISONS[relation], relation == "!="
        elif (name == "COND_ATOM" and rule == "$OP$") or (name == "JUDGE" and rule in {"!$OP$", "!$OPN$"}):
            opcode, reverse = "FEQUAL", name == "COND_ATOM"
        else:
            return None

        children = tuple(inference.expression_children(node))
        try:
            operands = tuple(self._infer_expression(child) for child in children)
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        if any(operand.storage_name == "text" for operand in operands):
            if relation and all(kind.storage_name == "text" and not kind.aggregate for kind in operands):
                return codegen.text_comparison(self.area_tree, (child.oplist for child in children), code_list,
                                               relation)
            raise SemanticError("this operation requires numeric operands", node.offset)
        is_real = tuple(operand.storage_name == "real" and not operand.dimensions for operand in operands)
        if not any(is_real):
            return None
        if name in inference.INTEGER_ONLY_OPERATIONS:
            raise SemanticError("this operator requires integer operands", node.offset)
        if any(operand.aggregate for operand in operands):
            raise SemanticError("floating-point operators require scalar operands", node.offset)
        return codegen.real_expression(self.area_tree, opcode, (child.oplist for child in children),
                                       code_list, is_real, reverse=reverse)

    def _initializer_node(self, expression, inferred):
        if inferred.elements is not None:
            elements = [[self._initializer_node(element, kind)] for element, kind in inferred.elements]
            return ASTNode("ARRAY_TEMPORARY", expression.rule, [inferred], elements,
                           expression.source, expression.offset)
        if inferred.branches is not None:
            choice = inference.unwrap_value(expression)
            condition = next(inference.expression_children(choice))
            branches = [[self._initializer_node(branch, kind)] for branch, kind in inferred.branches]
            return ASTNode("AGGREGATE_CONDITIONAL", choice.rule, choice.oplist,
                           [[condition], *branches], choice.source, choice.offset)
        source = inferred.source
        if inferred.aggregate:
            self._allow_aggregate_call(expression)
        if inferred.aggregate and source is not None:
            return ASTNode("INFERRED_ADDRESS", source.rule, source.oplist, source.children, source.source, source.offset)
        return expression

    def _aggregate_call_type(self, expression):
        node = inference.unwrap_value(expression)
        if node.name != "CALL":
            return None
        if node.rule != "$TOKEN$.$CALL$" and not self._collect_returns:
            node = self._resolve_call(node, self.area_tree, self._value_type)
        structure = inference.constructor_class(node, self.area_tree, self._function_types)
        if structure is not None:
            return inference.InferredType(structure.name)
        if not self._aggregate_functions:
            return None
        try:
            node = self._flatten_method_call(node) if node.rule == "$TOKEN$.$CALL$" else node
            label = inference.call_label(node, self.area_tree, self._function_types, self._inference_checks)
            return self._aggregate_functions.get(label)
        except ValueError as error:
            raise SemanticError(str(error), node.offset) from error

    def _allow_aggregate_call(self, expression):
        node = inference.unwrap_value(expression)
        if node.name in {"CALL", "EMPTY_COLLECTION"}:
            self._allowed_aggregate_calls.add(node.offset)

    def _is_aggregate_expression(self, expression):
        node = inference.unwrap_value(expression)
        if node.name == "CALL":
            return (self._aggregate_call_type(node) is not None
                    or inference.is_slice_constructor(node, self._function_types, self.area_tree))
        if node.name in {"RESULT_ACCESS", "TRY_RESULT", "BYTE_LITERAL"}:
            return self._value_type(node).aggregate
        if node.name == "TERNARY":
            _, left, right = inference.expression_children(node)
            return self._is_aggregate_expression(left) or self._is_aggregate_expression(right)
        return inference.assignment_target(node, self.area_tree, self._linked_items, require_inferred=False) is not None

    def _prepare_result_access(self, node):
        discard = node.offset in self._discarded_result_access
        try:
            result, operations = inference.result_access(
                node, self.area_tree, self._infer_expression, self._inference_checks,
                self._function_types, self._linked_items, discard=discard,
            )
        except ValueError as error:
            raise SemanticError(str(error), getattr(error, "offset", node.offset)) from error
        receiver = next(inference.expression_children(node))
        if node.rule == "$VALUE$$RESULT_PATH$":
            receiver = self._initializer_node(receiver, self._value_type(receiver))
        else:
            self._allow_aggregate_call(receiver)
        children = [[receiver]]
        plan = []
        for step in operations:
            if isinstance(step, inference.ResultIndex):
                children.append([step.expression])
                if step.bound is None:
                    step = replace(step, bound=codegen.reserve_temporary(self.area_tree, 1), save_bound=True)
            elif isinstance(step, inference.ResultCall):
                method = step.expression
                self._record_typed_arguments(method, step.label, from_result=step.indirect)
                arguments = [child for child in inference.expression_children(method) if child.name == "ARG"]
                children.append(arguments)
                destination = None
                if step.result.aggregate and step.result.storage_name != "void":
                    width = self._aggregate_width(step.result, method.offset)
                    try:
                        destination = codegen.reserve_temporary(self.area_tree, width)
                    except ValueError as error:
                        raise SemanticError(str(error), method.offset) from error
                if step.indirect:
                    plan.append(codegen.ResultCall(step.label, destination,
                                                   target=codegen.reserve_temporary(self.area_tree, 1)))
                    continue
                actual = inference.call_arguments(method, self._linked_items)
                supplied = len(actual)
                self._call_sites.append((step.label, supplied, method.offset))
                named_call = None
                defaults = None
                if has_named_arguments(actual):
                    named_call, defaults = self._named_call_layout(step.label, actual, method.offset)
                elif (layout := self._default_parameters.get(step.label)) is not None:
                    defaults = layout.positional(supplied)
                step = codegen.ResultCall(step.label, destination, defaults, named=named_call)
            plan.append(step)
        return [result.aggregate, plan], children

    def _prepare_slice(self, node):
        try:
            operand, start, count, array = inference.slice_arguments(
                node, self._value_type, self._linked_items, self._inference_checks,
            )
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        length = (codegen.slice_length(self.area_tree, array.slice_token) if array.is_slice
                  else array.dimensions[0])
        width = self._object_width(array.storage_name, operand.offset)
        source = (self._string_argument_node(operand) if operand.name == "STRING"
                  else self._initializer_node(operand, array))
        return [length, width, start.oplist, count.oplist, node.name == "ARRAY_RANGE_SLICE"], [[source], [start], [count]]

    def _uses_inferred_initializer(self, node):
        kind, name = node.oplist[:2]
        if kind.split()[-1] == "auto" or node.rule.endswith("=$ARRAY_LITERAL$"):
            return True
        if not node.rule.endswith("=$VALUE$"):
            return False
        expression = node.children[-1][0]
        if "[" in name or kind not in inference.SCALAR_TYPES:
            return self._is_aggregate_expression(expression)
        return self._aggregate_call_type(expression) is not None

    def _object_width(self, kind, offset):
        structure = self.area_tree.find_type(kind)
        if structure is not None and structure.kind == token_type.structure:
            return structure.size
        if self._specializations is not None and kind in self._specializations.layouts:
            raise generics.DeclarationNeeded(kind, self._statement_index, offset)
        raise SemanticError(f"object type {kind!r} must be declared before it is returned by value", offset)

    def _aggregate_width(self, result, offset):
        width = self._object_width(result.storage_name, offset) * prod(result.dimensions)
        if width >= MEMORY_SIZE - 1:
            raise SemanticError(f"result of type {result.declared_name} exceeds the VM frame capacity", offset)
        return width

    @staticmethod
    def _constant_condition(children):
        condition = next((child.source for child in children if child.name == "COND"), "").strip()
        while condition.startswith("(") and condition.endswith(")"):
            condition = condition[1:-1].strip()
        if condition in {"true", "1"}:
            return True
        if condition in {"false", "0"}:
            return False
        return None

    @classmethod
    def _sequence_exits(cls, children):
        exits = {"next"}
        for child in children:
            if "next" not in exits:
                break
            exits.remove("next")
            exits.update(cls._statement_exits(child))
        return exits

    @classmethod
    def _switch_exits(cls, case_list):
        exits = set()
        while case_list is not None:
            children = list(inference.expression_children(case_list))
            body = [child for child in children if child.name == "SENTENCE"]
            current = cls._sequence_exits(body)
            if case_list.rule.startswith("default"):
                exits.update(current)
                break
            # A completed or unmatched case continues checking later cases.
            exits.update(current - {"next"})
            case_list = next((child for child in children if child.name == "CASELIST"), None)
        else:
            exits.add("next")
        if "BREAK" in exits:
            exits.remove("BREAK")
            exits.add("next")
        return exits

    @classmethod
    def _statement_exits(cls, node):
        if node.name in {"RETURN", "BREAK", "CONTINUE"}:
            return {node.name}
        if node.name not in {"AREA", "SENTENCE", "IF", "ELIF", "TRY_CATCH", "WHILE", "DO", "FOR", "SWITCH", "GUARD"}:
            return {"next"}

        children = list(inference.expression_children(node))
        if node.name in {"AREA", "SENTENCE"}:
            return cls._sequence_exits(children)
        if node.name == "SWITCH":
            return cls._switch_exits(next(child for child in children if child.name == "CASELIST"))

        branches = [child for child in children if child.name in {"AREA", "ELIF"}]
        condition = cls._constant_condition(children)
        if node.name in {"IF", "ELIF"}:
            afterwards = set()
            if condition is not False:
                afterwards.update(cls._statement_exits(branches[0]))
            if condition is not True:
                afterwards.update(cls._statement_exits(branches[1]) if len(branches) == 2 else {"next"})
            return afterwards
        if node.name == "TRY_CATCH":
            return cls._statement_exits(branches[0]) | cls._statement_exits(branches[1])
        if node.name == "GUARD":
            return {"next"} | cls._statement_exits(branches[0])

        while_or_for = node.name != "DO"
        if while_or_for and condition is False:
            return {"next"}
        body = cls._statement_exits(branches[0])
        exits = body & {"RETURN"}
        if ("BREAK" in body or (condition is not True and
                               (while_or_for or "next" in body or "CONTINUE" in body))):
            exits.add("next")
        return exits

    @classmethod
    def _always_returns(cls, node):
        return not (cls._statement_exits(node) - {"RETURN"})

    def _aggregate_return_expression(self, node, result):
        expression = next((child for child in inference.expression_children(node)
                           if child.name in {"VALUE", "ARRAY_LITERAL", "STRING"}), None)
        category = "an array" if result.dimensions else "an object"
        message = f"return requires {category} of type {result.declared_name}"
        if expression is None:
            raise SemanticError(message, node.offset)
        try:
            actual = self._infer_expression(expression, element_type=result.storage_name)
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        self._check_borrow_return(actual, expression.offset)
        if actual.borrowed:
            raise SemanticError("return requires an array with a known length", expression.offset)
        if actual.is_slice:
            raise SemanticError("return requires an array with a fixed length", expression.offset)
        if actual.storage_name != result.storage_name or actual.dimensions != result.dimensions:
            raise SemanticError(message, expression.offset)
        if expression.name == "STRING":
            return self._string_argument_node(expression)
        return self._initializer_node(expression, actual)

    def _infer_aggregate_assignment(self, node):
        destination, expression = inference.expression_children(node)
        literal = expression.name == "ARRAY_LITERAL"
        try:
            if literal:
                target = self._infer_expression(destination)
                if not target.dimensions:
                    raise inference.InferenceError("an array literal requires an array destination", destination.offset)
            else:
                aggregate_call = self._aggregate_call_type(expression)
                target = inference.assignment_target(destination, self.area_tree, self._linked_items)
                if target is None and self._is_aggregate_expression(expression):
                    target = inference.assignment_target(destination, self.area_tree, self._linked_items,
                                                         require_inferred=False)
                if target is None:
                    if aggregate_call is not None:
                        category = "an array" if aggregate_call.dimensions else "an object"
                        raise inference.InferenceError(
                            f"assignment requires {category} destination of type {aggregate_call.declared_name}",
                            destination.offset,
                        )
                    return None
                self._infer_expression(destination)
            value = self._infer_expression(expression, element_type=target.storage_name)
            if target.is_slice or value.is_slice:
                raise inference.InferenceError("aggregate assignment requires fixed array lengths", expression.offset)
            if target.borrowed or value.borrowed:
                raise inference.InferenceError("aggregate assignment requires a known array length", expression.offset)
            if target.dimensions != value.dimensions:
                raise inference.InferenceError(
                    f"assignment requires dimensions {target.dimensions}, got {value.dimensions}", expression.offset,
                )
            self._inference_checks.match(target.name, value.name, "assignment requires the same value type",
                                         expression.offset)
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        address = [self._initializer_node(destination, target)]
        if literal:
            elements = [[self._initializer_node(element, kind)] for element, kind in value.elements]
            return "ARRAY_LITERAL_ASSIGNMENT", value, [address, *elements]
        return "INFERRED_ASSIGNMENT", target, [address, [self._initializer_node(expression, value)]]

    @staticmethod
    def _resource_initializer(name, expression):
        declaration = ASTNode("DIM", "$TYPE$$EMPTY$$TOKEN$=$VALUE$", ["auto", name, *expression.oplist],
                              [[expression]], expression.source, expression.offset)
        return ASTNode("USING_RESOURCE", "using$EMPTY$$DIM$;", declaration.oplist, [[declaration]],
                       expression.source, expression.offset)

    def _temporary_list_name(self, source):
        if self._list_type is None and self._text_list_type is None:
            return None
        if inference.unwrap_value(source).name not in {
            "CALL", "TRY_RESULT", "RESULT_ACCESS", "COLLECTION_SLICE", "EMPTY_COLLECTION",
        }:
            return None
        if not self._list_element_type(self._value_type(source)):
            return None
        return f"_yc_loop_list_{source.offset}"

    def _validate_generator(self, node):
        if node.oplist[0] not in SCALAR_TYPES:
            raise SemanticError("a generator must declare a scalar item type", node.offset)
        names = set()
        for parameter in self._parameter_declarations(node):
            kind, name = parameter.oplist[:2]
            if (kind not in SCALAR_TYPES or parameter.rule != "$TYPE$$EMPTY$$TOKEN$"
                    or "[" in name or name in names or name in REGISTERS):
                raise SemanticError("generator parameters must be distinct scalar values without defaults",
                                    parameter.offset)
            names.add(name)

    def _generator_value(self, expression, kind, prefix, controls):
        value = inference.contextual_text_literals(expression)
        actual = self._value_type(value)
        if actual.aggregate or actual.function_target:
            raise SemanticError("a generator uses scalar arguments and items", expression.offset)
        if self._collect_returns:
            return "", actual
        code = self.show_and_compile(value, "", prefix, controls=controls)
        code = self._convert_scalar_value(value, code, kind)
        return codegen.value_into_eax(self.area_tree, value.oplist, code), actual

    def _compile_generator_loop(self, node, prefix, controls):
        *bindings, expression, body = (child for child in inference.expression_children(node) if child.name != "EMPTY")
        call = inference.unwrap_value(expression)
        if (call.name != "CALL" or call.rule == "$TOKEN$.$CALL$"
                or inference.indirect_function(call, self.area_tree, collect_returns=self._collect_returns) is not None):
            return None
        name = inference.qualified_function(call.oplist[0], self.area_tree, self._generators)
        declaration = self._generators.get(name)
        if declaration is None:
            return None
        if not controls or "RETURN" not in controls:
            raise SemanticError("a generator loop requires a function or method", node.offset)
        if name in self._active_generators:
            raise SemanticError("recursive generator expansion is not supported", call.offset)
        if node.rule.startswith("for(ref") or ",ref" in node.rule:
            raise SemanticError("generator iteration requires a by-value loop variable", node.offset)
        names = [binding.oplist[0] for binding in bindings]
        if len(set(names)) != len(names) or any("[" in name or name in REGISTERS for name in names):
            raise SemanticError("generator loop variables must be distinct names", node.offset)
        parameters = self._parameter_declarations(declaration)
        arguments = inference.call_arguments(call, self._linked_items)
        if has_named_arguments(arguments):
            try:
                supplied = bind_named_arguments(arguments, parameter_names(parameters), len(parameters), call.offset)
            except NamedArgumentError as error:
                raise SemanticError(str(error), error.offset) from error
        elif len(arguments) == len(parameters):
            supplied = enumerate(arguments)
        else:
            raise SemanticError(f"generator {call.oplist[0]!r} expects {len(parameters)} arguments", call.offset)

        caller = self.area_tree
        item = codegen.reserve_temporary(caller, 1)
        index = codegen.reserve_temporary(caller, 1) if len(bindings)==2 else None
        self._result_handler_count += 1
        stop = f"@.generator_end.{self._result_handler_count}"
        consumer = _YieldConsumer(caller, body, tuple(bindings), declaration.oplist[0], item, index,
                                  len(self._deferred), stop, controls, frozenset(self._active_generators))
        initialized = []
        code = f"MOV {index} 0\n" if index is not None else ""
        for position, argument in supplied:
            kind, parameter = parameters[position].oplist[:2]
            slot = codegen.reserve_temporary(caller, 1)
            value, actual = self._generator_value(argument, kind, prefix, controls)
            token = y_token()
            token.set_as_variable(parameter, 1, kind, int(slot[1:]))
            token.borrow_origins = actual.borrow_origins
            initialized.append(token)
            code += value + f"MOV {slot} EAX\n"

        root = caller
        while root.father is not None:
            root = root.father
        producer = next(child for child in inference.expression_children(declaration) if child.name == "AREA")
        self._active_generators.add(name)
        try:
            with self._block_scope(lexical=True) as scope:
                scope.lookup_parent = root
                scope.namespace = name.rpartition("::")[0]
                scope.readonly_receiver = False
                for token in initialized:
                    scope.append_var(token, export_block_alias=False)
                producer_controls = dict(controls, YIELD_CONSUMER=consumer)
                for flag in ("BREAK", "CONTINUE", "GENERATOR_BREAK_JUMP", "GENERATOR_CONTINUE_JUMP"):
                    producer_controls.pop(flag, None)
                code += self.show_and_compile(producer, "", prefix, controls=producer_controls)
        finally:
            self._active_generators.remove(name)
        if self._collect_returns:
            return ""
        return code + f"LABEL {stop}\n"

    def _compile_yield(self, node, prefix, controls):
        consumer = controls.get("YIELD_CONSUMER") if controls else None
        if consumer is None:
            raise SemanticError("yield requires a generator body", node.offset)
        expression = next(child for child in inference.expression_children(node) if child.name in {"VALUE","STRING"})
        value, _ = self._generator_value(expression, consumer.kind, prefix, controls)
        self._result_handler_count += 1
        resume = f"@.generator_resume.{self._result_handler_count}"
        previous = self.area_tree
        active = self._active_generators
        self.area_tree = consumer.area
        self._active_generators = set(consumer.active_generators)
        try:
            with self._block_scope(lexical=True) as scope:
                for binding, kind, slot in zip(consumer.bindings,
                                               ("int", consumer.kind)[-len(consumer.bindings):],
                                               (consumer.index_slot, consumer.value_slot)[-len(consumer.bindings):],
                                               strict=True):
                    token = y_token()
                    token.set_as_variable(binding.oplist[0], 1, kind, int(slot[1:]))
                    token.readonly = slot == consumer.index_slot
                    if kind == "text":
                        token.borrow_origins = frozenset({token})
                        token.iteration_snapshot = True
                    scope.append_var(token, export_block_alias=False)
                    if self.inferred_declarations is not None and not self._collect_returns:
                        self._record_inferred_binding(binding, inference.InferredType(kind))
                body_controls = dict(consumer.controls, BREAK=consumer.cleanup_depth, CONTINUE=len(self._deferred),
                                     GENERATOR_BREAK_JUMP=consumer.stop, GENERATOR_CONTINUE_JUMP=resume)
                body = self.show_and_compile(consumer.body, "", prefix, controls=body_controls)
                if self._track_blocks and not self._collect_returns:
                    body = self._mark_block(body, scope)
        finally:
            self.area_tree = previous
            self._active_generators = active
        if self._collect_returns:
            return ""
        if self._track_statements:
            value = self._mark_statement(value, node.offset)
        index_step = f"ADD {consumer.index_slot} 1\n" if consumer.index_slot is not None else ""
        return value + f"MOV {consumer.value_slot} EAX\n" + body + f"LABEL {resume}\n" + index_step

    def _compile_temporary_list_loop(self, node, prefix, controls):
        if not controls or "RETURN" not in controls:
            return None
        source = tuple(inference.expression_children(node))[-2]
        name = self._temporary_list_name(source)
        if name is None:
            return None
        variable = ASTNode("VAR", "", [name], [], name, source.offset)
        loop = replace(node, children=[[variable if child is source else child for child in group]
                                       for group in node.children])
        with self._block_scope(lexical=True) as scope, self._cleanup_scope() as calls:
            code = self._compile_using_resource(self._resource_initializer(name, source), prefix, controls)
            code += self.show_and_compile(loop, "", prefix, controls=controls)
            code += self._cleanup_code(calls)
            return self._mark_block(code, scope) if self._track_blocks and scope.vars else code

    def _is_set_type(self, value):
        return value.storage_name in self._set_types and not value.dimensions and not value.is_slice

    def _snapshot_collection_source(self, source):
        if self._dict_type is None and not self._set_types:
            return None
        value = self._value_type(source, collection_receiver=True)
        if (inference.collection_type(value, self._dict_type, self._list_dict_type)
                or inference.is_value_of_type(value, self._text_dict_type)
                or inference.is_value_of_type(value, self._text_groups_type)
                or self._is_set_type(value)):
            return value
        return None

    def _collection_snapshot(self, source, value, method, prefix, controls):
        code = ""
        if self._is_set_type(value):
            method = "values"
        if value.source is not None and value.source.name == "VAR":
            receiver = value.source.oplist[0]
        else:
            receiver = f"_yc_loop_collection_{source.offset}"
            code = self._compile_using_resource(self._resource_initializer(receiver, source), prefix, controls)
        call = self._collection_call(receiver, method, source)
        acquisition = ASTNode("TRY_RESULT", "$CALL$?", call.oplist, [[call]], source.source, source.offset)
        name = f"_yc_collection_snapshot_{source.offset}"
        code += self._compile_using_resource(self._resource_initializer(name, acquisition), prefix, controls)
        self.area_tree.local_token(name).dictionary_snapshot = True
        return code, ASTNode("VAR", "", [name], [], name, source.offset)

    @staticmethod
    def _unpack_loop_binding(node, names):
        name = f"_unpack_loop_{node.offset}"
        binding = ASTNode("TOKEN", "", [name], [], name, names.offset)
        value = ASTNode("VAR", "", [name], [], name, names.offset)
        unpack = ASTNode("DESTRUCTURE", "auto[$DESTRUCTURE_NAMES$]=$VALUE$", [names.source, name],
                         [[names], [value]], names.source, names.offset)
        return binding, unpack

    @staticmethod
    def _prepend_statements(body, *statements):
        contents = [*statements, *(child for group in body.children[1:-1] for child in group)]
        return replace(body, rule="$AREA_S$$SENTENCE$$AREA_E$",
                       children=[body.children[0], contents, body.children[-1]])

    @staticmethod
    def _lower_loop_destructure(node):
        names, source, body = (child for child in inference.expression_children(node) if child.name != "EMPTY")
        binding, unpack = Compiler._unpack_loop_binding(node, names)
        body = Compiler._prepend_statements(body, unpack)
        return replace(node, rule="for(auto$EMPTY$$TOKEN$$EMPTY$in$EMPTY$$VALUE$)$AREA$",
                       children=[[binding], [source], [body]])

    def _compile_snapshot_loop(self, node, prefix, controls):
        *bindings, source, body = (child for child in inference.expression_children(node) if child.name != "EMPTY")
        value = self._snapshot_collection_source(source)
        if value is None:
            return None
        is_set = self._is_set_type(value)
        category = "set" if is_set else "dictionary"
        grouped = (inference.collection_type(value, self._list_dict_type)
                   or inference.is_value_of_type(value, self._text_groups_type))
        names = [binding.oplist[0] for binding in bindings]
        if len(set(names)) != len(names) or any("[" in name or name in REGISTERS for name in names):
            raise SemanticError(f"{category} loop variables must be distinct names", node.offset)
        if node.rule.startswith("for(ref") or ",ref" in node.rule:
            raise SemanticError(f"{category} iteration requires by-value loop variables", node.offset)
        if is_set and len(bindings) != 1:
            raise SemanticError("set iteration takes one variable", node.offset)
        if grouped and len(bindings) == 2:
            raise SemanticError("group dictionary iteration takes one key variable", node.offset)
        if not controls.get("RESULT_HANDLER") and (controls.get("AGGREGATE_RETURN") is None
                                                  or controls["DECLARED_RETURN_TYPE"] == "auto"):
            raise SemanticError(f"{category} iteration requires a try block or an explicit Result return type",
                                source.offset)
        pair = len(bindings) == 2
        with self._block_scope(lexical=True) as scope, self._cleanup_scope() as calls:
            code, snapshot = self._collection_snapshot(source, value, "items" if pair else "keys", prefix, controls)
            binding = bindings[0]
            if pair:
                name = f"_unpack_dictionary_{node.offset}"
                binding = ASTNode("TOKEN", "", [name], [], name, node.offset)
                declarations = []
                for original, field in zip(bindings, ("first", "second"), strict=True):
                    operand = f"{name}.{field}"
                    initializer = ASTNode("VAR", "", [operand], [], operand, original.offset)
                    declarations.append(ASTNode("DIM", "$TYPE$$EMPTY$$TOKEN$=$VALUE$",
                                                ["auto", original.oplist[0], operand], [[original], [initializer]],
                                                original.source, original.offset))
                body = self._prepend_statements(body, *declarations)
            loop = replace(node, rule="for(auto$EMPTY$$TOKEN$$EMPTY$in$EMPTY$$VALUE$)$AREA$",
                           children=[[binding], [snapshot], [body]])
            code += self.show_and_compile(loop, "", prefix, controls=controls)
            code += self._cleanup_code(calls)
            return self._mark_block(code, scope) if self._track_blocks and scope.vars else code

    def _slice_batch_arguments(self, expression):
        call = inference.unwrap_value(expression)
        if call.name != "CALL":
            return None
        if call.rule == "$TOKEN$.$CALL$":
            call = self._flatten_method_call(call)
            receiver, method = call.oplist[:2]
            if method not in {"windows", "chunks"}:
                return None
            operand = ASTNode("VAR", "", [receiver], [], receiver, call.offset)
            array = self._value_type(operand)
            if not (array.dimensions or array.is_slice):
                return None
            arguments = [operand, *inference.call_arguments(call.children[1][0], self._linked_items)]
        else:
            method = call.oplist[0]
            if method not in {"windows", "chunks"} or self.area_tree.find_token(method) is not None:
                return None
            arguments = inference.call_arguments(call, self._linked_items)
        if len(arguments) != 2 or has_named_arguments(arguments):
            raise SemanticError(f"{method} expects an array or slice and a positive width", call.offset)
        operand, width = arguments
        array = self._value_type(operand)
        if array.borrowed or (not array.is_slice and len(array.dimensions) != 1):
            raise SemanticError(f"{method} requires a one-dimensional array or slice", operand.offset)
        kind = self._value_type(width)
        if kind.aggregate or kind.storage_name not in {"int", "double"}:
            raise SemanticError(f"{method} width must be an integer", width.offset)
        literal = inference.unwrap_value(width)
        if literal.name == "CONST" and int(literal.oplist[0]) <= 0:
            raise SemanticError(f"{method} width must be positive", width.offset)
        return method, operand, width, array

    def _prepare_array_loop(self, node, prefix, controls):
        *bindings, source, body = (child for child in inference.expression_children(node) if child.name != "EMPTY")
        variable = bindings[-1]
        name = variable.oplist[0]
        index = bindings[0].oplist[0] if len(bindings) == 2 else None
        for binding in bindings:
            if "[" in binding.oplist[0]:
                raise SemanticError("array loop variable must be a name", binding.offset)
        if index == name:
            raise SemanticError("array loop index and element require distinct names", variable.offset)
        reference = node.rule.startswith("for(ref") or ",ref" in node.rule
        cleanup = ""
        try:
            batch = self._slice_batch_arguments(source)
            if batch is not None:
                method, operand, width, array = batch
                if reference:
                    raise SemanticError("slice iteration binds a view with auto", variable.offset)
                address = size = ""
                if not self._collect_returns:
                    address = self.show_and_compile(self._initializer_node(operand, array), "", prefix, controls=controls)
                    size = codegen.value_into_eax(self.area_tree, width.oplist,
                                                   self.show_and_compile(width, "", prefix, controls=controls))
                loop = codegen.prepare_slice_batch_loop(self.area_tree, name, array, address, size,
                                                        overlapping=method == "windows", index_name=index)
                if self.inferred_declarations is not None and not self._collect_returns:
                    token = self.area_tree.local_token(name)
                    self._record_inferred_binding(variable, inference.InferredType(
                        token.type, slice_token=token, readonly=token.readonly))
                    if index is not None:
                        self._record_inferred_binding(bindings[0], inference.InferredType("int"))
                return body, loop, cleanup
            array = self._infer_expression(source, collection_receiver=True)
            if array.storage_name == "text" and not array.aggregate:
                if reference:
                    raise SemanticError("text iteration requires a by-value loop variable", variable.offset)
                text = ""
                if not self._collect_returns:
                    self._check_borrow_use(array, self.area_tree, source.offset)
                    lowered = self.show_and_compile(source, "", prefix, controls=controls)
                    text = codegen.value_into_eax(self.area_tree, source.oplist, lowered)
                loop = codegen.prepare_text_loop(self.area_tree, name, text, index_name=index)
            elif inference.is_value_of_type(array, self._packed_byte_type):
                if reference:
                    raise SemanticError("byte iteration requires a by-value loop variable", variable.offset)
                data = ""
                if not self._collect_returns:
                    self._check_borrow_use(array, self.area_tree, source.offset)
                    data = self.show_and_compile(self._initializer_node(source, array), "", prefix, controls=controls)
                loop = codegen.prepare_byte_loop(self.area_tree, name, data, index_name=index)
            elif inference.is_value_of_type(array, self._integer_range_type):
                if reference:
                    raise SemanticError("range iteration requires a by-value loop variable", variable.offset)
                address = "" if self._collect_returns else self.show_and_compile(
                    self._initializer_node(source, array), "", prefix, controls=controls)
                loop = codegen.prepare_integer_range_loop(self.area_tree, name, address, index_name=index)
            elif element_type := self._list_element_type(array):
                if reference:
                    raise SemanticError("list iteration requires a by-value loop variable", variable.offset)
                receiver = inference.collection_variable(array, source)
                snapshot = None
                borrow_item = getattr(self.area_tree.find_token(receiver), "dictionary_snapshot", False)
                if inference.collection_type(array, self._text_record_list_type) and not borrow_item:
                    self._result_handler_count += 1
                    snapshot = f"@.record_iteration.{self._result_handler_count}"
                loop, cleanup = codegen.prepare_list_loop(self.area_tree, name, element_type,
                                                          None if self._collect_returns else receiver, index_name=index,
                                                          record_snapshot=snapshot, borrow_item=borrow_item)
            elif (inference.collection_type(array, self._dict_type, self._list_dict_type)
                    or any(inference.is_value_of_type(array, kind)
                           for kind in (self._text_dict_type, self._text_groups_type))):
                raise SemanticError("use keys() or items() as a dictionary comprehension source", source.offset)
            else:
                if array.readonly and reference:
                    raise SemanticError("read-only arrays require a by-value loop variable", variable.offset)
                if self._collect_returns and isinstance(kind := inference.resolved_type(array.name), inference.TypeVariable):
                    element = self._defer_layout(source, None, kind, loop_element=True)
                    array = inference.InferredType(element.name, (1,))
                if (not array.dimensions and not array.is_slice) or array.borrowed:
                    raise inference.InferenceError("array loop requires an array with a known length", source.offset)
                address = "" if self._collect_returns else self.show_and_compile(
                    self._initializer_node(source, array), "", prefix, controls=controls,
                )
                loop = codegen.prepare_array_loop(self.area_tree, name, array, address,
                                                  reference=reference, index_name=index)
            if self.inferred_declarations is not None and not self._collect_returns:
                for binding in bindings:
                    token = self.area_tree.local_token(binding.oplist[0])
                    self._record_inferred_binding(binding, inference.InferredType(token.type, tuple(token.muti_dimension)))
            return body, loop, cleanup
        except SemanticError:
            raise
        except ValueError as error:
            raise SemanticError(str(error), getattr(error, "offset", node.offset)) from error

    @staticmethod
    def _synthetic_call(name, source, *values):
        method = ASTNode("TOKEN", "", [name], [], name, source.offset)
        groups = [[method]]
        operands = [name]
        rule = "$TOKEN$()"
        if values:
            chain = []
            for argument in reversed(values):
                category = argument.name if argument.name in {"ARRAY_LITERAL", "NAMED_ARGUMENT", "STRING"} else "VALUE"
                rule = f"${category}$" + (",$tARG$" if chain else "")
                item = ASTNode("tARG", rule, argument.oplist, [[argument], *([chain] if chain else [])],
                               argument.source, argument.offset)
                chain = [item]
            fields = [operand for value in values for operand in value.oplist]
            groups.append([ASTNode("ARG", "$tARG$", fields, [chain], source.source, source.offset)])
            operands = [name, *fields]
            rule = "$TOKEN$($ARG$)"
        return ASTNode("CALL", rule, operands, groups, source.source, source.offset)

    @staticmethod
    def _collection_call(receiver, name, source, *values):
        call = Compiler._synthetic_call(name, source, *values)
        owner = ASTNode("TOKEN", "", [receiver], [], receiver, source.offset)
        return ASTNode("CALL", "$TOKEN$.$CALL$", [receiver, *call.oplist], [[owner], [call]],
                       source.source, source.offset)

    @staticmethod
    def _dictionary_entries(node):
        for entry in inference.expression_children(node):
            if entry.name == "DICT_TAIL":
                yield from Compiler._dictionary_entries(entry)
            else:
                yield entry, *map(inference.contextual_text_literals, inference.expression_children(entry))

    def _dictionary_literal(self, node, prefix, controls):
        entries = tuple(self._dictionary_entries(node))
        if not entries:
            return self._synthetic_call(f"{self._dict_type}<int>", node)
        if any(value.name == "ARRAY_LITERAL" for _, _, value in entries):
            return self._list_dictionary_literal(node, entries, prefix, controls)
        namespace = self._dict_type.rpartition("::")[0]
        items = []
        for entry, key, value in entries:
            pair = self._synthetic_call(f"{namespace}::pair", entry, key, value)
            items.append(ASTNode("ARRAY_ITEM", "$VALUE$", pair.oplist, [[pair]], entry.source, entry.offset))
        data = ASTNode("ARRAY_LITERAL", "", [], [items], node.source, node.offset)
        call = self._synthetic_call(f"{namespace}::dict", node, data)
        return ASTNode("TRY_RESULT", "$CALL$?", call.oplist, [[call]], node.source, node.offset)

    def _list_dictionary_literal(self, node, entries, prefix, controls):
        kind = None
        for _, _, value in entries:
            if inference.is_empty_array_literal(value):
                continue
            actual = self._value_type(value)
            if ((not actual.is_slice and len(actual.dimensions) != 1) or actual.storage_name not in NUMERIC_TYPES
                    or kind is not None and actual.storage_name != kind):
                raise SemanticError("a list-valued dictionary needs one-dimensional numeric values of the same type",
                                    value.offset)
            kind = actual.storage_name
        name = f"_yc_dictionary_{node.offset}"
        constructor = self._synthetic_call(f"{self._list_dict_type}<{kind or 'int'}>", node)
        with self._block_scope(lexical=True), self._cleanup_scope() as resources:
            code = self._compile_using_resource(self._resource_initializer(name, constructor), prefix, controls)
            result = self.area_tree.local_token(name)
            for entry, key, value in entries:
                call = self._collection_call(name, "set", entry, key, value)
                operation = ASTNode("TRY_RESULT", "$CALL$?", call.oplist, [[call]], entry.source, entry.offset)
                code += self._compile_try_result(operation, prefix, controls)
            code += self._cleanup_code(resources, moved=result) + f"ADDR EAX ${result.start_pos}\n"
        return ASTNode("COMPREHENSION_VALUE", "", [result.type, code], [], node.source, node.offset)

    def _collection_kind(self, receiver, area):
        token = area.find_token(receiver)
        if token is None or token.kind != token_type.variable or token.muti_dimension:
            return None
        kind = inference.InferredType(getattr(token, "inferred_type", token.type))
        if self._list_element_type(kind):
            return "list"
        if self._is_set_type(kind):
            return "set"
        if (inference.collection_type(kind, self._dict_type, self._list_dict_type)
                or any(inference.is_value_of_type(kind, name) for name in (self._text_dict_type, self._text_groups_type))):
            return "dictionary"
        return None

    def _list_element_type(self, value):
        return inference.list_element_type(value, self._list_type, self._text_list_type,
                                           self._record_list_type, self._text_record_list_type)

    def _lower_collection_access(self, node, area):
        method = None
        checked = True
        if node.name == "MEMBERSHIP":
            candidate, owner = (part for part in inference.expression_children(node) if part.name != "EMPTY")
            receiver = owner.oplist[0]
            if self._collection_kind(receiver, area) is None:
                raise SemanticError("in requires a list, dictionary, or set variable", owner.offset)
            method, arguments, checked = "contains", (candidate,), False
        elif node.name == "COLLECTION_SLICE":
            owner, *bounds = inference.expression_children(node)
            receiver = owner.oplist[0]
            limits = {part.name: next(inference.expression_children(part)) for part in bounds}
            arguments = tuple(limits.get(label, ASTNode("CONST", "", [str(value)], [], str(value), node.offset))
                              for label, value in (("SLICE_FIRST", 0), ("SLICE_LAST", I64_MAX)))
            kind = self._collection_kind(receiver, area)
            if kind == "set":
                raise SemanticError("sets do not have indices or slices", node.offset)
            if kind != "list":
                return ASTNode("ARRAY_RANGE_SLICE", node.rule, [], [[owner], [arguments[0]], [arguments[1]]],
                               node.source, node.offset)
            method = "section"
        elif node.name == "ARRIDX":
            receiver = node.oplist[0]
            kind = self._collection_kind(receiver, area)
            if kind == "set":
                raise SemanticError("sets do not have indices or slices", node.offset)
            if kind is not None:
                arguments = tuple(self._linked_items(node.children[1]))
                if len(arguments) != 1:
                    raise SemanticError("a collection lookup takes one index or key", node.offset)
                method = "get" if kind == "list" else "require"
        elif node.name == "VAR" and "[" in node.oplist[0]:
            match = re.fullmatch(r"(.+)\[([A-Za-z0-9_]+)\]", node.oplist[0])
            if match is not None:
                receiver, index = match.groups()
                kind = self._collection_kind(receiver, area)
                if kind == "set":
                    raise SemanticError("sets do not have indices or slices", node.offset)
                if kind is not None:
                    index_type = "CONST" if index.isdecimal() else "VAR"
                    arguments = (ASTNode(index_type, "", [index], [], index, node.offset),)
                    method = "get" if kind == "list" else "require"
        if method is None:
            return node
        call = self._collection_call(receiver, method, node, *arguments)
        if not checked:
            return call
        return ASTNode("TRY_RESULT", "$CALL$?", call.oplist, [[call]], node.source, node.offset)

    def _collection_assignment(self, node):
        target, value = inference.expression_children(node)
        if target.name not in {"VAR", "ARRIDX"}:
            return None
        if self._lower_text_access(target, self.area_tree) is not target:
            raise SemanticError("text characters cannot be assigned", target.offset)
        lowered = self._lower_collection_access(target, self.area_tree)
        if lowered is target:
            return None
        if node.rule not in {"$VAR$=$VALUE$", "$ARRIDX$=$VALUE$", "$VAR$=$STRING$", "$ARRIDX$=$STRING$",
                              "$VAR$=$ARRAY_LITERAL$", "$ARRIDX$=$ARRAY_LITERAL$"}:
            raise SemanticError("use a simple assignment to update a collection element", node.offset)
        lookup = next(inference.expression_children(lowered))
        arguments = inference.call_arguments(lookup, self._linked_items)
        update = self._collection_call(lookup.oplist[0], "set", node, *arguments, value)
        return replace(lowered, children=[[update]], oplist=update.oplist)

    @staticmethod
    def _interpolation_format(node, *, output=False):
        text = []
        fields = []
        stack = list(reversed(tuple(inference.expression_children(node))))
        while stack:
            item = stack.pop()
            if item.name == "INTERPOLATED_FIELD":
                text.append("{}")
                fields.append(next(inference.expression_children(item)))
            elif item.name == "INTERPOLATED_SEGMENT":
                text.append(item.source)
            else:
                stack.extend(reversed(tuple(inference.expression_children(item))))
        if output:
            text.append(r"\n")
        pattern = ASTNode("STRING", "", [], [], '"' + "".join(text) + '"', node.offset)
        return ASTNode("FORMAT_HANDLE", "TFOUT" if output else "TFORMAT", ["0"], [[pattern, *fields]],
                       node.source, node.offset)

    def _interpolated_text(self, node, *, output=False):
        render = self._interpolation_format(node, output=output)
        if output:
            module, name = self._standard_println.rpartition("::")[0], "interpolated_line"
        else:
            module, name = self._owned_text_type.rpartition("::")[0], "formatted"
        call = self._synthetic_call(f"{module}::{name}", node, render)
        if output:
            return call
        return ASTNode("TRY_RESULT", "$CALL$?", call.oplist, [[call]], node.source, node.offset)

    def _lower_extension_call(self, node, area):
        if (not self._extension_offsets or node.offset is None or node.name != "CALL"
                or node.rule != "$TOKEN$.$CALL$"):
            return node
        index = bisect_right(self._extension_offsets, node.offset) - 1
        if index < 0:
            return node
        routes = self._extension_routes[self._extension_offsets[index]]
        if not routes:
            return node
        call = self._flatten_method_call(node)
        receiver, method = call.oplist[:2]
        target = routes.get(method)
        if target is None:
            return node
        operand = ASTNode("VAR", "", [receiver], [], receiver, call.children[0][0].offset)
        actual = self._value_type(operand)
        member = f"{actual.storage_name}.{method}"
        if not (actual.is_slice or actual.dimensions) and (member in self._function_types or member in self._overloads):
            return node
        parameters = self._declared_parameters.get(target, ())
        if not parameters and target not in self._overloads:
            raise SemanticError("an extension function must have a receiver parameter", node.offset)
        if parameters and parameters[0].reference:
            operand = ASTNode("GETP", "&$VAR$", operand.oplist, [[operand]], operand.source, operand.offset)
        plain = call.children[1][0]
        return self._synthetic_call(target, node, operand, *inference.call_arguments(plain, self._linked_items))

    @staticmethod
    def _empty_slice(node, kind, *, readonly):
        return ASTNode("EMPTY_SLICE", "", [kind, readonly], [], node.source, node.offset)

    def _variadic_items(self, tail, kind, node):
        spreads = [argument for argument in tail if argument.name == "SPREAD_ARGUMENT"]
        if spreads:
            if len(tail) != 1:
                raise SemanticError("a spread must be the only argument in the variadic tail", spreads[0].offset)
            return next(inference.expression_children(spreads[0]))
        if not tail:
            return self._empty_slice(node, kind, readonly=True)
        elements = []
        for argument in tail:
            value = inference.contextual_text_literals(argument) if kind == "text" else argument
            elements.append(ASTNode("ARRAY_ITEM", f"${value.name}$", value.oplist,
                                    [[value]], value.source, value.offset))
        return ASTNode("ARRAY_LITERAL", "", [item for element in elements for item in element.oplist],
                       [elements], node.source, node.offset)

    def _lower_variadic_call(self, node, area):
        if node.name != "CALL" or node.packed_variadic or not self._variadic_offsets:
            return node
        method = node.rule == "$TOKEN$.$CALL$"
        if method:
            call = self._flatten_method_call(node)
            receiver, name = call.oplist[:2]
            owners = self._variadic_parameters.keys() | self._overloads.keys()
            if not any(label.endswith("." + name) for label in owners):
                return node
            value = ASTNode("VAR", "", [receiver], [], receiver, node.offset)
            owner = self._value_type(value).storage_name
            target = f"{owner}.{name}"
            plain = call.children[1][0]
        else:
            if inference.indirect_function(node, area) is not None:
                return node
            target = inference.qualified_function(node.oplist[0], area, self._call_names)
            plain = node
        parameters = self._variadic_parameters.get(target)
        arguments = inference.call_arguments(plain, self._linked_items)
        if parameters is None and not method and self._specializations is not None:
            plan = self._specializations
            base, explicit, options = plain.oplist[0].partition("<")
            name, template = plan.call_template(base, area.namespace)
            if template is not None and template.function:
                declared = self._parameter_declarations(template.node)
                if declared and declared[-1].offset in self._variadic_offsets:
                    kind = declared[-1].oplist[0]
                    if explicit:
                        bindings = plan.explicit_arguments(name, "function", template, options, area.namespace,
                                                           node.offset)
                        kind = bindings.get(kind, kind)
                    elif kind in template.parameters and len(arguments) < len(declared):
                        raise SemanticError("an empty generic variadic call needs explicit type arguments",
                                            node.offset)
                    parameters = len(declared)-1, kind
        selected = None
        if parameters is None and target in self._overloads:
            candidates = [item for item in self._overloads[target]
                          if not (item.module and item.module != area.namespace.partition("::")[0] and not item.exported)
                          and (not item.private_owner or item.private_owner == class_owner(area))]
            readonly = self._is_readonly_operand(value) if method else None
            if readonly:
                candidates = [item for item in candidates if item.readonly]
            spread = [index for index, argument in enumerate(arguments) if argument.name == "SPREAD_ARGUMENT"]
            if not spread and any(
                    overloads.matches_signature(arguments, self._declared_parameters[item.label],
                                               self._parameter_names[item.label], self._overload_defaults.get(item.label),
                                               node.offset, self._value_type, self._same_function_signature)
                    for item in candidates if item.label not in self._variadic_parameters):
                return node
            if not has_named_arguments(arguments):
                signatures = {}
                candidates = [item for item in candidates if item.label in self._variadic_parameters]
                eligible = []
                for option in candidates:
                    fixed, _ = self._variadic_parameters[option.label]
                    signature = self._declared_parameters[option.label]
                    if len(arguments) < fixed:
                        continue
                    if spread:
                        if spread != [fixed] or len(arguments) != fixed + 1:
                            continue
                        signatures[option.label] = signature
                    else:
                        element = replace(signature[-1], slice=False, readonly=False)
                        signatures[option.label] = (*signature[:-1], *([element] * (len(arguments) - fixed)))
                    eligible.append(option)
                if eligible:
                    operands = [next(inference.expression_children(argument))
                                if argument.name == "SPREAD_ARGUMENT" else argument for argument in arguments]
                    probe = self._synthetic_call(plain.oplist[0], plain, *operands)
                    selected = self._select_overload(target, eligible, probe, area, self._value_type,
                                                     readonly=readonly, parameters=signatures)
                    parameters = self._variadic_parameters[selected]
        if parameters is None:
            return node
        required, kind = parameters
        if len(arguments) < required or has_named_arguments(arguments):
            raise SemanticError("variadic calls need all fixed arguments before positional items", node.offset)
        fixed, tail = arguments[:required], arguments[required:]
        if any(argument.name == "SPREAD_ARGUMENT" for argument in fixed):
            raise SemanticError("only the variadic tail accepts an argument spread", node.offset)
        packed = self._variadic_items(tail, kind, node)
        lowered = self._synthetic_call(plain.oplist[0], plain, *fixed, packed)
        if selected is not None:
            spelling = selected.rsplit(".", 1)[-1] if method else selected
            lowered = self._synthetic_call(spelling, plain, *fixed, packed)
        if not method:
            return replace(lowered, packed_variadic=True)
        return replace(call, oplist=[receiver, *lowered.oplist], children=[call.children[0], [lowered]],
                       packed_variadic=True)

    def _lower_surface_expression(self, node, area):
        if node.name not in _SURFACE_EXPRESSIONS:
            return node
        node = self._lower_extension_call(node, area)
        if (variadic := self._lower_variadic_call(node, area)) is not node:
            return variadic
        if (access := self._lower_text_access(node, area)) is not node:
            node = access
        if node.name in {"ADD", "MUL", "TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE"}:
            return self._fold_text_operation(node)
        if (node.name == "CALL" and node.rule != "$TOKEN$.$CALL$" and self._record_list_type is not None
                and area.namespace == self._record_list_type.rpartition("::")[0]
                and node.oplist[0] in {"record_width", "record_retain", "record_release"}):
            (value,) = inference.call_arguments(node, self._linked_items)
            return replace(node, name="RECORD_STORAGE", oplist=[node.oplist[0]], children=[[value]])
        if (constructor := self._empty_collection_constructor(node, area)) is not None:
            return constructor
        if node.name == "JUDGE" and self._data_classes and node.rule in {"$OP$==$OP$", "$OP$!=$OP$"}:
            left, right = inference.expression_children(node)
            candidate = inference.unwrap_value(left)
            if candidate.name == "VAR":
                symbol = area.find_token(candidate.oplist[0])
                if (symbol is not None and symbol.type in self._data_classes
                        and self._typed_receiver(right, area, symbol.type) is not None):
                    equals = self._collection_call(candidate.oplist[0], "equals", node, right)
                    one = ASTNode("CONST", "", ["1"], [], "1", node.offset)
                    return replace(node, oplist=[*equals.oplist, "1"], children=[[equals], [one]])
        if node.name == "DIV" and self._path_type is not None:
            left, right = inference.expression_children(node)
            if (receiver := self._typed_receiver(left, area, self._path_type)) is not None:
                call = self._collection_call(receiver, "join", node, right)
                return ASTNode("TRY_RESULT", "$CALL$?", call.oplist, [[call]], node.source, node.offset)
        if node.name == "INTERPOLATED_TEXT":
            return self._interpolated_text(node)
        if (node.name == "CALL" and node.rule != "$TOKEN$.$CALL$" and self._standard_println is not None
                and self._default_call_target(node, area) == self._standard_println):
            values = inference.call_arguments(node, self._linked_items)
            if len(values) == 1 and (value := inference.unwrap_value(values[0])).name == "INTERPOLATED_TEXT":
                return self._interpolated_text(value, output=True)
            if len(values) == 1 and value.name == "VAR":
                symbol = area.find_token(value.oplist[0])
                if symbol is not None and symbol.type in self._data_classes and not symbol.muti_dimension:
                    return self._collection_call(value.oplist[0], "print", node)
        if node.name == "CALL" and node.rule != "$TOKEN$.$CALL$" and self._list_type is not None:
            namespace = self._list_type.rpartition("::")[0]
            label = self._default_call_target(node, area)
            if label == f"{namespace}::sorted":
                values = inference.call_arguments(node, self._linked_items)
                if values:
                    receiver = self._numeric_list_receiver(values[0], area) or self._typed_receiver(
                        values[0], area, self._text_list_type)
                    if receiver is not None:
                        return self._collection_call(receiver, "sorted", node, *values[1:])
            elif label == f"{namespace}::counter":
                values = inference.call_arguments(node, self._linked_items)
                if len(values)==1 and (receiver := self._typed_receiver(values[0], area, self._text_list_type)) is not None:
                    return self._collection_call(receiver, "counts", node)
            elif label == f"{namespace}::zip":
                values = inference.call_arguments(node, self._linked_items)
                owners = tuple(self._numeric_list_receiver(value, area) for value in values)
                if len(owners) == 2 and all(owner is not None for owner in owners):
                    views = [self._collection_call(owner, "borrow_data", argument)
                             for owner, argument in zip(owners, values, strict=True)]
                    return self._synthetic_call(f"{namespace}::zip_lists", node, *views)
        if node.name == "CALL" and self._path_type is not None:
            namespace = self._path_type.rpartition("::")[0]
            label = node.oplist[0]
            if label in {f"{namespace}::{name}" for name in ("open", "read_text", "read_bytes", "write_text",
                                                              "write_bytes", "info", "exists", "open_dir")}:
                values = inference.call_arguments(node, self._linked_items)
                if values and (receiver := self._typed_receiver(values[0], area, self._path_type)) is not None:
                    view = self._collection_call(receiver, "view", values[0])
                    return self._synthetic_call(label, node, view, *values[1:])
        return self._lower_collection_access(node, area)

    def _lower_text_access(self, node, area):
        receiver = None
        if node.name in {"TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE"}:
            receiver, *indices = inference.expression_children(node)
            name = node.name
        elif node.name == "COLLECTION_SLICE":
            receiver, *bounds = inference.expression_children(node)
            limits = {part.name: next(inference.expression_children(part)) for part in bounds}
            indices = [limits.get(label, ASTNode("CONST", "", [str(value)], [], str(value), node.offset))
                       for label, value in (("SLICE_FIRST", 0), ("SLICE_LAST", I64_MAX))]
            name = "TEXT_SECTION"
        elif node.name == "ARRIDX":
            operand = node.oplist[0]
            receiver = ASTNode("VAR", "", [operand], [], operand, node.offset)
            indices = tuple(self._linked_items(node.children[1]))
            name = "TEXT_INDEX"
        elif node.name == "VAR" and "[" in node.oplist[0]:
            match = re.fullmatch(r"(.+)\[([A-Za-z0-9_]+)\]", node.oplist[0])
            if match is not None:
                operand, index = match.groups()
                receiver = ASTNode("VAR", "", [operand], [], operand, node.offset)
                indices = [ASTNode("CONST" if index.isdecimal() else "VAR", "", [index], [], index, node.offset)]
                name = "TEXT_INDEX"
        elif node.name == "RESULT_ACCESS":
            call, *path = inference.expression_children(node)
            tail = next(inference.expression_children(path[-1]))
            if tail.name == "RESULT_INDEX":
                receiver = call if len(path) == 1 else replace(node, children=[[call], path[:-1]])
                indices = tuple(inference.expression_children(tail))
                name = "TEXT_INDEX"
        if receiver is None:
            return node
        try:
            kind = (inference._variable_type(receiver, area, collect_returns=self._collect_returns)
                    if receiver.name == "VAR" else self._infer_at_scope(receiver, area, None))
        except (inference.InferenceError, inference.LayoutPending):
            return node
        if not inference.is_value_of_type(kind, "text"):
            if node.name == "TEXT_SECTION" and (kind.dimensions or kind.is_slice):
                return replace(node, name="ARRAY_RANGE_SLICE")
            if node.name == "TEXT_INDEX" and (kind.dimensions or kind.is_slice):
                index, = indices
                selector = ASTNode("RESULT_INDEX", "[$OP$]", index.oplist, [[index]], index.source, index.offset)
                path = ASTNode("RESULT_PATH", "$RESULT_INDEX$", index.oplist, [[selector]], index.source, index.offset)
                return replace(node, name="RESULT_ACCESS", rule="$VALUE$$RESULT_PATH$",
                               children=[[receiver], [path]])
            return node
        if name == "TEXT_INDEX":
            if len(indices) != 1:
                raise SemanticError("a text subscript takes one index", node.offset)
            index = inference.unwrap_value(indices[0])
            if index.name == "VAR":
                spelling = index.oplist[0]
                first, separator, step = spelling.partition("::")
                # Keep a real qualified index distinct from the compact start::step slice.
                if (separator and first.isidentifier() and step.isidentifier()
                        and area.find_token(spelling) is None
                        and area.find_token(first) is not None and area.find_token(step) is not None):
                    start_node = ASTNode("VAR", "", [first], [], first, index.offset)
                    stride_node = ASTNode("VAR", "", [step], [], step, index.offset + len(first) + 2)
                    end_node = ASTNode("CONST", "", ["0"], [], "0", index.offset)
                    omitted_stop = ASTNode("CONST", "", ["2"], [], "2", index.offset)
                    return replace(node, name="TEXT_STRIDE",
                                   children=[[receiver], [start_node], [end_node], [stride_node], [omitted_stop]])
            if node.name == "TEXT_INDEX":
                return node
        return replace(node, name=name, children=[[receiver], *([index] for index in indices)])

    def _fold_text_operation(self, node):
        def literal(operand):
            operand = inference.unwrap_value(operand)
            if operand.name in {"ADD", "MUL", "TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE"}:
                operand = self._fold_text_operation(operand)
            if operand.name == "TEXT_CONSTANT":
                return operand.oplist[0]
            if operand.name in {"STRING", "TEXT_LITERAL", "UTF8_LITERAL"}:
                return self._decoded_text_literal(operand)
            return None

        source, *operands = inference.expression_children(node)
        left = literal(source)
        if node.name == "MUL":
            value = left if left is not None else literal(operands[0])
            count = inference.unwrap_value(operands[0] if left is not None else source)
            if value is None or count.name not in {"CONST", "BOOLEAN_LITERAL"}:
                return node
            times = int(count.oplist[0])
            if not I64_MIN <= times <= I64_MAX or value and times > 4096 // len(value.encode()):
                return node
            value *= max(times, 0) if value else 0
            return replace(node, name="TEXT_CONSTANT", rule="", oplist=[value], children=[])
        if left is None:
            return node
        if node.name == "ADD":
            right = literal(operands[0])
            if right is None:
                return node
            value = left + right
        else:
            bounds = [inference.unwrap_value(operand) for operand in operands]
            if any(bound.name != "CONST" for bound in bounds):
                return node
            indices = [integer_literal(bound.oplist[0]) for bound in bounds]
            for index, bound in zip(indices, bounds, strict=True):
                if not I64_MIN <= index <= I64_MAX:
                    raise SemanticError("text index is outside the signed 64-bit range", bound.offset)
            if node.name == "TEXT_INDEX":
                try:
                    value = left[indices[0]]
                except IndexError as error:
                    raise SemanticError("text index is out of bounds", node.offset) from error
            elif node.name == "TEXT_STRIDE":
                start, stop, step, omitted = indices
                if step == 0:
                    raise SemanticError("text slice step cannot be zero", bounds[2].offset)
                value = left[slice(None if omitted & 1 else start, None if omitted & 2 else stop, step)]
            else:
                value = left[slice(*indices)]
        return replace(node, name="TEXT_CONSTANT", rule="", oplist=[value], children=[])

    def _empty_collection_constructor(self, node, area):
        if node.name == "EMPTY_COLLECTION":
            element, factory = node.oplist
        elif (self._list_type is not None and node.name == "CALL" and node.rule != "$TOKEN$.$CALL$"
              and not inference.call_arguments(node, self._linked_items)):
            namespace, _, factory = self._default_call_target(node, area).rpartition("::")
            if namespace != self._list_type.rpartition("::")[0] or factory not in {"list", "dict"}:
                return None
            element = "int"
        else:
            return None
        if factory == "list":
            kind = self._list_storage(element, node.offset)
            if kind is None:
                raise SemanticError("list elements must be numbers, text, or copyable records", node.offset)
        elif element == "text":
            kind = self._text_dict_type
        elif element in NUMERIC_TYPES:
            kind = f"{self._dict_type}<{element}>"
        else:
            raise SemanticError("dictionary values must be numbers or text", node.offset)
        return replace(node, name="CALL", rule="$SCOPED_NAME$()", oplist=[kind], children=[])

    def _compile_record_storage(self, node):
        if self._collect_returns:
            return ""
        value = inference.unwrap_value(next(inference.expression_children(node)))
        kind = self._value_type(value).storage_name
        operation = node.oplist[0]
        if operation == "record_width":
            return f"MOV EAX {self.area_tree.find_type(kind).size}\n"
        if value.name != "VAR" or self._is_readonly_operand(value):
            raise SemanticError("record text storage requires a writable record variable", node.offset)
        address = codegen._addr(self.area_tree, value.oplist[0])
        cells = codegen.record_text_cells(self.area_tree, kind, address)
        if operation == "record_release":
            return codegen.release_record_text(cells)
        self._result_handler_count += 1
        return codegen.retain_record_text(cells, f"@.record_retain.{self._result_handler_count}")

    @staticmethod
    def _typed_receiver(argument, area, kind):
        operand = inference.unwrap_value(argument)
        if kind is not None and operand.name == "VAR":
            symbol = area.find_token(operand.oplist[0])
            if symbol is not None and symbol.type == kind and not symbol.muti_dimension:
                return operand.oplist[0]
        return None

    def _numeric_list_receiver(self, argument, area):
        operand = inference.unwrap_value(argument)
        if operand.name == "VAR":
            token = area.find_token(operand.oplist[0])
            if token is not None and token.type and token.type.partition("<")[0] == self._list_type:
                return operand.oplist[0]
        return None

    def _list_storage(self, element, offset):
        if element == "text":
            return self._text_list_type
        if element in NUMERIC_TYPES:
            return f"{self._list_type}<{element}>"
        if (self._specializations is not None
                and self._specializations.copyable_value(element, offset, allow_text=True)):
            template = (self._text_record_list_type
                        if self._specializations.text_record(element, offset) else self._record_list_type)
            return f"{template}<{element}>"
        return None

    def _comprehension_constructor(self, projection, expression):
        kind = None
        if not projection.dimensions and not projection.is_slice and not projection.borrowed:
            element = "text" if projection.storage_name == self._owned_text_type else projection.storage_name
            kind = self._list_storage(element, expression.offset)
        if kind is None:
            raise SemanticError("a list comprehension must produce a number, text, or copyable record", expression.offset)
        return ASTNode("CALL", "$SCOPED_NAME$()", [kind], [], expression.source, expression.offset)

    def _compile_list_comprehension(self, node, prefix, controls):
        if "RESULT_HANDLER" not in controls:
            outgoing = controls.get("AGGREGATE_RETURN")
            message = "a list comprehension requires a try block or a function with an explicit Result return type"
            if outgoing is None or controls["DECLARED_RETURN_TYPE"] == "auto":
                raise SemanticError(message, node.offset)
            try:
                inference.result_layout(self.area_tree, outgoing[0], node.offset)
            except inference.InferenceError as error:
                raise SemanticError(message, node.offset) from error
        item, binding, origin, *filters = (child for child in inference.expression_children(node)
                                            if child.name != "EMPTY")
        binding = next(child for child in inference.expression_children(binding) if child.name != "EMPTY")
        unpack = None
        if binding.name == "DESTRUCTURE_NAMES":
            binding, unpack = self._unpack_loop_binding(node, binding)
        project = inference.contextual_text_literals(next(inference.expression_children(item)))
        source = next(inference.expression_children(origin))
        result_name = f"_yc_comprehension_{node.offset}"
        loop_rule = "for(auto$EMPTY$$TOKEN$$EMPTY$in$EMPTY$$VALUE$)$AREA$"
        body = ASTNode("AREA", "", [], [], node.source, node.offset)
        with self._block_scope(lexical=True) as scope, self._cleanup_scope() as resources:
            code = ""
            if (collection := self._snapshot_collection_source(source)) is not None:
                if unpack is not None and not self._is_set_type(collection):
                    raise SemanticError("use items()? to destructure dictionary entries in a comprehension", source.offset)
                code, source = self._collection_snapshot(source, collection, "keys", prefix, controls)
            source_name = self._temporary_list_name(source)
            if source_name is not None:
                using = self._resource_initializer(source_name, source)
                code += self._compile_using_resource(using, prefix, controls)
                source = ASTNode("VAR", "", [source_name], [], source.source, source.offset)
            loop = ASTNode("FOR", loop_rule, [], [[binding], [source], [body]], node.source, node.offset)
            _, (initialize, condition, step, bind), item_cleanup = self._prepare_array_loop(loop, prefix, controls)
            if unpack is not None:
                bind += self._compile_destructure(unpack, prefix, controls)
            projection = self._value_type(project)
            dependency = inference.resolved_type(projection.name)
            if self._collect_returns and isinstance(dependency, inference.TypeVariable):
                pending = self._defer_layout(project, None, dependency, list_projection=True)
                return ASTNode("COMPREHENSION_VALUE", "", [pending.name, ""], [], node.source, node.offset)
            owns_text = inference.is_value_of_type(projection, self._owned_text_type)
            constructor = self._comprehension_constructor(projection, project)
            code += initialize + self._compile_using_resource(
                self._resource_initializer(result_name, constructor), prefix, controls,
            )
            result = self.area_tree.local_token(result_name)
            if not self._collect_returns:
                with self._cleanup_scope() as iteration:
                    if item_cleanup:
                        iteration.append(_CleanupAction(item_cleanup))
                    guard = self.show_and_compile(filters[0], "", prefix, controls=controls) if filters else ""
                    with self._block_scope(lexical=True), self._cleanup_scope() as projection_resources:
                        selected = ""
                        if owns_text:
                            name = f"_yc_projection_{node.offset}"
                            selected = self._compile_using_resource(
                                self._resource_initializer(name, project), prefix, controls,
                            )
                            project = self._collection_call(name, "view", project)
                        append = self._collection_call(result_name, "append", project, project)
                        operation = ASTNode("TRY_RESULT", "$CALL$?", append.oplist, [[append]],
                                            append.source, append.offset)
                        selected += self._compile_try_result(operation, prefix, controls)
                        selected += self._cleanup_code(projection_resources)
                    if filters:
                        selected, _ = codegen.Complie("IF", "", [], [guard, selected], self.area_tree)
                    repeated = bind + selected + self._cleanup_code(iteration)
                loop_code, _ = codegen.Complie("FOR", loop_rule, [], ["", condition, step, repeated], self.area_tree)
                # The destination declaration takes ownership after the comprehension succeeds.
                code += loop_code + self._cleanup_code(resources, moved=result)
                code += f"ADDR EAX ${result.start_pos}\n"
                if self._track_blocks:
                    code = self._mark_block(code, scope)
        return ASTNode("COMPREHENSION_VALUE", "", [result.type, code], [], node.source, node.offset)

    def _infer_return(self, node, result):
        expression = next((child for child in inference.expression_children(node)
                           if child.name in {"VALUE", "ARRAY_LITERAL", "STRING"}), None)
        offset = expression.offset if expression is not None else node.offset
        try:
            kind = "void"
            if expression is not None:
                value = self._infer_expression(expression)
                self._check_borrow_return(value, expression.offset)
                if value.borrowed:
                    raise ValueError("return requires an array with a known length")
                if value.is_slice:
                    raise ValueError("return requires an array with a fixed length")
                kind = value.signature()
            result.include(kind, offset, self._inference_checks)
            return isinstance(kind, inference.InferredType) and kind.aggregate
        except ValueError as error:
            raise SemanticError(str(error), getattr(error, "offset", offset)) from error

    def _settle_inferred_types(self):
        try:
            self._settle_pending_layouts()
            self._inference_checks.finish()
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        if not any(isinstance(kind, inference.TypeVariable) for kind in self._function_types.values()):
            return
        for label, kind in self._function_types.items():
            resolved = inference.resolved_type(kind)
            if isinstance(resolved, inference.TypeVariable):
                raise SemanticError(f"cannot infer the return type of {label!r} from its return expressions", kind.offset)
            if isinstance(resolved, inference.InferredType) and resolved.is_slice:
                raise SemanticError("return requires an array with a fixed length", kind.offset)
        pending = [self.area_tree]
        while pending:
            area = pending.pop()
            pending.extend(area.areas)
            for token in area.vars:
                kind = getattr(token, "inferred_type", None)
                if kind is not None:
                    resolved = inference.resolved_type(kind)
                    if isinstance(resolved, inference.InferredType):
                        token.type = resolved.declared_name if token.kind == token_type.function else resolved.storage_name
                    else:
                        token.type = resolved
                    if token.kind == token_type.function:
                        token.return_types = token.type

    def _register_foreign_type(self, text, offset, kind, foreign_types, value_records, namespace):
        if self.area_tree.father is not None:
            raise SemanticError(f"extern {kind} declarations must appear at file scope", offset)
        value_record = False
        try:
            if kind == "pointer":
                name, layout = parse_pointer_declaration(text)
            elif kind == "scalar":
                name, layout = parse_scalar_declaration(text)
            elif kind == "record":
                name, layout, value_record = parse_record_declaration(text, SCALARS, foreign_types)
                if layout.width > MEMORY_SIZE:
                    raise ValueError("foreign record is larger than Y memory")
            elif kind == "optional":
                name, layout = parse_optional_declaration(text, SCALARS, foreign_types, value_records)
                if layout.width > MEMORY_SIZE:
                    raise ValueError("optional value is larger than Y memory")
                value_record = True
            elif kind in {"tuple", "variant", "expected"}:
                name, layout = parse_indexed_record_declaration(text, SCALARS, foreign_types)
                if layout.width > MEMORY_SIZE:
                    raise ValueError(f"{kind} value is larger than Y memory")
                value_record = True
            else:
                name, layout = parse_callback_declaration(text, SCALARS, foreign_types)
        except ValueError as error:
            raise SemanticError(str(error), offset) from error
        if (name in _KEYWORDS or name in RESULTS or name in MEMORY_PARAMETERS or name in REAL_BINDINGS
                or not isinstance(parse_signature_type(name), str)):
            raise SemanticError(f"reserved foreign {kind} name {name!r}", offset)
        if name in foreign_types:
            raise SemanticError(f"duplicate foreign {kind} {name!r}", offset)
        foreign_types[name] = layout
        if value_record:
            value_records.add(name)
            qualified = f"{namespace}::{name}" if namespace else name
            self._install_value_record(qualified, layout, foreign_types, debug_name=name if namespace else None)

    def _install_value_record(self, name, layout, foreign_types, *, debug_name=None):
        self._record_layout_names[id(layout)] = name
        fields = []
        offset = 0
        for member, field in layout.fields:
            dimensions = [member.count] if isinstance(member, ForeignArray) else []
            kind = member.item if isinstance(member, ForeignArray) else member
            if isinstance(kind, ForeignBitField):
                kind = kind.scalar
            if isinstance(kind, ForeignRecord):
                field_type = self._record_layout_names.get(id(kind))
                if field_type is None:
                    field_type = f"$record.{len(self._record_layout_names)}"
                    alias = next(alias for alias, value in foreign_types.items() if value is kind)
                    self._install_value_record(field_type, kind, foreign_types, debug_name=alias)
            else:
                field_type = "real" if kind in CALLBACK_REALS else "bool" if kind == "bool" else "int"
                if kind in BORROWED_TEXT_PAYLOADS:
                    field_type = "text"
            width = getattr(member, "width", 1)
            token = y_token()
            token.set_as_variable(field, width, field_type, offset, dimensions)
            fields.append(token)
            offset += width
        token = y_token()
        token.set_as_structure(name, layout.width, [], fields)
        if debug_name is not None:
            token.debug_name = debug_name
        self.area_tree.append_var(token)

    def _argument_count(self, node):
        return len(inference.call_arguments(node, self._linked_items))

    def _mark_block(self, code, block):
        lines = code.splitlines(keepends=True)
        indices = [index for index, line in enumerate(lines) if line.partition("//")[0].strip()]
        if not indices:
            return code
        key = len(self._blocks) + 1
        self._blocks[key] = block
        for index, bound in ((indices[0], "start"), (indices[-1], "end")):
            lines[index] = lines[index].removesuffix("\n") + f"// yc-block-{bound} {key}\n"
        return "".join(lines)

    @contextmanager
    def _block_scope(self, *, lexical=False):
        parent = self.area_tree
        self.area_tree = parent.new_area(False)
        if lexical:
            self.area_tree.export_block_aliases = False
        try:
            yield self.area_tree
        finally:
            self.area_tree = parent

    @contextmanager
    def _cleanup_scope(self):
        calls = _CleanupScope()
        self._deferred.append(calls)
        try:
            yield calls
        finally:
            self._deferred.pop()

    def _is_readonly_operand(self, node):
        node = inference.unwrap_value(node)
        if node.name not in {"VAR", "ARRIDX"}:
            return False
        root = node.oplist[0].partition(".")[0].partition("[")[0]
        return readonly_variable(root, self.area_tree.find_token(root), self.area_tree)

    def _compile_method_implementation(self, node, prefix):
        owner = node.oplist[0]
        parent = self.area_tree
        layout = parent.find_type(owner)
        if layout is None or layout.kind != token_type.structure:
            raise SemanticError(f"no class layout for method on {owner!r}", node.offset)
        scope = parent.new_area(True, owner)
        scope.is_structure = True
        scope.structure_layout = layout
        for field in layout.vars:
            scope.append_var(copy(field))
        self.area_tree = scope
        try:
            member = next(inference.expression_children(node))
            code = self.show_and_compile(member, "", prefix)
            layout.functions.extend(item for item in scope.vars if item.kind == token_type.function)
            return code
        finally:
            self.area_tree = parent

    @staticmethod
    def _inferred_binding(node, name, value):
        initializer = value.name if value.name in {
            "STRING", "ARRAY_LITERAL", "LIST_COMPREHENSION", "DICT_LITERAL",
        } else "VALUE"
        return ASTNode("DIM", f"$TYPE$$EMPTY$$TOKEN$=${initializer}$",
                       ["auto", name, *value.oplist], [[value]], node.source, node.offset)

    @classmethod
    def _guard_exits(cls, node):
        return "next" not in cls._statement_exits(node)

    def _prepare_option_binding(self, node, binding, expression, prefix, controls):
        operand = inference.unwrap_value(expression)
        existing = self._managed_receiver(operand.oplist[0]) if operand.name == "VAR" else None
        if existing is not None and existing.name == operand.oplist[0]:
            receiver, code = existing.name, ""
        else:
            receiver = f"_unpack_{node.name.lower()}_{node.offset}"
            owned_text = False
            if self._owned_text_type is not None and operand.name in {"CALL", "RESULT_ACCESS", "TRY_RESULT"}:
                value = self._value_type(expression)
                module = self._owned_text_type.rpartition("::")[0]
                owned_text = (inference.is_value_of_type(value, f"{module}::OptionalText")
                              and not value.borrow_origins)
            if owned_text:
                holder = self._resource_initializer(receiver, expression)
                code = self._compile_using_resource(holder, prefix, controls)
            else:
                holder = self._inferred_binding(node, receiver, expression)
                code = self.show_and_compile(holder, "", prefix, controls=controls)
        test = self._collection_call(receiver, "is_some", node)
        atom = ASTNode("COND_ATOM", "$OP$", test.oplist, [[test]], test.source, test.offset)
        condition = ASTNode("COND", "$COND_ATOM$", atom.oplist, [[atom]], atom.source, atom.offset)
        value = self._collection_call(receiver, "value", binding)
        declaration = ASTNode("LET", "", [*binding.oplist, *value.oplist],
                              [[binding], [value]], node.source, binding.offset)
        return code, condition, declaration

    def _compile_guard(self, node, prefix, controls):
        parts = [part for part in inference.expression_children(node) if part.name != "EMPTY"]
        failure = parts[-1]
        if not self._guard_exits(failure):
            raise SemanticError("guard else must end with return, break, or continue on every path", failure.offset)
        code = ""
        declaration = None
        if len(parts) == 3:
            binding, expression, _ = parts
            code, condition, declaration = self._prepare_option_binding(node, binding, expression, prefix, controls)
        else:
            condition = parts[0]
        boundaries = [group for group in failure.children if group[0].name in {"AREA_S", "AREA_E"}]
        empty = ASTNode("AREA", "$AREA_S$$AREA_E$", [], boundaries, "{}", node.offset)
        branch = ASTNode("IF", "if($COND$)$AREA$else$AREA$", condition.oplist,
                         [[condition], [empty], [failure]], node.source, node.offset)
        code = self.show_and_compile(branch, code, prefix, controls=controls)
        if declaration is not None:
            return code + self._compile_let(declaration, prefix, controls)
        return code

    def _compile_if_let(self, node, prefix, controls):
        binding, expression, success, *alternative = (
            part for part in inference.expression_children(node) if part.name != "EMPTY"
        )
        with self._block_scope(lexical=True) as scope, self._cleanup_scope() as resources:
            code, condition, declaration = self._prepare_option_binding(node, binding, expression, prefix, controls)
            success = self._prepend_statements(success, declaration)
            rule = "if($COND$)$AREA$"
            if alternative:
                rule += "$ELIF$" if alternative[0].name == "ELIF" else "else$AREA$"
            branch = replace(node, rule=rule, oplist=condition.oplist,
                             children=[[condition], [success], *([part] for part in alternative)])
            code = self.show_and_compile(branch, code, prefix, controls=controls)
            code += self._cleanup_code(resources)
        return self._mark_block(code, scope) if self._track_blocks and scope.vars else code

    def _compile_assert(self, node, prefix, controls):
        if self.area_tree.is_structure:
            raise SemanticError("assert requires an executable scope", node.offset)
        if self._collect_returns:
            return ""
        condition, *detail = (part for part in inference.expression_children(node) if part.name != "EMPTY")
        with self._block_scope(lexical=True) as test_scope, self._cleanup_scope() as resources:
            test = self.show_and_compile(condition, "", prefix, controls=controls)
            test += self._cleanup_code(resources)
        if self._track_blocks and test_scope.vars:
            test = self._mark_block(test, test_scope)
        with self._block_scope(lexical=True) as scope, self._cleanup_scope():
            if detail:
                value = inference.contextual_text_literals(next(inference.expression_children(detail[0])))
                if not inference.is_value_of_type(self._value_type(value), "text"):
                    raise SemanticError("assert message requires text", value.offset)
                failure = self.show_and_compile(value, "", prefix, controls=controls)
                failure = codegen.value_into_eax(self.area_tree, value.oplist, failure)
            else:
                failure = codegen.text_literal(condition.source.replace("~and~", " && ").replace("~or~", " || "))
            trap = "TASSERT EAX\n"
            if self._track_statements:
                trap = self._mark_statement(trap, node.offset)
            failure += trap
        if self._track_blocks and scope.vars:
            failure = self._mark_block(failure, scope)
        branch, _ = codegen.Complie("IF", "if($COND$)$AREA$else$AREA$", [], [test, "", failure], self.area_tree)
        return branch

    def _compile_let(self, node, prefix, controls):
        if self.area_tree.is_structure:
            raise SemanticError("let declares an executable-scope binding", node.offset)
        binding, value = (part for part in inference.expression_children(node) if part.name != "EMPTY")
        if "[" in binding.oplist[0]:
            raise SemanticError("let infers array dimensions from the initializer", binding.offset)
        if value.name == "ARRAY_LITERAL":
            value = inference.contextual_text_literals(value)
        declaration = self._inferred_binding(node, binding.oplist[0], value)
        declaration = replace(declaration, children=[[binding], *declaration.children])
        if value.name == "STRING":
            declaration = replace(declaration, oplist=["text", *declaration.oplist[1:]])
        code = self.show_and_compile(declaration, "", prefix, controls=controls)
        self.area_tree.local_token(binding.oplist[0], namespace=self.area_tree.namespace).readonly = True
        if value.name == "STRING" and self.inferred_declarations is not None and not self._collect_returns:
            self._record_inferred_binding(binding, inference.InferredType("text"))
        return code

    def _compile_parallel_assignment(self, node, prefix, controls):
        names, expressions = inference.expression_children(node)
        targets = names.source.split(",")
        values = [
            value
            for part in inference.expression_children(expressions)
            for value in (inference.expression_children(part) if part.name == "PARALLEL_TAIL" else (part,))
        ]
        if len(values) != len(targets):
            raise SemanticError("parallel assignment requires one value per target", node.offset)
        if len(set(targets)) != len(targets):
            raise SemanticError("parallel assignment requires distinct targets", names.offset)
        code = ""
        references = []
        for index, (target, value) in enumerate(zip(targets, values)):
            variable = self.area_tree.find_token(target)
            if variable is None or variable.kind != token_type.variable:
                raise SemanticError(f"unknown parallel assignment variable {target!r}", names.offset)
            temporary = f"_unpack_parallel_{node.offset}_{index}"
            declaration = self._inferred_binding(node, temporary, value)
            if value.name == "STRING" and variable.type == "text":
                declaration = replace(declaration, oplist=["text", *declaration.oplist[1:]])
            code = self.show_and_compile(declaration, code, prefix, controls=controls)
            destination = ASTNode("VAR", "", [target], [], target, names.offset)
            source = ASTNode("VAR", "", [temporary], [], temporary, value.offset)
            references.append((destination, source))
        for destination, source in references:
            assignment = ASTNode("EQUAL", "$VAR$=$VALUE$", [*destination.oplist, *source.oplist],
                                 [[destination], [source]], node.source, node.offset)
            code = self.show_and_compile(assignment, code, prefix, controls=controls)
        return code

    def _compile_destructure(self, node, prefix, controls):
        if self.area_tree.is_structure:
            raise SemanticError("destructuring requires an executable scope", node.offset)
        names = node.children[0][0]
        positions = tuple(re.finditer(r"[^,]+", names.source))
        bindings = [(index, name) for index, name in enumerate(positions) if name[0] != "_"]
        distinct = {name[0] for _, name in bindings}
        if len(distinct) != len(bindings) or distinct & (_KEYWORDS | REGISTERS.keys()):
            raise SemanticError("destructuring requires distinct variable names", node.offset)
        value = node.children[-1][0]
        temporary = f"_unpack{node.offset}"

        def declaration(name, initializer, binding=None):
            rule = "$TYPE$$EMPTY$$TOKEN$=$ARRAY_LITERAL$" if initializer.name == "ARRAY_LITERAL" else (
                "$TYPE$$EMPTY$$TOKEN$=$VALUE$"
            )
            children = [[binding], [initializer]] if binding is not None else [[initializer]]
            return ASTNode("DIM", rule, ["auto", name, *initializer.oplist], children, node.source, node.offset)

        code = self.show_and_compile(declaration(temporary, value), "", prefix, controls=controls)
        if not bindings:
            operand = ASTNode("DESTRUCTURE_ITEM", "", [temporary, 0, len(positions)], [], node.source, node.offset)
            try:
                inference.destructured_operand(operand, self.area_tree, collect_returns=self._collect_returns)
            except inference.InferenceError as error:
                raise SemanticError(str(error), error.offset) from error
        for index, name in bindings:
            offset = None if names.offset is None else names.offset + name.start()
            binding = ASTNode("TOKEN", "", [name[0]], [], name[0], offset)
            operand = ASTNode("DESTRUCTURE_ITEM", "", [temporary, index, len(positions)], [], node.source, offset)
            code += self.show_and_compile(declaration(name[0], operand, binding), "", prefix, controls=controls)
        return code

    @staticmethod
    def _cleanup_code(actions, *, moved=None):
        return "".join(action.code for action in reversed(actions) if moved is None or action.resource is not moved)

    def _exit_actions(self, depth, *, moved=None):
        return "".join(self._cleanup_code(scope, moved=moved) for scope in reversed(self._deferred[depth:]))

    def _prepare_length(self, node):
        try:
            argument, kind = inference.length_argument(
                node, lambda operand: self._value_type(operand, collection_receiver=True),
                self._linked_items, self._inference_checks,
            )
        except inference.InferenceError as error:
            raise SemanticError(str(error), error.offset) from error
        if kind.storage_name == "text" and not kind.aggregate:
            opcode = "TBYTELEN" if node.oplist[0] == "byte_len" else "TLEN"
            return "TEXT_LENGTH", [opcode, *argument.oplist], [[argument]]
        if inference.is_value_of_type(kind, self._integer_range_type):
            return "RANGE_LENGTH", [], [[self._initializer_node(argument, kind)]]
        if inference.is_value_of_type(kind, self._packed_byte_type):
            return "BYTE_SPAN_LENGTH", [], [[self._initializer_node(argument, kind)]]
        if (inference.collection_type(kind, self._list_type, self._dict_type,
                                      self._record_list_type, self._text_record_list_type, self._list_dict_type)
                or any(inference.is_value_of_type(kind, name)
                       for name in (self._text_list_type, self._text_dict_type, self._text_groups_type))
                or self._is_set_type(kind)):
            return "COLLECTION_LENGTH", [inference.collection_variable(kind, argument)], []
        source = kind.source
        indexed = source is not None and (source.name == "ARRIDX" or "[" in source.oplist[0])
        computed = (kind.branches is not None or kind.elements is not None
                    or self._aggregate_call_type(argument) is not None
                    or inference.unwrap_value(argument).name == "RESULT_ACCESS"
                    or kind.is_slice and kind.slice_token is None)
        children = [[self._initializer_node(argument, kind)]] if indexed or computed else []
        length = codegen.slice_length(self.area_tree, kind.slice_token) if kind.is_slice else kind.dimensions[0]
        return "ARRAY_LENGTH", [length], children

    def _compile_literal_comparison(self, node, prefix, controls):
        if self._collect_returns:
            return ""
        operands = tuple(inference.expression_children(node))
        lowered = []
        for operand in operands:
            if operand.name == "STRING":
                lowered.append(self._compile_text_literal(operand))
            else:
                kind = self._value_type(operand)
                if kind.storage_name != "text" or kind.aggregate:
                    raise SemanticError("a text comparison requires two text values", operand.offset)
                lowered.append(self.show_and_compile(operand, "", prefix, controls=controls))
        relation = node.rule.replace("$OP$", "").replace("$STRING$", "")
        return codegen.text_comparison(self.area_tree, (operand.oplist for operand in operands), lowered, relation)

    @staticmethod
    def _decoded_text_literal(node):
        source = node.source.removeprefix("u8") if node.name == "UTF8_LITERAL" else node.source
        try:
            return decode_text_literal(source)
        except ValueError as error:
            raise SemanticError(str(error), node.offset) from error

    def _compile_text_literal(self, node):
        return codegen.text_literal(self._decoded_text_literal(node))

    def _compile_text_operation(self, node, prefix, controls):
        if self._collect_returns:
            return "MOV EAX 0\n"
        if self.area_tree.is_structure or (codegen.in_parameters() and "DEFAULT_ARGUMENTS" not in controls):
            raise SemanticError("computed text requires an executable scope", node.offset)
        self._value_type(node)
        scope = self._deferred[-1]
        if scope.text_head is None:
            scope.text_head = codegen.reserve_temporary(self.area_tree, 1)
            self.area_tree.find_top_father().text_scope_slots.append(scope.text_head)
            scope.append(_CleanupAction(f"TDROP {scope.text_head}\n"))
        operands = tuple(inference.expression_children(node))
        base = codegen.reserve_temporary(self.area_tree, len(operands))
        slots = tuple(codegen._offset_cell(base, index) for index in range(len(operands)))
        code = ""
        for operand, slot in zip(operands, slots, strict=True):
            operand = inference.contextual_text_literals(operand)
            lowered = self.show_and_compile(operand, "", prefix, controls=controls)
            code += codegen.value_into_eax(self.area_tree, operand.oplist, lowered) + f"MOV {slot} EAX\n"
        if node.name == "ADD":
            code += f"TJOIN {slots[0]} {slots[1]}\n"
        elif node.name == "MUL":
            first = self._value_type(inference.contextual_text_literals(operands[0]))
            text, count = slots if first.storage_name == "text" else slots[::-1]
            code += f"TREPEAT {text} {count}\n"
        elif node.name == "TEXT_STRIDE":
            code += "TSTRIDE " + " ".join(slots) + "\n"
        else:
            text, start, *stop = slots
            length = codegen.reserve_temporary(self.area_tree, 1)
            code += f"TLEN {text}\nMOV {length} EAX\n"
            for bound in (start, *stop):
                code += f"LESS {bound} 0\nJPIF 2\nADD {bound} {length}\n"
                if stop:
                    code += (f"LESS {bound} 0\nJPIF 2\nMOV {bound} 0\n"
                             f"GREATER {bound} {length}\nJPIF 2\nMOV {bound} {length}\n")
            count = "1"
            if stop:
                count = stop[0]
                code += f"LESS {count} {start}\nJPIF 2\nMOV {count} {start}\nSUB {count} {start}\n"
            code += f"TSLICE {text} {start} {count}\n"
        return code + f"THOLD {scope.text_head} EAX\n"

    def _compile_format_handle(self, node, prefix, controls):
        if self._collect_returns:
            return ""
        arguments = tuple(inference.expression_children(node))
        if not arguments:
            raise SemanticError("format expects a text pattern", node.offset)

        def lower(argument):
            literal = inference.unwrap_value(argument)
            if literal.name in {"STRING", "UTF8_LITERAL"}:
                value = self._decoded_text_literal(literal)
                return "text", codegen.text_literal(value), value
            value = self._value_type(argument)
            kind = value.storage_name
            if value.aggregate or value.function_target is not None or kind not in FORMAT_TAGS:
                raise SemanticError("format values must be text, int, real or bool", argument.offset)
            return kind, self.show_and_compile(argument, "", prefix, controls=controls), None

        pattern, *fields = arguments
        named_pattern = pattern.name == "NAMED_ARGUMENT"
        if named_pattern:
            label, operand = tuple(inference.expression_children(pattern))
            if label.source != "pattern":
                raise SemanticError("the first format argument must be the text pattern", pattern.offset)
            pattern = operand
        kind, pattern_code, template = lower(pattern)
        if kind != "text":
            raise SemanticError("format expects a text pattern", pattern.offset)
        names = []
        supplied = set()
        expressions = []
        for field in fields:
            if field.name == "NAMED_ARGUMENT":
                label, expression = tuple(inference.expression_children(field))
                name = label.source
                if name in supplied:
                    raise SemanticError(f"format value {name!r} was supplied twice", label.offset)
                supplied.add(name)
            else:
                if named_pattern or supplied:
                    raise SemanticError("positional format values must appear before named values", field.offset)
                name, expression = None, field
            names.append(name)
            expressions.append(expression)
        if template is None and supplied:
            raise SemanticError("named format values require a text literal pattern", pattern.offset)
        slots = None
        if template is not None:
            try:
                rewritten, slots = format_argument_slots(template, names)
            except ValueError as error:
                raise SemanticError(str(error), pattern.offset) from error
            if rewritten != template:
                pattern_code = codegen.text_literal(rewritten)
        values = []
        for field in expressions:
            kind, generated, _ = lower(field)
            values.append((FORMAT_TAGS[kind], field.oplist, generated))
        return codegen.format_text(self.area_tree, node.rule, (pattern.oplist, pattern_code), values, slots)

    def _managed_receiver(self, operand):
        root = operand.split(".", 1)[0].split("[", 1)[0]
        token = self.area_tree.find_token(root)
        return token if getattr(token, "managed_resource", False) else None

    def _check_managed_operand(self, node):
        if node.name not in {"VAR", "ARRIDX", "INFERRED_ADDRESS"}:
            return
        operand = node.oplist[0]
        names = [operand]
        if "[" in operand:
            names.extend(index for _, *indices in y_token.trans_var(operand) for index in indices)
        for name in names:
            if token := self._managed_receiver(name):
                raise SemanticError(f"managed resource {token.name!r} can only be used through its methods", node.offset)

    def _compile_using_resource(self, node, prefix, controls):
        if not controls or "RETURN" not in controls:
            raise SemanticError("using auto requires a function or method", node.offset)
        declaration = next(child for child in inference.expression_children(node) if child.name == "DIM")
        kind, name = declaration.oplist[:2]
        if (kind != "auto" or "[" in name
                or declaration.rule not in {"$TYPE$$EMPTY$$TOKEN$=$VALUE$", "$TYPE$$EMPTY$$TOKEN$=$LIST_COMPREHENSION$",
                                            "$TYPE$$EMPTY$$TOKEN$=$DICT_LITERAL$"}):
            raise SemanticError("use 'using auto name = acquire();' to declare a resource", node.offset)
        if any(token.name == name for token in self.area_tree.vars):
            raise SemanticError(f"duplicate declaration of {name!r}", node.offset)
        initializer = self._lower_surface_expression(inference.unwrap_value(declaration.children[-1][0]), self.area_tree)
        if initializer.name in {"LIST_COMPREHENSION", "DICT_LITERAL"}:
            prepared = (self._dictionary_literal(initializer, prefix, controls) if initializer.name == "DICT_LITERAL"
                        else self._compile_list_comprehension(initializer, prefix, controls))
            declaration = replace(declaration, rule="$TYPE$$EMPTY$$TOKEN$=$VALUE$", oplist=[kind, name],
                                  children=[*declaration.children[:-1], [prepared]])
            initializer = prepared
        if initializer.name == "TRY_RESULT":
            initializer = next(inference.expression_children(initializer))
        if initializer.name not in {"CALL", "RESULT_ACCESS", "COMPREHENSION_VALUE"}:
            raise SemanticError("a managed resource requires an acquisition call", initializer.offset)
        code = self.show_and_compile(declaration, "", prefix, controls=controls, managed_binding=True)
        if self._collect_returns:
            return code
        token = self.area_tree.local_token(name)
        label = f"{token.type}.close"
        if (token.muti_dimension or token.is_slice or self._declared_parameters.get(label) != ()
                or inference.resolved_type(self._function_types.get(label)) != "void"
                or label in self._inference_checks.private_methods):
            raise SemanticError("a managed resource requires a public 'void close()' method", node.offset)
        self._deferred[-1].append(_CleanupAction(codegen.resource_cleanup(self.area_tree, name), token))
        return code

    def _moved_return(self, node):
        value = next((child for child in inference.expression_children(node) if child.name == "VALUE"), None)
        if value is None:
            return None
        call = inference.unwrap_value(value)
        if call.name != "CALL" or call.rule == "$TOKEN$.$CALL$" or call.oplist[0] != "move":
            return None
        scope = self.area_tree
        if (inference.qualified_function("move", scope, self._call_names) in self._call_names
                or inference.indirect_function(call, scope) is not None
                or self._specializations is not None and self._specializations.call_template("move", scope.namespace)[1]):
            return None
        arguments = inference.call_arguments(call, self._linked_items)
        operand = inference.unwrap_value(arguments[0]) if len(arguments) == 1 else None
        token = self._managed_receiver(operand.oplist[0]) if operand is not None and operand.name == "VAR" else None
        if (token is None or token.name != operand.oplist[0]
                or token.frame_area is not scope.find_top_father()):
            raise SemanticError("return move() requires one resource owned by using in this function", call.offset)
        return token

    def _compile_moved_return(self, node, token, controls):
        owned = inference.InferredType(token.type)
        result = controls.get("AGGREGATE_RETURN")
        if result is None:
            inferred = controls.get("INFER_RETURN")
            if inferred is None:
                raise SemanticError("return move() requires the resource type or a Result of that type", node.offset)
            inferred.include(owned, node.offset, self._inference_checks)
            return ""
        expected, width = result
        wrapped = None
        if expected != owned:
            try:
                wrapped = inference.result_layout(self.area_tree, expected, node.offset)
            except inference.InferenceError:
                pass
            if wrapped is None or wrapped.payload.type != token.type or wrapped.payload.muti_dimension:
                raise SemanticError("return move() requires the resource type or a Result of that type", node.offset)
        if self._collect_returns:
            return ""
        cleanup = self._exit_actions(controls["RETURN"], moved=token)
        slot = self.area_tree.find_top_father().aggregate_return_slot
        return cleanup + codegen.move_resource_return(self.area_tree, token, slot, width, wrapped)

    def _compile_try_result(self, node, prefix, controls):
        handler = controls.get("RESULT_HANDLER") if controls else None
        if handler is None:
            result = controls.get("AGGREGATE_RETURN") if controls else None
            if result is None or controls["DECLARED_RETURN_TYPE"] == "auto":
                raise SemanticError("? requires a try block or a function with an explicit Result return type",
                                    node.offset)
            outgoing = inference.result_layout(self.area_tree, result[0], node.offset)
        if self._collect_returns:
            return "MOV EAX 0\n"
        expression = next(inference.expression_children(node))
        actual = self._value_type(expression)
        incoming = inference.result_layout(self.area_tree, actual, node.offset)
        value = self._initializer_node(expression, actual)
        if handler is not None:
            if (incoming.error.size != handler.layout.size
                    or incoming.error_fields != inference.record_fields(handler.layout)):
                raise SemanticError("? requires the same Error fields as the catch binding", node.offset)
            self._check_borrow_use(actual, handler.scope, expression.offset)
            handler.borrow_origins.update(actual.borrow_origins)
            code = self.show_and_compile(value, "", prefix, controls=controls)
            return codegen.catch_result(self.area_tree, code, incoming, handler.destination, handler.label,
                                        handler.checkpoint, self._exit_actions(handler.cleanup_depth))
        if incoming.error.size != outgoing.error.size or incoming.error_fields != outgoing.error_fields:
            raise SemanticError("? requires the same Error fields as the enclosing Result", node.offset)
        if any(getattr(origin, "iteration_snapshot", False) for origin in actual.borrow_origins):
            raise SemanticError("? cannot propagate a result that borrows a text loop item outside its iteration",
                                expression.offset)
        code = self.show_and_compile(value, "", prefix, controls=controls)
        frame = self.area_tree.find_top_father()
        return codegen.try_result(self.area_tree, code, incoming, outgoing, frame.aggregate_return_slot,
                                  self._exit_actions(controls["RETURN"]))

    def _compile_try_catch(self, node, prefix, controls):
        if not controls or "RETURN" not in controls or self.area_tree.is_structure:
            raise SemanticError("try/catch requires a function or method", node.offset)
        protected, kind, binding, recovery = (child for child in inference.expression_children(node)
                                               if child.name != "EMPTY")
        type_name = kind.oplist[0]
        layout = self.area_tree.find_type(type_name)
        if layout is None or layout.kind != token_type.structure or not layout.size:
            raise SemanticError("catch requires an Error record type, such as result::Error", kind.offset)
        name = binding.oplist[0]
        if "[" in name or name in REGISTERS:
            raise SemanticError("catch requires a single error variable name", binding.offset)

        self._result_handler_count += 1
        label = f"@.catch.{self._result_handler_count}"
        destination = codegen.reserve_temporary(self.area_tree, layout.size)
        stack, pending_frame = (codegen.reserve_temporary(self.area_tree, 1) for _ in range(2))
        handler = _ResultHandler(layout, destination, label, len(self._deferred), self.area_tree,
                                 (stack, pending_frame))
        with self._block_scope(lexical=True) as scope:
            body = self.show_and_compile(protected, "", prefix, controls=controls | {"RESULT_HANDLER": handler})
            if self._track_blocks and scope.vars:
                body = self._mark_block(body, scope)
        with self._block_scope(lexical=True) as scope:
            token = y_token()
            token.set_as_variable(name, layout.size, type_name, int(destination[1:]))
            token.borrow_origins = frozenset(handler.borrow_origins)
            scope.append_var(token, export_block_alias=False)
            caught = f"LABEL {label}\n"
            if self._track_statements:
                caught = self._mark_statement(caught, kind.offset)
            caught += self.show_and_compile(recovery, "", prefix, controls=controls)
            if self._track_blocks:
                caught = self._mark_block(caught, scope)
        if self._collect_returns:
            return ""
        # Cleanups must still be able to read locals after abandoning a staged call.
        frame = self.area_tree.find_top_father()
        frame.temporary_end = max(frame.temporary_end, frame.current_pos)
        done = label + ".done"
        checkpoint = f"MOV {stack} ESP\nMOV {pending_frame} ETP\n"
        return checkpoint + body + f"JMP {done}\n" + caught + f"LABEL {done}\n"

    def show_and_compile(self, node, code, prefix="", *, structure_name=False, method_target=False,
                         controls=None, private_member=False, managed_binding=False):
        codelists=[]
        if(isinstance(node, (tuple, ASTNode))):
            if isinstance(node, ASTNode):
                node = self._lower_surface_expression(node, self.area_tree)
            member_call = node[0] == "CALL" and node[1] == "$TOKEN$.$CALL$"
            if member_call:
                node = self._flatten_method_call(node)
                receiver, method = node.oplist[:2]
                symbol = self.area_tree.find_token(receiver)
                if (not self._collect_returns and symbol is not None and symbol.type in self._data_classes
                        and symbol.borrow_origins):
                    self._check_borrow_use(inference.with_borrow_origins(inference.InferredType(symbol.type),
                                                                       symbol.borrow_origins),
                                           self.area_tree, node.offset)
                if token := self._managed_receiver(receiver):
                    if receiver != token.name or method.partition("<")[0] in {"close", "init"}:
                        raise SemanticError(f"cannot call {method!r} on managed resource {token.name!r}", node.offset)
            name=node[0]
            if self.cancelled is not None and name == "SENTENCE":
                check_cancelled(self.cancelled)
            rule=node[1]
            oplist=node[2]
            code_list=node[3]
            if name == "OPN" and rule == "$VAR$":
                operand = code_list[0][0]
                if self._lower_text_access(operand, self.area_tree) is not operand:
                    rule = "$TEXT_INDEX$"
                elif self._lower_collection_access(operand, self.area_tree) is not operand:
                    rule = "$TRY_RESULT$"
            offset = getattr(node, "offset", None)
            register_uses = self._source_register_uses
            if self._track_unsafe and name in {"REGS", "VAR"} and oplist and oplist[0] in REGISTERS:
                self._source_register_uses += 1
            if isinstance(node, ASTNode):
                self._check_managed_operand(node)
            if name == "GETP":
                operand = next(inference.expression_children(node), None)
                if operand is not None and self._lower_text_access(operand, self.area_tree) is not operand:
                    raise SemanticError("text characters do not have an address", offset)
            if name in {"TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE"} or (
                    name in {"ADD", "MUL"} and self._inference_checks.typed_scalars
                    and self._value_type(node).storage_name == "text"):
                return code + self._compile_text_operation(node, prefix, controls)
            if name == "METHOD_IMPLEMENTATION":
                return code + self._compile_method_implementation(node, prefix)
            if name == "OPERATOR":
                raise SemanticError("operator declarations are unsupported", offset)
            if name == "DISCARD":
                expression = code_list[-1][0]
                self._explicit_discards.add(expression.offset)
                statement = ASTNode("SENTENCE", f"${expression.name}$;", expression.oplist,
                                    [[expression]], node.source, offset)
                try:
                    return self.show_and_compile(statement, code, prefix, controls=controls)
                finally:
                    self._explicit_discards.discard(expression.offset)
            if name == "GUARD":
                return code + self._compile_guard(node, prefix, controls)
            if name == "IF" and rule.startswith("if$EMPTY$let"):
                return code + self._compile_if_let(node, prefix, controls)
            if name == "ASSERT":
                return code + self._compile_assert(node, prefix, controls)
            if name == "LET":
                return code + self._compile_let(node, prefix, controls)
            if name == "PARALLEL_ASSIGN":
                return code + self._compile_parallel_assignment(node, prefix, controls)
            if name == "DESTRUCTURE":
                return code + self._compile_destructure(node, prefix, controls)
            if name == "USING_RESOURCE":
                return code + self._compile_using_resource(node, prefix, controls)
            if name == "EQUAL" and self._is_readonly_operand(next(inference.expression_children(node))):
                raise SemanticError("cannot assign to a read-only value", offset)
            if name == "EQUAL" and (update := self._collection_assignment(node)) is not None:
                return code + self._compile_try_result(update, prefix, controls)
            if name == "EQUAL" and rule.partition("=")[0].endswith(("+", "-", "*", "/", "%")):
                destination, expression = inference.expression_children(node)
                if inference.is_value_of_type(self._value_type(destination, read=False), "text"):
                    if "+=" not in rule:
                        raise SemanticError("text only supports concatenation with +=", offset)
                    if destination.name != "VAR" or "[" in destination.oplist[0]:
                        raise SemanticError("text += requires a named text variable", destination.offset)
                    addition = ASTNode("ADD", "", [*destination.oplist, *expression.oplist],
                                       [[destination], [expression]], node.source, offset)
                    rule = f"${destination.name}$=$VALUE$"
                    code_list = [[destination], [addition]]
                    node = replace(node, rule=rule, children=code_list)
                elif expression.name == "STRING":
                    raise SemanticError("text concatenation requires a text destination", offset)
            if name == "DIM" and rule.endswith(("=$LIST_COMPREHENSION$", "=$DICT_LITERAL$")):
                using = ASTNode("USING_RESOURCE", "using$EMPTY$$DIM$;", oplist, [[node]], node.source, node.offset)
                return code + self._compile_using_resource(using, prefix, controls)
            if name == "DIM" and not managed_binding and oplist[0] == "auto" and rule.endswith("=$VALUE$"):
                operand = inference.unwrap_value(code_list[-1][0])
                managed_access = (operand.name == "INTERPOLATED_TEXT"
                                  or operand.name == "COLLECTION_SLICE"
                                  and self._collection_kind(next(inference.expression_children(operand)).oplist[0],
                                                            self.area_tree) == "list"
                                  or self._empty_collection_constructor(operand, self.area_tree) is not None)
                if operand.name == "DIV" and self._path_type is not None:
                    managed_access = self._typed_receiver(next(inference.expression_children(operand)),
                                                          self.area_tree, self._path_type) is not None
                access = self._lower_collection_access(operand, self.area_tree) if operand.name in {"VAR", "ARRIDX"} else operand
                if access is not operand:
                    accessed = self._value_type(operand)
                    if inference.collection_type(accessed, self._owned_record_type):
                        owner = f"_yc_record_{offset}"
                        using = self._resource_initializer(owner, access)
                        view = self._collection_call(owner, "view", operand)
                        declaration = replace(node, children=[*code_list[:-1], [view]])
                        code += self._compile_using_resource(using, prefix, controls)
                        self.area_tree.local_token(owner).borrow_name = oplist[1]
                        return code + self.show_and_compile(declaration, "", prefix, controls=controls)
                    managed_access = (inference.is_value_of_type(accessed, self._owned_text_type)
                                      or self._list_element_type(accessed) is not None)
                if managed_access:
                    using = ASTNode("USING_RESOURCE", "using$EMPTY$$DIM$;", oplist, [[node]], node.source, node.offset)
                    return code + self._compile_using_resource(using, prefix, controls)
            if name == "COMPREHENSION_VALUE":
                return code + oplist[1]
            if name == "RECORD_STORAGE":
                return code + self._compile_record_storage(node)
            if name == "TRY_RESULT":
                return code + self._compile_try_result(node, prefix, controls)
            if name == "YIELD":
                return code + self._compile_yield(node, prefix, controls)
            if name == "GENERATOR":
                raise SemanticError("generator declarations must be at file or namespace scope", offset)
            if name == "TRY_CATCH":
                return code + self._compile_try_catch(node, prefix, controls)
            if name == "DESTRUCTURE_ITEM":
                try:
                    operand = inference.destructured_operand(node, self.area_tree)
                except inference.InferenceError as error:
                    raise SemanticError(str(error), error.offset) from error
                value = ASTNode("OPN", "$VAR$", operand.oplist, [[operand]], operand.source, operand.offset)
                lowered = self.show_and_compile(value, "", prefix, controls=controls)
                return code + codegen.value_into_eax(self.area_tree, operand.oplist, lowered)
            if name in {"TYPE_ALIAS", "TEMPLATE_ALIAS"}:
                raise SemanticError("type aliases must appear at file or namespace scope", offset)
            if name == "NAMESPACE":
                raise SemanticError("namespace declarations must appear at file scope", offset)
            if name in {"TEMPLATE_STRUCTURE", "TEMPLATE_FUNCTION"}:
                raise SemanticError("generic declarations must appear at file scope", offset)
            if name == "MEMBER_VISIBILITY":
                if not self.area_tree.is_structure:
                    raise SemanticError("member visibility requires a class or structure declaration", offset)
                return self.show_and_compile(self._visible_member(node), code, prefix, controls=controls,
                                             private_member=oplist[0] == "private")
            if self._collect_returns and (name in _RETURN_DISCOVERY_IGNORED or (
                    name == "SENTENCE" and rule in {"$CALL$;", "$JUDGE$;", "$RESULT_ACCESS$;", "$TRY_RESULT$;"})):
                return code
            if name == "PRINT" and code_list[0][0].name == "STRING":
                return code + self._compile_text_literal(code_list[0][0]) + "TOUT EAX\n"
            if name == "JUDGE" and "$STRING$" in rule:
                return code + self._compile_literal_comparison(node, prefix, controls)
            if self._collect_returns and name == "SWITCH":
                code_list = [[], *code_list[1:]]
            if name == "CALL" and not (self._collect_returns or member_call or method_target):
                node = self._resolve_call(node, self.area_tree, self._value_type)
                oplist = node.oplist
            if name in {"EQUAL", "INCR", "DECR"}:
                destination = next(inference.expression_children(node))
                if name != "EQUAL" and self._lower_text_access(destination, self.area_tree) is not destination:
                    raise SemanticError("text characters cannot be assigned", destination.offset)
                if name != "EQUAL" and self._is_readonly_operand(destination):
                    raise SemanticError("cannot assign to a read-only value", destination.offset)
                if destination.name in {"VAR", "ARRIDX"}:
                    operand = destination.oplist[0]
                    variable = self.area_tree.find_token(operand) if destination.name == "VAR" else None
                    if getattr(variable, "is_slice", False):
                        raise SemanticError("select a slice element before writing", destination.offset)
                    target = (self._value_type(destination, read=name != "EQUAL").function_target if "." in operand else
                              getattr(variable, "function_target", None))
                    if target:
                        self._check_function_assignment(node, target)
            if name in _FOREIGN_TYPE_NODES:
                if self.area_tree.father is not None:
                    kind = name.removeprefix("FOREIGN_").lower()
                    raise SemanticError(f"extern {kind} declarations must appear at file scope", offset)
                return code
            if name == "FOREIGN":
                return code + self._foreign_definition(offset)
            if name == "STRING_ARGUMENT":
                if self.area_tree.is_structure:
                    raise SemanticError("string arguments require an executable scope", offset)
                try:
                    return code + codegen.string_argument(self.area_tree, oplist[0])
                except ValueError as error:
                    raise SemanticError(str(error), offset) from error
            if name == "EMPTY_SLICE":
                return code + "MOV EAX 0\nMOV EBX 0\n"
            if name == "SPREAD_ARGUMENT":
                raise SemanticError("argument spreading requires a variadic function", offset)
            if name in {"TEXT_LITERAL", "UTF8_LITERAL"}:
                return code + self._compile_text_literal(node)
            if name == "TEXT_CONSTANT":
                return code + codegen.text_literal(oplist[0])
            if name == "FORMAT_HANDLE":
                return code + self._compile_format_handle(node, prefix, controls)
            if name == "BYTE_LITERAL":
                if self._packed_byte_type is None:
                    raise SemanticError("byte literals require import std.bytes", offset)
                try:
                    data = decode_text_literal(code_list[0][0].source, binary=True).encode("latin-1")
                except ValueError as error:
                    raise SemanticError(str(error), offset) from error
                return code + codegen.byte_span_literal(self.area_tree, data)
            if name == "GETP" and rule in {"&$VAR$", "&$SCOPED_NAME$", "&$GENERIC_TYPE$"}:
                target = inference.qualified_function(oplist[0], self.area_tree, self._call_names)
                if target in self._overloads and self.area_tree.find_token(oplist[0]) is None:
                    raise SemanticError(f"the overloaded function {target!r} requires call arguments", offset)
                if label := inference.addressed_function(node, self.area_tree, self._function_types):
                    aggregate_result = self._aggregate_functions.get(label)
                    if aggregate_result is not None and (self._statement_index, offset) not in self._typed_function_addresses:
                        category = "array" if aggregate_result.dimensions else "object"
                        raise SemanticError(f"an {category}-returning function needs a caller-provided result", offset)
                    if label in self._default_parameters:
                        label = codegen.default_argument_entry(label, self._default_parameters[label],
                                                               aggregate_result=aggregate_result is not None)
                    return code + f"MOV EAX @{label}\n"
                if rule != "&$VAR$":
                    raise SemanticError(f"unknown function {oplist[0]!r}", offset)
            if name == "GETP" and any(self._is_readonly_operand(child) for child in inference.expression_children(node)):
                raise SemanticError("cannot take a writable address from a read-only view", offset)
            if name == "CONST" and not I64_MIN <= int(oplist[0]) <= I64_MAX:
                raise SemanticError("integer literal is outside the signed 64-bit range", offset)
            if name == "CASE_VALUE" and not oplist[0].removeprefix("-").isdigit():
                raise SemanticError("case label requires an integer or boolean constant", offset)
            if name in {"FLOATBITS", "REAL_LITERAL"}:
                try:
                    bits = float_literal_bits(node[4]) if name == "FLOATBITS" else decimal_float_bits(node[4])
                except ValueError as error:
                    raise SemanticError(str(error), offset) from error
                return code + f"MOV EAX {bits}\n"
            inferred = None
            aggregate_result_type = None
            aggregate_return = None
            method_label = None
            indirect_call = False
            named_call = None
            constructor = None
            object_argument_width = None
            default_arguments = None
            array_argument = None
            if (name == "SENTENCE" and rule == "$CALL$;") or name == "DEFER":
                call = next(child for child in inference.expression_children(node) if child.name == "CALL")
                self._allow_aggregate_call(call)
                if name == "SENTENCE" and call.offset not in self._explicit_discards:
                    self._discarded_calls.add(call.offset)
            elif name == "SENTENCE" and rule == "$RESULT_ACCESS$;":
                self._discarded_result_access.add(next(inference.expression_children(node)).offset)
            cast = (inference.real_cast_name(node, self._function_types, self.area_tree)
                    if name == "CALL" and not method_target else None)
            if cast:
                try:
                    argument, scalar = inference.real_cast_argument(
                        node, cast, self._infer_expression, self._linked_items,
                    )
                except inference.InferenceError as error:
                    raise SemanticError(str(error), error.offset) from error
                operation = ""
                if cast == "to_real" and scalar.storage_name != "real":
                    operation = "I2F"
                elif cast == "to_int" and scalar.storage_name == "real":
                    operation = "F2I"
                name, oplist, code_list = "REAL_CAST", [operation, *argument.oplist], [[argument]]
            elif name == "CALL" and not method_target and inference.is_length_builtin(
                    node, self._function_types, self.area_tree):
                name, oplist, code_list = self._prepare_length(node)
            elif name == "ARRAY_RANGE_SLICE" or (name == "CALL" and not method_target and
                    inference.is_slice_constructor(node, self._function_types, self.area_tree)):
                oplist, code_list = self._prepare_slice(node)
                name = "SLICE_VIEW"
            elif name == "DIM":
                symbol = oplist[1].partition("[")[0]
                if "::" in symbol and self.area_tree.find_token(symbol) is not None:
                    raise SemanticError(f"duplicate namespace variable {symbol!r}", offset)
                reference_alias = rule.startswith(REFERENCE_RULES) and "=" in rule
                parameter_function = self._parameter_callable(oplist[0])
                if parameter_function is not None and "[" in oplist[1]:
                    raise SemanticError("a function value declaration requires scalar storage", node.offset)
                if self._specializations is not None and oplist[0] != "auto" and rule in {
                    "$TYPE$$EMPTY$$TOKEN$=$VALUE$", "$TYPE$$EMPTY$$TOKEN$=$ARRAY_LITERAL$",
                }:
                    shape = y_token.trans_token(oplist[1])[1:]
                    if all(dimension.isdigit() for dimension in shape):
                        target = inference.InferredType(oplist[0], tuple(map(int, shape)))
                        self._expect_expression_type(code_list[-1][0], target)
                if reference_alias:
                    inferred, code_list = self._reference_initializer(node)
                elif parameter_function is not None:
                    if rule.endswith("=$VALUE$") and not self._collect_returns:
                        self._check_function_value(code_list[-1][0], parameter_function, assignment=True)
                    inferred = inference.InferredType("int", function_target=parameter_function)
                elif self._uses_inferred_initializer(node):
                    inferred = self._infer_declaration(node)
                    if inferred.function_target and "=" in rule:
                        self._allow_typed_function_address(code_list[-1][0])
                    if inferred.elements is not None:
                        code_list = [[self._initializer_node(element, kind)] for element, kind in inferred.elements]
                    elif inferred.aggregate:
                        code_list = [[self._initializer_node(code_list[-1][0], inferred)]]
                elif oplist[0] == "text" and rule.endswith("=$STRING$"):
                    code_list = [*code_list[:-1], [replace(code_list[-1][0], name="TEXT_LITERAL")]]
                if not self._collect_returns and (self._emit_typed_scalars or self._inference_checks.borrowing_methods):
                    if inferred is None and oplist[0] == "text" and rule.endswith("=$VALUE$"):
                        value = self._value_type(code_list[-1][0])
                        if value.borrow_origins:
                            inferred = value
                    if inferred is not None:
                        self._check_borrow_use(inferred, self.area_tree, offset)
                        if inferred.borrow_origins and (self.area_tree.father is None or self.area_tree.is_structure):
                            raise SemanticError("a local borrowed view requires local storage", offset)
                if self.inferred_declarations is not None and inferred is not None and oplist[0] == "auto":
                    self._record_inferred_declaration(node, inferred)
                if (self._collect_returns and "=" in rule and not reference_alias
                        and not rule.endswith("=$STRING$")):
                    rule, code_list = "$TYPE$$EMPTY$$TOKEN$", []
            elif name == "EQUAL" and rule.endswith("=$STRING$"):
                destination, literal = inference.expression_children(node)
                kind = self._value_type(destination, read=False)
                if kind.storage_name != "text" or kind.aggregate:
                    raise SemanticError("a string assignment requires a text destination", destination.offset)
                rule = rule.replace("$STRING$", "$VALUE$")
                code_list = [code_list[0], [replace(literal, name="TEXT_LITERAL")]]
                if self._emit_typed_scalars or self._inference_checks.borrowing_methods:
                    self._note_borrow_assignment(destination, literal)
            elif name == "EQUAL" and rule in {
                "$VAR$=$VALUE$", "$ARRIDX$=$VALUE$", "$VAR$=$ARRAY_LITERAL$", "$ARRIDX$=$ARRAY_LITERAL$",
            }:
                destination, expression = inference.expression_children(node)
                if self._specializations is not None and inference.unwrap_value(expression).name in {
                    "CALL", "RESULT_ACCESS", "TRY_RESULT", "TERNARY", "ARRAY_LITERAL",
                } | inference.NUMERIC_OPERATIONS | inference.INTEGER_ONLY_OPERATIONS:
                    target = self._value_type(destination, read=False)
                    if not target.is_slice and not target.borrowed and isinstance(inference.resolved_type(target.name), str):
                        self._expect_expression_type(expression, target)
                assignment = self._infer_aggregate_assignment(node)
                if assignment is not None:
                    name, inferred, code_list = assignment
                if self._emit_typed_scalars or self._inference_checks.borrowing_methods:
                    self._note_borrow_assignment(destination, expression)
            elif name == "RESULT_ACCESS":
                oplist, code_list = self._prepare_result_access(node)
            if name == "CALL" and not method_target:
                indirect_call = inference.indirect_function(node, self.area_tree) is not None
                arguments = inference.call_arguments(node, self._linked_items)
                named = has_named_arguments(arguments)
                structure = inference.constructor_class(node, self.area_tree, self._function_types)
                if structure is not None:
                    init = self._resolve_method(structure.name, "init", node, self.area_tree)
                    supplied = self._argument_count(node)
                    if structure.name == self._integer_range_type and supplied == 3:
                        step = arguments[2]
                        if named:
                            bound = self._bind_named_arguments(init, arguments, offset)
                            step = next(expression for index, expression in bound if index == 2)
                        step = inference.unwrap_value(step)
                        if step.name == "CONST" and int(step.oplist[0]) == 0:
                            raise SemanticError("range step must not be zero", step.offset)
                    if init not in self._function_types:
                        if supplied:
                            raise SemanticError(f"{structure.name!r} has no init method accepting arguments", offset)
                        init = None
                    elif inference.resolved_type(self._function_types[init]) != "void":
                        raise SemanticError(f"constructor {init!r} must return void", offset)
                    constructor = structure, init
                label = init if constructor is not None else None
                if ((named or indirect_call or self._function_parameters or self._inference_checks.private_methods
                     or member_call and (self._specializations is not None or self._overloads))
                        and (constructor is None or init is not None)):
                    label = self._record_typed_arguments(node, label)
                if member_call:
                    method_label = label
                aggregate_result_type = self._aggregate_call_type(node)
                if offset in self._discarded_calls and not self._collect_returns:
                    if aggregate_result_type is not None:
                        try:
                            inference.result_layout(self.area_tree, aggregate_result_type, offset)
                        except inference.InferenceError:
                            pass
                        else:
                            self.discard_warnings[offset] = "discarded Result. Use ?, check the value, or write discard."
                    if self._must_use_functions and not indirect_call and constructor is None:
                        resolved = label or inference.call_label(node, self.area_tree, self._function_types,
                                                                 self._inference_checks)
                        if resolved in self._must_use_functions:
                            self.discard_warnings[offset] = "discarded must_use return value. Use it or write discard."
                if aggregate_result_type and (
                        offset not in self._allowed_aggregate_calls or self.area_tree.is_structure):
                    category = "array" if aggregate_result_type.dimensions else "object"
                    raise SemanticError(f"use an {category}-returning call where an entire {category} can be used",
                                        offset)
                if named:
                    named_call, default_arguments = self._named_call_layout(label, arguments, offset)
                    if member_call:
                        plain = node.children[1][0]
                        code_list = [group for group in plain.children if group and group[0].name == "ARG"]
                elif self._default_parameters and not indirect_call:
                    label = label or inference.call_label(
                        node, self.area_tree, self._function_types, self._inference_checks,
                    )
                    if (layout := self._default_parameters.get(label)) is not None:
                        default_arguments = layout.positional(self._argument_count(node))
                if constructor is not None and init is not None:
                    self._call_sites.append((init, supplied, offset))
                elif not member_call and not indirect_call:
                    label = inference.qualified_function(oplist[0], self.area_tree, self._function_types)
                    oplist = [label, *oplist[1:]]
            elif name == "tARG" and code_list:
                expression = code_list[0][0]
                if expression.name == "NAMED_ARGUMENT":
                    expression = expression.children[-1][0]
                    code_list = [[expression], *code_list[1:]]
                    rule = rule.replace("$NAMED_ARGUMENT$", f"${expression.name}$", 1)
                    oplist = expression.oplist
                    node = replace(node, rule=rule, oplist=oplist, children=code_list)
                expected = self._argument_types.get(id(expression))
                if expected is not None and expected.callback is not None:
                    address = self._specialize_callback_argument(expression, expected.callback)
                    if address is not expression:
                        code_list = [[address], *code_list[1:]]
                        node = replace(node, children=code_list)
                        self._argument_types[id(address)] = expected
                elif expected is not None and expected.function_target is not None and not expected.reference:
                    self._check_function_value(expression, expected.function_target)
                elif expected is not None and expected.fixed_array:
                    code_list = [[self._fixed_array_argument(expression, expected)], *code_list[1:]]
                elif expected is not None and (expected.foreign_array or expected.slice):
                    argument, array_argument = self._array_argument(expression, expected)
                    code_list = [[argument], *code_list[1:]]
                elif expected is not None and expected.typed_record and expected.reference:
                    code_list = [[self._record_reference_argument(expression, expected)], *code_list[1:]]
                elif expected is not None and expected.typed_reference:
                    code_list = [[self._typed_reference_argument(expression, expected)], *code_list[1:]]
                elif expected is not None and expected.object_value:
                    actual = self._value_type(expression)
                    if actual.dimensions or actual.is_slice or actual.storage_name != expected.name:
                        raise SemanticError(f"argument requires an object of type {expected.name}", expression.offset)
                    object_argument_width = self._object_width(expected.name, expression.offset)
                    code_list = [[self._initializer_node(expression, actual)], *code_list[1:]]
                elif (expected is not None and expected.name == "text" and not expected.dimensions
                      and expression.name == "STRING"):
                    code_list = [[replace(expression, name="TEXT_LITERAL")], *code_list[1:]]
                elif expression.name == "STRING":
                    code_list = [[self._string_argument_node(expression)], *code_list[1:]]
                elif expression.name == "ARRAY_LITERAL":
                    actual = self._value_type(expression)
                    code_list = [[self._initializer_node(expression, actual)], *code_list[1:]]
            external_arity = self._external_arity(node, offset) if name == "EXTERN" else None
            if controls is None:
                controls = {}
            if name in _CONTROL_ERRORS and name not in controls:
                raise SemanticError(_CONTROL_ERRORS[name], offset)
            if name == "FOR" and rule.startswith("for(auto["):
                with self._block_scope(lexical=True) as scope:
                    loop = self.show_and_compile(self._lower_loop_destructure(node), "", prefix, controls=controls)
                if self._track_blocks and scope.vars:
                    loop = self._mark_block(loop, scope)
                return code + loop
            for_in = name == "FOR" and rule.startswith(("for(auto", "for(ref"))
            if for_in:
                generator_loop = self._compile_generator_loop(node, prefix, controls)
                if generator_loop is not None:
                    return code + generator_loop
                snapshot_loop = self._compile_snapshot_loop(node, prefix, controls)
                if snapshot_loop is not None:
                    return code + snapshot_loop
                temporary_loop = self._compile_temporary_list_loop(node, prefix, controls)
                if temporary_loop is not None:
                    return code + temporary_loop
            if name == "FUNC":
                if self.area_tree.is_structure:
                    codegen.prepare_structure(self.area_tree)
                controls = {"RETURN": len(self._deferred), "DECLARED_RETURN_TYPE": oplist[0]}
                label = f"{self.area_tree.name}.{oplist[1]}" if self.area_tree.is_structure else oplist[1]
                if label in self._inference_checks.const_methods:
                    controls["CONST_METHOD"] = True
                result_kind = inference.resolved_type(self._function_types.get(label))
                if (self.inferred_declarations is not None and not self._collect_returns and oplist[0] == "auto"
                        and isinstance(result_kind, (str, inference.InferredType))):
                    returned = inference.InferredType(result_kind) if isinstance(result_kind, str) else result_kind
                    self._record_inferred_declaration(node, returned, "FUNCNAME")
                if result_kind == "bool":
                    body = next(child for child in inference.expression_children(node) if child.name == "AREA")
                    if not self._always_returns(body):
                        raise SemanticError(f"function {label!r} must return a bool on every path", node.offset)
                if isinstance(result_kind, inference.InferredType) and result_kind.function_target:
                    body = next(child for child in inference.expression_children(node) if child.name == "AREA")
                    if not self._always_returns(body):
                        raise SemanticError(f"function {label!r} must return a function value on every path", node.offset)
                    controls["CALLABLE_RETURN"] = result_kind.function_target
                    if oplist[0] != "auto":
                        controls["DECLARED_RETURN_TYPE"] = "int"
                        oplist = ["int", *oplist[1:]]
                if label in self._default_parameters:
                    controls["DEFAULT_ARGUMENTS"] = self._default_parameters[label]
                if label in self._aggregate_functions:
                    result = self._aggregate_functions[label]
                    body = next(child for child in inference.expression_children(node) if child.name == "AREA")
                    if not self._always_returns(body):
                        category = "array" if result.dimensions else "object"
                        raise SemanticError(f"function {oplist[1]!r} must return its {category} on every path", node.offset)
                    controls["AGGREGATE_RETURN"] = result, self._aggregate_width(result, node.offset)
                    oplist = [result.declared_name, *oplist[1:]]
                elif oplist[0] == "auto":
                    kind = self._function_types.get(label)
                    if not isinstance(kind, inference.TypeVariable):
                        kind = inference.TypeVariable(label, offset)
                        self._function_types[label] = kind
                    controls["INFER_RETURN"] = inference.ReturnInference(kind)
            elif name in {"FOR", "WHILE", "DO"}:
                controls = controls | {"BREAK": len(self._deferred), "CONTINUE": len(self._deferred)}
                controls.pop("GENERATOR_BREAK_JUMP", None)
                controls.pop("GENERATOR_CONTINUE_JUMP", None)
            elif name == "SWITCH":
                controls = controls | {"BREAK": len(self._deferred)}
                controls.pop("GENERATOR_BREAK_JUMP", None)
            elif name == "RETURN":
                if consumer := controls.get("YIELD_CONSUMER"):
                    if any(child.name in {"VALUE", "STRING", "ARRAY_LITERAL"}
                           for child in inference.expression_children(node)):
                        raise SemanticError("use yield for a generator item and return without a value to stop", offset)
                    return "" if self._collect_returns else code + self._exit_actions(consumer.cleanup_depth) + f"JMP {consumer.stop}\n"
                if moved := self._moved_return(node):
                    return code + self._compile_moved_return(node, moved, controls)
                declared = controls["DECLARED_RETURN_TYPE"]
                callable_result = controls.get("CALLABLE_RETURN")
                if callable_result is not None and not self._collect_returns:
                    expression = next((child for child in inference.expression_children(node)
                                       if child.name == "VALUE"), None)
                    if expression is None:
                        raise SemanticError("return requires a function value with a matching signature", node.offset)
                    self._check_function_value(expression, callable_result, returning=True)
                elif self._specializations is not None and declared not in {"auto", "void"}:
                    value = next((child for child in inference.expression_children(node)
                                  if child.name in {"VALUE", "ARRAY_LITERAL"}), None)
                    if value is not None:
                        self._expect_expression_type(value, self._aggregate_result_type(declared, offset))
                if self._collect_returns:
                    if (result := controls.get("INFER_RETURN")) is not None:
                        self._infer_return(node, result)
                    return code
                if (result := controls.get("AGGREGATE_RETURN")) is not None:
                    kind, width = result
                    code_list = [[self._aggregate_return_expression(node, kind)]]
                    aggregate_return = self.area_tree.find_top_father().aggregate_return_slot, width
                elif (result := controls.get("INFER_RETURN")) is not None:
                    if self._infer_return(node, result):
                        # The next pass will lower the copy into the caller's result slot.
                        rule, code_list = "$RETURN_WORD$", []
                else:
                    children = tuple(inference.expression_children(node))
                    if declared == "text" and (self._emit_typed_scalars or self._inference_checks.borrowing_methods):
                        value = next((item for item in children if item.name == "VALUE"), None)
                        if value is not None:
                            self._check_borrow_return(self._value_type(value), value.offset)
                    literal = next((item for item in children if item.name == "STRING"), None)
                    if literal is not None and declared == "text":
                        code_list = [*code_list[:-1], [replace(literal, name="TEXT_LITERAL")]]
                    elif literal is not None or any(item.name == "ARRAY_LITERAL" for item in children):
                        raise SemanticError("return an array literal or string from a function with an array return type",
                                            node.offset)
            array_loop = None
            iteration_cleanup = ""
            if for_in:
                body, array_loop, iteration_cleanup = self._prepare_array_loop(node, prefix, controls)
                code_list = [[body]]
            if name == "DEFER" and self.area_tree.is_structure:
                raise SemanticError("defer requires an executable scope", offset)
            source_text=node[4]
            if self.trace is not None:
                self._trace(prefix+self.cut_str(name)+"-->"+self.cut_str(rule)+"-->"+
                            self.cut_str(str(oplist))+"-->"+self.cut_str(source_text))
            if name == "ARRIDX" or (name == "INFERRED_ADDRESS" and rule == "$VAR$$SUBSCRIPTS$"):
                indices = list(self._linked_items(code_list[1]))
                if self._emit_typed_scalars:
                    self._check_real_indices(node, indices)
                oplist = [oplist[0], *(index.oplist[0] if index.oplist else "" for index in indices)]
                code_list = [[index] for index in indices]
            elif name in {"VAR", "INFERRED_ADDRESS"}:
                if self._emit_typed_scalars and "[" in oplist[0]:
                    self._check_real_indices(node)
                if name == "INFERRED_ADDRESS":
                    code_list = []
            elif name == "TERNARY":
                if self._specializations is not None or self._emit_typed_scalars:
                    inferred = self._value_type(node)
                first, second = (branch[0].oplist for branch in code_list[1:])
                oplist = [first[0] if first else "", second[0] if second else ""]
            elif name == "AREA" and self.area_tree.is_structure and len(code_list) == 3:
                start, members, end = code_list
                # Keep field initialization order and finish the layout before lowering any method.
                def is_method(member):
                    declaration = member.children[0][0]
                    if declaration.name == "MEMBER_VISIBILITY":
                        declaration = self._visible_member(declaration)
                    return declaration.name == "FUNC"

                members = sorted(members, key=is_method)
                code_list = [start, members, end]
            if code_list:
                context = codegen.parameter_context() if name in ("PAR", "tPAR") else nullcontext()
                owns_defaults = name == "FUNC" and "DEFAULT_ARGUMENTS" in controls
                default_scope = self._cleanup_scope() if owns_defaults else nullcontext()
                with context, default_scope as default_resources:
                    for index, group in enumerate(code_list):
                        child_code = ""
                        body = (bool(iteration_cleanup) or name == "AREA" and index == 1 or name == "CASELIST" and
                                index == (len(code_list) - 1 if rule.startswith("default") else 2))
                        case_scope = self._block_scope() if body and name == "CASELIST" else nullcontext()
                        with case_scope as case_area, self._cleanup_scope() if body else nullcontext() as calls:
                            if iteration_cleanup:
                                calls.append(_CleanupAction(iteration_cleanup))
                            for child in group:
                                creates_scope = (child[0] == "FOR"
                                                 or child[0] == "AREA" and name not in {"FUNC", "STRUCTURE"})
                                lexical = name == "SENTENCE" and child[0] == "AREA"
                                condition = child[0] == "COND" and name in {"IF", "ELIF", "FOR", "WHILE", "DO", "TERNARY"}
                                block_scope = self._block_scope(lexical=lexical or condition) if (
                                    creates_scope or condition
                                ) else nullcontext()
                                cleanup_scope = self._cleanup_scope() if condition else nullcontext()
                                with block_scope as block, cleanup_scope as condition_actions:
                                    fragment = self.show_and_compile(
                                        child, "", prefix+" ",
                                        structure_name=name == "STRUCTURE" and child[0] == "FUNCNAME",
                                        method_target=member_call and child[0] == "CALL",
                                        controls=controls,
                                    )
                                    if condition_actions:
                                        fragment += self._cleanup_code(condition_actions)
                                if self._track_blocks and block is not None and block.vars:
                                    fragment = self._mark_block(fragment, block)
                                if (child[0] == "PAR" and default_resources is not None
                                        and default_resources.text_head is not None):
                                    # The parameter text stays live while the body uses it.
                                    frame = self.area_tree.find_top_father()
                                    frame.current_pos = max(frame.current_pos, frame.temporary_end)
                                child_code += fragment
                        if calls:
                            child_code += self._cleanup_code(calls)
                        if self._track_blocks and case_area is not None and case_area.vars:
                            child_code = self._mark_block(child_code, case_area)
                        codelists.append(child_code)
                    if default_resources:
                        codelists[-1] += self._cleanup_code(default_resources)
                code_list = codelists
            if array_loop is not None:
                initialize, condition, step, bind = array_loop
                code_list = [initialize, condition, step, bind + code_list[0]]
            if self._collect_returns and name in _RETURN_DISCOVERY_CONTROL:
                return code
            lowered_name = name
            if aggregate_return is not None:
                lowered_name, oplist = "AGGREGATE_RETURN", aggregate_return
            if name == "FUNC" and (result := controls.get("INFER_RETURN")) is not None:
                try:
                    result.finish(self._inference_checks)
                except inference.InferenceError as error:
                    raise SemanticError(str(error), error.offset) from error
                inferred = inference.InferredType(result.variable)
                known = inference.resolved_type(result.variable)
                if isinstance(known, inference.InferredType) and known.aggregate:
                    self._aggregate_functions[result.variable.label] = known
                oplist = [known.declared_name if isinstance(known, inference.InferredType) else inferred.storage_name,
                          *oplist[1:]]
            if name == "EXTERN":
                call = f"NCALL {oplist[1]} {external_arity}\n"
                if self._track_statements and offset is not None:
                    call = self._mark_statement(call, offset)
                code_list.append(call)
                lowered_name = "FUNC"
            elif name == "DEFER":
                action = "".join(code_list)
                if self._track_statements and offset is not None:
                    action = self._mark_statement(action, offset)
                self._deferred[-1].append(_CleanupAction(action))
                return code
            try:
                aggregate_result = None
                if aggregate_result_type is not None:
                    width = self._aggregate_width(aggregate_result_type, offset)
                    aggregate_result = codegen.reserve_temporary(self.area_tree, width)
                real_storage = (self._scalar_storage(node, code_list, inferred, controls)
                                if self._emit_typed_scalars and lowered_name == name == node.name else False)
                b_code = (self._lower_scalar_expression(node, code_list, inferred)
                          if self._emit_typed_scalars or node.name == "NOT" else None)
                if b_code is None:
                    b_code, self.area_tree = codegen.Complie(
                        lowered_name, rule, oplist, code_list, self.area_tree, structure_name=structure_name,
                        inferred=inferred, real_storage=real_storage, aggregate_result=aggregate_result,
                        default_arguments=default_arguments, array_argument=array_argument,
                        object_argument_width=object_argument_width, constructor=constructor,
                        method_label=method_label, indirect_call=indirect_call,
                        private_member=private_member, const_method=controls.get("CONST_METHOD", False),
                        managed_binding=managed_binding, named_call=named_call,
                    )
            except SemanticError:
                raise
            except ValueError as error:
                raise SemanticError(str(error), offset) from error
            if name == "FUNCNAME" and not structure_name and "AGGREGATE_RETURN" in controls:
                self.area_tree.aggregate_return_slot = self.area_tree.clac_current_pos()
                self.area_tree.add_current_pos(1)
            if name == "FUNCNAME" and not structure_name and "DEFAULT_ARGUMENTS" in controls:
                layout = controls["DEFAULT_ARGUMENTS"]
                first = self.area_tree.clac_current_pos()
                self.area_tree.add_current_pos(layout.mask_words)
                self.area_tree.parameter_end = self.area_tree.clac_current_pos() + layout.frame_size
                with codegen.parameter_context():
                    scratch = codegen.reserve_temporary(self.area_tree, 1)
                self.area_tree.default_argument_flags = first, layout, scratch
            if name in _CONTROL_ERRORS:
                if jump := controls.get(f"GENERATOR_{name}_JUMP"):
                    b_code = f"JMP {jump}\n"
                actions = self._exit_actions(controls[name])
                if actions:
                    if name == "RETURN":
                        body = b_code.removesuffix("JMP END\n")
                        b_code = body + "PUSH EAX\n" + actions + "POP EAX\nJMP END\n"
                    else:
                        b_code = actions + b_code
            if name in {"FUNC", "EXTERN"}:
                label = b_code.split("\n", 1)[0].removeprefix("ALLOC @")
                arity = external_arity if name == "EXTERN" else self._parameter_count(node)
                self._register_function(label, arity, offset)
            elif name == "CALL" and not method_target and constructor is None and not indirect_call:
                _, marker, target = b_code.rpartition("CALL @")
                if marker:
                    self._call_sites.append((target.strip(), self._argument_count(node), offset))
            if (self._track_statements and offset is not None and name == "SENTENCE"
                    and not any(part in rule for part in (
                        "$FUNC$", "$EXTERN$", "$FOREIGN$", "$FOREIGN_RECORD$", "$FOREIGN_CALLBACK$", "$STRUCTURE$",
                        "$FOREIGN_POINTER$", "$FOREIGN_SCALAR$", "$FOREIGN_OPTIONAL$", "$FOREIGN_TUPLE$",
                        "$FOREIGN_VARIANT$", "$FOREIGN_EXPECTED$",
                        "$MEMBER_VISIBILITY$",
                    ))):
                b_code = self._mark_statement(b_code, offset)
            if self._track_unsafe:
                register_statement = (register_uses != self._source_register_uses
                                      and (name in {"DIM", "RETURN"} or name == "SENTENCE"
                                           and not any(declaration in rule
                                                       for declaration in ("$FUNC$", "$STRUCTURE$", "$NAMESPACE$"))))
                unsafe = name in {"ASM", "DEREF", "GETP", "SETP"} or register_statement
                unchecked_array = name == "FUNC" and any(
                    parameter.dimensions and not parameter.reference
                    for parameter in self._declared_parameters.get(label, ())
                )
                if unsafe or unchecked_array:
                    lines = b_code.splitlines()
                    first = 2 if unchecked_array else 0
                    lines[first:] = [line + " // yc-unsafe" for line in lines[first:]]
                    b_code = "\n".join(lines) + "\n"
            code+=b_code
            return code
        else:   assert(1==0)
    def call_offset(self, name):
        return next((offset for target, _, offset in self._call_sites
                     if target == name and offset is not None), None)

    def _debug_object(self, structure, area, slot, shape=(), indirect=False, length_slot=None, readonly=False):
        fields = {}
        for member in structure.vars:
            entry = self._debug_variable_entry(member, area)
            if entry is not None and debug_variable_fits_memory(entry, structure.size):
                fields[member.name] = entry
        name = getattr(structure, "debug_name", structure.name)
        return DebugObject(slot, name, structure.size, shape, fields, indirect, length_slot, readonly)

    def _debug_variable_entry(self, token, area):
        slot = token.start_pos
        shape = tuple(token.muti_dimension)
        indirect = token.is_param_array or token.is_param_ref
        length_slot = slot + 1 if token.is_slice else None
        if token.type in inference.SCALAR_TYPES:
            kind = "int" if token.type == "double" else token.type
            if shape or length_slot is not None:
                return DebugArray(slot, shape, indirect, kind, length_slot, token.readonly)
            if token.function_target is not None:
                entry = DebugReference if indirect else DebugScalar
                return entry(slot, "callable", readonly=True)
            if indirect:
                return DebugReference(slot, kind, token.readonly)
            return DebugScalar(slot, kind, token.readonly) if kind != "int" or token.readonly else slot
        structure = area.find_type(token.type)
        if structure is not None and structure.kind == token_type.structure:
            return self._debug_object(structure, area, slot, shape, indirect, length_slot, token.readonly)
        return None

    def _variable_slots(self, tokens, area):
        variables = {}
        for token in tokens:
            if (token.kind == token_type.variable and token.name != "_this" and not token.name.startswith("_unpack")
                    and not getattr(token, "borrow_name", None) and not getattr(token, "dictionary_snapshot", False)):
                entry = self._debug_variable_entry(token, area)
                if entry is not None and debug_variable_fits_memory(entry):
                    variables.setdefault(token.name, entry)
        return variables

    def debug_variables(self):
        def slots(area):
            variables = self._variable_slots(chain(area.vars, area.block_aliases()), area)
            if area.father is not None and area.father.is_structure:
                receiver = area.find_token("_this")
                structure = area.father.father.find_type(area.father.name)
                if receiver is not None and structure is not None:
                    variables.setdefault("this", self._debug_object(
                        structure, area, receiver.start_pos, indirect=True, readonly=area.readonly_receiver,
                    ))
            return variables

        def scopes(area, prefix=""):
            for child in area.areas:
                if child.is_structure:
                    yield from scopes(child, prefix + child.name + ".")
                elif child.is_top_area:
                    yield prefix + child.name, slots(child)

        return {"": slots(self.area_tree), **dict(scopes(self.area_tree))}

    def debug_blocks(self, ranges):
        for key, area in self._blocks.items():
            start, end = ranges.get(key, (None, None))
            if start is not None and end is not None and start < end:
                variables = self._variable_slots(area.vars, area)
                if variables:
                    yield DebugBlock(start, end, area.level, variables)

    def _entry_call(self, declaration):
        if declaration is None:
            raise SemanticError(f"entry function {self.entry!r} was not declared", None)
        if self._function_arity[self.entry]:
            raise SemanticError("an entry function takes no parameters", declaration.offset)
        message = "an entry function returns int, void, Result<int>, or Status"
        if aggregate := self._aggregate_functions.get(self.entry):
            try:
                layout = inference.result_layout(self.area_tree, aggregate, declaration.offset)
            except inference.InferenceError as error:
                raise SemanticError(message, declaration.offset) from error
            if layout.payload.muti_dimension or (layout.payload.type != "int" and layout.payload.size != 0):
                raise SemanticError(message, declaration.offset)
            code = next((item for item in layout.error_type.vars if item.name == "code"), None)
            if code is None or code.type != "int" or code.muti_dimension:
                raise SemanticError("the entry Result error requires an integer code", declaration.offset)
            detail = next((item for item in layout.error_type.vars if item.name == "message"), None)
            if detail is not None and (detail.type != "text" or detail.muti_dimension):
                raise SemanticError("the entry Result error message requires text", declaration.offset)
            return codegen.result_entry(self.area_tree, self.entry, layout, code.start_pos,
                                        detail.start_pos if detail is not None else None)
        result = inference.resolved_type(self._function_types[self.entry])
        if isinstance(result, inference.InferredType) and not result.aggregate and result.function_target is None:
            result = result.storage_name
        if result not in ("void", "int"):
            raise SemanticError(message, declaration.offset)
        status = "EAX" if result == "int" else "0"
        return codegen._call_code(self.entry, "") + f"EXIT {status}\n"

    def real_compile(self, c_lists, *, typed_scalars=False, known_returns=None, collect_returns=False, overload_groups=None):
        area_tree=varea(None,True,"Main")
        code=""
        self.area_tree=area_tree
        self._function_arity.clear()
        self._function_types.clear()
        self._aggregate_functions = {}
        self._allowed_aggregate_calls = set()
        self._discarded_result_access = set()
        self._discarded_calls = set()
        self._explicit_discards = set()
        self._must_use_functions = set()
        self._variadic_parameters = {}
        self.discard_warnings = {}
        self._default_parameters = {}
        self._overload_defaults = {}
        self._class_method_defaults = {}
        self._overloads = dict(overload_groups or ())
        self._inference_checks = inference.InferenceChecks(
            lower_surface_expression=self._lower_surface_expression,
            text_result=self._text_result,
            data_classes=self._data_classes,
            typed_scalars=typed_scalars, collect_returns=collect_returns,
            packed_byte_type=self._packed_byte_type, integer_range_type=self._integer_range_type,
            list_type=self._list_type, dict_type=self._dict_type,
            record_list_type=self._record_list_type, text_record_list_type=self._text_record_list_type,
            list_dict_type=self._list_dict_type,
            concrete_collection_types=(self._text_list_type, self._text_dict_type, self._text_groups_type, *self._set_types),
            expect_arguments=self._expect_call_arguments,
            same_function_signature=self._same_function_signature,
            check_borrow_use=None if collect_returns else self._check_borrow_use,
        )
        self._known_returns = known_returns or {}
        self._collect_returns = collect_returns
        self._pending_layouts = []
        self._method_anchors = frozenset()
        self._emit_typed_scalars = typed_scalars and known_returns is not None
        self._function_parameters = {}
        self._declared_parameters = {}
        self._parameter_names = {}
        self._argument_types = {}
        self._typed_function_addresses = set()
        self._source_register_uses = 0
        self._result_handler_count = 0
        self._expected_calls = {}
        self._active_generic_defaults = set()
        self._record_layout_names = {}
        self._foreign_bindings = {}
        self._blocks.clear()
        if self.inferred_declarations is not None:
            self.inferred_declarations.clear()
        if self.selected_overloads is not None:
            self.selected_overloads.clear()
        self._method_declarations = {}
        self._call_sites.clear()
        self._deferred = [_CleanupScope()]
        self._text_origins = {}
        self._index_foreign_bindings(c_lists)
        self._overload_targets = {candidate.label: candidate for group in self._overloads.values() for candidate in group}
        if self._specializations is not None or self._overloads or self._standard_calls or self._generators:
            self._inference_checks.resolve_call = self._resolve_call
            self._inference_checks.resolve_method = self._resolve_method
        if self._specializations is not None:
            self._inference_checks.infer_contextual_items = self._infer_contextual_items
        self._index_function_types(c_lists)
        self._call_names = self._function_types.keys() | self._overloads.keys()
        entry_declaration = None
        for self._statement_index, node in enumerate(c_lists):
            check_cancelled(self.cancelled)
            if self.entry is not None:
                declaration = next(inference.expression_children(node)) if node.name == "SENTENCE" else node
                if declaration.name not in _DECLARATION_NODES:
                    raise SemanticError("put executable statements inside the entry function", declaration.offset)
                if declaration.name == "FUNC" and declaration.oplist[1] == self.entry:
                    entry_declaration = declaration
            namespace = node.oplist[1].partition("[")[0].rpartition("::")[0] if node.name == "DIM" else ""
            area_tree.namespace = namespace
            try:
                fragment = self.show_and_compile(node, "")
            finally:
                area_tree.namespace = ""
            if namespace and self._track_statements:
                fragment = self._mark_statement(fragment, node.offset)
            code += fragment
        self._settle_inferred_types()
        for name, actual, offset in self._call_sites:
            expected = self._function_arity.get(name)
            if expected is not None:
                layout = self._default_parameters.get(name)
                minimum = expected if layout is None else layout.required
                if defaults := self._deferred_defaults(name):
                    minimum = defaults.required
                if not minimum <= actual <= expected:
                    count = str(expected) if minimum == expected else f"{minimum} to {expected}"
                    raise SemanticError(f"function {name!r} expects {count} arguments, got {actual}", offset)
        if self.trace is not None:
            self._trace(area_tree)
        if self.entry is not None and not collect_returns:
            code += self._entry_call(entry_declaration)
        code = codegen.allocate_frame_temporaries(code, area_tree)
        return code + self._cleanup_code(self._deferred[0]) + codegen.declaration_helpers()
if __name__=="__main__":
    a=Compiler()
    d=Preprocesser()
    a.construct_componets(Path(__file__).with_name("grammar.txt"))
    with open("code.txt", 'r', encoding='utf-8') as file:
        content = file.read()
    preprocessed_code=d.process(content)
    state,code=a.Complie_file(preprocessed_code)
    if state:print(code)
