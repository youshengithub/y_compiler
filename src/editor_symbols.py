"""Best-effort source symbols for partially edited Y files."""

from dataclasses import dataclass, replace
from bisect import bisect_right
from pathlib import Path
import re

from .cli import FRONTEND_GRAMMAR, LIBRARY_DIRECTORIES, ROOT
from .editor_positions import line_starts
from .foreign import parse_declaration
from .foreign_types import split_native_parts
from .frontend.call_layout import parameter_names
from .frontend.inference import expression_children, unwrap_value
from .frontend.modules import ModuleGraph, ModuleSources, has_module_context, may_use_modules, module_reader
from .frontend.parser import Compiler, _KEYWORDS
from .frontend.preprocessor import Preprocesser, SourceError, _MULTILINE_TEXT, _UNCLOSED_MULTILINE
from .project import find_project, load_project


KEYWORDS = tuple(sorted(_KEYWORDS | {"as", "borrow", "export", "import", "int", "text"}))
_TYPE_NAMES = {"STRUCTURE", "TEMPLATE_STRUCTURE", "TYPE_ALIAS", "TEMPLATE_ALIAS"}
_FUNCTION_NAMES = {"FUNC", "TEMPLATE_FUNCTION", "EXTERN"}
_DECLARATION_NAMES = _TYPE_NAMES | _FUNCTION_NAMES | {"NAMESPACE", "FOREIGN", "DIM", "LET"}
_LEXICAL = re.compile(
    rf'//[^\r\n]*|/\*[\s\S]*?(?:\*/|$)|{_MULTILINE_TEXT}|{_UNCLOSED_MULTILINE}|'
    r'"(?:\\[^\r\n]|[^"\\\r\n])*(?:"|(?=[\r\n])|$)'
    r"|'(?:\\[^\r\n]|[^'\\\r\n])*(?:'|(?=[\r\n])|$)"
)
_NATIVE_FUNCTION = re.compile(r"extern\s+(?:c|cpp)\s+(\w+)\s+(\w+(?:::\w+)*)")
_DECLARATION = re.compile(
    r"(?<![\w:.])(?:auto\s*\[(?P<unpacked>\s*[A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*\s*)\](?=\s*(?:in\b|=(?!=)))|"
    r"(?:(?P<managed>using)\s+)?"
    r"(?:(?P<readonly>const)\s+(?:ref\s+)?|ref\s+)?"
    r"(?P<kind>[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*(?:\s*<[^;{}\n]+>)?)"
    r"[ \t]+(?P<name>[A-Za-z_]\w*)(?=[ \t]*[=;,\[)]|\s+in\b))"
)
_CONSTRUCTOR = re.compile(r"[ \t]*=[ \t]*([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)[ \t]*(?:<[^()\n]+>)?\(")
_FUNCTION_INITIALIZER = re.compile(
    r"[ \t]*=[ \t]*&[ \t]*([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)(?:[ \t]*(<[^;{}\n]+>))?[ \t]*(?=;)"
)
_BODY_START = re.compile(r"\s*(?:const\s*)?\{")
_CONDITIONAL_LET = re.compile(r"\b(?P<statement>if|guard)\s+(?P<let>let)\s+[A-Za-z]\w*\s*=")
_CONDITIONAL_BLOCK = re.compile(r"[;{}]")
_COMPREHENSION_LOOP = re.compile(
    r"\bfor(?:\s+(?P<single>[A-Za-z]\w*)\s+|"
    r"\s*\[(?P<unpacked>\s*[A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*\s*)\]\s*)in\b"
)
_COMPREHENSION_TOKENS = re.compile(r"[\[\]]|\b(?:for|if)\b")


@dataclass(frozen=True, slots=True)
class Symbol:
    name: str
    kind: int
    detail: str
    position: tuple | None = None
    owner: str = ""
    value_type: str = ""
    parameters: tuple[str, ...] = ()
    container: str = ""
    extent: tuple | None = None
    private: bool = False
    function_reference: str = ""
    template_parameters: tuple[tuple[str, str], ...] = ()
    receiver_type_only: bool = False
    managed: bool = False
    overloads: tuple["Symbol", ...] = ()
    named_parameters: tuple[str, ...] = ()
    format_template: bool = False
    readonly: bool = False
    generic: bool = False


def _mask(match):
    return "".join(character if character in "\r\n" else " " for character in match[0])


def mask_literals(text):
    return _LEXICAL.sub(_mask, text)


def _declared_node(node):
    if node.name == "SENTENCE":
        node = next(expression_children(node), node)
    if node.name == "MODULE_EXPORT":
        node = next(child for child in expression_children(node) if child.name != "EMPTY")
    return node


def _body(node):
    area = next((child for child in expression_children(node) if child.name == "AREA"), None)
    return () if area is None else expression_children(area)


def _template_parameters(arguments):
    if not arguments:
        return ()
    try:
        declarations = (part.partition("=") for part in split_native_parts(arguments.removesuffix(">"), ","))
        return tuple((parameter.partition(":")[0], default) for parameter, _, default in declarations)
    except ValueError:
        return ()


def source_symbols(text, source, include_dirs=(), *, overlays=None, included_files=None, declarations_only=False):
    preprocessor = Preprocesser(include_dirs=include_dirs, warning_handler=lambda *_: None, overlays=overlays)
    preprocessor.set_lib_dirs(LIBRARY_DIRECTORIES)
    try:
        normalized = preprocessor.process(text, source_path=source, track_locations=True)
        compiler = Compiler(trace=None)
        compiler.construct_componets(str(ROOT / FRONTEND_GRAMMAR))
        project = None
        use_modules = False
        if may_use_modules(normalized):
            if (manifest := find_project(source)) is not None:
                project = load_project(manifest)
            use_modules = has_module_context(project, normalized)
        valid, statements = compiler.ana2(normalized, module_syntax=use_modules)
        if use_modules and not declarations_only:
            reader = module_reader(LIBRARY_DIRECTORIES, include_dirs, overlays=overlays)
            graph = ModuleGraph(project, LIBRARY_DIRECTORIES[0], compiler, reader)
            try:
                sources = graph.prepare(Path(source).resolve(), normalized, preprocessor, statements, editor=True)
            except SourceError:
                pass  # Keep any declarations that were recognized in the current buffer.
            else:
                preprocessor = sources
                normalized, statements = sources.text, sources.editor_statements
    except (ValueError, OSError, RecursionError):
        return ()
    finally:
        if included_files is not None:
            included_files.update(preprocessor.included_files)
    return syntax_symbols(compiler, preprocessor, normalized, valid, statements, declarations_only=declarations_only)


def syntax_symbols(compiler, preprocessor, normalized, valid, statements, *, declarations_only=False):
    """Collect editor symbols from a parse before lowering transforms its nodes."""
    if declarations_only:
        foreign_types = {"FOREIGN_RECORD", "FOREIGN_OPTIONAL", "FOREIGN_TUPLE", "FOREIGN_VARIANT",
                         "FOREIGN_EXPECTED", "FOREIGN_CALLBACK", "FOREIGN_POINTER", "FOREIGN_SCALAR"}
        if not valid or any(_declared_node(item).name not in _DECLARATION_NAMES | foreign_types for item in statements):
            return ()
    paths = {}
    variadics = getattr(preprocessor, "editor_variadics", {})

    def source_location(offset):
        result = preprocessor.source_location(normalized, offset)
        if result is None or result[0] is None or result[2] is None:
            return None
        path, line, column = result
        if path not in paths:
            paths[path] = Path(path).resolve()
        return paths[path], line, column

    def type_name(node, kind):
        if isinstance(preprocessor, ModuleSources) and node.offset is not None and kind:
            return preprocessor.editor_type_name(kind, node.offset)
        return kind

    def walk(nodes, prefix="", owner=""):
        for statement in nodes:
            node = _declared_node(statement)
            name = node.name
            private = False
            if name == "MEMBER_VISIBILITY":
                private = node.oplist[0] == "private"
                node = next(child for child in expression_children(node) if child.name in _FUNCTION_NAMES | {"DIM"})
                name = node.name
            if name not in _DECLARATION_NAMES:
                continue
            container = owner or prefix.removesuffix("::")
            extent = bounds(node)
            if name == "NAMESPACE":
                namespace = prefix + node.oplist[0]
                yield Symbol(namespace, 9, "namespace", location(node, node.oplist[0]),
                             container=container, extent=extent)
                yield from walk(_body(node), namespace + "::")
            elif name in _TYPE_NAMES:
                label, _, template = node.oplist[0].partition("<")
                qualified = prefix + label
                kind = node.oplist[1] if name in {"TYPE_ALIAS", "TEMPLATE_ALIAS"} else ""
                yield Symbol(qualified, 7, node.source.partition("{")[0], location(node, label),
                             value_type=type_name(node, kind),
                             container=container, extent=extent, private=private,
                             template_parameters=_template_parameters(template))
                if name in {"STRUCTURE", "TEMPLATE_STRUCTURE"}:
                    yield from walk(_body(node), owner=qualified)
            elif name in _FUNCTION_NAMES:
                label, _, template = node.oplist[1].partition("<")
                detail = node.source.partition("{")[0].rstrip("; ")
                readonly = "$CONST_METHOD$" in node.rule
                declarations = compiler._parameter_declarations(node)
                parameters = tuple(parameter.source for parameter in declarations)
                if variadic := variadics.get(node.offset):
                    parameters += (variadic,)
                    detail = f"{detail.partition('(')[0]}({', '.join(parameters)})"
                if readonly:
                    detail = detail.removesuffix("const").rstrip() + " const"
                generics = _template_parameters(template) if name == "TEMPLATE_FUNCTION" else ()
                yield Symbol(label if owner else prefix + label, 2 if owner else 3, detail, location(node, label),
                             owner, type_name(node, node.oplist[0]), parameters, container, extent, private,
                             template_parameters=generics, named_parameters=parameter_names(declarations),
                             format_template=bool(variadic), readonly=readonly,
                             generic=name == "TEMPLATE_FUNCTION" or any(parameter.oplist[0] == "auto"
                                                                      for parameter in declarations))
            elif name == "FOREIGN" and (match := _NATIVE_FUNCTION.match(node.source)):
                label = match[2]
                parameters = node.source.partition("(")[2].partition(")")[0]
                try:
                    names = parse_declaration(node.source).argument_names
                except ValueError:
                    names = ()
                yield Symbol(prefix + label, 3, node.source.rstrip(";"), location(node, label),
                             value_type=match[1],
                             parameters=tuple(parameter.strip() for parameter in parameters.split(",") if parameter.strip()),
                             container=container, extent=extent, private=private, named_parameters=names)
            elif name in {"DIM", "LET"}:
                kind, token = node.oplist[:2] if name == "DIM" else ("let", node.oplist[0])
                label = token.partition("[")[0]
                reference = ""
                if kind == "auto" and node.rule.endswith("=$VALUE$"):
                    value = unwrap_value(node.children[-1][0])
                    if value.name == "GETP" and value.rule in {"&$VAR$", "&$SCOPED_NAME$", "&$GENERIC_TYPE$"}:
                        reference = value.oplist[0]
                yield Symbol(label if owner else prefix + label, 5 if owner else 6,
                             f"{kind} {label}", location(node, label), owner, type_name(node, kind),
                             container=container, extent=extent, private=private, function_reference=reference,
                             readonly=node.rule.startswith(("$CONST_REF_TYPE$", "$CONST_SLICE_TYPE$")))

    def location(node, name):
        if node.offset is None:
            return None
        for child in expression_children(node):
            if child.name in {"FUNCNAME", "TEMPLATE_SPEC", "TOKEN", "SLICE_NAME"} and child.source.startswith(name):
                return source_location(child.offset)
        match = re.search(r"\b" + re.escape(name) + r"\b", node.source)
        return source_location(node.offset + (match.start() if match else 0))

    def bounds(node):
        if node.offset is None or not node.source:
            return None
        start = source_location(node.offset)
        end = source_location(node.offset + len(node.source) - 1)
        if start and end and start[0] == end[0]:
            return start, (end[0], end[1], end[2] + 1)
        return None

    symbols = tuple(walk(statements))
    if isinstance(preprocessor, ModuleSources):
        receivers = (replace(symbol, receiver_type_only=True)
                     for symbol in walk(preprocessor.editor_hidden_types) if symbol.kind != 9)
        symbols += tuple(receivers)
    return symbols


def _function_initializer(fragment, offset):
    if match := _FUNCTION_INITIALIZER.match(fragment, offset):
        return match[1] + (match[2] or "")
    return ""


def substitute_types(source, types):
    return re.sub(r"\b[A-Za-z_]\w*\b", lambda token: types.get(token[0], token[0]), source) if types else source


def template_bindings(parameters, arguments):
    try:
        explicit = split_native_parts(arguments, ",") if arguments else ()
    except ValueError:
        explicit = ()
    types = {}

    for index, (parameter, default) in enumerate(parameters):
        argument = explicit[index] if index < len(explicit) else substitute_types(default, types)
        if argument:
            types[parameter] = argument.strip()
    return types


def function_value_signature(symbol, label, reference):
    types = template_bindings(symbol.template_parameters, reference.partition("<")[2].removesuffix(">"))
    parameters = tuple(substitute_types(parameter.partition("=")[0].strip(), types) for parameter in symbol.parameters)
    return f"{substitute_types(symbol.value_type, types)} {label}({', '.join(parameters)})", parameters


class LocalSymbols:
    """Index lexical declarations once for a version of an editor buffer."""

    def __init__(self, text, source, *, starts=None):
        self.masked = mask_literals(text)
        self.lines = line_starts(text) if starts is None else starts
        events = [(match.start(), match[0]) for match in re.finditer(r"[{}()]", self.masked)]
        scope_ends = {}
        parameter_scopes = {}
        braces = []
        parentheses = []
        for offset, token in events:
            if token == "{":
                braces.append(offset)
            elif token == "}" and braces:
                scope_ends[braces.pop()] = offset
            elif token == "(":
                parentheses.append(offset)
            elif token == ")" and parentheses:
                opening = parentheses.pop()
                if body := _BODY_START.match(self.masked, offset + 1):
                    parameter_scopes[opening] = body.end() - 1
        braces.clear()
        parentheses.clear()
        cursor = 0
        self.declarations = []
        self.by_name = {}
        conditional_lets = {match.start("let"): match["statement"] for match in _CONDITIONAL_LET.finditer(self.masked)}
        for declaration in _DECLARATION.finditer(self.masked):
            while cursor < len(events) and events[cursor][0] < declaration.start():
                offset, token = events[cursor]
                if token == "{":
                    braces.append(offset)
                elif token == "}" and braces:
                    braces.pop()
                elif token == "(":
                    parentheses.append(offset)
                elif token == ")" and parentheses:
                    parentheses.pop()
                cursor += 1
            scope = braces[-1] if braces else -1
            if parentheses:
                if (body := parameter_scopes.get(parentheses[-1])) is None:
                    continue
                scope = body
            visible = max(declaration.end() + 1, scope + 1)
            end = scope_ends.get(scope, len(text))
            if names := declaration["unpacked"]:
                for item in re.finditer(r"[A-Za-z_]\w*", names):
                    name = item[0]
                    if name != "_":
                        self._add(name, "auto", declaration.start("unpacked") + item.start(), source, visible, end)
                continue
            kind, name = declaration["kind"], declaration["name"]
            if kind in _KEYWORDS and kind not in {"auto", "let", "bool", "int", "real", "double"}:
                continue
            reference = ""
            conditional = conditional_lets.get(declaration.start("kind"))
            if conditional:
                boundary = _CONDITIONAL_BLOCK.search(self.masked, declaration.end())
                if boundary is None or boundary[0] != "{":
                    continue
                opening = boundary.start()
                closing = scope_ends.get(opening, len(text))
                if conditional == "if":
                    visible, end = opening + 1, closing
                else:
                    visible = closing + 1
                kind = "auto"
            elif kind in {"auto", "let"}:
                if constructor := _CONSTRUCTOR.match(self.masked, declaration.end()):
                    kind = constructor[1]
                else:
                    reference = _function_initializer(self.masked, declaration.end())
            self._add(name, kind, declaration.start("name"), source, visible, end, reference,
                      managed=declaration["kind"] == "auto" and declaration["managed"] is not None,
                      readonly=conditional is not None or declaration["readonly"] is not None)
        self._index_comprehensions(source)

    def _index_comprehensions(self, source):
        binders = {match.start(): match for match in _COMPREHENSION_LOOP.finditer(self.masked)}
        if not binders:
            return

        def add_bindings(scope, end):
            start, binding, guard = scope
            if binding is None:
                return
            name_group = "single" if binding["single"] else "unpacked"
            for item in re.finditer(r"[A-Za-z_]\w*", binding[name_group]):
                if item[0] == "_":
                    continue
                declaration = binding.start(name_group) + item.start()
                self._add(item[0], "auto", declaration, source, start + 1, binding.end() - 1)
                if guard is not None:
                    self._add(item[0], "auto", declaration, source, guard, end)

        scopes = []
        for token in _COMPREHENSION_TOKENS.finditer(self.masked):
            offset = token.start()
            if token[0] == "[":
                scopes.append((offset, None, None))
            elif scopes:
                if token[0] == "]":
                    add_bindings(scopes.pop(), offset)
                else:
                    start, binding, guard = scopes[-1]
                    if token[0] == "for" and offset in binders:
                        scopes[-1] = start, binders[offset], None
                    elif token[0] == "if" and binding is not None and guard is None:
                        scopes[-1] = start, binding, offset
        for scope in reversed(scopes):
            add_bindings(scope, len(self.masked))

    def _add(self, name, kind, start, source, visible, end, reference="", *, managed=False, readonly=False):
        line = bisect_right(self.lines, start)
        column = start - self.lines[line - 1] + 1
        symbol = Symbol(name, 6, f"{kind} {name}", (source, line, column), value_type=kind,
                        function_reference=reference, managed=managed, readonly=readonly)
        entry = visible, end, symbol
        self.declarations.append(entry)
        self.by_name.setdefault(name, []).append(entry)

    def visible(self, offset, name=None):
        entries = self.declarations if name is None else self.by_name.get(name, ())
        return tuple(symbol for start, end, symbol in entries if start <= offset <= end)
