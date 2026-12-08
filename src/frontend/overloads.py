"""Give overloaded Y functions unique labels and select by argument type."""

from collections import defaultdict
from dataclasses import dataclass, replace

from .call_layout import NamedArgumentError, bind_named_arguments, has_named_arguments
from .generics import unresolved_type_arguments
from .inference import (
    InferenceError, LayoutPending, TypeVariable, array_value_error, contextual_text_literals, expression_children,
    is_empty_array_literal, resolved_type, scalar_value_error, unwrap_value,
)
from .tokens import SCALAR_TYPES


@dataclass(frozen=True, slots=True)
class Overload:
    label: str
    module: str
    exported: bool
    declaration: int
    readonly: bool
    private_owner: str


def rename_functions(statements, parameter_declarations, parameter_type, module_scopes, module_exports, entry):
    definitions = defaultdict(list)
    externals = {}

    def collect(node, owner="", private=False):
        if node.name == "SENTENCE":
            collect(next(expression_children(node)), owner)
            return
        if node.name == "MEMBER_VISIBILITY":
            member = next(child for child in expression_children(node) if child.name in {"FUNC", "DIM"})
            collect(member, owner, node.oplist[0] == "private")
            return
        if node.name in {"STRUCTURE", "METHOD_IMPLEMENTATION"}:
            members = (next(child for child in expression_children(node) if child.name == "AREA")
                       if node.name == "STRUCTURE" else node)
            for member in expression_children(members):
                collect(member, node.oplist[0])
            return
        if node.name == "FUNC" and "<" not in node.oplist[1]:
            label = f"{owner}.{node.oplist[1]}" if owner else node.oplist[1]
            definitions[label].append((node, owner, private))
        elif node.name == "EXTERN":
            label = f"{owner}.{node.oplist[1]}" if owner else node.oplist[1]
            externals[label] = node

    for statement in statements:
        collect(statement)

    groups = {}
    renamed = {}
    for name, declarations in definitions.items():
        if len(declarations) < 2:
            continue
        if name in externals:
            raise InferenceError(f"duplicate function marker @{name}", externals[name].offset)
        signatures = set()
        candidates = []
        facts = [(node, owner, private, tuple(map(parameter_type, parameter_declarations(node))),
                  "$CONST_METHOD$" in node.rule) for node, owner, private in declarations]
        preserved = None
        if name == entry or name.endswith(".close"):
            zero_parameters = [(readonly, index) for index, (_, _, _, parameters, readonly) in enumerate(facts)
                               if not parameters]
            preserved = min(zero_parameters)[1] if zero_parameters else None
        if name == entry and preserved is None:
            raise InferenceError("an overloaded entry function requires a zero-argument declaration",
                                 declarations[0][0].offset)
        for index, (node, owner, private, parameters, readonly) in enumerate(facts):
            signature = parameters, readonly
            if signature in signatures:
                raise InferenceError(f"duplicate function marker @{name} for the same parameter types", node.offset)
            signatures.add(signature)
            original = node.oplist[1]
            namespace, separator, short_name = original.rpartition("::")
            renamed_name = (original if index == preserved else
                            f"{namespace}{separator}_yc_overload_{short_name}_{index + 1}")
            label = f"{owner}.{renamed_name}" if owner else renamed_name
            children = [[replace(child, oplist=[renamed_name]) if child.name == "FUNCNAME" else child for child in group]
                        for group in node.children]
            renamed[id(node)] = replace(node, oplist=[node.oplist[0], renamed_name, *node.oplist[2:]], children=children)
            declaration = next(child for child in expression_children(node) if child.name == "FUNCNAME")
            candidates.append(Overload(label, module_scopes.get(node.offset, ""), node.offset in module_exports,
                                       declaration.offset, readonly, owner if private else ""))
        groups[name] = tuple(candidates)

    def rewrite(node):
        if node.name == "FUNC":
            return renamed.get(id(node), node)
        if node.name not in {"SENTENCE", "MEMBER_VISIBILITY", "STRUCTURE", "AREA", "METHOD_IMPLEMENTATION"}:
            return node
        children = [[rewrite(child) for child in group] for group in node.children]
        return replace(node, children=children)

    return [rewrite(statement) for statement in statements] if groups else statements, groups


def _argument_rank(argument, parameter, infer, same_function, *, direct=False):
    operand = unwrap_value(argument)
    if is_empty_array_literal(operand):
        # The empty literal has a length but no element type with which to rank slice candidates.
        return 0 if parameter.slice and not parameter.foreign_array else None
    if not parameter.reference and parameter.name == "text" and not parameter.slice and not parameter.dimensions:
        if operand.name == "STRING":
            return 0
    implicit_reference = parameter.reference and parameter.readonly and operand.name in {"VAR", "ARRIDX"}
    explicit_reference = parameter.reference and operand.name == "GETP"
    if parameter.reference and not (implicit_reference or explicit_reference):
        return None
    target = next(expression_children(operand)) if explicit_reference else argument
    if not parameter.reference and parameter.name == "text" and (parameter.slice or parameter.dimensions):
        target = contextual_text_literals(target)
    actual = infer(target)
    if isinstance(kind := resolved_type(actual.name), TypeVariable):
        raise LayoutPending(kind)
    if parameter.function_target or actual.function_target and (
            not direct or parameter.reference or parameter.slice or parameter.foreign_array):
        return (0 if actual.function_target and parameter.function_target
                and same_function(parameter.function_target, actual.function_target) else None)
    if direct and not (parameter.reference or parameter.slice or parameter.foreign_array):
        # A lone ordinary declaration accepts the conversions used by direct calls.
        # Ordinary overload groups keep their existing exact type ranking.
        if parameter.dimensions:
            return None if array_value_error(parameter.name, actual) else 0
        if parameter.name in SCALAR_TYPES:
            return None if scalar_value_error(parameter.name, actual) else 0
    if actual.storage_name != parameter.name:
        return None
    if actual.readonly and not parameter.readonly and (parameter.reference or parameter.slice):
        return None
    if parameter.slice:
        if actual.borrowed or not (actual.is_slice or len(actual.dimensions) == 1):
            return None
        return int(not actual.is_slice) + int(parameter.readonly and not actual.readonly)
    if actual.is_slice or actual.borrowed or actual.dimensions != parameter.dimensions:
        return None
    if operand.name == "STRING":
        return 1
    return int(implicit_reference or parameter.reference and parameter.readonly and not actual.readonly)


def _preferred(left, right):
    left_ranks, left_defaults = left
    right_ranks, right_defaults = right
    if left_ranks == right_ranks:
        return left_defaults < right_defaults
    return all(first <= second for first, second in zip(left_ranks, right_ranks, strict=True))


def _supports_context(parameter):
    return not (parameter.reference or parameter.foreign_array or parameter.slice or parameter.dimensions)


def matches_signature(arguments, signature, names, defaults, offset, infer, same_function, *, direct=False,
                      assume_pending=False):
    required = len(signature) if defaults is None else defaults.required
    if has_named_arguments(arguments):
        try:
            bound = bind_named_arguments(arguments, names, required, offset)
        except NamedArgumentError:
            return False
        supplied = ((argument, signature[index]) for index, argument in bound)
    else:
        if not required <= len(arguments) <= len(signature):
            return False
        supplied = zip(arguments, signature)
    pending = None
    for argument, parameter in supplied:
        try:
            if _argument_rank(argument, parameter, infer, same_function, direct=direct) is None:
                return False
        except LayoutPending as dependency:
            if not direct:
                raise
            pending = pending or dependency
        except ValueError as error:
            if not (direct and _supports_context(parameter) and unresolved_type_arguments(error) is not None):
                raise
    if pending is not None and not assume_pending:
        raise pending
    return True


def choose(name, options, arguments, parameters, names, defaults, module, offset, infer, same_function,
           *, owner=None, readonly=None, expect_argument=None, allow_no_match=False):
    matches = []
    descriptions = []
    binding_errors = []
    literal_errors = []
    call_types = {}
    named = has_named_arguments(arguments)

    def argument_type(expression):
        key = id(expression)
        if key not in call_types:
            call_types[key] = expression, infer(expression)
        return call_types[key][1]

    for candidate in options:
        if candidate.module and candidate.module != module and not candidate.exported:
            continue
        if candidate.private_owner and candidate.private_owner != owner or readonly and not candidate.readonly:
            continue
        signature = parameters[candidate.label]
        layout = defaults.get(candidate.label)
        required = len(signature) if layout is None else layout.required
        description = ", ".join(
            ("const " if parameter.readonly else "") + ("ref " if parameter.reference else "")
            + parameter.name + ("[]" if parameter.slice else "".join(f"[{size}]" for size in parameter.dimensions))
            for parameter in signature
        )
        qualifier = " const" if candidate.readonly else ""
        descriptions.append(f"{name}({description}){qualifier}")
        if named:
            try:
                labels = names.get(candidate.label)
                if labels is None:
                    raise NamedArgumentError("named arguments require a function declaration with parameter names", offset)
                bound = bind_named_arguments(arguments, labels, required, offset)
            except NamedArgumentError as error:
                binding_errors.append(error)
                continue
            supplied = ((argument, signature[index]) for index, argument in bound)
        else:
            if not required <= len(arguments) <= len(signature):
                continue
            supplied = zip(arguments, signature)
        ranks = []
        pending = []
        for argument, parameter in supplied:
            try:
                ranks.append(_argument_rank(argument, parameter, argument_type, same_function))
            except ValueError as error:
                if expect_argument is None or unresolved_type_arguments(error) is None:
                    if (isinstance(error, InferenceError) and (parameter.slice or parameter.dimensions)
                            and unwrap_value(argument).name == "ARRAY_LITERAL"):
                        # Another overload can provide a different type for the same literal.
                        literal_errors.append(error)
                        ranks.append(None)
                        continue
                    raise
                if not _supports_context(parameter):
                    ranks.append(None)
                else:
                    pending.append((argument, parameter))
                    ranks.append(0)
        if None not in ranks:
            if readonly is not None:
                ranks.append(int(candidate.readonly and not readonly))
            matches.append((candidate.label, (tuple(ranks), len(signature) - len(arguments)), pending))

    listed = ", ".join(descriptions)
    suffix = f". Candidates: {listed}" if listed else ""
    if any(pending for _, _, pending in matches):
        # Only infer types that all still-compatible candidates agree on.
        contexts = {tuple((id(argument), parameter.name) for argument, parameter in pending)
                    for _, _, pending in matches}
        if len(contexts) > 1:
            raise InferenceError(f"ambiguous overload for {name!r}; supply explicit type arguments{suffix}", offset)
        pending = matches[0][2]
        for argument, parameter in pending:
            expect_argument(argument, parameter.name)
        if any(_argument_rank(argument, parameter, argument_type, same_function) != 0
               for argument, parameter in pending):
            matches = []

    best = [label for label, rank, _ in matches
            if not any(_preferred(other, rank) for _, other, _ in matches)]
    if len(best) == 1:
        return best[0]
    if not best and allow_no_match:
        return None
    if (binding_errors and len(binding_errors) == len(descriptions)
            and len({error.args[0] for error in binding_errors}) == 1):
        error = binding_errors[0]
        suggestions = tuple(sorted({label for problem in binding_errors for label in problem.suggestions}))
        detail = NamedArgumentError(error.args[0], error.offset, suggestions=suggestions)
        raise InferenceError(str(detail), error.offset)
    if not best and literal_errors:
        raise literal_errors[0]
    reason = "ambiguous overload" if best else "no matching overload"
    raise InferenceError(f"{reason} for {name!r}{suffix}", offset)
