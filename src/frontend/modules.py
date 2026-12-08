"""Resolve module imports before sending the combined program to the existing backends."""

from bisect import bisect_right
from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path
import re
from sys import getsizeof
from threading import Lock

from ..foreign_types import split_native_parts
from .inference import call_arguments, expression_children, qualified_name
from .parser import MODULE_REFERENCE_NODES, ModuleReference, check_cancelled
from .preprocessor import Preprocesser, SourceError, read_utf8_source
from .tokens import ASTNode


_IMPORT = re.compile(
    r'import\s*(?:"(?P<package>[A-Za-z][A-Za-z0-9_.-]*)"::)?'
    r'(?P<module>[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*)'
    r'(?:\s+as\s+(?P<alias>[A-Za-z][A-Za-z0-9_]*))?;'
)
_DIRECTIVE = re.compile(r'(?<![\w:])(?:import(?=\s|\")|export(?=\s))')
_QUALIFIED = re.compile(r"(?<![A-Za-z0-9_:.])([A-Za-z][A-Za-z0-9_]*)::([A-Za-z][A-Za-z0-9_]*)")
_INTERNAL_SCOPE = re.compile(r"(?<![A-Za-z0-9_])(_yc_module_[0-9]+)::")
_MODULE_DIRECTIVES = frozenset(("MODULE_IMPORT", "MODULE_EXPORT", "MODULE_REEXPORT", "MODULE_EXTENSION"))
_EXTENSION = re.compile(r"use\s+extension\s+(\w+)::(\w+)(?:\s+as\s+(\w+))?;")
_REEXPORT = re.compile(r"export\s+use\s+(\w+)::(\w+)(?:\s+as\s+(\w+))?;")
_EXPORTED_TYPES = frozenset(("STRUCTURE", "TEMPLATE_STRUCTURE", "TYPE_ALIAS", "TEMPLATE_ALIAS"))
_RUNTIME_EXPRESSIONS = frozenset(("CALL", "RESULT_ACCESS", "IN", "DEREF"))
_STANDARD_MODULES = {"std.args": "std_args.y", "std.bytes": "std_bytes.y",
                     "std.bigint": "std_bigint.y", "std.binary": "std_binary.y", "std.collections": "std_collections.y",
                     "std.csv": "std_csv.y", "std.encoding": "std_encoding.y", "std.fs": "std_fs.y",
                     "std.hash": "std_hash.y",
                     "std.sets": "std_sets.y",
                     "std.decimal": "std_decimal.y", "std.random": "std_random.y", "std.process": "std_process.y", "std.http": "std_http.y", "std.task": "std_task.y",
                     "std.io": "std_io.y", "std.iter": "std_iter.y", "std.json": "std_json.y", "std.math": "std_math.y",
                     "std.option": "std_option.y", "std.result": "std_result.y", "std.text": "std_text.y",
                     "std.time": "std_time.y", "std.unicode": "std_unicode.y", "std.zoneinfo": "std_zoneinfo.y"}
_STANDARD_OWNER = "_standard"
_STANDARD_ALIASES = {name.rsplit(".", 1)[1]: name for name in _STANDARD_MODULES}
_STANDARD_CALLS = {
    "println": "std.io", "range": "std.iter", "set": "std.sets",
    "list": "std.collections", "dict": "std.collections", "pair": "std.collections", "triple": "std.collections",
    "split": "std.collections", "sorted": "std.collections", "records": "std.collections", "zip": "std.collections",
    "splitlines": "std.collections",
    "counter": "std.collections", "defaultdict": "std.collections", "text_groups": "std.collections", "path": "std.fs",
    "sum": "std.math", "min": "std.math", "max": "std.math",
    "any": "std.iter", "all": "std.iter",
}
_EMPTY_COLLECTION_FACTORIES = frozenset(("list", "dict"))
_STANDARD_GENERIC_CALLS = frozenset((
    "list", "dict", "pair", "triple", "sorted", "records", "zip", "defaultdict", "sum", "min", "max",
))
_STANDARD_USE = re.compile(
    r"(?<![A-Za-z0-9_.:])(?:(?:" + "|".join(_STANDARD_CALLS) + r")\s*\(|(?:"
    + "|".join(sorted(_STANDARD_GENERIC_CALLS)) + r")\s*<|(?:"
    + "|".join(_STANDARD_ALIASES) + r")::)"
)
_STANDARD_SYNTAX_HINT = re.compile(
    r'\bfor(?:\s+[A-Za-z][A-Za-z0-9_]*\s+|\s*\[[^\[\]]+\]\s*)in\b|=\s*\{|(?<!\w)f"|\bdata\s+class\b'
)
_STANDARD_FORMATTERS = {
    "std.text": ("format", "formatted", "TFORMAT"),
    "std.io": ("print_format", "formatted_output", "TFOUT"),
}


class _ModuleSyntaxCache:
    def __init__(self, *, max_bytes=16 * 1024 * 1024, max_entries=64):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.entries = OrderedDict()
        self.weight = 0
        self.lock = Lock()

    def get(self, key):
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key][0]
        return None

    def add(self, key, statements):
        size = getsizeof(key[1]) + getsizeof(statements)
        pending = list(statements)
        while pending and size <= self.max_bytes:
            node = pending.pop()
            size += sum(map(getsizeof, (node, node.source, node.oplist, node.children)))
            size += sum(map(getsizeof, node.oplist))
            for group in node.children:
                size += getsizeof(group)
                pending.extend(group)
        if size > self.max_bytes:
            return
        with self.lock:
            if key in self.entries:
                return
            self.entries[key] = statements, size
            self.weight += size
            while self.weight > self.max_bytes or len(self.entries) > self.max_entries:
                _, (_, removed) = self.entries.popitem(last=False)
                self.weight -= removed


_MODULE_SYNTAX = _ModuleSyntaxCache()


def _parse_module(compiler, text):
    check_cancelled(compiler.cancelled)
    key = compiler.grammar_identity, text
    cacheable = compiler.trace is None and compiler.grammar_identity is not None and not compiler.track_parse_matches
    if cacheable and (statements := _MODULE_SYNTAX.get(key)) is not None:
        compiler.syntax_position = None
        compiler.syntax_diagnostic = ""
        return True, statements

    valid, statements = compiler.ana2(text, module_syntax=True)
    if valid and cacheable:
        statements = tuple(statements)
        _MODULE_SYNTAX.add(key, statements)
    return valid, statements


def display_module_names(message, names):
    def replacement(match):
        name = names.get(match[1])
        if name is None:
            return match[0]
        return f"{name}::" if name else ""

    return _INTERNAL_SCOPE.sub(replacement, message)


def may_use_modules(text):
    return (_DIRECTIVE.search(text) is not None or _STANDARD_USE.search(text) is not None
            or _STANDARD_SYNTAX_HINT.search(text) is not None)


def has_module_context(project, text):
    return ("import std." in text or _STANDARD_USE.search(text) is not None
            or _STANDARD_SYNTAX_HINT.search(text) is not None or project is not None and (
        bool(project.modules) or any(library.modules for library in project.libraries)
    ))


def _visible_modules(project, libraries, standard_directory, owner):
    yield _STANDARD_OWNER, {name: standard_directory / file for name, file in _STANDARD_MODULES.items()}
    if project is None or owner == _STANDARD_OWNER:
        return
    if owner is None:
        yield None, project.modules
        dependencies = project.direct_dependencies
    else:
        library = libraries[owner]
        yield owner, library.modules
        dependencies = library.dependencies
    for name in dependencies:
        yield name, libraries[name].modules


def available_modules(project, standard_directory, package=None):
    libraries = {library.name: library for library in project.libraries} if project else {}
    names = set()
    for owner, modules in _visible_modules(project, libraries, standard_directory, None):
        if package is None or owner == package:
            names.update(modules)
    return names


def module_reader(library_directories, include_dirs, *, strict_includes=False, warning_handler=None, overlays=None):
    edited = {Path(path).resolve(): value for path, value in (overlays or {}).items()}

    def read(path, library):
        directories = (*library.include_dirs, *include_dirs) if library is not None else include_dirs
        processor = Preprocesser(strict_includes=strict_includes, include_dirs=directories,
                                 warning_handler=warning_handler, overlays=overlays)
        processor.set_lib_dirs(library_directories)
        original = edited[path] if path in edited else read_utf8_source(path)
        return processor.process(original, source_path=path, track_locations=True), processor

    return read


def _declaration(statement):
    return next(expression_children(statement)) if statement.name == "SENTENCE" else statement


def _exports(statements):
    exports = {}
    for statement in statements:
        item = _declaration(statement)
        if item.name != "MODULE_EXPORT":
            continue
        declaration = next(child for child in expression_children(item) if child.name != "EMPTY")
        index = 1 if declaration.name in {"DIM", "FUNC", "GENERATOR", "TEMPLATE_FUNCTION"} else 0
        name = re.split(r"[<\[]", declaration.oplist[index], maxsplit=1)[0]
        exports.setdefault(name, []).append(declaration)
    return exports


@dataclass(slots=True)
class _Source:
    path: Path
    name: str
    owner: str | None
    namespace: str
    text: str
    preprocessor: Preprocesser
    statements: list
    exports: dict = field(default_factory=dict)
    imports: dict = field(default_factory=dict)
    reexports: dict = field(default_factory=dict)
    extensions: dict = field(default_factory=dict)
    standard_calls: dict = field(default_factory=dict)
    legacy_println: str | None = None

    def exported_target(self, name):
        return self.reexports.get(name, (self, name))

    def has_export(self, name):
        return name in self.exports or name in self.reexports

    def public_declarations(self):
        return (node for declarations in self.exports.values() for node in declarations)

    def error(self, offset, detail):
        location = self.preprocessor.source_location(self.text, offset)
        return SourceError(*(location or (self.path, 1, None)), detail)


class ModuleSources:
    """Map a program-wide position back to the module that supplied it."""

    def __init__(self, sources):
        self.sources = []
        self.offsets = []
        self.included_files = set()
        self.native_headers = {}
        self.native_constants = {}
        self.scopes = {}
        self.exports = set()
        self.standard_calls = {}
        self.extension_routes = {}
        base = 0
        for source in sources:
            self.sources.append(source)
            self.offsets.append(base)
            self.included_files.update(source.preprocessor.included_files)
            self.native_headers.update(source.preprocessor.native_headers)
            self.native_constants.update(source.preprocessor.native_constants)
            for offset, target in source.standard_calls.items():
                legacy = source.legacy_println if target.endswith("::println") else None
                self.standard_calls[base + offset] = target, legacy
            self.extension_routes[base] = source.extensions
            base += len(source.text) + 1
        self.text = "\n".join(source.text for source in sources)
        counts = Counter(source.name for source in self.sources)
        aliases = self.sources[-1].imports
        self.module_names = {
            source.namespace: (
                f"{source.owner}::{source.name}" if source.owner else f"project.{source.name}"
            ) if counts[source.name] > 1 or source.name in aliases and aliases[source.name] is not source else source.name
            for source in self.sources if source.namespace
        }
        self.entry_names = self.names_for(self.sources[-1])

    def import_routes(self):
        return [(source.namespace, sorted((alias, target.namespace) for alias, target in source.imports.items()),
                 sorted(source.standard_calls.items()), source.legacy_println)
                for source in self.sources]

    def source_location(self, _normalized, offset):
        index = bisect_right(self.offsets, offset) - 1
        if index < 0:
            return None
        source = self.sources[index]
        return source.preprocessor.source_location(source.text, offset - self.offsets[index])

    def names_for(self, source):
        names = self.module_names.copy()
        names.update((target.namespace, alias) for alias, target in source.imports.items())
        if source.namespace:
            names[source.namespace] = ""
        return names

    def display_names(self, message, offset, *, entry_scope=False):
        index = bisect_right(self.offsets, offset) - 1
        if index < 0:
            return message
        source = self.sources[index]
        names = self.entry_names if entry_scope else self.names_for(source)
        if not entry_scope and (spelling := _QUALIFIED.match(source.text, offset - self.offsets[index])):
            alias = spelling[1]
            if alias in source.imports:
                names[source.imports[alias].namespace] = alias

        return display_module_names(message, names)

    def editor_type_name(self, kind, offset):
        index = bisect_right(self.offsets, offset) - 1
        if index < 0 or index == len(self.sources) - 1:
            return kind
        imports = self.sources[index].imports
        names = self.entry_names

        def replacement(match):
            target = imports.get(match[1])
            if target is None:
                return match[0]
            alias = names[target.namespace]
            return f"{alias}::{match[2]}" if alias else match[2]

        return _QUALIFIED.sub(replacement, kind)

    def statement_locations(self, normalized, offsets):
        locations = {}
        for offset in offsets:
            if origin := self.source_location(normalized, offset):
                path, line, _ = origin
                locations[offset] = str(path), line
        return locations


class ModuleGraph:
    def __init__(self, project, standard_directory, compiler, read_module):
        self.project = project
        self.standard_directory = standard_directory
        self.compiler = compiler
        self.read_module = read_module
        self.libraries = {library.name: library for library in project.libraries} if project else {}
        self.loaded = {}
        self.active = []
        self.order = []

    def targets(self, owner, module, package):
        for name, modules in _visible_modules(self.project, self.libraries, self.standard_directory, owner):
            if package is None or package == name:
                if path := modules.get(module):
                    yield name, path

    def load_target(self, source, module, owner, path, offset):
        key = owner, path
        target = self.loaded.get(key)
        if target is not None:
            if any(target is active for active in self.active):
                chain = " -> ".join(item.name for item in (*self.active, target))
                raise source.error(offset, f"cyclic module import: {chain}")
            return target
        try:
            text, preprocessor = self.read_module(path, self.libraries.get(owner))
        except OSError as error:
            raise source.error(offset, f"could not load module {module!r}: {error}") from error
        valid, statements = _parse_module(self.compiler, text)
        target = _Source(path, module, owner, f"_yc_module_{len(self.loaded)}", text, preprocessor, statements)
        if not valid:
            raise target.error(self.compiler.syntax_position, "invalid syntax in imported module")
        target.exports = _exports(statements)
        self.loaded[key] = target
        self.visit(target)
        return target

    def load_standard_defaults(self, source):
        if not (_STANDARD_USE.search(source.text) or _STANDARD_SYNTAX_HINT.search(source.text)):
            return
        aliases, calls = {}, {}
        local_namespaces = set()
        local_calls = set()
        scoped_generics = set()
        typed_calls = {}
        collection_literal = None
        interpolation = None
        declarations = [(statement, "") for statement in reversed(source.statements)]
        while declarations:
            statement, namespace = declarations.pop()
            declaration = _declaration(statement)
            if declaration.name == "MODULE_EXPORT":
                declaration = next(child for child in expression_children(declaration) if child.name != "EMPTY")
            if declaration.name == "NAMESPACE":
                scope = namespace + declaration.oplist[0] + "::"
                body = next(child for child in expression_children(declaration) if child.name == "AREA")
                declarations.extend((child, scope) for child in reversed(tuple(expression_children(body))))
                continue
            if declaration.name in {"FUNC", "GENERATOR", "TEMPLATE_FUNCTION", "EXTERN"}:
                name = declaration.oplist[1].partition("<")[0]
                if name == "println" and not namespace:
                    origin = source.preprocessor.source_location(source.text, declaration.offset)
                    if origin is not None and Path(origin[0]) == self.standard_directory / "stdio.y":
                        source.legacy_println = f"{source.namespace}::println" if source.namespace else "println"
                        continue
                if not namespace:
                    local_calls.add(name)
            elif declaration.name in _EXPORTED_TYPES:
                name = declaration.oplist[0].partition("<")[0]
                if not namespace and declaration.name in {"STRUCTURE", "TEMPLATE_STRUCTURE"}:
                    local_calls.add(name)
            else:
                continue
            if name in _STANDARD_GENERIC_CALLS:
                scoped_generics.add(namespace + name)

        pending = [(node, False, "") for node in reversed(source.statements)]
        while pending:
            check_cancelled(self.compiler.cancelled)
            node, method_target, namespace = pending.pop()
            if node.name == "NAMESPACE":
                local_namespaces.add(node.oplist[0].partition("::")[0])
                namespace += node.oplist[0] + "::"
            elif node.name == "FOREIGN":
                local_namespaces.update(match[1] for match in _QUALIFIED.finditer(node.source))
            elif node.name in {"LIST_COMPREHENSION", "DICT_LITERAL"}:
                collection_literal = node.offset
            elif node.name == "INTERPOLATED_TEXT":
                interpolation = node.offset
            member_call = node.name == "CALL" and node.rule == "$TOKEN$.$CALL$"
            if node.name == "CALL" and not (method_target or member_call):
                name = node.oplist[0]
                if name in _STANDARD_CALLS:
                    if (name != "println" or source.legacy_println is None
                            or any(child.name == "ARG" for child in expression_children(node))):
                        calls[node.offset] = name
                elif node.rule.startswith("$GENERIC_TYPE$") and name.partition("<")[0] in _STANDARD_GENERIC_CALLS:
                    typed_calls[node.offset] = name.partition("<")[0], namespace.removesuffix("::")
            if node.name in MODULE_REFERENCE_NODES and node.oplist:
                for match in _QUALIFIED.finditer(node.oplist[0]):
                    if match[1] in _STANDARD_ALIASES:
                        aliases.setdefault(match[1], node.offset)
            pending.extend((child, member_call and child.name == "CALL", namespace)
                           for child in reversed(tuple(expression_children(node))))

        def standard(module, offset):
            path = self.standard_directory / _STANDARD_MODULES[module]
            return self.load_target(source, module, _STANDARD_OWNER, path, offset)

        for alias, offset in aliases.items():
            if alias not in source.imports and alias not in local_namespaces:
                source.imports[alias] = standard(_STANDARD_ALIASES[alias], offset)
        for offset, (name, namespace) in typed_calls.items():
            if qualified_name(name, namespace, scoped_generics) not in scoped_generics:
                calls[offset] = name
        for offset, name in calls.items():
            if name not in local_calls:
                target = standard(_STANDARD_CALLS[name], offset)
                source.standard_calls[offset] = f"{target.namespace}::{name}"
        if collection_literal is not None:
            standard("std.collections", collection_literal)
        if interpolation is not None:
            standard("std.text", interpolation)

    def visit(self, source):
        self.active.append(source)
        for statement in source.statements:
            check_cancelled(self.compiler.cancelled)
            directive = _declaration(statement)
            if directive.name != "MODULE_IMPORT":
                continue
            found = _IMPORT.fullmatch(directive.source)
            package, module, alias = found.group("package", "module", "alias")
            alias = alias or module.rsplit(".", 1)[-1]
            if alias in source.imports:
                raise source.error(directive.offset, f"duplicate module alias {alias!r}")
            targets = list(self.targets(source.owner, module, package))
            if not targets:
                raise source.error(directive.offset, f"module {module!r} is not available in this project")
            if len(targets) > 1:
                owners = ", ".join(owner or "this project" for owner, _ in targets)
                raise source.error(directive.offset, f"module {module!r} is ambiguous between {owners}")
            owner, path = targets[0]
            source.imports[alias] = self.load_target(source, module, owner, path, directive.offset)
        if source.owner != _STANDARD_OWNER:
            self.load_standard_defaults(source)
        for statement in source.statements:
            directive = _declaration(statement)
            if directive.name == "MODULE_EXTENSION":
                alias, name, method = _EXTENSION.fullmatch(directive.source).groups()
                target = source.imports.get(alias)
                if target is None or not target.has_export(name):
                    raise source.error(directive.offset, f"extension {alias}::{name} is not an exported function")
                origin, original = target.exported_target(name)
                if any(node.name != "FUNC" for node in origin.exports[original]):
                    raise source.error(directive.offset, "an extension requires an exported non-template function")
                method = method or name
                if method in source.extensions:
                    raise source.error(directive.offset, f"duplicate extension method {method!r}")
                source.extensions[method] = f"{origin.namespace}::{original}"
                continue
            if directive.name != "MODULE_REEXPORT":
                continue
            if not source.namespace:
                raise source.error(directive.offset, "export use requires a module")
            alias, name, exported = _REEXPORT.fullmatch(directive.source).groups()
            target = source.imports.get(alias)
            if target is None:
                raise source.error(directive.offset, f"unknown import alias {alias!r} in export use")
            if not target.has_export(name):
                raise source.error(directive.offset, f"module {alias!r} does not export {name!r}")
            exported = exported or name
            if source.has_export(exported):
                raise source.error(directive.offset, f"duplicate export {exported!r}")
            source.reexports[exported] = target.exported_target(name)
        self.active.pop()
        self.order.append(source)

    def prepare(self, path, text, preprocessor, statements, *, editor=False):
        module = (next((name for name, value in self.project.modules.items() if value == path), None)
                  if self.project is not None else None)
        namespace = "_yc_module_0" if module is not None else ""
        entry = _Source(path, module or path.name, None, namespace, text, preprocessor, statements,
                        exports=_exports(statements))
        self.loaded[None, path] = entry
        self.visit(entry)
        sources = ModuleSources(self.order)
        if editor:
            positions = {id(source): base for source, base in zip(sources.sources, sources.offsets, strict=True)}
            sources.editor_statements = [_shift(node, positions[id(entry)]) for node in entry.statements]
            sources.editor_hidden_types = []
            sources.editor_variadics = {
                positions[id(source)] + node.offset: "values..."
                for source in sources.sources
                if source.owner == _STANDARD_OWNER and source.name in _STANDARD_FORMATTERS
                for node in source.exports.get(_STANDARD_FORMATTERS[source.name][0], ())
            }

            def projected_namespace(name, source, declarations, *, include_reexports=False):
                base = positions[id(source)]
                projected = [_shift(node, base) for node in declarations]
                if include_reexports:
                    for exported, (origin, original) in source.reexports.items():
                        for node in origin.exports[original]:
                            public = _rename_export(node, original, exported)
                            projected.append(_shift(public, positions[id(origin)]))
                body = ASTNode("AREA", "", [], [projected], source.text, base)
                return ASTNode("NAMESPACE", "", [name], [[body]], source.text, base)

            for alias, source in entry.imports.items():
                sources.editor_statements.append(projected_namespace(
                    alias, source, source.public_declarations(), include_reexports=True))
            visible = {source.namespace for source in entry.imports.values()} | {entry.namespace}
            standard = {source.namespace: source for source in sources.sources if source.owner == _STANDARD_OWNER}
            for qualified in sorted(set(entry.standard_calls.values())):
                namespace, name = qualified.rsplit("::", 1)
                source = standard[namespace]
                sources.editor_statements.extend(_shift(node, positions[id(source)]) for node in source.exports[name])
                visible.add(namespace)
            for source in sources.sources:
                if source.namespace in visible:
                    continue
                types = [node for node in source.public_declarations() if node.name in _EXPORTED_TYPES]
                if types:
                    name = sources.module_names[source.namespace]
                    sources.editor_hidden_types.append(projected_namespace(name, source, types))
        return sources

    def compiler_statements(self, sources):
        lowered = []
        for source, base in zip(sources.sources, sources.offsets, strict=True):
            statements = _module_statements(source, base, self.compiler._linked_items)
            if source.namespace:
                sources.scopes.update((_declaration(statement).offset, source.namespace) for statement in statements)
                sources.exports.update(base + node.offset for node in source.public_declarations())
                body = ASTNode("AREA", "", [], [statements], source.text, base)
                statements = [ASTNode("NAMESPACE", "", [source.namespace], [[body]], source.text, base)]
            lowered.extend(statements)
        return lowered

    def standard_type(self, sources, module, name):
        for source in sources.sources:
            if source.owner == _STANDARD_OWNER and source.name == module and name in source.exports:
                return f"{source.namespace}::{name}"
        return None


def _rename_export(node, original, exported):
    if original == exported:
        return node
    index = 1 if node.name in {"DIM", "FUNC", "GENERATOR", "TEMPLATE_FUNCTION"} else 0
    operands = list(node.oplist)
    operands[index] = exported + operands[index][len(original):]
    # The editor takes the symbol name from the declaration operand and uses
    # the original declaration token for its source position.
    return replace(node, oplist=operands)


def _shift(node, base, qualify=str, rewrite=None):
    children = [[_shift(child, base, qualify, rewrite) for child in group] for group in node.children]
    operands = [qualify(value) if isinstance(value, ModuleReference) else value for value in node.oplist]
    shifted = replace(node, offset=None if node.offset is None else base + node.offset,
                      oplist=operands, children=children)
    return shifted if rewrite is None else rewrite(shifted)


def _module_statements(source, base, linked_items):
    def qualify(value):
        def replacement(match):
            target = source.imports.get(match[1])
            if target is None:
                return match[0]
            origin, name = target.exported_target(match[2])
            return f"{origin.namespace}::{name}"
        return _QUALIFIED.sub(replacement, value)

    def validate(node, initializer):
        if node.name in _MODULE_DIRECTIVES:
            raise source.error(node.offset, "imports and exports must appear at file scope")
        if initializer and node.name in _RUNTIME_EXPRESSIONS:
            raise source.error(node.offset, "module-level initializers require static values")
        if node.name in MODULE_REFERENCE_NODES and node.oplist:
            for match in _QUALIFIED.finditer(node.oplist[0]):
                alias, name = match.groups()
                if alias in source.imports and not source.imports[alias].has_export(name):
                    raise source.error(node.offset, f"module {alias!r} does not export {name!r}")
        for child in expression_children(node):
            validate(child, initializer)

    if source.namespace == "" and source.exports:
        declaration = next(source.public_declarations())
        raise source.error(declaration.offset, "export declarations require a module")
    for statement in source.statements:
        node = _declaration(statement)
        if node.name in {"MODULE_IMPORT", "MODULE_REEXPORT", "MODULE_EXTENSION"}:
            continue
        if node.name == "MODULE_EXPORT":
            node = next(child for child in expression_children(node) if child.name != "EMPTY")
        if node.name == "NAMESPACE" and node.oplist[0] in source.imports:
            raise source.error(node.offset, f"namespace {node.oplist[0]!r} conflicts with an import alias")
        validate(node, bool(source.namespace) and node.name in {"DIM", "LET"})

    formatters = {}
    for module in source.imports.values():
        if module.owner == _STANDARD_OWNER and module.name in _STANDARD_FORMATTERS:
            name, implementation, opcode = _STANDARD_FORMATTERS[module.name]
            formatters[f"{module.namespace}::{name}"] = f"{module.namespace}::{implementation}", opcode

    collection_modules = {module.namespace for module in source.imports.values()
                          if module.owner == _STANDARD_OWNER and module.name == "std.collections"}

    def rewrite_standard(node):
        if node.name == "CALL" and node.rule.startswith("$GENERIC_TYPE$"):
            factory, _, arguments = node.oplist[0].partition("<")
            namespace, _, name = factory.rpartition("::")
            default = source.standard_calls.get(node.offset - base)
            if (node.rule == "$GENERIC_TYPE$()" and name in _EMPTY_COLLECTION_FACTORIES
                    and (namespace in collection_modules or not namespace and default)):
                supplied = split_native_parts(arguments[:-1], ",")
                if len(supplied) != 1:
                    raise source.error(node.offset - base, f"{name} takes one type argument when called without values")
                return replace(node, name="EMPTY_COLLECTION", rule="", oplist=[supplied[0], name], children=[])
            if not namespace and default and name in _STANDARD_GENERIC_CALLS:
                return replace(node, oplist=[f"{default}<{arguments}", *node.oplist[1:]])
        if node.name != "CALL" or node.rule == "$TOKEN$.$CALL$" or node.oplist[0] not in formatters:
            return node
        target, opcode = formatters[node.oplist[0]]
        actual = call_arguments(node, linked_items)
        render = ASTNode("FORMAT_HANDLE", opcode, ["0"], [list(actual)], node.source, node.offset)
        passed = ASTNode("tARG", "$VALUE$", ["0"], [[render]], node.source, node.offset)
        arguments = ASTNode("ARG", "$tARG$", ["0"], [[passed]], node.source, node.offset)
        name = replace(node.children[0][0], oplist=[target])
        return replace(node, rule="$SCOPED_NAME$($ARG$)", oplist=[target, "0"], children=[[name], [arguments]])

    resolve = qualify if source.imports else str
    result = []
    for statement in source.statements:
        node = _declaration(statement)
        if node.name == "MODULE_EXPORT":
            statement = next(child for child in expression_children(node) if child.name != "EMPTY")
        if node.name not in {"MODULE_IMPORT", "MODULE_REEXPORT", "MODULE_EXTENSION"}:
            rewrite = rewrite_standard if formatters or collection_modules or source.standard_calls else None
            result.append(_shift(statement, base, resolve, rewrite))
    return result
