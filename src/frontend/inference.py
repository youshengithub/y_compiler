"""Infer a Y storage type from the syntax and visible declarations."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from math import prod

from . import codegen
from .tokens import ASTNode, SCALAR_LAYOUTS, SCALAR_TYPES, class_owner, readonly_variable, token_type, y_token


_RETURN_TYPES = SCALAR_TYPES | {"void"}
_VALUE_WRAPPERS = frozenset(("VALUE", "OP", "OPN", "UNARY", "FACTOR"))
NUMERIC_OPERATIONS = frozenset(("ADD", "SUB", "MUL", "DIV", "NEG"))
INTEGER_ONLY_OPERATIONS = frozenset(("MOD", "AND", "OR", "XOR", "NOT"))
_LITERAL_TYPES = {
    "CONST": "int", "FLOATBITS": "int", "REAL_LITERAL": "real", "BOOLEAN_LITERAL": "bool",
    "UTF8_LITERAL": "text", "TEXT_LITERAL": "text", "TEXT_CONSTANT": "text",
    "RECORD_STORAGE": "int",
}
_CELL_VALUES = frozenset(("REGS", "IN", "FORMAT_HANDLE"))
_CONDITION_NODES = frozenset(("COND", "LOGICAL_AND", "COND_ATOM", "JUDGE"))
_REGISTERS = frozenset(("EAX", "EBX", "EBP", "ESP", "EIP", "EFG", "ETP"))
REAL_CASTS = {"to_real": "real", "to_int": "int", "real_bits": "int", "real_from_bits": "real"}


@dataclass(frozen=True)
class InferredType:
    name: str | TypeVariable
    dimensions: tuple[int, ...] = ()
    source: ASTNode | None = None
    elements: tuple[tuple[ASTNode, InferredType], ...] | None = None
    borrowed: bool = False
    inferred_storage: bool = False
    branches: tuple[tuple[ASTNode, InferredType], ...] | None = None
    slice_token: y_token | None = None
    slice_view: bool = False
    readonly: bool = False
    function_target: str | None = None
    borrow_origins: frozenset[y_token] = field(default_factory=frozenset, compare=False, repr=False)

    @property
    def is_slice(self):
        return self.slice_view or self.slice_token is not None

    @property
    def aggregate(self):
        resolved = resolved_type(self.name)
        return (bool(self.dimensions) or self.is_slice or isinstance(resolved, InferredType) and resolved.aggregate
                or self.storage_name not in SCALAR_TYPES)

    @property
    def storage_name(self):
        # Unresolved function values have one cell in the existing calling convention.
        resolved = resolved_type(self.name)
        if isinstance(resolved, InferredType):
            return resolved.storage_name
        return "int" if isinstance(resolved, TypeVariable) else resolved

    @property
    def declared_name(self):
        return self.storage_name + "".join(f"[{length}]" for length in self.dimensions)

    def signature(self):
        if self.function_target is not None:
            return InferredType("int", function_target=self.function_target)
        if self.aggregate:
            return InferredType(self.storage_name, self.dimensions, slice_view=self.is_slice, readonly=self.readonly)
        return self.name


class TypeVariable:
    """Join return types across call and return expressions."""

    def __init__(self, label, offset):
        self.label = label
        self.offset = offset
        self.parent = self
        self.rank = 0
        self.bound = None

    def root(self):
        if self.parent is not self:
            self.parent = self.parent.root()
        return self.parent


def resolved_type(kind):
    if not isinstance(kind, TypeVariable):
        return kind
    root = kind.root()
    return root.bound if root.bound is not None else root


class TypeConflict(ValueError):
    def __init__(self, left, right):
        def display(kind):
            if isinstance(kind, InferredType):
                return f"function value &{kind.function_target}" if kind.function_target else kind.declared_name
            return kind

        self.left, self.right = map(display, (left, right))
        super().__init__(f"incompatible types {self.left} and {self.right}")


class InferenceError(ValueError):
    def __init__(self, message, offset):
        super().__init__(message)
        self.offset = offset


class LayoutPending(Exception):
    def __init__(self, dependency):
        self.dependency = dependency


class TypeScope:
    """Capture the bindings visible at an expression whose layout is still unknown."""

    is_structure = False

    def __init__(self, area):
        self.receiver = class_owner(area)
        self.readonly_receiver = area.readonly_receiver
        self.namespace = area.namespace
        self.scopes = []
        while area is not None:
            self.scopes.append((area, area.binding_revision, area.structure_layout))
            area = area.lookup_parent

    def find_token(self, name):
        for area, revision, layout in self.scopes:
            token = area.local_token(name, revision, namespace=self.namespace)
            if token is not None:
                return token
            if layout is not None and name in (area.name, area.name.rpartition("::")[2]):
                return layout
        return None

    def find_type(self, name):
        return SCALAR_LAYOUTS.get(name) or self.find_token(name)


@dataclass(frozen=True)
class TypeRequirement:
    expected: str | TypeVariable
    given: str | TypeVariable
    message: str
    offset: int | None

    def check(self):
        try:
            return unify_types(self.expected, self.given)
        except TypeConflict as error:
            raise InferenceError(f"{self.message}, got {error.left} and {error.right}", self.offset) from error


@dataclass(frozen=True)
class NumericType:
    result: TypeVariable
    operands: tuple[str | TypeVariable, ...]
    mismatch: str | None = None
    allow_aggregate: bool = False
    boolean_complement: bool = False

    def resolve(self, same_function_signature=None):
        operands = tuple(map(resolved_type, self.operands))
        if any(isinstance(kind, InferredType) for kind in operands):
            if self.allow_aggregate:
                if any(isinstance(kind, TypeVariable) for kind in operands):
                    return None
                try:
                    return unify_types(*operands, same_function_signature=same_function_signature)
                except TypeConflict as error:
                    raise InferenceError(f"{self.mismatch}, got {error.left} and {error.right}",
                                         self.result.offset) from error
            if any(isinstance(kind, InferredType) and kind.aggregate for kind in operands):
                raise InferenceError("numeric operators require scalar operands", self.result.offset)
            operands = tuple(kind.storage_name if isinstance(kind, InferredType) else kind for kind in operands)
        if "text" in operands:
            if self.mismatch is not None:
                try:
                    return unify_types(*operands)
                except TypeConflict as error:
                    raise InferenceError(f"{self.mismatch}, got {error.left} and {error.right}",
                                         self.result.offset) from error
            raise InferenceError("numeric operators require integer or real operands", self.result.offset)
        if "real" in operands:
            return "real"
        if all(isinstance(kind, str) for kind in operands):
            if self.boolean_complement and operands == ("bool",):
                return "bool"
            if self.mismatch is not None:
                if "bool" in operands and all(kind in SCALAR_TYPES for kind in operands):
                    return next((kind for kind in operands if kind != "bool"), "bool")
                try:
                    return unify_types(*operands)
                except TypeConflict as error:
                    raise InferenceError(f"{self.mismatch}, got {error.left} and {error.right}",
                                         self.result.offset) from error
            return "int"
        return None


@dataclass
class InferenceChecks:
    typed_scalars: bool = False
    collect_returns: bool = False
    packed_byte_type: str | None = None
    integer_range_type: str | None = None
    list_type: str | None = None
    dict_type: str | None = None
    record_list_type: str | None = None
    text_record_list_type: str | None = None
    list_dict_type: str | None = None
    concrete_collection_types: tuple[str | None, ...] = ()
    value_uses: list = field(default_factory=list)
    requirements: list[TypeRequirement] = field(default_factory=list)
    numeric_types: list[NumericType] = field(default_factory=list)
    integer_uses: list = field(default_factory=list)
    private_methods: dict[str, str] = field(default_factory=dict)
    const_methods: set[str] = field(default_factory=set)
    borrowing_methods: set[str] = field(default_factory=set)
    borrowing_arguments: dict[str, tuple[int, ...]] = field(default_factory=dict)
    check_borrow_use: Callable | None = None
    resolve_call: Callable | None = None
    resolve_method: Callable | None = None
    expect_arguments: Callable | None = None
    same_function_signature: Callable | None = None
    infer_contextual_items: Callable | None = None
    lower_surface_expression: Callable | None = None
    text_result: Callable | None = None
    data_classes: frozenset[str] = frozenset()

    def check_method_access(self, label, area, offset):
        owner = self.private_methods.get(label)
        if owner is not None and class_owner(area) != owner:
            raise InferenceError(f"method {label!r} is private", offset)

    def match(self, expected, given, message, offset):
        requirement = TypeRequirement(expected, given, message, offset)
        first, second = resolved_type(expected), resolved_type(given)
        if first == second:
            return first
        if isinstance(first, TypeVariable) or isinstance(second, TypeVariable):
            if any(isinstance(kind, str) and kind not in _RETURN_TYPES for kind in (first, second)):
                return requirement.check()
            self.requirements.append(requirement)
            return second if isinstance(first, TypeVariable) else first
        return requirement.check()

    def finish(self):
        for kind, label, offset in self.value_uses:
            if resolved_type(kind) == "void":
                raise InferenceError(f"void function {label!r} does not produce a value", offset)
        pending = self._settle_numeric_types(self.numeric_types)
        for requirement in self.requirements:
            requirement.check()
        pending = self._settle_numeric_types(pending)
        for numeric in pending:
            if isinstance(resolved_type(numeric.result), TypeVariable):
                unify_types(numeric.result, "int")
        self._settle_numeric_types(pending)
        for kind, offset in self.integer_uses:
            if resolved_type(kind) in {"real", "text"}:
                raise InferenceError("this operator requires integer operands", offset)

    def settle_known_numeric_types(self):
        self.numeric_types[:] = self._settle_numeric_types(self.numeric_types)

    def numeric_result(self, types, offset, *, mismatch=None, allow_aggregate=False, boolean_complement=False):
        if mismatch is not None:
            first, second = map(resolved_type, types)
            if first == second:
                return first
            if not self.typed_scalars:
                return self.match(first, second, mismatch, offset)
        elif not self.typed_scalars:
            return "int"
        result = TypeVariable("numeric expression", offset)
        numeric = NumericType(result, types, mismatch, allow_aggregate, boolean_complement)
        known = numeric.resolve(self.same_function_signature)
        if known is not None:
            return known
        self.numeric_types.append(numeric)
        return result

    def _settle_numeric_types(self, pending):
        unresolved = dict(enumerate(pending))
        waiting = defaultdict(list)
        for index, numeric in unresolved.items():
            for operand in set(map(resolved_type, numeric.operands)):
                if isinstance(operand, TypeVariable):
                    waiting[operand].append(index)
        ready = deque(unresolved)
        while ready:
            index = ready.popleft()
            numeric = unresolved.get(index)
            if numeric is None:
                continue
            kind = numeric.resolve(self.same_function_signature)
            if kind is None:
                continue
            destination = resolved_type(numeric.result)
            try:
                unify_types(destination, kind, same_function_signature=self.same_function_signature)
            except TypeConflict as error:
                raise InferenceError(str(error), numeric.result.offset) from error
            del unresolved[index]
            ready.extend(waiting.pop(destination, ()))
        return tuple(unresolved.values())


def unify_types(left, right, *, same_function_signature=None):
    left, right = resolved_type(left), resolved_type(right)
    if left == right:
        return left
    if (same_function_signature is not None and isinstance(left, InferredType) and isinstance(right, InferredType)
            and left.function_target and right.function_target
            and same_function_signature(left.function_target, right.function_target)):
        return left
    if isinstance(left, TypeVariable) and isinstance(right, TypeVariable):
        if left.rank < right.rank:
            left, right = right, left
        right.parent = left
        if left.rank == right.rank:
            left.rank += 1
        return left
    if isinstance(right, TypeVariable):
        left, right = right, left
    if isinstance(left, TypeVariable):
        if not isinstance(right, InferredType) and right not in _RETURN_TYPES:
            raise TypeConflict("a Y return type", right)
        left.bound = right
        return right
    raise TypeConflict(left, right)


def scalar_value_error(expected, actual):
    kind = actual.storage_name
    if expected == "text" or kind == "text":
        if expected != kind or actual.aggregate:
            return "a text value and a numeric value have different types"
    elif actual.aggregate:
        if actual.readonly:
            return "select an element instead of converting a read-only view to a scalar"
        if expected in {"bool", "real"}:
            return f"a {expected} value requires a scalar expression"
    elif kind == "real" and expected not in {"bool", "real"}:
        return "use to_int or real_bits to convert a real value to an integer"
    return None


def array_value_error(expected, actual):
    if actual.readonly:
        return "cannot pass a read-only view to a writable array parameter"
    if ({expected, actual.storage_name} & {"real", "bool", "text"}
            and (not actual.dimensions or expected != actual.storage_name)):
        return f"argument requires an array of {expected} values"
    return None


@dataclass
class ReturnInference:
    variable: TypeVariable
    branches: list[tuple[str | TypeVariable, int | None]] = field(default_factory=list)

    def _unify(self, expected, actual, offset, checks):
        try:
            return unify_types(expected, actual, same_function_signature=checks.same_function_signature)
        except TypeConflict as error:
            raise InferenceError(f"auto function {self.variable.label!r} returns both {error.left} and {error.right}",
                                 offset) from error

    def include(self, kind, offset, checks):
        if not checks.typed_scalars:
            self._unify(self.variable, kind, offset, checks)
        self.branches.append((kind, offset))

    def finish(self, checks):
        if not self.branches:
            self._unify(self.variable, "void", self.variable.offset, checks)
        elif checks.typed_scalars:
            kind, offset = self.branches[0]
            for branch, offset in self.branches[1:]:
                first, second = map(resolved_type, (kind, branch))
                if "void" in (first, second) or any(isinstance(item, InferredType) for item in (first, second)):
                    kind = self._unify(kind, branch, offset, checks)
                else:
                    kind = checks.numeric_result((kind, branch), offset,
                                                 mismatch=f"incompatible return types for {self.variable.label!r}",
                                                 allow_aggregate=checks.collect_returns)
            self._unify(self.variable, kind, offset, checks)


def expression_children(node):
    return (child for group in node.children for child in group)


def unwrap_value(node):
    while node.name in _VALUE_WRAPPERS:
        node = next(expression_children(node))
    return node


def contextual_text_literals(node):
    operand = unwrap_value(node)
    if operand.name == "STRING":
        return replace(operand, name="TEXT_LITERAL")
    if operand.name in {"ARRAY_LITERAL", "ARRAY_TAIL", "ARRAY_ITEM"}:
        return replace(operand, children=[[contextual_text_literals(child) for child in group]
                                          for group in operand.children])
    return node


def literal_type(node):
    kind = _LITERAL_TYPES.get(unwrap_value(node).name)
    return InferredType(kind) if kind is not None else None


@dataclass(frozen=True)
class ResultLayout:
    width: int
    succeeded: y_token
    payload: y_token
    error: y_token
    error_type: y_token

    @property
    def error_fields(self):
        return record_fields(self.error_type)


def record_fields(layout):
    return tuple((field.name, field.type, field.start_pos, field.size, tuple(field.muti_dimension))
                 for field in layout.vars if field.kind == token_type.variable)


def result_layout(area, value, offset):
    kind = resolved_type(value.name)
    if isinstance(kind, TypeVariable):
        raise LayoutPending(kind)
    base, arguments, _ = value.storage_name.partition("<")
    if value.dimensions or value.is_slice or not arguments or base.rsplit("::", 1)[-1] != "Result":
        raise InferenceError("? requires a Result value", offset)
    layout = area.find_type(value.storage_name)
    if layout is None or layout.kind != token_type.structure:
        raise InferenceError("could not find the Result layout", offset)
    fields = {item.name: item for item in layout.vars}
    succeeded = fields.get("succeeded")
    payload = fields.get("payload")
    error = fields.get("failure")
    if (succeeded is None or succeeded.type != "bool" or succeeded.muti_dimension
            or payload is None or error is None or error.muti_dimension):
        raise InferenceError("? requires the Result type from result.y", offset)
    error_type = area.find_type(error.type)
    if error_type is None or error_type.kind != token_type.structure:
        raise InferenceError("Result requires an Error record", offset)
    return ResultLayout(layout.size, succeeded, payload, error, error_type)


def with_borrow_origins(value, origins):
    if origins and (value.aggregate or value.storage_name == "text"):
        return replace(value, borrow_origins=value.borrow_origins | origins)
    return value


def receiver_borrow_origins(operand, area):
    root = operand.partition(".")[0].partition("[")[0]
    token = area.find_token(root)
    if token is None or token.kind != token_type.variable:
        return frozenset()
    return (token.borrow_origins | {token}) if token.managed_resource else token.borrow_origins


def _variable_type(node, area, indices=0, *, collect_returns=False):
    operand = node.oplist[0]
    if operand in _REGISTERS:
        return InferredType("int")
    root, *fields = y_token.trans_var(operand)
    token = area.find_token(root[0])
    origins = getattr(token, "borrow_origins", frozenset())
    if root[0] == "this" and token is None:
        name = class_owner(area)
    else:
        name = token.type if token is not None and token.kind == token_type.variable else None
    if name is None:
        raise ValueError(f"undefined variable {root[0]!r}")
    inferred_storage = hasattr(token, "inferred_type")
    readonly = readonly_variable(root[0], token, area)
    for position, (field, *subscripts) in enumerate((root, *fields)):
        if position:
            token = codegen._object_field(area, name, field)
            name = token.type
            inferred_storage |= hasattr(token, "inferred_type")
        kind = resolved_type(getattr(token, "inferred_type", name))
        function_target = getattr(token, "function_target", None)
        inferred_slice = isinstance(kind, InferredType) and kind.is_slice
        if isinstance(kind, InferredType):
            function_target = function_target or kind.function_target
            name, dimensions = kind.storage_name, kind.dimensions
            readonly |= kind.readonly and getattr(token, "is_slice", False)
            kind = kind.name
        else:
            dimensions = tuple(token.muti_dimension) if token is not None else ()
        slice_token = token if inferred_slice or getattr(token, "is_slice", False) else None
        if slice_token is not None:
            dimensions = (None,)
        last = position == len(fields)
        index_count = len(subscripts) + (indices if last else 0)
        if collect_returns and isinstance(kind, TypeVariable) and (not last or index_count):
            raise LayoutPending(kind)
        if index_count > len(dimensions) or (not last and index_count != len(dimensions)):
            raise ValueError(f"wrong number of array indices for {field!r}")
    dimensions = dimensions[index_count:]
    if slice_token is not None and index_count == 0:
        return with_borrow_origins(InferredType(kind, source=node, inferred_storage=inferred_storage,
                                                slice_token=slice_token, readonly=readonly), origins)
    borrowed = bool(dimensions and not token.has_known_array_length)
    if kind == "void":
        raise ValueError(f"{operand!r} was inferred from a void result")
    result = InferredType(kind, dimensions, node, borrowed=borrowed, inferred_storage=inferred_storage,
                          readonly=readonly, function_target=function_target if not dimensions else None)
    return with_borrow_origins(result, origins)


def destructured_operand(node, area, *, collect_returns=False):
    name, index, count = node.oplist
    variable = ASTNode("VAR", "", [name], [], name, node.offset)
    value = _variable_type(variable, area, collect_returns=collect_returns)
    if collect_returns and isinstance(kind := resolved_type(value.name), TypeVariable):
        raise LayoutPending(kind)
    if value.is_slice or value.borrowed:
        raise InferenceError("destructuring requires an array with a fixed length", node.offset)
    if value.dimensions:
        length = value.dimensions[0]
        operand = f"{name}[{index}]"
    elif value.aggregate and (definition := area.find_type(value.storage_name)) is not None:
        length = len(definition.vars)
        operand = f"{name}.{definition.vars[index].name}" if index < length else name
    else:
        raise InferenceError("destructuring requires an array or a value with fields", node.offset)
    if length != count:
        raise InferenceError(f"destructuring needs {length} variables, got {count}", node.offset)
    return replace(variable, oplist=[operand], source=operand)


def assignment_target(node, area, linked_items, *, require_inferred=True):
    node = unwrap_value(node)
    if node.name not in {"VAR", "ARRIDX"}:
        return None
    operand = node.oplist[0]
    if require_inferred and "." not in operand:
        root = operand.partition("[")[0]
        if not hasattr(area.find_token(root), "inferred_type"):
            return None
    index_count = sum(1 for _ in linked_items(node.children[1])) if node.name == "ARRIDX" else 0
    try:
        target = _variable_type(node, area, index_count)
    except ValueError:
        # Ordinary assignments use their existing address diagnostics.
        return None
    return target if target.aggregate and (target.inferred_storage or not require_inferred) else None


def qualified_name(name, namespace, names):
    while namespace:
        candidate = f"{namespace}::{name}"
        if candidate in names:
            return candidate
        namespace = namespace.rpartition("::")[0]
    return name


def qualified_function(name, area, function_types):
    return qualified_name(name, area.namespace if area is not None else "", function_types)


def addressed_function(node, area, function_types):
    if node.name != "GETP" or node.rule not in {"&$VAR$", "&$SCOPED_NAME$", "&$GENERIC_TYPE$"}:
        return None
    name = node.oplist[0]
    label = qualified_function(name, area, function_types)
    symbol = area.find_token(name) if area is not None else None
    return label if label in function_types and (symbol is None or symbol.kind == token_type.function) else None


def indirect_function(node, area, *, collect_returns=False):
    if area is not None and node.rule != "$TOKEN$.$CALL$":
        token = area.find_token(node.oplist[0])
        if token is not None and token.kind == token_type.variable:
            if token.function_target:
                return token.function_target
            inferred = resolved_type(getattr(token, "inferred_type", None))
            if isinstance(inferred, InferredType):
                return inferred.function_target
            if collect_returns and isinstance(inferred, TypeVariable):
                raise LayoutPending(inferred)
    return None


def is_length_builtin(node, function_types, area=None):
    name = node.oplist[0]
    return (node.rule != "$TOKEN$.$CALL$" and name in {"len", "byte_len"}
            and (area is None or indirect_function(node, area) is None)
            and qualified_function(name, area, function_types) not in function_types)


def is_slice_constructor(node, function_types, area=None):
    return (node.rule != "$TOKEN$.$CALL$" and node.oplist[0] == "slice"
            and (area is None or indirect_function(node, area) is None)
            and qualified_function("slice", area, function_types) not in function_types)


def real_cast_name(node, function_types, area=None):
    name = node.oplist[0]
    if (node.rule != "$TOKEN$.$CALL$" and name in REAL_CASTS
            and (area is None or indirect_function(node, area) is None)
            and qualified_function(name, area, function_types) not in function_types):
        return name
    return None


def call_arguments(node, linked_items):
    plain = node.children[1][0] if node.rule == "$TOKEN$.$CALL$" else node
    arguments = next((child for child in expression_children(plain) if child.name == "ARG"), None)
    return tuple(linked_items(arguments.children[0])) if arguments is not None else ()


def _positional_arguments(node, linked_items):
    arguments = call_arguments(node, linked_items)
    for argument in arguments:
        if argument.name == "NAMED_ARGUMENT":
            raise InferenceError(f"{node.oplist[0]} requires positional arguments", argument.offset)
    return arguments


def is_value_of_type(value, expected):
    return value.storage_name == expected and not value.dimensions and not value.is_slice


def collection_type(value, *templates):
    name, separator, _ = value.storage_name.partition("<")
    return bool(separator and name in templates and not value.dimensions and not value.is_slice)


def list_element_type(value, template, text_list_type=None, *record_list_types):
    if is_value_of_type(value, text_list_type):
        return "text"
    if collection_type(value, template, *record_list_types):
        return value.storage_name.partition("<")[2].removesuffix(">")
    return None


def collection_variable(value, argument):
    source = value.source
    if source is None or source.name != "VAR" or any(mark in source.oplist[0] for mark in ".["):
        raise InferenceError("bind the collection to a variable before using len or for-in", argument.offset)
    return source.oplist[0]


def length_argument(node, infer, linked_items, checks):
    name = node.oplist[0]
    arguments = _positional_arguments(node, linked_items)
    if len(arguments) != 1:
        message = ("len expects one array argument, text value, byte span, integer range, list, or dictionary"
                   if name == "len" else "byte_len expects one text value")
        raise InferenceError(message, node.offset)
    argument, = arguments
    value = infer(argument)
    if value.storage_name == "text" and not value.aggregate:
        return argument, value
    if name == "byte_len":
        raise InferenceError("byte_len requires a text value", argument.offset)
    if is_value_of_type(value, checks.integer_range_type) or is_value_of_type(value, checks.packed_byte_type):
        return argument, value
    if (collection_type(value, checks.list_type, checks.dict_type, checks.record_list_type,
                        checks.text_record_list_type, checks.list_dict_type)
            or any(is_value_of_type(value, kind) for kind in checks.concrete_collection_types)):
        collection_variable(value, argument)
        return argument, value
    if (not value.dimensions and not value.is_slice) or value.borrowed:
        raise InferenceError("len requires an array with a known length, slice, text, byte span, "
                             "integer range, list, dictionary, or set",
                             argument.offset)
    return argument, value


def slice_arguments(node, infer, linked_items, checks):
    range_syntax = node.name == "ARRAY_RANGE_SLICE"
    arguments = tuple(expression_children(node)) if range_syntax else _positional_arguments(node, linked_items)
    if len(arguments) != 3:
        raise InferenceError("slice expects an array, a start index, and a length", node.offset)
    operand, start, length = arguments
    array = infer(operand)
    kind = resolved_type(array.name)
    if checks.collect_returns and isinstance(kind, TypeVariable):
        raise LayoutPending(kind)
    if array.borrowed or (not array.is_slice and len(array.dimensions) != 1):
        raise InferenceError("slice requires a one-dimensional array with a known length", operand.offset)
    for part in (start, length):
        index = infer(part)
        if index.aggregate or index.storage_name in {"real", "text"}:
            message = "slice bounds require integers" if range_syntax else "slice start and length require integers"
            raise InferenceError(message, part.offset)
    first, count = map(unwrap_value, (start, length))
    if not range_syntax and not array.is_slice and first.name == count.name == "CONST":
        position, size = int(first.oplist[0]), int(count.oplist[0])
        total = array.dimensions[0]
        if not 0 <= position <= total or not 0 <= size <= total - position:
            raise InferenceError(
                f"array slice (start {position}, length {size}) exceeds source length {total}", start.offset,
            )
    return operand, start, length, array


def real_cast_argument(node, name, infer, linked_items):
    arguments = _positional_arguments(node, linked_items)
    if len(arguments) != 1:
        raise InferenceError(f"{name} expects one argument", node.offset)
    argument, = arguments
    value = infer(argument)
    if value.aggregate:
        raise InferenceError(f"{name} requires a scalar argument", argument.offset)
    kind = resolved_type(value.name)
    if isinstance(kind, str):
        if kind == "text":
            raise InferenceError(f"{name} requires a numeric value", argument.offset)
        if name == "real_bits" and kind != "real":
            raise InferenceError("real_bits requires a real value", argument.offset)
        if name == "real_from_bits" and kind == "real":
            raise InferenceError("real_from_bits requires an integer bit pattern", argument.offset)
    return argument, value


def call_label(node, area, function_types, checks, *, collect_returns=False):
    if node.rule == "$TOKEN$.$CALL$":
        receiver, method = node.oplist[:2]
        receiver_node = ASTNode("VAR", "", [receiver], [], receiver, node.offset)
        value = _variable_type(receiver_node, area, collect_returns=collect_returns)
        if checks.check_borrow_use is not None:
            checks.check_borrow_use(value, area, node.offset)
        if value.is_slice:
            raise InferenceError("select a slice element before calling a method", node.offset)
        kind = resolved_type(value.name)
        if collect_returns and isinstance(kind, TypeVariable):
            raise LayoutPending(kind)
        owner = value.storage_name
        label = f"{owner}.{method}"
        if checks.resolve_method is not None:
            label = checks.resolve_method(owner, method, node, area, readonly=value.readonly)
        if value.readonly and label not in checks.const_methods:
            raise InferenceError(f"method {label!r} requires a writable receiver", node.offset)
        return label
    return indirect_function(node, area, collect_returns=collect_returns) or qualified_function(
        node.oplist[0], area, function_types,
    )


def constructor_class(node, area, function_types):
    if node.rule == "$TOKEN$.$CALL$":
        return None
    name = node.oplist[0]
    if name in SCALAR_TYPES or indirect_function(node, area) or qualified_function(name, area, function_types) in function_types:
        return None
    token = area.find_token(name)
    if token is not None and token.kind == token_type.structure:
        return token
    return None


def _infer_arguments(node, label, infer, checks, linked_items):
    arguments = call_arguments(node, linked_items)
    if checks.expect_arguments is not None:
        arguments = checks.expect_arguments(label, arguments, node.offset)
    return tuple(infer(argument) if argument is not None else InferredType("int") for argument in arguments)


def argument_borrow_origins(label, arguments, checks):
    indices = checks.borrowing_arguments.get(label, ())
    return frozenset(origin for index in indices if index < len(arguments) for origin in arguments[index].borrow_origins)


def _called_type(node, area, function_types, infer, checks, linked_items):
    structure = constructor_class(node, area, function_types)
    if structure is not None:
        label = f"{structure.name}.init"
        if checks.resolve_method is not None:
            label = checks.resolve_method(structure.name, "init", node, area)
        checks.check_method_access(label, area, node.offset)
        arguments = _infer_arguments(node, label, infer, checks, linked_items)
        value = InferredType(structure.name)
        if structure.name in checks.data_classes:
            return with_borrow_origins(value, frozenset(origin for arg in arguments for origin in arg.borrow_origins))
        return value
    label = call_label(node, area, function_types, checks, collect_returns=checks.collect_returns)
    arguments = _infer_arguments(node, label, infer, checks, linked_items)
    checks.check_method_access(label, area, node.offset)
    result = _function_result(label, area, function_types, checks, node.offset)
    origins = argument_borrow_origins(label, arguments, checks)
    if label in checks.borrowing_methods:
        origins |= receiver_borrow_origins(node.oplist[0], area)
    return with_borrow_origins(result, origins)


def _function_result(label, area, function_types, checks, offset, *, allow_void=False):
    if "." in label:
        owner, _, method = label.rpartition(".")
        definition = area.find_type(owner)
        functions = definition.functions if definition is not None else ()
        token = next((item for item in functions if item.name == method), None)
    else:
        token = area.find_token(label)
    returned = function_types.get(label)
    if returned is None and token is not None and token.kind == token_type.function:
        returned = token.return_types
    if returned is None:
        raise ValueError(f"cannot infer the return type of {label!r} from its declaration")
    returned = resolved_type(returned)
    if isinstance(returned, TypeVariable):
        if not allow_void:
            checks.value_uses.append((returned, label, offset))
        return InferredType(returned)
    if returned == "void" and not allow_void:
        raise ValueError(f"void function {label!r} does not produce a value")
    result = returned if isinstance(returned, InferredType) else InferredType(returned)
    if result.storage_name not in _RETURN_TYPES:
        kind = area.find_type(result.storage_name)
        if kind is None or kind.kind != token_type.structure:
            raise ValueError(f"object type {result.storage_name!r} must be declared before using the result of {label!r}")
    return result


@dataclass(frozen=True)
class ResultIndex:
    expression: ASTNode
    bound: int | str | None
    stride: int
    save_bound: bool = False


@dataclass(frozen=True)
class ResultCall:
    expression: ASTNode
    label: str
    result: InferredType
    indirect: bool = False


def result_access(node, area, infer, checks, function_types, linked_items, *, discard=False):
    call, *path = expression_children(node)
    current = infer(call)
    if call.name == "TRY_RESULT" and f"{current.storage_name}.close" in function_types:
        raise InferenceError("bind the resource with using before continuing a ? chain", call.offset)
    operations = []
    for segment in path:
        step = next(expression_children(segment))
        kind = resolved_type(current.name)
        if checks.collect_returns and isinstance(kind, TypeVariable):
            raise LayoutPending(kind)
        indirect = step.name == "RESULT_INVOKE"
        if not indirect and (not current.aggregate or current.storage_name == "void"):
            raise InferenceError("field or index access requires an object or array result", step.offset)
        if indirect or step.name == "RESULT_METHOD":
            if indirect:
                if (label := current.function_target) is None:
                    raise InferenceError("calling a result requires a value with an inferred function signature",
                                         step.offset)
            else:
                if current.dimensions or current.is_slice:
                    raise InferenceError("select an array element before calling a method", step.offset)
                label = f"{current.storage_name}.{step.oplist[0]}"
                if checks.resolve_method is not None:
                    label = checks.resolve_method(current.storage_name, step.oplist[0], step, area,
                                                  readonly=current.readonly)
            arguments = _infer_arguments(step, label, infer, checks, linked_items)
            if not indirect:
                if current.readonly and label not in checks.const_methods:
                    raise InferenceError(f"method {label!r} requires a writable receiver", step.offset)
                checks.check_method_access(label, area, step.offset)
            origins = current.borrow_origins
            try:
                current = _function_result(label, area, function_types, checks, step.offset,
                                           allow_void=discard and segment is path[-1])
            except ValueError as error:
                raise InferenceError(str(error), step.offset) from error
            borrowed = argument_borrow_origins(label, arguments, checks)
            if label in checks.borrowing_methods:
                borrowed |= origins
            current = with_borrow_origins(current, borrowed)
            operations.append(ResultCall(step, label, current, indirect))
            continue
        if step.name == "RESULT_MEMBER":
            if current.dimensions or current.is_slice:
                raise InferenceError("select an array element before accessing a field", step.offset)
            try:
                member = codegen._object_field(area, current.storage_name, step.oplist[0])
            except ValueError as error:
                raise InferenceError(str(error), step.offset) from error
            declared = resolved_type(getattr(member, "inferred_type", member.type))
            readonly = current.readonly
            selected = (replace(declared, readonly=readonly or declared.readonly) if isinstance(declared, InferredType)
                        else InferredType(declared, tuple(member.muti_dimension), readonly=readonly,
                                          function_target=member.function_target))
            current = with_borrow_origins(selected, current.borrow_origins)
            operations.append(member.start_pos)
            continue
        if not current.dimensions and not current.is_slice:
            raise InferenceError("index access requires an array result", step.offset)
        expression = next(expression_children(step))
        index = infer(expression)
        if index.aggregate or index.storage_name in {"real", "text"}:
            raise InferenceError("array indices require integers", expression.offset)
        bound, *remaining = (None,) if current.is_slice else current.dimensions
        operand = unwrap_value(expression)
        if operand.name == "CONST" and bound is not None:
            try:
                codegen._check_index(call.source, int(operand.oplist[0]), bound)
            except ValueError as error:
                raise InferenceError(str(error), expression.offset) from error
        stride = area.find_type(current.storage_name).size * prod(remaining)
        operations.append(ResultIndex(expression, bound, stride))
        current = with_borrow_origins(InferredType(current.name, tuple(remaining), readonly=current.readonly),
                                      current.borrow_origins)
    return current, operations


def infer_expression(node, area, function_types, flatten_method, linked_items, checks):
    try:
        return _infer_expression(node, area, function_types, flatten_method, linked_items, checks)
    except InferenceError:
        raise
    except ValueError as error:
        raise InferenceError(str(error), node.offset) from error


def array_literal_elements(node):
    items = (child if child.name == "ARRAY_ITEM" else next(expression_children(child))
             for child in expression_children(node))
    return (next(expression_children(item)) for item in items)


def is_empty_array_literal(node):
    return node.name == "ARRAY_LITERAL" and not any(expression_children(node))


def _array_element_type(elements, checks, element_type):
    if checks.collect_returns:
        for _, _, element in elements:
            kind = resolved_type(element.name)
            if isinstance(kind, TypeVariable):
                raise LayoutPending(kind)
    _, _, first = elements[0]
    kind = element_type or first.name
    for position, item, element in elements:
        if element.is_slice:
            raise InferenceError("an array literal requires elements with a fixed shape", item.offset)
        if element.borrowed:
            raise InferenceError("cannot infer the length of a borrowed array; select an element", item.offset)
        if element.dimensions != first.dimensions:
            raise InferenceError(
                f"array literal elements must have the same dimensions, "
                f"element {position} has {element.dimensions}, expected {first.dimensions}",
                item.offset,
            )
        reason = f"array literal elements must have the same type at element {position}"
        left, right = map(resolved_type, (kind, element.name))
        if element_type == "bool" and right in SCALAR_TYPES - {"text"}:
            kind = "bool"
        elif all(isinstance(value, TypeVariable) or value in SCALAR_TYPES for value in (left, right)):
            kind = checks.numeric_result((kind, element.name), item.offset, mismatch=reason)
        else:
            kind = checks.match(kind, element.name, reason, item.offset)
    return InferredType(kind, first.dimensions)


def infer_array_literal(node, infer, checks, *, element_type=None):
    def infer_item(item):
        if item.name == "ARRAY_LITERAL":
            return infer_array_literal(item, infer, checks, element_type=element_type)
        return infer(item)

    items = array_literal_elements(node)
    if checks.infer_contextual_items is None:
        elements = [(position, item, infer_item(item)) for position, item in enumerate(items, 1)]
    else:
        items = tuple(items)
        types = checks.infer_contextual_items(
            items, infer_item, lambda known: _array_element_type(known, checks, element_type),
        )
        elements = [(position, item, kind) for position, (item, kind) in enumerate(zip(items, types, strict=True), 1)]
    if not elements:
        raise InferenceError("cannot infer the type of an empty array", node.offset)
    common = _array_element_type(elements, checks, element_type)
    kind = common.name
    linear = []
    for _, item, item_type in elements:
        linear.extend(item_type.elements if item_type.elements is not None else ((item, item_type),))
    for item, element in linear:
        if element.aggregate:
            checks.match(kind, element.name, "array literal copies require the same element type", item.offset)
    origins = frozenset(origin for _, _, item_type in elements for origin in item_type.borrow_origins)
    return with_borrow_origins(InferredType(kind, (len(elements), *common.dimensions), elements=tuple(linear)), origins)


def _infer_expression(node, area, function_types, flatten_method, linked_items, checks):
    if checks.lower_surface_expression is not None:
        node = checks.lower_surface_expression(node, area)
    def infer(child):
        return infer_expression(child, area, function_types, flatten_method, linked_items, checks)

    def require_scalar(child, reason):
        if infer(child).aggregate:
            raise InferenceError(reason, child.offset)

    if node.name in _VALUE_WRAPPERS:
        return infer(next(expression_children(node)))
    if node.name == "STRING":
        return InferredType("int", (len(node.oplist[0]) + 1,))
    if node.name == "COMPREHENSION_VALUE":
        return InferredType(node.oplist[0])
    if node.name == "BYTE_LITERAL":
        if checks.packed_byte_type is None:
            raise InferenceError("byte literals require import std.bytes", node.offset)
        return InferredType(checks.packed_byte_type)
    if kind := _LITERAL_TYPES.get(node.name):
        return InferredType(kind)
    if node.name == "EMPTY_SLICE":
        return InferredType(node.oplist[0], slice_view=True, readonly=node.oplist[1])
    if node.name == "ARRAY_LITERAL":
        return infer_array_literal(node, infer, checks)
    if node.name in _CELL_VALUES:
        return InferredType("int")
    if node.name == "GETP":
        return InferredType("int", function_target=addressed_function(node, area, function_types))
    if node.name == "JUDGE" and "$STRING$" in node.rule:
        return InferredType("int")
    if node.name == "PREDICATE_VALUE" or node.name in _CONDITION_NODES:
        for child in expression_children(node):
            require_scalar(child, "conditions require scalar operands")
        return InferredType("int")
    if node.name == "DEREF":
        require_scalar(next(expression_children(node)), "dereference requires a scalar address")
        return InferredType("int")
    if node.name == "VAR":
        return _variable_type(node, area, collect_returns=checks.collect_returns)
    if node.name == "DESTRUCTURE_ITEM":
        operand = destructured_operand(node, area, collect_returns=checks.collect_returns)
        return _variable_type(operand, area, collect_returns=checks.collect_returns)
    if node.name == "ARRIDX":
        indices = tuple(linked_items(node.children[1]))
        for index in indices:
            require_scalar(index, "array indices require scalar values")
        return _variable_type(node, area, len(indices), collect_returns=checks.collect_returns)
    if node.name == "RESULT_ACCESS":
        return result_access(node, area, infer, checks, function_types, linked_items)[0]
    if node.name == "TRY_RESULT":
        operand = next(expression_children(node))
        result = infer(operand)
        payload = result_layout(area, result, node.offset).payload
        return with_borrow_origins(InferredType(payload.type, tuple(payload.muti_dimension),
                                                function_target=payload.function_target), result.borrow_origins)
    if node.name in {"TEXT_INDEX", "TEXT_SECTION", "TEXT_STRIDE"}:
        source, *indices = expression_children(node)
        if not is_value_of_type(infer(contextual_text_literals(source)), "text"):
            raise InferenceError("text subscripts require a text value", source.offset)
        for index in indices:
            kind = infer(index)
            if kind.aggregate or kind.storage_name not in {"int", "double"} or kind.function_target is not None:
                raise InferenceError("text indices require integers", index.offset)
        return checks.text_result(area) if checks.text_result is not None else InferredType("text")
    if node.name in {"CALL", "ARRAY_RANGE_SLICE"}:
        if node.name == "CALL":
            node = flatten_method(node) if node.rule == "$TOKEN$.$CALL$" else node
            if checks.resolve_call is not None and node.rule != "$TOKEN$.$CALL$":
                node = checks.resolve_call(node, area, infer)
        if node.name == "ARRAY_RANGE_SLICE" or is_slice_constructor(node, function_types, area):
            _, _, _, array = slice_arguments(node, infer, linked_items, checks)
            return with_borrow_origins(InferredType(array.name, slice_view=True, readonly=array.readonly),
                                      array.borrow_origins)
        if is_length_builtin(node, function_types, area):
            if not checks.collect_returns:
                length_argument(node, infer, linked_items, checks)
            return InferredType("int")
        if cast := real_cast_name(node, function_types, area):
            real_cast_argument(node, cast, infer, linked_items)
            return InferredType(REAL_CASTS[cast])
        return _called_type(node, area, function_types, infer, checks, linked_items)
    if node.name in NUMERIC_OPERATIONS or node.name in INTEGER_ONLY_OPERATIONS:
        types = []
        children = tuple(expression_children(node))
        operands = tuple(infer(contextual_text_literals(child) if node.name in {"ADD", "MUL"} else child)
                         for child in children)
        if node.name in {"ADD", "MUL"}:
            text = tuple(is_value_of_type(operand, "text") for operand in operands)
            if any(text):
                if node.name == "ADD" and not all(text):
                    raise InferenceError("text concatenation requires two text values", node.offset)
                if node.name == "MUL":
                    count_index = int(text[0])
                    count = operands[count_index]
                    kind = resolved_type(count.name)
                    if isinstance(kind, TypeVariable):
                        checks.integer_uses.append((kind, children[count_index].offset))
                    elif count.aggregate or count.function_target or kind not in {"int", "double", "bool"}:
                        raise InferenceError("text repetition requires one text value and one integer count",
                                             children[count_index].offset)
                return checks.text_result(area) if checks.text_result is not None else InferredType("text")
        for child, operand in zip(children, operands, strict=True):
            if operand.aggregate or operand.storage_name == "text":
                raise InferenceError("numeric operators require scalar operands", child.offset)
            types.append(operand.name)
        if node.name in INTEGER_ONLY_OPERATIONS:
            if checks.typed_scalars:
                checks.integer_uses.extend((kind, node.offset) for kind in types)
                if node.name == "NOT":
                    return InferredType(checks.numeric_result(tuple(types), node.offset, boolean_complement=True))
            return InferredType("int")
        return InferredType(checks.numeric_result(tuple(types), node.offset))
    if node.name == "TERNARY":
        condition, left, right = expression_children(node)
        require_scalar(condition, "conditions require scalar operands")
        if checks.infer_contextual_items is None:
            first, second = infer(left), infer(right)
        else:
            first, second = checks.infer_contextual_items((left, right), infer, lambda known: known[0][2])
        if first.is_slice or second.is_slice:
            raise InferenceError("conditional array branches require fixed lengths", right.offset)
        if first.aggregate or second.aggregate:
            if checks.collect_returns:
                for known, pending in ((first, second), (second, first)):
                    if known.aggregate and isinstance(resolved_type(pending.name), TypeVariable):
                        signature = known.signature()
                        checks.match(signature, pending.name, "aggregate conditional branches require the same type",
                                     right.offset)
                        return signature
            if not (first.aggregate and second.aggregate) or first.dimensions != second.dimensions:
                raise InferenceError("aggregate conditional branches require the same dimensions and type", right.offset)
            if first.borrowed or second.borrowed:
                raise InferenceError("aggregate conditional branches require a known array length", right.offset)
            kind = checks.match(first.name, second.name, "aggregate conditional branches require the same type", right.offset)
            return with_borrow_origins(InferredType(kind, first.dimensions, branches=((left, first), (right, second))),
                                          first.borrow_origins | second.borrow_origins)
        if first.function_target and second.function_target:
            if (first.function_target == second.function_target or checks.same_function_signature is not None
                    and checks.same_function_signature(first.function_target, second.function_target)):
                return InferredType("int", function_target=first.function_target)
        kind = checks.numeric_result((first.name, second.name), right.offset,
                                     mismatch="conditional branches must produce the same scalar type",
                                     allow_aggregate=checks.collect_returns)
        return with_borrow_origins(InferredType(kind), first.borrow_origins | second.borrow_origins)
    raise ValueError(f"cannot infer a Y type from {node.source!r}")
