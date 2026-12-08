"""Resolve qualified names and specialize generic Y types and functions."""

from dataclasses import dataclass, field, replace
from itertools import chain
import re

from ..foreign_types import split_native_parts
from ..ir import fits_i64
from .call_layout import NamedArgumentError, bind_named_arguments, has_named_arguments, ordered_arguments, parameter_names
from .conditions import evaluate_constant
from .inference import (
    InferenceChecks, InferredType, LayoutPending, REAL_CASTS, TypeVariable, call_arguments, expression_children,
    infer_expression, is_empty_array_literal, literal_type, qualified_name, resolved_type, unwrap_value,
)
from .integer_literals import integer_literal
from .tokens import ASTNode, NUMERIC_TYPES, REFERENCE_RULES, SCALAR_TYPES, varea, y_token


_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_EXPRESSION_NAMES = re.compile(r"\b[A-Za-z][A-Za-z0-9_]*\b")
_VALUE_SUBSCRIPT = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")
_TYPE_NODES = frozenset((
    "DIM", "FUNC", "EXTERN", "TYPE", "RETURN_ARRAY_TYPE", "BORROW_RETURN_TYPE", "EMPTY_COLLECTION",
))
_TEMPLATE_NODES = frozenset(("TEMPLATE_STRUCTURE", "TEMPLATE_FUNCTION", "TEMPLATE_ALIAS"))
_TYPE_DECLARATIONS = _TEMPLATE_NODES | {"TYPE_ALIAS"}
_MAX_SPECIALIZATION_DEPTH = 48
_DECLARATIONS = _TEMPLATE_NODES | {"FUNC", "STRUCTURE", "TYPE_ALIAS", "EXTERN", "FOREIGN"}
_FILE_EXPRESSIONS = {"DIM", "DESTRUCTURE", "EQUAL", "PRINT", "OUTNUM", "CALL", "RESULT_ACCESS"}


class TypeExpansionError(ValueError):
    def __init__(self, detail, offset):
        super().__init__(detail)
        self.offset = offset


class UnresolvedTypeArguments(TypeExpansionError):
    """A call has no concrete type for one or more of its generic arguments."""


def unresolved_type_arguments(error):
    while error is not None and not isinstance(error, UnresolvedTypeArguments):
        error = error.__cause__
    return error


@dataclass(frozen=True, slots=True)
class ExpectedResultPayload:
    kind: InferredType


class SpecializationNeeded(Exception):
    def __init__(self, label, statement_index, offset, *, function=True):
        self.label = label
        self.statement_index = statement_index
        self.offset = offset
        self.function = function


class DeclarationNeeded(SpecializationNeeded):
    pass


class DefaultArgumentsNeeded(Exception):
    """Recompile a specialization with the defaults used by a newly resolved call."""


class MethodNeeded(Exception):
    def __init__(self, owner, label, enclosing, statement_index, offset):
        self.owner = owner
        self.label = label
        self.enclosing = enclosing
        self.statement_index = statement_index
        self.offset = offset


@dataclass(frozen=True, slots=True)
class _Template:
    node: ASTNode
    namespace: str
    parameters: tuple[str, ...]
    numeric: frozenset[str]
    function: bool
    automatic: tuple[tuple[str, str], ...] = ()
    integral: frozenset[str] = frozenset()
    outer_bindings: tuple[tuple[str, str], ...] = ()
    outer_integral: frozenset[str] = frozenset()
    defaults: tuple[tuple[str, str], ...] = ()
    plain: frozenset[str] = frozenset()
    record: frozenset[str] = frozenset()


@dataclass(slots=True)
class _ParameterDefaults:
    required: int
    parameters: tuple[ASTNode, ...]
    namespace: str
    bindings: dict[str, str]
    integer_bindings: dict[str, str]
    used: set[int] = field(default_factory=set)
    expanded: dict[int, ASTNode] = field(default_factory=dict)

    def request(self, supplied):
        if len(supplied) >= len(self.parameters):
            return False
        missing = set(range(self.required, len(self.parameters))).difference(supplied)
        if missing <= self.used:
            return False
        self.used.update(missing)
        return True


def _replace_parameters(declaration, replacements):
    def rewrite(node):
        if id(node) in replacements:
            return replacements[id(node)]
        return replace(node, children=[[rewrite(child) for child in group] for group in node.children])

    children = [[rewrite(child) if child.name == "PAR" else child for child in group]
                for group in declaration.children]
    return replace(declaration, children=children)


def _contains_generic_application(expression):
    if "<" not in expression.source:
        return False
    pending = [expression]
    while pending:
        node = pending.pop()
        if node.name == "GENERIC_TYPE":
            return True
        pending.extend(expression_children(node))
    return False


def _declaration(statement):
    return next(expression_children(statement)) if statement.name == "SENTENCE" else statement


def _member_declaration(statement):
    member = _declaration(statement)
    if member.name == "MEMBER_VISIBILITY":
        return next(child for child in expression_children(member) if child.name in {"DIM", "FUNC", "TEMPLATE_FUNCTION"})
    return member


def constructor_declaration(node):
    body = next(child for child in expression_children(node) if child.name == "AREA")
    for statement in expression_children(body):
        member = _member_declaration(statement)
        if member.name in {"FUNC", "TEMPLATE_FUNCTION"} and member.oplist[1].partition("<")[0] == "init":
            return member
    return None


def _file_scope_calls(statements, plan, linked_items):
    """Find calls whose specialization can be installed in source order before type checking."""
    blocked = set(REAL_CASTS) | {"len", "slice"} | plan.types
    variables = {}
    candidates = {}

    def argument_type(argument):
        operand = unwrap_value(argument)
        return variables.get(operand.oplist[0]) if operand.name == "VAR" else literal_type(operand)

    for statement in statements:
        declaration = _declaration(statement)
        pending = [(declaration, declaration.name in _FILE_EXPRESSIONS)]
        while pending:
            node, direct = pending.pop()
            if node.name in {"FUNC", "EXTERN"} and id(node) not in plan.implicit_functions:
                blocked.add(node.oplist[1])
            elif node.name == "FOREIGN":
                blocked.add(node.source.partition("(")[0].split()[-1])
            direct = direct and not (node.name in _DECLARATIONS or node.name == "AREA"
                                     or node.rule.endswith(".$CALL$")
                                     or node.name == "DIM" and "::" in node.oplist[1])
            if node.name == "CALL" and (template := plan.templates.get(node.oplist[0])) is not None:
                if template.function and not template.namespace:
                    arguments = call_arguments(node, linked_items)
                    types = tuple(map(argument_type, arguments)) if direct else ()
                    if direct and None not in types:
                        candidates.setdefault(id(statement), []).append((node, arguments, types))
                    else:
                        # A later specialization must not change the scope of an earlier inferred call.
                        blocked.add(node.oplist[0])
            pending.extend((child, direct) for child in reversed(list(expression_children(node))))
        if declaration.name == "DIM":
            kind, token = declaration.oplist[:2]
            name, brackets, _ = token.partition("[")
            scalar = (not brackets and kind in SCALAR_TYPES and (
                declaration.rule == "$TYPE$$EMPTY$$TOKEN$" or
                declaration.rule == "$TYPE$$EMPTY$$TOKEN$=$VALUE$" and literal_type(declaration.children[-1][0])
            ))
            variables.setdefault(name, InferredType(kind) if scalar else None)
        elif declaration.name in {"FUNC", "EXTERN"} and id(declaration) not in plan.implicit_functions:
            variables.setdefault(declaration.oplist[1], None)
        elif declaration.name == "STRUCTURE":
            variables.setdefault(declaration.oplist[0], None)
        elif declaration.name == "FOREIGN":
            variables.setdefault(declaration.source.partition("(")[0].split()[-1], None)
    return {statement: [call for call in calls if call[0].oplist[0] not in blocked]
            for statement, calls in candidates.items()}


def _file_scope_method_calls(statements, arities):
    """Find explicit method instances with a statically named file-scope receiver."""
    classes = set()
    variables = {}
    blocked = set()
    candidates = {}
    for statement in statements:
        declaration = _declaration(statement)
        direct = declaration.name in _FILE_EXPRESSIONS and not (
            declaration.name == "DIM" and "::" in declaration.oplist[1]
        )
        pending = [(declaration, direct)]
        while pending:
            node, direct = pending.pop()
            direct = direct and node.name not in _DECLARATIONS and node.name != "AREA"
            if node.name == "RESULT_METHOD":
                blocked.add(node.oplist[0].partition("<")[0])
            elif node.name == "CALL" and node.rule == "$TOKEN$.$CALL$":
                receiver, method = node.oplist[:2]
                name, explicit, options = method.partition("<")
                child = node.children[1][0]
                owner = variables.get(receiver)
                arity = arities.get(f"{owner}.{name}") if owner is not None else None
                if (direct and explicit and child.rule != node.rule and arity is not None
                        and len(split_native_parts(options[:-1], ",")) == arity):
                    candidates.setdefault(id(statement), []).append((owner, name, options, child.offset))
                else:
                    blocked.add(name)
                # In a receiver chain the inner receiver has a different type from the first one.
                direct = direct and child.rule != node.rule
            pending.extend((child, direct) for child in reversed(tuple(expression_children(node))))
        if declaration.name == "STRUCTURE":
            classes.add(declaration.oplist[0])
        elif declaration.name == "DIM":
            kind, name = declaration.oplist[:2]
            name, array, _ = name.partition("[")
            variables.setdefault(name, kind if kind in classes and not array else None)
    return {statement: [call for call in calls if call[1] not in blocked]
            for statement, calls in candidates.items()}


class Specializations:
    def __init__(self, statements, reserved, parameter_declarations, linked_items, module_scopes):
        self.linked_items = linked_items
        self.reserved = reserved
        self.parameter_declarations = parameter_declarations
        self.templates = {}
        self.methods = {}
        self.types = set(SCALAR_TYPES)
        self.records = {}
        self.callable_types = {}
        self.callable_targets = {}
        self.aliases = {}
        self.resolved_aliases = {}
        self.output = []
        self.instances = set()
        self.layouts = {}
        self.functions = {}
        self.default_arguments = {}
        self.class_method_defaults = {}
        self.default_nodes = {}
        self.default_expansion_depth = None
        self.positions = {}
        self.active = set()
        self.active_defaults = set()
        self.inferred_depth = {}
        self.implicit_functions = set()
        self.explicit_method_arities = {}
        symbols = set()
        for statement in statements:
            node = _declaration(statement)
            if node.name == "STRUCTURE":
                self.types.add(node.oplist[0])
                self.records[node.oplist[0]] = node
                if "<" in node.source:
                    body = next(child for child in expression_children(node) if child.name == "AREA")
                    for member in map(_member_declaration, expression_children(body)):
                        if member.name == "TEMPLATE_FUNCTION":
                            name, _, options = member.oplist[1].partition("<")
                            arity = len(split_native_parts(options[:-1], ",")) + len(self._auto_parameters(member))
                            self.explicit_method_arities[f"{node.oplist[0]}.{name}"] = arity
            elif node.name == "FOREIGN_RECORD" and node.source.startswith("extern record value "):
                alias = node.source.removeprefix("extern record value ").partition("(")[0].strip()
                namespace = module_scopes.get(node.offset)
                self.types.add(f"{namespace}::{alias}" if namespace else alias)
            elif node.name in {"FOREIGN_OPTIONAL", "FOREIGN_TUPLE", "FOREIGN_VARIANT", "FOREIGN_EXPECTED"}:
                alias = node.source.partition("(")[0].split()[-1]
                namespace = module_scopes.get(node.offset)
                self.types.add(f"{namespace}::{alias}" if namespace else alias)
            elif node.name in _TEMPLATE_NODES:
                name, template = self._explicit_template(node)
                self._add_template(name, template)
            elif node.name == "FUNC":
                symbols.add(node.oplist[1])
                candidates = self._auto_parameters(node)
                if not candidates:
                    continue
                name = node.oplist[1]
                keys = tuple(key for _, key in candidates)
                self._add_template(name, _Template(node, name.rpartition("::")[0], keys, frozenset(), function=True,
                                                    automatic=candidates))
                self.implicit_functions.add(id(node))
            elif node.name == "TYPE_ALIAS":
                name, kind = node.oplist[:2]
                short = name.rpartition("::")[2]
                if not _IDENTIFIER.fullmatch(short) or short in self.reserved or "[" in kind:
                    raise TypeExpansionError("type aliases require an identifier and a non-array type", node.offset)
                if name in self.aliases:
                    raise TypeExpansionError(f"duplicate type alias {name!r}", node.offset)
                self.aliases[name] = node
            elif node.name in {"EXTERN", "DIM"}:
                symbols.add(node.oplist[1].partition("[")[0])
            elif node.name == "FOREIGN":
                symbols.add(node.source.partition("(")[0].split()[-1])
        for name, template in self.templates.items():
            if name in self.types and not template.function:
                raise TypeExpansionError(f"generic type {name!r} conflicts with a declared type", template.node.offset)
            if template.node.name == "TEMPLATE_ALIAS" and name in symbols:
                raise TypeExpansionError(f"type alias {name!r} conflicts with a declaration", template.node.offset)
        for name, node in self.aliases.items():
            if name in self.types or name in self.templates or name in symbols:
                raise TypeExpansionError(f"type alias {name!r} conflicts with a declaration", node.offset)
        self.types.update(self.aliases)
        self.has_type_patterns = any(not template.function and (
            template.node.name == "TEMPLATE_ALIAS" or template.defaults
        ) for template in self.templates.values())

    def _explicit_template(self, node):
        function = node.name == "TEMPLATE_FUNCTION"
        name, _, options = node.oplist[1 if function else 0].partition("<")
        if node.name == "TEMPLATE_ALIAS" and "[" in node.oplist[1]:
            raise TypeExpansionError("type aliases require a non-array type", node.offset)
        declarations = tuple(option.partition("=") for option in split_native_parts(options[:-1], ","))
        types = tuple(declaration.partition(":") for declaration, _, _ in declarations)
        parameters = tuple(parameter for parameter, _, _ in types)
        if (len(set(parameters)) != len(parameters) or
                any(not _IDENTIFIER.fullmatch(p) or p in self.reserved for p in parameters)):
            raise TypeExpansionError("generic parameters must be distinct type identifiers", node.offset)
        for _, _, constraint in types:
            if constraint not in {"", "numeric", "int", "plain", "record"}:
                raise TypeExpansionError(f"unknown generic constraint {constraint!r}", node.offset)
        numeric = frozenset(parameter for parameter, _, constraint in types if constraint == "numeric")
        integral = frozenset(parameter for parameter, _, constraint in types if constraint == "int")
        plain = frozenset(parameter for parameter, _, constraint in types if constraint == "plain")
        record = frozenset(parameter for parameter, _, constraint in types if constraint == "record")
        defaults = tuple((parameter, value) for parameter, (_, equal, value) in
                         zip(parameters, declarations, strict=True) if equal)
        if defaults and tuple(parameter for parameter, _ in defaults) != parameters[-len(defaults):]:
            raise TypeExpansionError("generic parameters with defaults must come last", node.offset)
        automatic = self._auto_parameters(node) if function else ()
        parameters += tuple(key for _, key in automatic)
        return name, _Template(node, name.rpartition("::")[0], parameters, numeric, function,
                               automatic=automatic, integral=integral, defaults=defaults, plain=plain, record=record)

    def _add_template(self, name, template):
        if name in self.templates:
            category = "function" if template.function else "type"
            raise TypeExpansionError(f"duplicate generic {category} {name!r}", template.node.offset)
        self.templates[name] = template

    def call_template(self, name, namespace):
        label = qualified_name(name, namespace, self.templates)
        return label, self.templates.get(label)

    def _auto_parameters(self, node):
        if "auto" not in node.source:
            return ()
        names = tuple(parameter.oplist[1].partition("[")[0] for parameter in self.parameter_declarations(node)
                      if parameter.oplist[0] == "auto")
        if len(set(names)) != len(names):
            raise TypeExpansionError("auto parameter names must be distinct", node.offset)
        return tuple((name, f"$auto{index}") for index, name in enumerate(names))

    @staticmethod
    def _replace_member_group(statement, structure, area, members):
        body = replace(area, children=[area.children[0], members, area.children[-1]])
        structure = replace(structure, children=[[body if child is area else child for child in group]
                                                 for group in structure.children])
        return replace(statement, children=[[structure]]) if statement.name == "SENTENCE" else structure

    def _strip_generic_methods(self, statement, bindings=None, integral=frozenset()):
        node = _declaration(statement)
        if node.name != "STRUCTURE" or ("auto" not in node.source and "<" not in node.source):
            return statement
        area = next(child for child in expression_children(node) if child.name == "AREA")
        if len(area.children) != 3:
            return statement
        owner = node.oplist[0]
        namespace = owner.partition("<")[0].rpartition("::")[0]
        normal = []
        for member in area.children[1]:
            declaration = _member_declaration(member)
            if declaration.name == "TEMPLATE_FUNCTION":
                name, template = self._explicit_template(declaration)
                if bindings and any(parameter in bindings for parameter in template.parameters):
                    raise TypeExpansionError("method template parameter shadows a class template parameter",
                                             declaration.offset)
            elif declaration.name == "FUNC" and (automatic := self._auto_parameters(declaration)):
                name = declaration.oplist[1]
                keys = tuple(key for _, key in automatic)
                template = _Template(declaration, namespace, keys, frozenset(), function=True, automatic=automatic)
            else:
                normal.append(member)
                continue
            key = f"{owner}.{name}"
            if key in self.methods:
                raise TypeExpansionError(f"duplicate generic method {key!r}", declaration.offset)
            template = replace(template, namespace=namespace, outer_bindings=tuple((bindings or {}).items()),
                               outer_integral=integral)
            self.methods[key] = template, _declaration(member)
        if len(normal) == len(area.children[1]):
            return statement
        return self._replace_member_group(statement, node, area, normal)

    def rewrite_structure(self, statement, namespace, parameters, *, values=None):
        structure = _declaration(statement)
        area = next(child for child in expression_children(structure) if child.name == "AREA")
        if len(area.children) != 3:
            return self.rewrite(statement, namespace, parameters, values=values), ()
        fields, methods = [], []
        for member in area.children[1]:
            group = methods if _member_declaration(member).name == "FUNC" else fields
            group.append(member)
        if not methods:
            return self.rewrite(statement, namespace, parameters, values=values), ()

        layout = self._replace_member_group(statement, structure, area, fields)
        layout = self.rewrite(layout, namespace, parameters, values=values)
        owner = structure.oplist[0]
        owner_namespace = owner.partition("<")[0].rpartition("::")[0] or namespace
        start = len(self.output)
        if parameters:
            methods = [self._rewrite_class_method(member, owner, owner_namespace, parameters, values)
                       for member in methods]
        else:
            methods = [self.rewrite(member, owner_namespace, parameters, values=values) for member in methods]
        if start == len(self.output):
            rewritten = _declaration(layout)
            body = next(child for child in expression_children(rewritten) if child.name == "AREA")
            return self._replace_member_group(layout, rewritten, body, body.children[1] + methods), ()

        # Methods can introduce types such as Result<ThisClass> after the field layout is available.
        dependencies = self.output[start:]
        del self.output[start:]
        return layout, (*dependencies, *(
            _method_implementation(owner, _declaration(member)) for member in methods
        ))

    def _rewrite_class_method(self, node, owner, namespace, bindings, values):
        if node.name in {"MEMBER_VISIBILITY", "SENTENCE"}:
            return replace(node, children=[
                [self._rewrite_class_method(child, owner, namespace, bindings, values) for child in group]
                for group in node.children
            ])
        if node.name != "FUNC":
            return node
        declaration, defaults = self._defer_parameter_defaults(node, namespace, bindings, values,
                                                               only_explicit_generics=True)
        instance = self.rewrite(declaration, namespace, bindings, values=values)
        if defaults is not None:
            # A single source declaration can belong to several instantiated classes and
            # overload selection can rename a method. Its owner and offset stay stable.
            self.class_method_defaults[owner, node.offset] = defaults
            self.default_nodes[id(instance)] = defaults
        return instance

    def preload_file_calls(self, calls, parameter_declarations):
        for node, arguments, types in calls:
            label = node.oplist[0]
            template = self.templates[label]
            known = dict(zip(map(id, arguments), types, strict=True))
            try:
                instance = self.deduce(label, template, parameter_declarations(template.node), arguments,
                                       lambda argument: known[id(argument)], node.offset, collect_returns=False)
            except TypeExpansionError:
                continue
            start = len(self.output)
            self.resolve(instance, "", {}, node.offset, function=True)
            self.use_default_arguments(instance, range(len(arguments)))
            for declaration in self.output[start:]:
                if declaration.name == "FUNC":
                    self.inferred_depth[declaration.oplist[1]] = 1

    def preload_file_methods(self, calls):
        for owner, name, options, offset in calls:
            method = f"{owner}.{name}"
            if (entry := self.methods.get(method)) is None:
                continue
            label = self.method_label(method, entry[0], options, "", offset)
            if label not in self.instances:
                self.include_method(MethodNeeded(owner, label, "", len(self.output), offset))

    def preload_default_calls(self, statement):
        if not self.default_arguments:
            return
        declaration = _declaration(statement)
        if declaration.name not in _FILE_EXPRESSIONS:
            return
        # Explicit specializations in file-scope expressions already identify the callee.
        pending = [declaration]
        while pending:
            node = pending.pop()
            if node.name == "CALL" and node.oplist[0] in self.default_arguments:
                arguments = call_arguments(node, self.linked_items)
                if not has_named_arguments(arguments):
                    self.use_default_arguments(node.oplist[0], range(len(arguments)))
            pending.extend(expression_children(node))

    def deduce(self, label, template, declarations, arguments, infer, offset, *, collect_returns, infer_default=None,
               explicit=None, expected=None):
        if has_named_arguments(arguments):
            required = next((index for index, parameter in enumerate(declarations) if "=" in parameter.rule),
                            len(declarations))
            try:
                bound = bind_named_arguments(arguments, parameter_names(declarations), required, offset)
            except NamedArgumentError as error:
                raise TypeExpansionError(str(error), error.offset) from error
            arguments = ordered_arguments(bound, len(declarations))
        missing_arguments = {index for index in range(len(declarations))
                             if index >= len(arguments) or arguments[index] is None}
        bindings = dict(explicit or ())
        unknown = set(template.parameters).difference(bindings)
        outer = dict(template.outer_bindings)
        automatic = dict(template.automatic)
        placeholders = {name: name for name in template.parameters} | outer if self.has_type_patterns else None
        deferred = None
        for declaration, argument in zip(declarations, arguments):
            if argument is None:
                continue
            pattern, name = declaration.oplist[:2]
            if pattern == "auto":
                pattern = automatic.get(name.partition("[")[0], pattern)
                dependencies = pattern in unknown
            else:
                if placeholders is not None:
                    pattern = self._type_pattern(pattern, template.namespace, placeholders, declaration.offset)
                elif outer:
                    pattern = _IDENTIFIER.sub(lambda match: outer.get(match[0], match[0]), pattern)
                dependencies = bool(unknown.intersection(_IDENTIFIER.findall(pattern)))
            dimensions = y_token.trans_token(name)[1:] if template.integral else ()
            infer_dimensions = template.integral.intersection(dimensions, unknown)
            if not dependencies and not infer_dimensions:
                continue
            if declaration.rule.endswith("$SLICE_NAME$") and is_empty_array_literal(unwrap_value(argument)):
                # Another argument, a default or the result context can supply the element type.
                continue
            if declaration.rule.startswith(REFERENCE_RULES):
                reference = unwrap_value(argument)
                if reference.name == "GETP":
                    argument = next(expression_children(reference))
                elif not declaration.rule.startswith("$CONST_REF_TYPE$"):
                    raise TypeExpansionError(
                        f"generic reference parameter {name!r} requires an address or explicit type arguments",
                        argument.offset,
                    )
            try:
                literal = unwrap_value(argument).name == "STRING"
                if (literal and "[" not in name and pattern in unknown
                        and pattern not in template.numeric | template.integral
                        and not declaration.rule.startswith(REFERENCE_RULES)):
                    actual = InferredType("text")
                else:
                    actual = infer(argument)
            except ValueError as error:
                if (failure := unresolved_type_arguments(error)) is None:
                    raise
                # The specialized parameter can give the inner call a concrete result type.
                deferred = deferred or failure
                continue
            if collect_returns and isinstance(kind := resolved_type(actual.name), TypeVariable):
                raise LayoutPending(kind)
            if ("[" in name) != bool(actual.dimensions or actual.is_slice):
                raise TypeExpansionError(f"argument shape does not match generic parameter {name!r}", argument.offset)
            if dependencies:
                kind = actual.storage_name
                if template.function and pattern in template.parameters:
                    kind = self._callable_kind(actual)
                self._bind_pattern(pattern, kind, template, bindings, argument.offset)
            if infer_dimensions:
                if actual.borrowed or actual.is_slice or len(dimensions) != len(actual.dimensions):
                    raise TypeExpansionError(f"generic parameter {name!r} requires a fixed array of matching rank",
                                             argument.offset)
                for dimension, size in zip(dimensions, actual.dimensions, strict=True):
                    self._bind_pattern(outer.get(dimension, dimension), str(size), template, bindings, argument.offset)
        default_failure = None
        if len(bindings) < len(template.parameters) and missing_arguments:
            default_failure = self._bind_defaults(template, declarations, missing_arguments, bindings, infer_default)
        if expected is not None and len(bindings) < len(template.parameters):
            known = len(bindings)
            self._bind_expected_result(label, template, expected, bindings, offset)
            if known < len(bindings) < len(template.parameters) and missing_arguments:
                default_failure = (self._bind_defaults(template, declarations, missing_arguments, bindings, infer_default)
                                   or default_failure)
        if template.defaults and len(bindings) < len(template.parameters):
            known = len(bindings)
            self._apply_template_defaults(template, bindings, offset)
            if known < len(bindings) < len(template.parameters) and missing_arguments:
                default_failure = (self._bind_defaults(template, declarations, missing_arguments, bindings, infer_default)
                                   or default_failure)
        aliases = {key: name for name, key in template.automatic}
        missing = [aliases.get(parameter, parameter) for parameter in template.parameters if parameter not in bindings]
        if missing:
            if default_failure is not None:
                raise default_failure
            if deferred is not None:
                raise deferred
            raise UnresolvedTypeArguments(
                f"cannot infer type arguments {', '.join(missing)} for {label!r}; supply them explicitly", offset,
            )
        return f"{label}<{','.join(bindings[parameter] for parameter in template.parameters)}>"

    def _callable_kind(self, value):
        target = value.function_target
        if target is None:
            return value.storage_name
        if target not in self.callable_types:
            name = f"__y_callable_{len(self.callable_types)}"
            self.callable_types[target] = name
            self.callable_targets[name] = target
        return self.callable_types[target]

    def _bind_expected_result(self, label, template, expected, bindings, offset):
        missing = set(template.parameters).difference(bindings)
        if template.function:
            pattern, *dimensions = y_token.trans_token(template.node.oplist[0])
        else:
            pattern = f"{label}<{','.join(template.parameters)}>"
            dimensions = []
        unwrap_result = isinstance(expected, ExpectedResultPayload)
        if unwrap_result:
            if dimensions or expected.kind.is_slice:
                return
        elif len(dimensions) != len(expected.dimensions):
            return
        outer = dict(template.outer_bindings)
        if self.has_type_patterns or unwrap_result:
            placeholders = {name: name for name in template.parameters} | outer
            pattern = self._type_pattern(pattern, template.namespace, placeholders, offset)
        if unwrap_result:
            payload = self._result_payload_pattern(pattern, offset)
            if payload is None:
                return
            pattern, dimensions = payload
            expected = expected.kind
            if len(dimensions) != len(expected.dimensions):
                return
        if missing.intersection(_IDENTIFIER.findall(pattern)):
            pattern = _IDENTIFIER.sub(lambda match: outer.get(match[0], match[0]), pattern)
            self._bind_pattern(pattern, expected.storage_name, template, bindings, offset)
        if template.integral.intersection(dimensions, missing):
            for dimension, size in zip(dimensions, expected.dimensions, strict=True):
                self._bind_pattern(outer.get(dimension, dimension), str(size), template, bindings, offset)

    def _result_payload_pattern(self, pattern, offset):
        label, bracket, options = pattern.partition("<")
        if not bracket or label.rsplit("::", 1)[-1] != "Result":
            return None
        result = self.templates.get(label)
        if result is None or result.node.name != "TEMPLATE_STRUCTURE":
            return None
        arguments = split_native_parts(options[:-1], ",")
        if len(arguments) != len(result.parameters):
            return None
        substitutions = dict(zip(result.parameters, arguments, strict=True))
        body = next(child for child in expression_children(result.node) if child.name == "AREA")
        for statement in expression_children(body):
            field = _member_declaration(statement)
            if field.name != "DIM":
                continue
            name, *dimensions = y_token.trans_token(field.oplist[1])
            if name == "payload":
                kind = self._type_pattern(field.oplist[0], result.namespace, substitutions, offset)
                return kind, [substitutions.get(size, size) for size in dimensions]
        return None

    def _bind_defaults(self, template, declarations, missing, bindings, infer_default):
        scope = varea(None)
        scope.namespace = template.namespace
        outer = dict(template.outer_bindings)
        automatic = dict(template.automatic)
        failure = None

        def add_parameter(name, kind, dimensions=(), *, slice_view=False, reference=False, readonly=False):
            token = y_token()
            target = self.callable_targets.get(kind)
            token.set_as_variable(name, 1, "int" if target is not None else kind, scope.current_pos, dimensions)
            token.function_target = target
            token.is_param_array = bool(dimensions) or slice_view
            token.is_fixed_array_parameter = reference and bool(dimensions)
            token.is_slice = slice_view
            token.readonly = readonly
            scope.append_var(token, 1)

        for name in template.integral | template.outer_integral:
            if name in bindings or name in outer:
                add_parameter(name, "int", readonly=True)
        for index, declaration in enumerate(declarations):
            pattern, label = declaration.oplist[:2]
            name, *shape = y_token.trans_token(label)
            if pattern == "auto":
                pattern = automatic.get(name, pattern)
            if (index in missing and not shape and pattern in template.parameters and pattern not in bindings
                    and pattern not in template.integral
                    and declaration.rule == "$TYPE$$EMPTY$$TOKEN$=$VALUE$"):
                default = declaration.children[-1][0]
                try:
                    actual = (infer_default(default, scope) if infer_default is not None
                              else self._preload_default_type(default, scope))
                except TypeExpansionError as error:
                    failure = error
                    actual = None
                except ValueError:
                    actual = None
                if actual is not None and not actual.aggregate and actual.storage_name in SCALAR_TYPES:
                    bindings[pattern] = self._callable_kind(actual) if template.function else actual.storage_name
            parameters = outer | bindings
            kind = parameters.get(pattern, pattern)
            if self.has_type_patterns:
                kind = self._type_pattern(kind, template.namespace, parameters, declaration.offset)
            elif "<" in kind:
                kind = _IDENTIFIER.sub(lambda match: parameters.get(match[0], match[0]), kind)
            kind = qualified_name(kind, template.namespace, self.types)
            if kind in self.aliases:
                kind = self.resolve_alias(kind)
            if kind not in self.types and kind not in self.callable_targets:
                continue
            slice_view = declaration.rule.endswith("$SLICE_NAME$")
            try:
                dimensions = () if slice_view else tuple(int(parameters.get(size, size)) for size in shape)
            except ValueError:
                continue
            add_parameter(name, kind, dimensions, slice_view=slice_view,
                          reference=declaration.rule.startswith(REFERENCE_RULES),
                          readonly=declaration.rule.startswith(("$CONST_REF_TYPE$", "$CONST_SLICE_TYPE$")))
        return failure

    def _preload_default_type(self, expression, scope):
        pending = [expression]
        while pending:
            node = pending.pop()
            if node.name in {"CALL", "GETP", "RESULT_ACCESS"}:
                return None
            pending.extend(expression_children(node))
        return infer_expression(expression, scope, {}, None, self.linked_items, InferenceChecks(typed_scalars=True))

    def _type_pattern(self, kind, namespace, substitutions, offset, active=frozenset()):
        if kind in substitutions:
            return substitutions[kind]
        if kind.startswith("("):
            expression = _EXPRESSION_NAMES.sub(lambda match: substitutions.get(match[0], match[0]), kind)
            try:
                return self._integer_argument(expression, {}, offset)
            except TypeExpansionError:
                return expression
        name, bracket, options = kind.partition("<")
        if not bracket:
            target = qualified_name(name, namespace, self.types)
            return self.resolve_alias(target) if target in self.aliases else target
        target = qualified_name(name, namespace, self.templates)
        arguments = tuple(self._type_pattern(argument, namespace, substitutions, offset, active)
                          for argument in split_native_parts(options[:-1], ","))
        template = self.templates.get(target)
        if template is None or (template.node.name != "TEMPLATE_ALIAS" and not template.defaults):
            return f"{target}<{','.join(arguments)}>"
        bindings = dict(zip(template.parameters, arguments))
        self._apply_template_defaults(template, bindings, offset, pattern_active=active)
        complete = len(arguments) <= len(template.parameters) == len(bindings)
        if template.node.name != "TEMPLATE_ALIAS":
            if complete:
                arguments = tuple(bindings[parameter] for parameter in template.parameters)
            return f"{target}<{','.join(arguments)}>"
        if target in active or len(active) >= _MAX_SPECIALIZATION_DEPTH:
            raise TypeExpansionError(f"type alias {target!r} expands recursively", template.node.offset)
        if not complete:
            raise TypeExpansionError(f"type alias {target!r} expects {len(template.parameters)} type arguments", offset)
        return self._type_pattern(template.node.oplist[1], template.namespace, bindings, offset, active | {target})

    def _apply_template_defaults(self, template, bindings, offset, *, pattern_active=None):
        if not template.defaults:
            return
        scope = dict(template.outer_bindings) | bindings
        for parameter, default in template.defaults:
            if parameter in bindings:
                continue
            key = id(template.node), parameter
            if key in self.active_defaults or len(self.active_defaults) >= _MAX_SPECIALIZATION_DEPTH:
                raise TypeExpansionError(f"generic default for {parameter!r} expands recursively", offset)
            self.active_defaults.add(key)
            try:
                if pattern_active is not None:
                    kind = self._type_pattern(default, template.namespace, scope, offset, pattern_active)
                elif parameter in template.integral:
                    kind = self._integer_argument(default, scope, offset)
                else:
                    kind = self.resolve(default, template.namespace, scope, offset)
                    label = template.node.oplist[1 if template.function else 0].partition("<")[0]
                    self._validate_type_argument(label, template, parameter, kind, offset)
            finally:
                self.active_defaults.remove(key)
            scope[parameter] = bindings[parameter] = kind

    def _bind_pattern(self, pattern, actual, template, bindings, offset):
        if pattern in template.parameters:
            if pattern in template.integral and not actual.lstrip("-").isdigit():
                raise TypeExpansionError(f"generic parameter {pattern!r} requires an integer argument", offset)
            previous = bindings.setdefault(pattern, actual)
            # A specialized parameter checks the complete signature, including nested function values.
            if previous != actual and not (previous in self.callable_targets and actual in self.callable_targets):
                category = "integer" if pattern in template.integral else "type"
                raise TypeExpansionError(f"{category} argument {pattern} was inferred as both {previous!r} and {actual!r}",
                                         offset)
            return
        if pattern.startswith("(") or pattern.lstrip("-")[:1].isdigit():
            if self._integer_argument(pattern, dict(template.outer_bindings) | bindings, offset) == actual:
                return
        head, delimiter, options = pattern.partition("<")
        if delimiter:
            given, bracket, elements = actual.partition("<")
            expected = qualified_name(head, template.namespace, self.templates)
            if bracket and expected == given:
                declared = split_native_parts(options[:-1], ",")
                found = split_native_parts(elements[:-1], ",")
                if len(declared) == len(found):
                    for nested, type_name in zip(declared, found, strict=True):
                        self._bind_pattern(nested, type_name, template, bindings, offset)
                    return
        elif self.resolve(head, template.namespace, {}, offset) == actual:
            return
        raise TypeExpansionError(f"type {actual!r} does not match generic parameter type {pattern!r}", offset)

    def include_inferred(self, request):
        statements = self.output
        original = _declaration(statements[request.statement_index])
        enclosing = (original.oplist[1] if original.name == "FUNC" else
                     original.oplist[0] if original.name == "STRUCTURE" else "")
        depth = self.inferred_depth.get(enclosing, 0) + 1
        if depth > _MAX_SPECIALIZATION_DEPTH or request.label in self.instances:
            category = "function" if request.function else "type"
            raise TypeExpansionError(f"cannot complete recursive generic {category} {request.label!r}", request.offset)
        self.output = []
        try:
            self.resolve(request.label, "", {}, request.offset, function=request.function)
            statements[request.statement_index:request.statement_index] = self.output
            for node in self.output:
                if node.name == "FUNC":
                    self.inferred_depth[node.oplist[1]] = depth
                elif node.name == "STRUCTURE":
                    self.inferred_depth[node.oplist[0]] = depth
        finally:
            self.output = statements

    def index_positions(self):
        self.positions = {id(node): index for index, node in enumerate(self.output)}

    def use_default_arguments(self, label, supplied):
        defaults = self.default_arguments.get(label)
        return defaults is not None and defaults.request(supplied)

    def materialized_statements(self):
        if not self.default_nodes:
            return self.output

        # Expand demanded defaults between compile passes, where a new generic may add declarations.
        candidates = chain(tuple(self.default_arguments.items()),
                           ((owner, defaults) for (owner, _), defaults in tuple(self.class_method_defaults.items())))
        for label, defaults in candidates:
            pending = defaults.used.difference(defaults.expanded)
            if pending:
                self.default_expansion_depth = self.inferred_depth.get(label, 0)
                try:
                    for index in sorted(pending):
                        defaults.expanded[index] = self.rewrite(defaults.parameters[index], defaults.namespace,
                                                                defaults.bindings, values=defaults.integer_bindings)
                finally:
                    self.default_expansion_depth = None

        containers = {"METHOD_IMPLEMENTATION", "MEMBER_VISIBILITY"}
        if self.class_method_defaults:
            containers.update({"STRUCTURE", "AREA", "SENTENCE"})

        def materialize(node):
            if node.name in containers:
                children = [[materialize(child) for child in group] for group in node.children]
                if any(child is not expanded for before, after in zip(node.children, children)
                       for child, expanded in zip(before, after)):
                    return replace(node, children=children)
                return node
            defaults = self.default_nodes.get(id(node))
            if defaults is None or not defaults.expanded:
                return node
            parameters = tuple(self.parameter_declarations(node))
            return _replace_parameters(node, {id(parameters[index]): parameter
                                              for index, parameter in defaults.expanded.items()})

        return [materialize(node) for node in self.output]

    def require_function(self, label, statement_index, offset):
        if (definition := self.functions.get(label)) is not None and (
                self.positions.get(id(definition), len(self.output)) > statement_index):
            raise DeclarationNeeded(label, statement_index, offset)

    def include_declaration(self, request):
        anchor = request.statement_index
        later = {id(node): index for index, node in enumerate(self.output) if index >= anchor}
        needed = set()

        def collect(kind):
            definition = self.layouts.get(kind) or self.functions.get(kind)
            identity = id(definition)
            if identity not in later or identity in needed:
                return
            if later[identity] == anchor:
                if definition.name == "STRUCTURE":
                    raise TypeExpansionError(f"generic type {kind!r} needs its own incomplete layout", request.offset)
                return
            needed.add(identity)
            pending = [definition]
            while pending:
                node = pending.pop()
                if node.name in _TYPE_NODES:
                    collect(node.oplist[0].partition("[")[0])
                elif node.name == "CALL":
                    collect(node.oplist[0])
                pending.extend(expression_children(node))

        collect(request.label)
        if not needed:
            raise TypeExpansionError(f"generic declaration {request.label!r} is unavailable at this call", request.offset)
        prefix, tail = self.output[:anchor], self.output[anchor:]
        self.output[:] = (prefix + [node for node in tail if id(node) in needed]
                          + [node for node in tail if id(node) not in needed])

    def include_method(self, request):
        # The outer argument list may itself contain generic types.
        method = request.label.rsplit(".", 1)[1]
        name, _, options = method.partition("<")
        template, visibility = self.methods[f"{request.owner}.{name}"]
        depth = self.inferred_depth.get(request.enclosing, 0) + 1
        if depth > _MAX_SPECIALIZATION_DEPTH or request.label in self.instances:
            raise TypeExpansionError(f"cannot complete recursive generic method {request.label!r}", request.offset)
        types = split_native_parts(options[:-1], ",")
        bindings = dict(zip(template.parameters, types, strict=True))
        statements = self.output
        self.output = []
        try:
            member = self._function_instance(template, method, bindings, owner=request.owner)
            dependencies = self.output
        finally:
            self.output = statements
        if visibility.name == "MEMBER_VISIBILITY":
            children = [[member if child is template.node else child for child in group]
                        for group in visibility.children]
            member = replace(visibility, children=children)
        for index, statement in enumerate(self.output):
            node = _declaration(statement)
            if node.name == "STRUCTURE" and node.oplist[0] == request.owner:
                # Compile the method when both the receiver layout and the argument types are visible.
                position = max(index + 1, request.statement_index)
                instance = _method_implementation(request.owner, member)
                self.output[position:position] = [*dependencies, instance]
                break
        else:
            raise TypeExpansionError(f"no class layout for method {request.label!r}", request.offset)
        self.instances.add(request.label)
        self.inferred_depth[request.label] = depth

    def method_label(self, name, template, options, namespace, offset):
        _, arguments = self._type_arguments(name, "method", template, options, namespace, {}, offset)
        return f"{name}<{','.join(arguments)}>"

    def explicit_arguments(self, name, category, template, options, namespace, offset):
        bindings, _ = self._type_arguments(name, category, template, options, namespace, {}, offset, partial=True)
        return bindings

    def resolve_alias(self, name):
        return self._expand_alias(name, self.aliases[name], name.rpartition("::")[0], {})

    def _expand_alias(self, name, node, namespace, bindings):
        if name in self.resolved_aliases:
            return self.resolved_aliases[name]
        if name in self.active or len(self.active) + (self.default_expansion_depth or 0) >= _MAX_SPECIALIZATION_DEPTH:
            raise TypeExpansionError(f"type alias {name!r} expands recursively", node.offset)
        self.active.add(name)
        try:
            target = self.resolve(node.oplist[1], namespace, bindings, node.offset)
        finally:
            self.active.remove(name)
        if target != "void" and target not in self.types and target not in self.active:
            raise TypeExpansionError(f"unknown type {target!r} in alias {name!r}", node.offset)
        self.resolved_aliases[name] = target
        return target

    def resolve(self, kind, namespace, parameters, offset, *, function=False, partial=False):
        name, bracket, arguments = kind.partition("<")
        if not bracket:
            if name in parameters:
                return parameters[name]
            target = qualified_name(name, namespace, self.types)
            return self.resolve_alias(target) if target in self.aliases else target

        target = qualified_name(name, namespace, self.templates)
        template = self.templates.get(target)
        category = "function" if function else "type"
        if template is None or template.function != function:
            raise TypeExpansionError(f"unknown generic {category} {target!r}", offset)
        bindings, actual = self._type_arguments(target, category, template, arguments, namespace, parameters, offset,
                                               partial=partial and template.node.name != "TEMPLATE_ALIAS")
        label = f"{target}<{','.join(actual)}>"
        if template.node.name == "TEMPLATE_ALIAS":
            return self._expand_alias(label, template.node, template.namespace, bindings)
        if len(bindings) < len(template.parameters):
            return label
        if label in self.instances or label in self.active:
            return label
        depth = len(self.active) + (self.default_expansion_depth or 0)
        if depth >= _MAX_SPECIALIZATION_DEPTH:
            raise TypeExpansionError(f"generic {category} {target!r} expands recursively", offset)
        self.active.add(label)
        method_dependencies = ()
        if function:
            result = self._function_instance(template, label, bindings)
            self.functions[label] = result
        else:
            identifier = ASTNode("FUNCNAME", "$TOKEN$", [label], [], label, template.node.offset)
            fields = next(child for child in expression_children(template.node) if child.name == "AREA")
            result = replace(template.node, name="STRUCTURE", rule="", oplist=[label], children=[[identifier], [fields]])
            result = self._strip_generic_methods(result, bindings, template.integral)
            values = {parameter: bindings[parameter] for parameter in template.integral}
            result, method_dependencies = self.rewrite_structure(result, template.namespace, bindings, values=values)
            self.types.add(label)
            self.layouts[label] = result
        self.output.append(result)
        self.output.extend(method_dependencies)
        self.active.remove(label)
        self.instances.add(label)
        if self.default_expansion_depth is not None:
            # The new specialization's defaults may be requested on a later pass.
            self.inferred_depth[label] = depth + 1
        return label

    def _type_arguments(self, name, category, template, options, namespace, parameters, offset, *, partial=False):
        try:
            arguments = split_native_parts(options[:-1], ",")
        except ValueError as error:
            raise TypeExpansionError("invalid generic type arguments", offset) from error
        missing = template.parameters[len(arguments):]
        if len(arguments) > len(template.parameters) or (
                not partial and set(missing).difference(parameter for parameter, _ in template.defaults)):
            raise TypeExpansionError(
                f"generic {category} {name!r} expects {len(template.parameters)} type arguments, got {len(arguments)}",
                offset,
            )
        supplied = template.parameters[:len(arguments)]
        actual = tuple(self._integer_argument(argument, parameters, offset) if parameter in template.integral
                       else self.resolve(argument, namespace, parameters, offset)
                       for parameter, argument in zip(supplied, arguments, strict=True))
        bindings = dict(zip(supplied, actual, strict=True))
        for parameter, item in bindings.items():
            if parameter not in template.integral:
                self._validate_type_argument(name, template, parameter, item, offset)
        if not partial:
            self._apply_template_defaults(template, bindings, offset)
            actual = tuple(bindings[parameter] for parameter in template.parameters)
        return bindings, actual

    def _validate_type_argument(self, name, template, parameter, item, offset):
        if item not in self.types and item not in self.active and not (template.function and item in self.callable_targets):
            raise TypeExpansionError(f"unknown type argument {item!r} for {name!r}", offset)
        if parameter in template.numeric and item not in NUMERIC_TYPES:
            kind = "a function value" if item in self.callable_targets else repr(item)
            raise TypeExpansionError(f"type argument {parameter} for {name!r} must be numeric, got {kind}", offset)
        if parameter in template.plain and not self.copyable_value(item, offset):
            raise TypeExpansionError(f"type argument {parameter} for {name!r} must be a plain value, got {item!r}",
                                     offset)
        if parameter in template.record and not self.copyable_value(item, offset, allow_text=True):
            raise TypeExpansionError(f"type argument {parameter} for {name!r} must be a copyable record, got {item!r}",
                                     offset)

    def text_record(self, kind, offset):
        return self.copyable_value(kind, offset, allow_text=True) and not self.copyable_value(kind, offset)

    def copyable_value(self, kind, offset, *, allow_text=False, active=frozenset()):
        if kind in NUMERIC_TYPES | {"bool"} or allow_text and kind == "text":
            return True
        declaration = self.layouts.get(kind) or self.records.get(kind)
        if declaration is None or kind in active:
            return False
        body = next(child for child in expression_children(declaration) if child.name == "AREA")
        namespace = kind.partition("<")[0].rpartition("::")[0]
        for member in map(_member_declaration, expression_children(body)):
            if member.name in {"FUNC", "TEMPLATE_FUNCTION"} and member.oplist[1].partition("<")[0] == "close":
                return False
            if member.name == "DIM":
                name = self.resolve(member.oplist[0], namespace, {}, offset)
                if (member.rule.startswith(REFERENCE_RULES)
                        or not self.copyable_value(name, offset, allow_text=allow_text, active=active | {kind})):
                    return False
        return True

    @staticmethod
    def _integer_argument(argument, parameters, offset):
        operand = parameters.get(argument, argument)
        if operand.startswith("("):
            try:
                return str(evaluate_constant(operand.replace("~and~", "&&").replace("~or~", "||"), parameters, {}))
            except ValueError as error:
                raise TypeExpansionError(str(error), offset) from error
        try:
            value = integer_literal(operand)
        except ValueError as error:
            raise TypeExpansionError(f"expected a generic integer argument, got {operand!r}", offset) from error
        if not fits_i64(value):
            raise TypeExpansionError("generic integer argument is outside the signed 64-bit range", offset)
        return str(value)

    def _function_instance(self, template, label, bindings, *, owner=None):
        node = template.node
        identifier = ASTNode("FUNCNAME", "$TOKEN$", [label], [], label, node.offset)
        automatic = {name: bindings[key] for name, key in template.automatic}
        children = [[identifier if child.name in {"FUNCNAME", "TEMPLATE_SPEC"}
                     else _bind_auto_parameters(child, automatic) if automatic and child.name == "PAR"
                     else child for child in group] for group in node.children]
        declaration = replace(node, name="FUNC", rule=node.rule.replace("$TEMPLATE_SPEC$", "$FUNCNAME$"),
                              oplist=[node.oplist[0], label, *node.oplist[2:]], children=children)
        parameters = dict(template.outer_bindings)
        explicit_count = len(template.parameters) - len(template.automatic)
        parameters.update((name, bindings[name]) for name in template.parameters[:explicit_count])
        values = {parameter: parameters[parameter] for parameter in template.integral | template.outer_integral}
        declaration, defaults = self._defer_parameter_defaults(declaration, template.namespace, parameters, values)
        instance = self.rewrite(declaration, template.namespace, parameters, values=values)
        if defaults is not None:
            self.default_arguments[f"{owner}.{label}" if owner else label] = defaults
            self.default_nodes[id(instance)] = defaults
        return instance

    def _defer_parameter_defaults(self, node, namespace, bindings, values, *, only_explicit_generics=False):
        if "=" in node.source.partition("{")[0]:
            declarations = tuple(self.parameter_declarations(node))
            first = next((index for index, parameter in enumerate(declarations) if "=" in parameter.rule), None)
            if first is not None and all("=" in parameter.rule for parameter in declarations[first:]):
                # Ordinary methods need a new pass only when rewriting an initializer
                # could expand an explicit generic application.
                if only_explicit_generics and not any(_contains_generic_application(parameter.children[-1][0])
                                                      for parameter in declarations[first:]):
                    return node, None
                defaults = _ParameterDefaults(first, declarations, namespace, bindings, values)
                without_initializers = {
                    id(parameter): replace(parameter, rule=parameter.rule.partition("=")[0],
                                           oplist=parameter.oplist[:2], children=parameter.children[:-1])
                    for parameter in declarations[first:]
                }
                return _replace_parameters(node, without_initializers), defaults
        return node, None

    def rewrite(self, node, namespace, parameters, *, method_target=False, values=None):
        if node.name in {"DIM", "FUNC", "STRUCTURE"}:
            index = 1 if node.name in {"DIM", "FUNC"} else 0
            name = node.oplist[index].partition("<")[0]
            namespace = name.rpartition("::")[0] or namespace
        if not (namespace or self.templates or self.methods or self.aliases or parameters):
            return node
        operands = node.oplist
        if node.name in _TYPE_NODES:
            kind, bracket, shape = operands[0].partition("[")
            if values and kind in values:
                raise TypeExpansionError(f"integer template parameter {kind!r} cannot name a type", node.offset)
            resolved = self.resolve(kind, namespace, parameters, node.offset)
            if kind != resolved:
                operands = [resolved + bracket + shape, *operands[1:]]
        elif (node.name == "CALL" and node.rule.startswith("$GENERIC_TYPE$(")
              or node.name == "RESULT_METHOD" and node.rule.startswith(".$GENERIC_TYPE$(")
              or node.name == "GETP" and node.rule == "&$GENERIC_TYPE$"):
            name, _, options = operands[0].partition("<")
            if method_target or node.name == "RESULT_METHOD":
                actual = (self._integer_argument(argument, parameters, node.offset) if argument.startswith("(")
                          else self.resolve(argument, namespace, parameters, node.offset)
                          for argument in split_native_parts(options[:-1], ","))
                resolved = f"{name}<{','.join(actual)}>"
            else:
                base = qualified_name(name, namespace, self.templates)
                template = self.templates.get(base)
                function = node.name == "GETP" or template is None or template.function
                resolved = self.resolve(operands[0], namespace, parameters, node.offset, function=function,
                                        partial=node.name == "CALL")
            operands = [resolved, *operands[1:]]
        elif node.name == "CALL" and not method_target and node.rule != "$TOKEN$.$CALL$":
            function = operands[0]
            if function in parameters and (values is None or function not in values):
                operands = [self.resolve(function, namespace, parameters, node.offset), *operands[1:]]
            else:
                alias = qualified_name(function, namespace, self.types)
                if alias in self.aliases:
                    operands = [self.resolve_alias(alias), *operands[1:]]
        if values and node.name != "EMPTY_COLLECTION":
            if node.name == "VAR" and operands[0] in values:
                return replace(node, name="CONST", rule="", oplist=[values[operands[0]]], children=[])
            operands = self._substitute_values(node, operands, values)
        member_call = node.name == "CALL" and node.rule == "$TOKEN$.$CALL$"
        children = [[self.rewrite(child, namespace, parameters, method_target=member_call and child.name == "CALL",
                                  values=values)
                     for child in group] for group in node.children]
        return replace(node, oplist=operands, children=children)

    @staticmethod
    def _substitute_values(node, operands, values):
        if node.name in {"STRING", "ASM", "FUNCNAME", "TEMPLATE_SPEC"}:
            return operands
        if node.name == "DIM" and operands[1].partition("[")[0] in values:
            raise TypeExpansionError(f"declaration shadows integer template parameter {operands[1]!r}", node.offset)
        if node.name == "GETP" and operands[0] in values:
            raise TypeExpansionError("cannot take the address of an integer template parameter", node.offset)
        if node.name in {"EQUAL", "INCR", "DECR"} and operands[0] in values:
            raise TypeExpansionError("cannot assign to an integer template parameter", node.offset)
        protected = 2 if node.name in {"DIM", "FUNC", "EXTERN"} or node.rule == "$TOKEN$.$CALL$" else (
            1 if node.name == "CALL" else 0
        )
        limit = 2 if node.name == "DIM" and node.rule.endswith("=$STRING$") else len(operands)
        rewritten = list(operands)
        for index in range(limit):
            value = operands[index]
            if protected <= index:
                value = values.get(value, value)
            rewritten[index] = _VALUE_SUBSCRIPT.sub(lambda match: f"[{values.get(match[1], match[1])}]", value)
        return rewritten


def _bind_auto_parameters(node, bindings):
    if node.name == "DIM":
        declared, name = node.oplist[:2]
        if declared != "auto":
            return node
        kind = bindings[name.partition("[")[0]]

        def change_type(part):
            if part.name not in {"REF_TYPE", "CONST_REF_TYPE", "CONST_SLICE_TYPE", "TYPE"}:
                return part
            children = [[change_type(child) for child in group] for group in part.children]
            return replace(part, oplist=[kind, *part.oplist[1:]], children=children)

        children = [[change_type(child) for child in group] for group in node.children]
        return replace(node, oplist=[kind, *node.oplist[1:]], children=children)
    children = [[_bind_auto_parameters(child, bindings) for child in group] for group in node.children]
    return replace(node, children=children)


def _method_implementation(owner, member):
    return ASTNode("METHOD_IMPLEMENTATION", "", [owner], [[member]], member.source, member.offset)


def prepare(statements, reserved, parameter_declarations, linked_items, module_scopes):
    specializations = Specializations(statements, reserved, parameter_declarations, linked_items, module_scopes)
    calls = (_file_scope_calls(statements, specializations, linked_items)
             if any(template.function for template in specializations.templates.values()) else {})
    arities = specializations.explicit_method_arities
    methods = _file_scope_method_calls(statements, arities) if arities else {}
    for statement in statements:
        declaration = _declaration(statement)
        if declaration.name not in _TYPE_DECLARATIONS and id(declaration) not in specializations.implicit_functions:
            template = specializations._strip_generic_methods(statement)
            method_dependencies = ()
            if declaration.name == "STRUCTURE":
                rewritten, method_dependencies = specializations.rewrite_structure(template, "", {})
            else:
                rewritten = specializations.rewrite(template, "", {})
            if requested := calls.get(id(statement)):
                specializations.preload_file_calls(requested, parameter_declarations)
            if requested := methods.get(id(statement)):
                specializations.preload_file_methods(requested)
            specializations.preload_default_calls(rewritten)
            specializations.output.append(rewritten)
            specializations.output.extend(method_dependencies)
    for name in specializations.aliases:
        specializations.resolve_alias(name)
    return specializations
