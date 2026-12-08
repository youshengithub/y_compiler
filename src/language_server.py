"""Language Server Protocol endpoint for the Y compiler."""

from bisect import bisect_right
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import chain
from os import walk
from os.path import commonprefix, normcase
from pathlib import Path
import re
import sys
from threading import Condition, Thread
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import __version__
from .cli import LIBRARY_DIRECTORIES, compile_source
from .editor_positions import line_starts, line_text, position_offset as _offset, utf16_units as _units
from .editor_protocol import MessageStream
from .editor_symbols import (
    KEYWORDS, LocalSymbols, Symbol, function_value_signature, source_symbols, substitute_types, syntax_symbols,
    template_bindings,
)
from .foreign_types import split_native_parts
from .frontend.inference import qualified_name
from .frontend.modules import available_modules
from .frontend.parser import CompilationCancelled
from .frontend.preprocessor import SourceError, _QUOTED_TEXT, read_utf8_source
from .frontend.text_literals import decode_text_literal
from .ir import DebugObject, REGISTERS, debug_variable_is_real
from .native import TARGETS, NativeError, host_target
from .project import find_project, load_project
from .source_format import _BUILD_DIRECTORIES, format_source
from .text_format import NamedFormatField, format_chunks


_WORD = re.compile(r"\w+")
_WORD_END = re.compile(r"\w*$")
_QUALIFIED_END = re.compile(r"\w+(?:::\w+)*$")
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_NAMED_ARGUMENT = re.compile(r"\s*([A-Za-z][A-Za-z0-9_]*)\s*=(?!=)")
_ARGUMENT_EQUALS = re.compile(r"\s*=(?!=)")
_CALL_OPEN = re.compile(r"\s*\(")
_TEMPLATE_OPEN = re.compile(r"\s*<")
_FORMAT_LITERAL = re.compile(rf"(?:u8)?(?:{_QUOTED_TEXT})")
_QUALIFIED_IDENTIFIER = r"[A-Za-z][A-Za-z0-9_]*(?:::[A-Za-z][A-Za-z0-9_]*)*"
_UNKNOWN_SYMBOL = re.compile(
    rf"(?:(?:undefined|unknown) (?P<category>variable|type|function) |cannot infer the return type of )"
    rf"'(?P<name>{_QUALIFIED_IDENTIFIER})'(?: from its declaration)?|unknown function marker @(?P<marker>{_QUALIFIED_IDENTIFIER})",
)
_INITIAL_DIRECTIVES = re.compile(r"^#(?:include|define|undef|pragma)\b")
_INCLUDE_DIRECTIVE = re.compile(r'^[ \t]*#include(?:[ \t]+(?P<native>cpp|c))?[ \t]*(?P<opening>["<])'
                                r'(?P<path>[^"<>\r\n]*)(?P<closing>[">])?')
_MODULE_PREFIX = re.compile(r'[ \t]*import[ \t]+(?:"(?P<package>[A-Za-z][A-Za-z0-9_.-]*)"::)?'
                            r'(?P<name>[A-Za-z0-9_.]*)')
_Y_INCLUDE_SUFFIXES = {".y", ".txt"}
_NATIVE_INCLUDE_SUFFIXES = {"", ".h", ".hh", ".hpp", ".hxx", ".inc", ".inl"}
_OUTLINE_KINDS = {2: 6, 3: 12, 5: 8, 6: 13, 7: 5, 9: 3}


def _path(uri):
    parts = urlsplit(uri)
    if parts.scheme != "file":
        raise ValueError("Y language services require a file URI")
    tail = parts.path if parts.netloc in {"", "localhost"} else "//" + parts.netloc + parts.path
    return Path(url2pathname(tail)).resolve()


def _point(line, character):
    return {"line": line, "character": character}


def _range(line, start, end):
    return {"start": _point(line, start), "end": _point(line, end)}


def _call_target(text, end):
    while end and text[end - 1].isspace():
        end -= 1
    if end == 0 or text[end - 1] != ">":
        return end
    depth = 0
    for index in range(end - 1, -1, -1):
        character = text[index]
        if character == ">":
            depth += 1
        elif character == "<":
            depth -= 1
            if depth == 0:
                while index and text[index - 1].isspace():
                    index -= 1
                return index
        elif character in ";{}=&|":
            break
    return end


def _has_explicit_call(text, end):
    """Recognize a closed type argument list followed by an open call."""
    opening = _TEMPLATE_OPEN.match(text, end)
    if opening is None:
        return False
    angle_depth, parentheses = 1, 0
    for index in range(opening.end(), min(len(text), opening.end() + 8192)):
        token = text[index]
        if token in ";{}":
            break
        if token == "(":
            parentheses += 1
        elif token == ")":
            if not parentheses:
                break
            parentheses -= 1
        elif not parentheses:
            angle_depth += (token == "<") - (token == ">")
            if not angle_depth:
                return _CALL_OPEN.match(text, index + 1) is not None
    return False


def _call_argument_starts(text, offset):
    """Find the enclosing call and each argument start in a masked editor buffer."""
    closing = {")": "(", "]": "[", "}": "{"}
    starts = []
    nested = []
    index = offset - 1
    while index >= 0:
        character = text[index]
        if not nested and character in ";{}":
            break
        if character in closing:
            nested.append(closing[character])
        elif nested and character == nested[-1]:
            nested.pop()
        elif not nested and character == ",":
            starts.append(index + 1)
        elif not nested and character == "(":
            starts.append(index + 1)
            return _call_target(text, index), tuple(reversed(starts))
        elif not nested and character == ">":
            target = _call_target(text, index + 1)
            if target < index and (name := _QUALIFIED_END.search(text, 0, target)):
                looks_called = _CALL_OPEN.match(text, index + 1, offset) is not None
                left = name.start()
                while left and text[left - 1].isspace():
                    left -= 1
                is_address = left > 0 and text[left - 1] == "&"
                if looks_called or is_address:
                    index = target
        index -= 1
    return None


def _available_parameter_names(symbol, completed):
    names = symbol.named_parameters
    if not names or len(completed) >= len(names):
        return ()
    available = dict(zip(names, symbol.parameters))
    has_named = False
    for position, argument in enumerate(completed):
        if match := _NAMED_ARGUMENT.match(argument):
            name = match[1]
            has_named = True
        elif has_named:
            return ()
        else:
            name = names[position]
        if name not in available:
            return ()
        del available[name]
    return available.items()


def _available_format_fields(pattern, completed):
    if (argument := _NAMED_ARGUMENT.match(pattern)) is not None:
        if argument[1] != "pattern":
            return ()
        pattern = pattern[argument.end():]
    match = _FORMAT_LITERAL.fullmatch(pattern.strip())
    if match is None or (literal := match["string"] or match["multiline"]) is None:
        return ()
    supplied = {name[1] for part in completed if (name := _NAMED_ARGUMENT.match(part)) is not None}
    try:
        fields = tuple(format_chunks(decode_text_literal(literal), named=True))
    except ValueError:
        return ()
    return ((field.name, "named format value") for field in fields
            if isinstance(field, NamedFormatField) and field.name not in supplied)


def _receiver_chain(text, start):
    """Read indexed fields and calls before a member access, with literals masked."""
    parts = []
    text = text.rstrip()
    while text:
        end = len(text)
        called = False
        while end and text[end - 1] in ")]":
            close = text[end - 1]
            opening = "(" if close == ")" else "["
            nesting = 1
            for index in range(end - 2, -1, -1):
                nesting += int(text[index] == close) - int(text[index] == opening)
                if nesting == 0:
                    break
            else:
                return ()
            called |= close == ")"
            end = _call_target(text, index) if close == ")" else len(text[:index].rstrip())
        match = _QUALIFIED_END.search(text, 0, end)
        if match is None:
            return ()
        name = match[0]
        offset = start + match.end() - len(name.rsplit("::", 1)[-1])
        parts.append((name, called, offset))
        before = text[:match.start()].rstrip()
        if not before.endswith("."):
            return tuple(reversed(parts))
        text = before[:-1].rstrip()
    return ()


@dataclass
class Document:
    path: Path
    text: str
    version: int | None = None
    symbols: tuple[Symbol, ...] | None = None
    includes: frozenset[Path] | None = None
    revision: int = 0
    objects: dict[str, DebugObject] = field(default_factory=dict)
    lexical_symbols: LocalSymbols | None = None
    inlays: tuple[dict, ...] = ()
    inferred_types: dict[tuple, str] = field(default_factory=dict)
    selected_overloads: dict[int, frozenset[tuple]] = field(default_factory=dict)
    inference_text: str | None = None
    inference_end: int = 0
    symbol_includes: frozenset[Path] = frozenset()

    @cached_property
    def line_starts(self):
        return line_starts(self.text)

    def offset(self, position):
        return _offset(self.text, position, self.line_starts)

    def line(self, index):
        return line_text(self.text, self.line_starts, index)


class LanguageServer:
    def __init__(self, transport):
        self.transport = transport
        self.documents = {}
        self.initialized = False
        self.shutdown = False
        self.roots = ()
        self.profile = None
        self.profile_project = None
        self.hierarchical_outline = False
        self.workspace_cache = {}
        self.pending = {}
        self.condition = Condition()
        self.closed_worker = False
        self.worker = Thread(target=self.work, name="Y diagnostics", daemon=True)
        self.worker.start()

    def send(self, **message):
        self.transport.send({"jsonrpc": "2.0", **message})

    def initialize(self, params):
        if self.initialized:
            raise ValueError("server is already initialized")
        folders = params.get("workspaceFolders")
        uris = [entry["uri"] for entry in folders] if folders is not None else [params.get("rootUri")]
        self.roots = tuple(dict.fromkeys(_path(uri) for uri in uris if uri and uri.startswith("file:")))
        options = params.get("initializationOptions") or {}
        self.profile = options.get("buildProfile") or None
        self.profile_project = _path(project) if (project := options.get("projectUri")) else None
        outline = params.get("capabilities", {}).get("textDocument", {}).get("documentSymbol", {})
        self.hierarchical_outline = outline.get("hierarchicalDocumentSymbolSupport", False)
        self.initialized = True
        return {"serverInfo": {"name": "Y", "version": __version__},
                "capabilities": {"positionEncoding": "utf-16", "textDocumentSync": 2,
                                 "completionProvider": {"triggerCharacters": [".", ":", '"', "<", "/"]},
                                 "signatureHelpProvider": {"triggerCharacters": ["(", ","],
                                                           "retriggerCharacters": [","]},
                                 "definitionProvider": True, "hoverProvider": True,
                                 "referencesProvider": True, "documentHighlightProvider": True,
                                 "renameProvider": {"prepareProvider": True},
                                 "codeActionProvider": {"codeActionKinds": ["quickfix"]},
                                 "inlayHintProvider": True,
                                 "documentSymbolProvider": True, "workspaceSymbolProvider": True,
                                 "documentFormattingProvider": True}}

    def document(self, uri):
        if (document := self.documents.get(uri)) is None:
            path = _path(uri)
            document = next((item for item in self.documents.values() if item.path == path), None)
            if document is None:
                document = Document(path, read_utf8_source(path))
        return document

    def project_settings(self, path):
        root = max((root for root in self.roots if path.is_relative_to(root)), key=lambda path: len(path.parts),
                   default=None)
        if (manifest := find_project(path, root=root)) is not None:
            profile = self.profile if self.profile_project in {None, manifest.parent} else None
            return load_project(manifest, profile=profile)
        return None

    def project(self, path):
        project = self.project_settings(path)
        return (project.include_dirs, project.strict_includes) if project else ((), False)

    def overlays(self):
        with self.condition:
            return {document.path: document.text for document in self.documents.values()}

    def report(self, uri, document, revision, overlays):
        diagnostics = []
        included = set()
        variables = {}
        types = {}
        calls = {}

        def current():
            return not self.closed_worker and self.documents.get(uri) is document and document.revision == revision

        def cancelled():
            with self.condition:
                return not current()

        def capture_symbols(compiler, preprocessor, text, valid, statements):
            with self.condition:
                if not current() or document.symbols is not None:
                    return
            try:
                symbols = syntax_symbols(compiler, preprocessor, text, valid, statements)
                dependencies = frozenset(Path(path).resolve() for path in preprocessor.included_files)
            except (OSError, RuntimeError, ValueError):
                return
            with self.condition:
                if current() and document.symbols is None:
                    document.symbol_includes = dependencies
                    document.symbols = symbols

        def report_at(path, line, column, detail, severity):
            path = Path(path).resolve() if path else document.path
            line = max(0, line - 1)
            column = self.source_column(path, line, max(0, (column or 1) - 1), overlays)
            area = _range(line, column, column + 1)
            message = {"range": area, "severity": severity, "source": "yc", "message": detail.splitlines()[0]}
            if path != document.path:
                message["range"] = _range(0, 0, 1)
                message["relatedInformation"] = [{"location": {"uri": path.as_uri(), "range": area},
                                                  "message": f"Included from {path.name}"}]
            diagnostics.append(message)

        try:
            project = self.project_settings(document.path)
            include_dirs = project.include_dirs if project else ()
            compile_source(document.path, source_text=document.text, include_dirs=include_dirs, project=project,
                           strict_includes=project.strict_includes if project else False,
                           overlays=overlays, included_files=included, variables=variables,
                           declaration_types=types, selected_overloads=calls, syntax_handler=capture_symbols,
                           cancelled=cancelled,
                           warning_handler=lambda *warning: report_at(*warning, 2))
        except CompilationCancelled:
            return
        except SourceError as error:
            report_at(error.path, error.line, error.column, error.detail, 1)
        except (NativeError, OSError, ValueError) as error:
            diagnostics.append({"range": _range(0, 0, 1), "severity": 1, "source": "yc", "message": str(error)})
        inlays = []
        inferred_types = {}
        for (path, line, column, name), kinds in types.items():
            if path is None or len(kinds) != 1:
                continue
            path = Path(path).resolve()
            kind = next(iter(kinds))
            inferred_types[(path, line, column, name)] = kind
            if path != document.path or line > len(document.line_starts):
                continue
            text = document.line(line - 1)
            if text[column - 1:column - 1 + len(name)] == name:
                end = _units(text[:column - 1 + len(name)])
                inlays.append({"position": _point(line - 1, end), "kind": 1, "label": ": " + kind})
        with self.condition:
            if not current():
                return
            document.includes = frozenset(Path(path).resolve() for path in included)
            if not any(entry["severity"] == 1 for entry in diagnostics):
                document.objects = {name: value for name, value in variables.get("", {}).items()
                                    if isinstance(value, DebugObject)}
                document.inlays = tuple(sorted(inlays, key=lambda hint: (hint["position"]["line"],
                                                                        hint["position"]["character"])))
                document.inferred_types = inferred_types
                document.selected_overloads = {
                    document.line_starts[line - 1] + column - 1: frozenset(
                        (Path(file).resolve(), row, character) for file, row, character in destinations
                        if file is not None and character is not None
                    )
                    for (path, line, column), destinations in calls.items()
                    if path is not None and Path(path).resolve() == document.path
                    and 1 <= line <= len(document.line_starts) and column is not None
                }
                document.inference_text = document.text
                document.inference_end = len(document.text)
            result = {"uri": uri, "diagnostics": diagnostics}
            if document.version is not None:
                result["version"] = document.version
            self.send(method="textDocument/publishDiagnostics", params=result)

    def work(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed_worker or self.pending)
                if self.closed_worker:
                    return
                uri = min(self.pending, key=lambda key: self.pending[key][2])
                document, revision, due = self.pending[uri]
                if (delay := due - monotonic()) > 0:
                    self.condition.wait(delay)
                    continue
                self.pending.pop(uri)
                overlays = self.overlays()
            self.report(uri, document, revision, overlays)

    def queue(self, *changed, open_file=False, editing=None):
        changed = frozenset(changed)
        for _, document in self.workspace_cache.values():
            if open_file or document.path in changed or not changed.isdisjoint(document.symbol_includes):
                document.symbols = None
        with self.condition:
            for uri, document in self.documents.items():
                if (open_file or document.path in changed or document.includes is None
                        or not changed.isdisjoint(document.includes)
                        or not changed.isdisjoint(document.symbol_includes)):
                    document.symbols = None
                    document.inlays = ()
                    document.selected_overloads = {}
                    if document.path != editing:
                        document.inferred_types = {}
                        document.inference_text = None
                        document.inference_end = 0
                    document.revision += 1
                    self.pending[uri] = (document, document.revision, monotonic() + 0.08)
            self.condition.notify()

    def close(self):
        with self.condition:
            self.closed_worker = True
            self.pending.clear()
            self.condition.notify()
        self.worker.join(timeout=1)

    def source_column(self, path, line, column, overlays=None):
        try:
            if overlays is None:
                document = self.document(path.as_uri())
                return _units(document.line(line)[:column]) if line < len(document.line_starts) else column
            text = overlays.get(path)
            if text is None:
                text = read_utf8_source(path)
            starts = line_starts(text)
        except (OSError, ValueError):
            return column
        return _units(line_text(text, starts, line)[:column]) if line < len(starts) else column

    def opened(self, params):
        data = params["textDocument"]
        uri = data["uri"]
        document = Document(_path(uri), data["text"], data.get("version"))
        with self.condition:
            self.documents[uri] = document
            self.queue(document.path, open_file=True)

    def changed(self, params):
        data = params["textDocument"]
        uri = data["uri"]
        document = self.documents[uri]
        text = document.text
        for change in params["contentChanges"]:
            if (span := change.get("range")) is None:
                text = change["text"]
                continue
            starts = document.line_starts if text is document.text else line_starts(text)
            start, end = (_offset(text, span[boundary], starts) for boundary in ("start", "end"))
            length = change.get("rangeLength")
            if start > end or length is not None and length != _units(text[start:end]):
                raise ValueError("invalid document change range")
            text = text[:start] + change["text"] + text[end:]
        typed = document.inference_text
        with self.condition:
            self.documents[uri] = replace(document, text=text, version=data.get("version"),
                                          symbols=None, lexical_symbols=None,
                                          inference_end=len(commonprefix((typed, text))) if typed is not None else 0)
            self.queue(document.path, editing=document.path)

    def closed(self, params):
        uri = params["textDocument"]["uri"]
        with self.condition:
            if (document := self.documents.pop(uri, None)) is not None:
                self.pending.pop(uri, None)
                self.queue(document.path)
                self.send(method="textDocument/publishDiagnostics", params={"uri": uri, "diagnostics": []})

    def watched_files_changed(self, params):
        changes = [(_path(change["uri"]), change["type"]) for change in params["changes"]]
        if any(path.name in {"yproject.toml", "y.lock.json"} for path, _ in changes):
            self.workspace_cache.clear()
            self.queue(open_file=True)
            return
        for path, _ in changes:
            self.workspace_cache.pop(path, None)
        if changes:
            self.queue(*(path for path, _ in changes), open_file=any(change != 2 for _, change in changes))

    def symbols(self, document):
        if document.symbols is None:
            try:
                include_dirs, _ = self.project(document.path)
            except (OSError, ValueError):
                include_dirs = ()
            included = set()
            document.symbols = source_symbols(document.text, document.path, include_dirs,
                                              overlays=self.overlays(), included_files=included)
            document.symbol_includes = frozenset(Path(path).resolve() for path in included)
        return document.symbols

    @staticmethod
    def lexical(document):
        if document.lexical_symbols is None:
            document.lexical_symbols = LocalSymbols(document.text, document.path, starts=document.line_starts)
        return document.lexical_symbols

    @staticmethod
    def with_inferred_type(document, symbol):
        if symbol.overloads:
            return replace(symbol, overloads=tuple(LanguageServer.with_inferred_type(document, item)
                                                   for item in symbol.overloads))
        if symbol.position is not None:
            name = symbol.name.rsplit("::", 1)[-1]
            kind = document.inferred_types.get((*symbol.position, name))
            if not kind:
                return symbol
            if symbol.position[0] == document.path and document.inference_end < len(document.text):
                lines = LanguageServer.lexical(document).lines
                if symbol.extent is not None:
                    _, line, column = symbol.extent[1]
                    end = lines[line - 1] + column - 1
                else:
                    _, line, _ = symbol.position
                    end = lines[line] if line < len(lines) else len(document.text)
                if end > document.inference_end:
                    return symbol
            if symbol.kind in {2, 3}:
                suffix = " const" if symbol.readonly else ""
                return replace(symbol, value_type=kind, detail=f"{kind} {name}({', '.join(symbol.parameters)}){suffix}")
            if not kind.startswith("fn("):
                return replace(symbol, value_type=kind, detail=f"{kind} {name}")
            if not symbol.function_reference:
                arguments, _, result = kind[3:].partition(") -> ")
                parameters = tuple(part.strip() for part in split_native_parts(arguments, ",")) if arguments else ()
                return replace(symbol, kind=3, detail=f"{result} {name}({arguments})", parameters=parameters)
        return symbol

    @staticmethod
    def group_candidates(entries):
        choices = {}
        for name, symbol in entries:
            previous = choices.get(name)
            if (previous is not None and previous.kind == symbol.kind and symbol.kind in {2, 3}
                    and previous.name == symbol.name and previous.owner == symbol.owner):
                symbol = replace(previous, overloads=(*(previous.overloads or (previous,)), symbol))
            choices[name] = symbol
        return choices

    def candidates(self, document, offset, *, whole_word=False):
        all_symbols = self.symbols(document)
        lexical = self.lexical(document)
        line = bisect_right(lexical.lines, offset)
        start = lexical.lines[line - 1]
        point = line, offset - start + 1
        current_class = ""
        namespace = ""
        readonly_this = False
        for symbol in all_symbols:
            if symbol.kind in {2, 7, 9} and symbol.extent is not None:
                first, last = symbol.extent
                if first[0] == document.path and first[1:] <= point <= last[1:]:
                    if symbol.kind == 7 and not symbol.value_type:
                        current_class = symbol.name
                        readonly_this = False
                    elif symbol.kind == 9:
                        namespace = symbol.name
                    elif symbol.kind == 2 and symbol.owner == current_class:
                        readonly_this = symbol.readonly
        symbols = tuple(symbol for symbol in all_symbols if not symbol.private or symbol.owner == current_class)
        visible_symbols = tuple(symbol for symbol in symbols if not symbol.receiver_type_only)
        code = lexical.masked[start:offset]
        typed = _WORD_END.search(code)[0]
        context = code[:len(code) - len(typed)].rstrip()
        word_end = offset
        if whole_word and (ending := _WORD.match(document.text, offset)):
            typed += ending[0]
            word_end = ending.end()
        if context.endswith("."):
            end = start + len(context) - 1
            receiver_start = max(0, end - 8192)
            receiver = _receiver_chain(lexical.masked[receiver_start:end], receiver_start)
            matches = self.members(document, symbols, lexical.visible(offset), receiver,
                                   current_class, namespace, readonly_this=readonly_this,
                                   completion_only=not whole_word) if receiver else {}
        elif context.endswith("::") and (qualifier := _QUALIFIED_END.search(context[:-2])):
            prefix = qualified_name(qualifier[0], namespace, {item.name for item in visible_symbols if item.kind == 9})
            start_of_name = prefix + "::"
            matches = self.group_candidates((item.name.removeprefix(start_of_name), item) for item in visible_symbols
                                            if not item.owner and item.name.startswith(start_of_name))
        else:
            matches = self.group_candidates((item.name, item) for item in visible_symbols if not item.owner)
            if namespace:
                parent = namespace
                visible = {}
                while parent:
                    prefix = parent + "::"
                    members = self.group_candidates((item.name.removeprefix(prefix), item) for item in visible_symbols
                                                    if not item.owner and item.container == parent)
                    for name, item in members.items():
                        visible.setdefault(name, item)
                    parent = parent.rpartition("::")[0]
                matches.update(visible)
            if current_class:
                matches.update((item.name, item) for item in visible_symbols if item.owner == current_class)
            matches.update((item.name, item) for item in lexical.visible(offset, typed if whole_word else None))
            if not whole_word:
                for keyword in KEYWORDS:
                    matches.setdefault(keyword, Symbol(keyword, 14, "Y keyword"))
        if whole_word and (function := matches.get(typed)) is not None and function.kind in {2, 3}:
            generic = tuple(item for item in function.overloads or (function,) if item.generic)
            if len(generic) == 1 and _has_explicit_call(lexical.masked, word_end):
                matches[typed] = generic[0]
        filtered = {name: self.with_inferred_type(document, item) for name, item in matches.items()
                    if name == typed or (not whole_word and name.casefold().startswith(typed.casefold()))}
        if any(item.function_reference for item in filtered.values()):
            functions = {item.name: item for item in symbols if item.kind == 3}
            for name, item in filtered.items():
                if not item.function_reference:
                    continue
                target = item.function_reference.partition("<")[0]
                scope = item.container if item.extent is not None else namespace
                if function := functions.get(qualified_name(target, scope, functions)):
                    detail, parameters = function_value_signature(function, name, item.function_reference)
                    filtered[name] = replace(item, kind=3, detail=detail, parameters=parameters)
        return filtered, _units(typed)

    @staticmethod
    def members(document, symbols, locals_, receiver, current_class, namespace, *,
                readonly_this=False, completion_only=False):
        variables = {item.name: item for item in symbols if item.kind == 6}
        local_variables = {item.name: item for item in locals_}
        functions = LanguageServer.group_candidates((item.name, item) for item in symbols if item.kind == 3)
        types = {item.name: item for item in symbols if item.kind == 7}

        def instance(kind, scope):
            seen = set()
            while True:
                base, _, arguments = kind.removeprefix("const ").partition("[")[0].partition("<")
                base = qualified_name(base.strip(), scope, types)
                if base not in types or base in seen:
                    return base, {}
                seen.add(base)
                alias = types[base]
                bindings = template_bindings(alias.template_parameters, arguments.removesuffix(">"))
                if not alias.value_type:
                    return base, bindings
                kind = substitute_types(alias.value_type, bindings)
                scope = alias.container

        def available(kind, scope, layout, readonly):
            owner, bindings = instance(kind, scope)
            if layout is not None and owner not in types:
                owner, bindings = instance(layout.kind, scope)

            def specialize(item):
                if not bindings:
                    return item
                item = LanguageServer.with_inferred_type(document, item)
                return replace(item, value_type=substitute_types(item.value_type, bindings),
                               detail=substitute_types(item.detail, bindings),
                               parameters=tuple(substitute_types(parameter, bindings) for parameter in item.parameters))

            result = LanguageServer.group_candidates((item.name, specialize(item)) for item in symbols
                                                     if item.owner == owner and owner
                                                     and (not readonly or item.kind != 2 or item.readonly))
            if owner not in types and layout is not None:
                for name, value in layout.fields.items():
                    type_name = value.kind if isinstance(value, DebugObject) else (
                        "real" if debug_variable_is_real(value) else "int"
                    )
                    result[name] = Symbol(name, 5, f"{type_name} {name}", value_type=type_name)
            return result

        def value_type(item):
            return LanguageServer.with_inferred_type(document, item).value_type

        def called_symbol(item, offset):
            if not item.overloads:
                return item
            if selected := LanguageServer.overload_at(document, item, offset):
                return selected
            kinds = {value_type(option) for option in item.overloads}
            return item.overloads[0] if len(kinds) == 1 else None

        name, called, position = receiver[0]
        scope = namespace
        layout = None
        managed = False
        readonly = False
        if called:
            function = functions.get(qualified_name(name, namespace, functions))
            if function is not None and (function := called_symbol(function, position)) is None:
                return {}
            kind = value_type(function) if function is not None else name
            if function is not None:
                scope = function.container
        elif name == "this":
            kind = current_class
            readonly = readonly_this
        else:
            variable = local_variables.get(name) or variables.get(qualified_name(name, namespace, variables))
            kind = value_type(variable) if variable is not None else ""
            if variable is not None:
                scope = variable.container or scope
                managed = variable.managed
                readonly = variable.readonly or kind.startswith("const ")
            layout = document.objects.get(name)
        for member, called, position in receiver[1:]:
            selected = available(kind, scope, layout, readonly).get(member)
            if selected is None or called != (selected.kind == 2):
                return {}
            if called and (selected := called_symbol(selected, position)) is None:
                return {}
            kind = value_type(selected)
            readonly = kind.startswith("const ") or (not called and (readonly or selected.readonly))
            if selected.owner:
                scope = selected.owner.rpartition("::")[0]
            field = layout.fields.get(member) if layout is not None and not called else None
            layout = field if isinstance(field, DebugObject) else None
        members = available(kind, scope, layout, readonly)
        if completion_only and managed and len(receiver) == 1:
            return {name: item for name, item in members.items() if item.kind == 2 and name not in {"init", "close"}}
        return members

    def include_at(self, document, offset):
        row = bisect_right(document.line_starts, offset) - 1
        start = document.line_starts[row]
        line = document.line(row)
        match = _INCLUDE_DIRECTIVE.match(line)
        if (match is not None and match.start("path") <= offset - start <= match.end("path")
                and "#include" in self.lexical(document).masked[start:start + match.start("path")]):
            return line, match, offset - start
        return None

    def include_directories(self, document, match):
        try:
            project = self.project_settings(document.path)
        except (ValueError, OSError):
            project = None
        include_dirs = project.include_dirs if project is not None else ()
        if match["opening"] == '"':
            return document.path.parent, Path.cwd(), *include_dirs
        if match["native"]:
            if project is None:
                return ()
            platform = project.target if project.target in TARGETS else None
            try:
                if platform is None and project.native_targets:
                    platform = host_target()
                _, options = project.native_selection(platform)
            except (NativeError, ValueError):
                options = project.native_options_for(platform)
            return tuple(options.get("native_include_dir", ()))
        return *include_dirs, *LIBRARY_DIRECTORIES, Path.cwd()

    def include_completion(self, document, position, context):
        line, match, column = context
        current = line[match.start("path"):column].replace("\\", "/")
        directory, separator, stem = current.rpartition("/")
        base = directory + separator
        suffixes = _NATIVE_INCLUDE_SUFFIXES if match["native"] else _Y_INCLUDE_SUFFIXES
        close = '"' if match["opening"] == '"' else ">"
        edit = _range(position["line"], _units(line[:match.start("path")]), _units(line[:match.end("path")]))
        choices = {}
        overlays = tuple(self.overlays()) if not match["native"] else ()
        for root in dict.fromkeys(self.include_directories(document, match)):
            folder = root / base
            try:
                absolute = folder.resolve()
                paths = chain(folder.iterdir() if folder.is_dir() else (),
                              (item for item in overlays if item.parent == absolute))
                for entry in paths:
                    name = entry.name
                    if not normcase(name).startswith(normcase(stem)) or name.startswith(".") and not stem.startswith("."):
                        continue
                    is_folder = entry.is_dir()
                    if not is_folder and (entry.suffix.lower() not in suffixes or not entry.is_file() and entry not in overlays):
                        continue
                    label = name + ("/" if is_folder else "")
                    text = base + label + (close if not is_folder and match["closing"] is None else "")
                    choices.setdefault(normcase(label), {"label": label, "kind": 19 if is_folder else 17,
                                                          "detail": str(entry), "textEdit": {"range": edit, "newText": text}})
            except OSError:
                continue
        items = sorted(choices.values(), key=lambda item: (item["kind"] != 19, item["label"]))
        return {"isIncomplete": len(items) > 200, "items": items[:200]}

    def completion(self, params):
        document = self.document(params["textDocument"]["uri"])
        position = params["position"]
        offset = document.offset(position)
        if context := self.include_at(document, offset):
            return self.include_completion(document, position, context)
        row = bisect_right(document.line_starts, offset) - 1
        start = document.line_starts[row]
        prefix = document.text[start:offset]
        if ((context := _MODULE_PREFIX.fullmatch(prefix))
                and self.lexical(document).masked[start:offset].lstrip().startswith("import")):
            try:
                project = self.project_settings(document.path)
            except (OSError, ValueError):
                project = None
            typed = context["name"]
            end = position["character"]
            edit = _range(position["line"], end - _units(typed), end)
            names = available_modules(project, LIBRARY_DIRECTORIES[0], context["package"])
            matches = sorted(name for name in names if name.startswith(typed))
            return {"isIncomplete": len(matches) > 200, "items": [
                {"label": name, "kind": 9, "detail": "Y module", "textEdit": {"range": edit, "newText": name}}
                for name in matches[:200]
            ]}
        matches, length = self.candidates(document, offset)
        end = position["character"]
        edit = _range(position["line"], max(0, end - length), end)
        items = self.named_argument_completion(document, offset, position)
        items.extend(
            {"label": label, "kind": symbol.kind,
             "detail": f"{len(symbol.overloads)} overloads" if symbol.overloads else symbol.detail,
             "textEdit": {"range": edit, "newText": label}}
            for label, symbol in sorted(matches.items())
        )
        return {"isIncomplete": len(items) > 200, "items": items[:200]}

    def named_argument_completion(self, document, offset, position):
        masked = self.lexical(document).masked
        site = _call_argument_starts(masked, offset)
        if site is None:
            return []
        target, starts = site
        typed = document.text[starts[-1]:offset].lstrip()
        if typed and _IDENTIFIER.fullmatch(typed) is None:
            return []
        options, _ = self.call_signatures(document, target)
        completed = tuple(masked[start:end - 1] for start, end in zip(starts, starts[1:]))
        choices = {}
        for option in options:
            available = (_available_format_fields(document.text[starts[0]:starts[1] - 1], completed[1:])
                         if completed and option.format_template else _available_parameter_names(option, completed))
            for name, detail in available:
                if name.startswith(typed):
                    choices.setdefault(name, detail)
        suffix = _WORD.match(document.text, offset)
        after_word = suffix.end() if suffix is not None else offset
        equals = "" if _ARGUMENT_EQUALS.match(document.text, after_word) else "="
        end = position["character"]
        edit = _range(position["line"], end - len(typed), end + _units(document.text[offset:after_word]))
        return [
            {"label": f"{name}=", "kind": 5, "detail": detail, "filterText": name, "sortText": f"0{name}",
             "textEdit": {"range": edit, "newText": f"{name}{equals}"}}
            for name, detail in sorted(choices.items())
        ]

    def selection(self, params):
        document = self.document(params["textDocument"]["uri"])
        offset = document.offset(params["position"])
        matches, _ = self.candidates(document, offset, whole_word=True)
        return next(iter(matches.values()), None)

    def hover(self, params):
        document = self.document(params["textDocument"]["uri"])
        symbol = self.selection(params)
        if symbol is None:
            return None
        options = symbol.overloads or (symbol,)
        selected = self.selected_overload(document, symbol, document.offset(params["position"]))
        detail = selected.detail if selected is not None else "\n".join(option.detail for option in options)
        return {"contents": {"kind": "plaintext", "value": detail}}

    def selected_overload(self, document, symbol, offset):
        if not symbol.overloads:
            return None
        line = bisect_right(document.line_starts, offset) - 1
        start = document.line_starts[line]
        word = _WORD_END.search(self.lexical(document).masked[start:offset])
        return self.overload_at(document, symbol, start + word.start())

    @staticmethod
    def overload_at(document, symbol, offset):
        positions = document.selected_overloads.get(offset, ())
        matches = [option for option in symbol.overloads if option.position in positions]
        return matches[0] if len(matches) == 1 else None

    def call_signatures(self, document, target):
        matches, _ = self.candidates(document, target, whole_word=True)
        symbol = next(iter(matches.values()), None)
        if symbol is not None and symbol.kind == 7:
            options = tuple(replace(method, detail=f"{symbol.name}({', '.join(method.parameters)})")
                            for method in self.symbols(document)
                            if method.owner == symbol.name and method.name == "init" and not method.private)
            return options, None
        if symbol is not None and symbol.kind in {2, 3}:
            return symbol.overloads or (symbol,), self.selected_overload(document, symbol, target)
        return (), None

    def signature_help(self, params):
        document = self.document(params["textDocument"]["uri"])
        offset = document.offset(params["position"])
        masked = self.lexical(document).masked
        site = _call_argument_starts(masked, offset)
        if site is None:
            return None
        target, starts = site
        options, selected = self.call_signatures(document, target)
        if not options:
            return None
        argument = len(starts) - 1
        named = _NAMED_ARGUMENT.match(masked[starts[-1]:offset])

        def parameter_index(option):
            if named is not None and named[1] in option.named_parameters:
                return option.named_parameters.index(named[1])
            return None

        if selected is None:
            selected = next((item for item in options if parameter_index(item) is not None), None)
            if selected is None:
                selected = next((item for item in options if argument < len(item.parameters)), options[0])
        active = parameter_index(selected)
        return {"signatures": [{"label": item.detail, "parameters": [{"label": label} for label in item.parameters]}
                               for item in options],
                "activeSignature": options.index(selected),
                "activeParameter": active if active is not None else min(argument, max(0, len(selected.parameters) - 1))}

    def definition(self, params):
        document = self.document(params["textDocument"]["uri"])
        if context := self.include_at(document, document.offset(params["position"])):
            _, match, _ = context
            overlays = self.overlays() if not match["native"] else {}
            if match["path"]:
                for root in self.include_directories(document, match):
                    candidate = (root / match["path"]).resolve()
                    if candidate in overlays or candidate.is_file():
                        return {"uri": candidate.as_uri(), "range": _range(0, 0, 0)}
            return None
        symbol = self.selection(params)
        if symbol is None or not symbol.overloads:
            return self.symbol_location(symbol)
        if selected := self.selected_overload(document, symbol, document.offset(params["position"])):
            return self.symbol_location(selected)
        return [location for option in symbol.overloads if (location := self.symbol_location(option)) is not None]

    def symbol_location(self, symbol):
        if symbol is None or symbol.position is None:
            return None
        source, line, column = symbol.position
        if source is None:
            return None
        path = source
        line = max(0, line - 1)
        column = self.source_column(path, line, max(0, (column or 1) - 1))
        return {"uri": path.as_uri(), "range": _range(line, column, column + _units(symbol.name.rsplit("::", 1)[-1]))}

    @staticmethod
    def symbol_position(symbol):
        if symbol is not None and symbol.position is not None and symbol.position[0] is not None:
            path, line, column = symbol.position
            return path, line, column
        return None

    def symbol_uses(self, document, symbol):
        position = self.symbol_position(symbol)
        name = symbol.name.rsplit("::", 1)[-1]
        if name not in document.text:
            return
        pattern = re.compile(r"\b" + re.escape(name) + r"\b")
        lexical = self.lexical(document)
        matches = tuple(pattern.finditer(lexical.masked))
        if not matches:
            return
        declared = {location for item in self.symbols(document)
                    if (location := self.symbol_position(item)) is not None and location[0] == document.path}
        declared.update(self.symbol_position(item) for _, _, item in lexical.declarations)
        for match in matches:
            line = bisect_right(lexical.lines, match.start()) - 1
            line_start = lexical.lines[line]
            if (document.path, line + 1, match.start() - line_start + 1) in declared:
                continue
            choices, _ = self.candidates(document, match.end(), whole_word=True)
            if self.symbol_position(choices.get(name)) == position:
                column = _units(document.text[line_start:match.start()])
                yield _range(line, column, column + _units(name))

    def references(self, params):
        symbol = self.selection(params)
        definition = self.symbol_location(symbol)
        if definition is None:
            return []
        result = [definition] if params.get("context", {}).get("includeDeclaration") else []
        current = self.document(params["textDocument"]["uri"])
        seen = set()
        for document in chain((current,), self.workspace_documents()):
            if document.path in seen:
                continue
            seen.add(document.path)
            result.extend({"uri": document.path.as_uri(), "range": area} for area in self.symbol_uses(document, symbol))
        return result

    def document_highlights(self, params):
        document = self.document(params["textDocument"]["uri"])
        symbol = self.selection(params)
        definition = self.symbol_location(symbol)
        if definition is None:
            return []
        result = [{"range": definition["range"], "kind": 1}] if definition["uri"] == document.path.as_uri() else []
        result.extend({"range": area, "kind": 1} for area in self.symbol_uses(document, symbol))
        return result

    def rename_word(self, document, position):
        lexical = self.lexical(document)
        offset = document.offset(position)
        line = bisect_right(lexical.lines, offset)
        first = lexical.lines[line - 1]
        last = lexical.lines[line] if line < len(lexical.lines) else len(document.text)
        for word in _WORD.finditer(lexical.masked, first, last):
            if word.start() <= offset <= word.end():
                start = _units(document.text[first:word.start()])
                area = _range(line - 1, start, start + _units(word[0]))
                return word[0], word.end(), (document.path, line, word.start() - first + 1), area
        return None

    def local_rename_target(self, params):
        document = self.document(params["textDocument"]["uri"])
        lexical = self.lexical(document)
        target = self.rename_word(document, params["position"])
        if target is None:
            return None
        name, end_offset, position, area = target
        declarations = lexical.by_name.get(name, ())
        declaration = next((item for item in declarations if item[2].position == position), None)
        if declaration is None:
            selected, _ = self.candidates(document, end_offset, whole_word=True)
            position = self.symbol_position(selected.get(name))
            declaration = next((item for item in declarations if item[2].position == position), None)
        if declaration is None:
            return None
        start, end, symbol = declaration
        if not any(item.kind in {2, 3} and item.extent
                   and item.extent[0][0] == position[0]
                   and item.extent[0][1:] < position[1:] < item.extent[1][1:]
                   for item in self.symbols(document)):
            return None
        return document, symbol, start, end, area

    def workspace_rename_target(self, params):
        document = self.document(params["textDocument"]["uri"])
        target = self.rename_word(document, params["position"])
        if target is None:
            return None
        name, offset, position, area = target
        symbols = self.symbols(document)
        item = next((item for item in symbols if self.symbol_position(item) == position), None)
        if item is None:
            selected, _ = self.candidates(document, offset, whole_word=True)
            chosen = self.symbol_position(selected.get(name))
            item = next((item for item in symbols if chosen is not None and self.symbol_position(item) == chosen), None)
        if item is None or item.kind != 3 or item.owner or item.detail.startswith("extern "):
            return None
        definition = self.symbol_location(item)
        if definition is None:
            return None
        project = find_project(document.path)
        roots = self.roots or ((project.parent if project is not None else document.path.parent),)
        if not self.rename_in_workspace(item.position[0], roots):
            return None
        return document, item, roots, area

    @staticmethod
    def rename_in_workspace(path, roots):
        return any(path.is_relative_to(root) and not any(
            name.startswith(".") or name in _BUILD_DIRECTORIES for name in path.relative_to(root).parts[:-1]
        ) for root in roots)

    def prepare_rename(self, params):
        target = self.local_rename_target(params) or self.workspace_rename_target(params)
        if target is not None:
            return {"range": target[-1], "placeholder": target[1].name.rsplit("::", 1)[-1]}
        return None

    def rename(self, params):
        target = self.local_rename_target(params)
        workspace_target = self.workspace_rename_target(params) if target is None else None
        if target is None and workspace_target is None:
            raise ValueError("select a local variable, parameter or Y function declared in the workspace")
        new_name = params["newName"]
        if not _IDENTIFIER.fullmatch(new_name) or new_name in KEYWORDS or new_name in REGISTERS:
            raise ValueError(f"{new_name!r} is not a valid Y identifier")
        if workspace_target is not None:
            return self.rename_workspace_function(*workspace_target[:-1], new_name)
        document, symbol, start, end, _ = target
        if new_name == symbol.name:
            return {"changes": {}}
        lexical = self.lexical(document)
        if any(other_start <= end and start <= other_end
               for other_start, other_end, _ in lexical.by_name.get(new_name, ())):
            raise ValueError(f"{new_name!r} is already in scope")
        definition = self.symbol_location(symbol)
        edits = [{"range": area, "newText": new_name}
                 for area in chain((definition["range"],), self.symbol_uses(document, symbol))]
        offsets = [(document.offset(edit["range"]["start"]), document.offset(edit["range"]["end"]))
                   for edit in edits]
        renamed = document.text
        for first, last in sorted(offsets, reverse=True):
            renamed = renamed[:first] + new_name + renamed[last:]
        include_dirs, strict = self.project(document.path)
        overlays = self.overlays()
        options = {"overlays": overlays, "include_dirs": include_dirs, "strict_includes": strict,
                   "warning_handler": lambda *_: None}
        try:
            original = compile_source(document.path, source_text=document.text, **options)
            overlays[document.path] = renamed
            if original != compile_source(document.path, source_text=renamed, **options):
                raise ValueError("renaming would change the compiled program")
        except (NativeError, SourceError) as error:
            raise ValueError(f"cannot verify the rename: {error}") from error
        return {"changes": {params["textDocument"]["uri"]: edits}}

    def rename_workspace_function(self, current, symbol, roots, new_name):
        source, _, _ = symbol.position
        old_name = symbol.name.rsplit("::", 1)[-1]
        if new_name == old_name:
            return {"changes": {}}
        declaration = self.symbol_location(symbol)
        docs = {document.path: document for document in self.workspace_documents(roots)}
        docs[current.path] = current
        if source not in docs:
            docs[source] = self.document(source.as_uri())
        edited = {}
        overlays = self.overlays()
        updated = overlays.copy()
        for path, document in docs.items():
            if not self.rename_in_workspace(path, roots):
                continue
            ranges = [declaration["range"]] if path == source else []
            ranges.extend(self.symbol_uses(document, symbol))
            if not ranges:
                continue
            offsets = sorted(((document.offset(area["start"]), document.offset(area["end"]))
                              for area in ranges), reverse=True)
            text = document.text
            for start, end in offsets:
                if document.text[start:end] != old_name:
                    raise ValueError("a function name was generated by a macro or changed on disk")
                text = text[:start] + new_name + text[end:]
            updated[path] = text
            edited[path] = [{"range": area, "newText": new_name} for area in ranges]
        self.verify_workspace_rename(docs, edited, overlays, updated)
        return {"changes": {path.as_uri(): edits for path, edits in edited.items()}}

    def verify_workspace_rename(self, documents, edits, original, updated):
        targets = dict.fromkeys(edits)
        for path, document in documents.items():
            if path not in targets and "#include" in document.text:
                self.symbols(document)
                if document.symbol_includes.intersection(edits):
                    targets[path] = None
        covered = set()
        errors = {}
        for path in targets:
            document = documents[path]
            include_dirs, strict = self.project(path)
            options = {"include_dirs": include_dirs, "strict_includes": strict,
                       "warning_handler": lambda *_: None}
            included = set()
            try:
                before = compile_source(path, source_text=document.text, overlays=original,
                                        included_files=included, **options)
            except (NativeError, SourceError) as error:
                errors[path] = error
                continue
            try:
                after = compile_source(path, source_text=updated.get(path, document.text), overlays=updated, **options)
            except (NativeError, SourceError) as error:
                raise ValueError(f"renaming would change {path}: {error}") from error
            if before != after:
                raise ValueError(f"renaming would change the compiled program {path}")
            covered.add(path)
            covered.update(Path(included_path).resolve() for included_path in included)
        if missing := targets.keys() - covered:
            path = min(missing)
            raise ValueError(f"cannot verify the rename in {path}: {errors[path]}")
        for path in edits.keys() - original.keys():
            if read_utf8_source(path) != documents[path].text:
                raise ValueError(f"{path} changed while checking the rename")

    def include_code_actions(self, params):
        context = params["context"]
        if "only" in context and "quickfix" not in context["only"]:
            return []
        error = None
        for diagnostic in context.get("diagnostics", ()):
            if diagnostic.get("source") == "yc" and not diagnostic.get("relatedInformation"):
                error = _UNKNOWN_SYMBOL.fullmatch(diagnostic["message"])
                if error is not None:
                    break
        if error is None:
            return []
        document = self.document(params["textDocument"]["uri"])
        name = error["name"] or error["marker"]
        kinds = {"variable": {6, 3}, "type": {7}, "function": {3}}[error["category"] or "function"]
        short = name.rsplit("::", 1)[-1]
        include_dirs, strict = self.project(document.path)
        directories = tuple(dict.fromkeys((document.path.parent, *include_dirs, *LIBRARY_DIRECTORIES)))
        overlays = self.overlays()
        row = 0
        continued = False
        for line in self.lexical(document).masked.splitlines():
            line = line.lstrip("\ufeff \t")
            if line and not continued and not _INITIAL_DIRECTIVES.match(line):
                break
            continued = bool(line.strip()) and line.rstrip().endswith("\\")
            row += 1
        point = _point(row, int(row == 0 and document.text.startswith("\ufeff")))
        offset = document.offset(point)
        newline = "\r\n" if "\r\n" in document.text else "\n"
        self.symbols(document)
        actions = []
        offered = set()
        for candidate in self.workspace_documents(directories):
            path = candidate.path
            if short not in candidate.text or path == document.path or path in document.symbol_includes:
                continue
            directory = next((item for item in directories if path.is_relative_to(item)), None)
            if directory is None:
                continue
            relative = path.relative_to(directory).as_posix()
            if any(char in relative for char in '"<>\r\n'):
                continue
            symbols = source_symbols(candidate.text, path, include_dirs, overlays=overlays, declarations_only=True)
            if not any(item.kind in kinds and item.name == name and item.position and item.position[0] == path
                       for item in symbols):
                continue
            literal = f'"{relative}"' if directory == document.path.parent else f"<{relative}>"
            if literal in offered:
                continue
            directive = f"#include {literal}"
            insertion = directive + newline
            changed = document.text[:offset] + insertion + document.text[offset:]
            included = set()
            try:
                compile_source(document.path, source_text=changed, overlays=overlays, include_dirs=include_dirs,
                               strict_includes=strict, included_files=included, warning_handler=lambda *_: None)
            except (NativeError, SourceError, OSError, ValueError):
                continue
            if not any(Path(item).resolve() == path for item in included):
                continue
            offered.add(literal)
            actions.append({"title": f"Add {directive}", "kind": "quickfix", "diagnostics": [diagnostic],
                            "edit": {"changes": {document.path.as_uri(): [
                                {"range": {"start": point, "end": point}, "newText": insertion},
                            ]}}})
        if len(actions) == 1:
            actions[0]["isPreferred"] = True
        return actions

    def document_symbols(self, params):
        document = self.document(params["textDocument"]["uri"])
        result = []
        children = {"": result}

        def point(location):
            _, line, column = location
            return _point(line - 1, _units(document.line(line - 1)[:column - 1]))

        for symbol in self.symbols(document):
            if not symbol.position or symbol.position[0] != document.path:
                continue
            name = symbol.name.rsplit("::", 1)[-1]
            start = point(symbol.position)
            selected = _range(start["line"], start["character"], start["character"] + _units(name))
            if not self.hierarchical_outline:
                result.append(self.symbol_info(symbol, document.path, selected))
                continue
            extent = selected if symbol.extent is None else {
                "start": point(symbol.extent[0]), "end": point(symbol.extent[1]),
            }
            entry = {"name": name, "detail": symbol.detail, "kind": _OUTLINE_KINDS[symbol.kind],
                     "range": extent, "selectionRange": selected}
            children.get(symbol.container, result).append(entry)
            if symbol.kind in {7, 9}:
                children[symbol.name] = entry["children"] = []
        return result

    @staticmethod
    def symbol_info(symbol, path, selected):
        return {"name": symbol.name.rsplit("::", 1)[-1], "kind": _OUTLINE_KINDS[symbol.kind],
                "containerName": symbol.container, "location": {"uri": path.as_uri(), "range": selected}}

    def workspace_documents(self, roots=None):
        opened = {document.path: document for document in self.documents.values()}
        yield from opened.values()
        seen = set(opened)
        for root in self.roots if roots is None else roots:
            for directory, subdirectories, files in walk(root):
                subdirectories[:] = sorted(name for name in subdirectories
                                           if not name.startswith(".") and name not in _BUILD_DIRECTORIES)
                for file in sorted(files):
                    if not file.lower().endswith(".y"):
                        continue
                    try:
                        path = (Path(directory) / file).resolve()
                        if path in seen or not path.is_relative_to(root):
                            continue
                        seen.add(path)
                        stat = path.stat()
                        stamp = stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
                        previous, document = self.workspace_cache.get(path, (None, None))
                        if previous != stamp:
                            document = Document(path, read_utf8_source(path))
                            self.workspace_cache[path] = stamp, document
                        yield document
                    except (OSError, ValueError):
                        continue
        if roots is None:
            self.workspace_cache = {path: entry for path, entry in self.workspace_cache.items() if path in seen}

    def workspace_symbols(self, params):
        query = params["query"].strip().casefold()
        matches = []
        for document in self.workspace_documents():
            for symbol in self.symbols(document):
                label = f"{symbol.owner}::{symbol.name}" if symbol.owner else symbol.name
                if query not in label.casefold() or not symbol.position or symbol.position[0] is None:
                    continue
                source, line, column = symbol.position
                if source != document.path:
                    continue
                start = _units(document.line(line - 1)[:column - 1])
                width = _units(symbol.name.rsplit("::", 1)[-1])
                matches.append(self.symbol_info(symbol, document.path, _range(line - 1, start, start + width)))
        return matches

    def formatting(self, params):
        document = self.document(params["textDocument"]["uri"])
        options = params["options"]
        size = options["tabSize"]
        if type(size) is not int or not 1 <= size <= 16:
            raise ValueError("tabSize must be in 1..16")
        formatted = format_source(document.text, " " * size if options["insertSpaces"] else "\t")
        if formatted == document.text:
            return []
        lines = re.split(r"\r\n|\r|\n", document.text)
        area = {"start": _point(0, 0), "end": _point(len(lines) - 1, _units(lines[-1]))}
        return [{"range": area, "newText": formatted}]

    def inlay_hints(self, params):
        document = self.document(params["textDocument"]["uri"])
        start, end = (params["range"][boundary] for boundary in ("start", "end"))
        first, last = (start["line"], start["character"]), (end["line"], end["character"])
        return [hint for hint in document.inlays
                if first <= (hint["position"]["line"], hint["position"]["character"]) < last]

    def run(self):
        requests = {"initialize": self.initialize, "textDocument/completion": self.completion,
                    "textDocument/hover": self.hover, "textDocument/definition": self.definition,
                    "textDocument/references": self.references, "textDocument/documentHighlight": self.document_highlights,
                    "textDocument/prepareRename": self.prepare_rename, "textDocument/rename": self.rename,
                    "textDocument/codeAction": self.include_code_actions,
                    "textDocument/signatureHelp": self.signature_help,
                    "textDocument/documentSymbol": self.document_symbols, "workspace/symbol": self.workspace_symbols,
                    "textDocument/formatting": self.formatting, "textDocument/inlayHint": self.inlay_hints}
        notifications = {"textDocument/didOpen": self.opened, "textDocument/didChange": self.changed,
                         "textDocument/didClose": self.closed, "workspace/didChangeWatchedFiles": self.watched_files_changed}
        while (message := self.transport.read()) is not None:
            method, params = message.get("method"), message.get("params", {})
            if method == "exit":
                return 0 if self.shutdown else 1
            if "id" not in message:
                if self.initialized and not self.shutdown and method in notifications:
                    try:
                        notifications[method](params)
                    except (KeyError, OSError, TypeError, ValueError) as error:
                        self.send(method="window/logMessage", params={"type": 1, "message": str(error)})
                continue
            request_id = message["id"]
            if not self.initialized and method != "initialize":
                self.send(id=request_id, error={"code": -32002, "message": "server is not initialized"})
                continue
            if self.shutdown:
                self.send(id=request_id, error={"code": -32600, "message": "server is shut down"})
                continue
            if method == "shutdown":
                self.shutdown = True
                self.close()
                self.send(id=request_id, result=None)
            elif method in requests:
                try:
                    self.send(id=request_id, result=requests[method](params))
                except (KeyError, OSError, TypeError, ValueError) as error:
                    self.send(id=request_id, error={"code": -32602, "message": str(error)})
            else:
                self.send(id=request_id, error={"code": -32601, "message": "method not supported"})
        return 0


def main():
    transport = MessageStream(sys.stdin.buffer, sys.stdout.buffer)
    server = LanguageServer(transport)
    try:
        return server.run()
    except (OSError, ValueError) as error:
        print(f"yc lsp: {error}", file=sys.stderr)
        return 1
    finally:
        server.close()
