from bisect import bisect_right
import json
from pathlib import Path, PureWindowsPath
import re
import os
import sys
from dataclasses import dataclass

from ..ir import parse_native_constant
from .conditions import evaluate_condition, evaluate_constant
from .integer_literals import character_literal


_MULTILINE_BODY = r'(?:\\[\s\S]|(?!""")[^\\])*+'
_MULTILINE_TEXT = r'"""' + _MULTILINE_BODY + r'"""'
_UNCLOSED_MULTILINE = r'"""' + _MULTILINE_BODY + r'\\?\Z'
_INLINE_QUOTES = (
    r'(?P<string>"(?:\\[^\r\n]|[^"\\\r\n])*")'
    r"|'(?:\\[^\r\n]|[^'\\\r\n])*'"
)
_QUOTED_TEXT = rf"(?P<multiline>{_MULTILINE_TEXT})|" + _INLINE_QUOTES
_NORMALIZATION_TOKEN = re.compile(
    rf"(?P<literal>{_QUOTED_TEXT})|(?P<else_if>\belse\s+if\b)|(?P<logical>&&|\|\|)"
    r"|(?P<space>\s+)|[A-Za-z_0-9]+|.",
)
_SOURCE_TOKENS = re.compile(
    r'^[^\S\r\n]*#include(?:[^\S\r\n]+(?:c|cpp))?[^\S\r\n]*<[^>\r\n]*>|'
    + rf'(?P<multiline>{_MULTILINE_TEXT})|(?P<unclosed_multiline>{_UNCLOSED_MULTILINE})|'
    + _INLINE_QUOTES
    + r'|(?P<comment>//[^\r\n]*|/\*[\s\S]*?(?:\*/|(?P<unclosed>\Z)))',
    re.MULTILINE,
)
_SOURCE_LINE_TOKENS = re.compile(_SOURCE_TOKENS.pattern + r"|(?P<newline>\n)", re.MULTILINE)
_NON_NEWLINE = re.compile(r"[^\r\n]")
_NATIVE_INCLUDE = re.compile(r"#include\s+(c|cpp)(?=\s|$)\s*(.*)")
_NATIVE_CONSTANT_DIRECTIVE = re.compile(r"#native_constant(?:\s+(.*))?")
_EMBED_DIRECTIVE = re.compile(r'#(embed|embed_text)\s+([A-Za-z][A-Za-z0-9_]*)\s+"([^"\r\n]+)"')
_EMBED_LIMIT = 1024 * 1024


_MACRO_WORDS = re.compile(_QUOTED_TEXT + r"|(?P<word>\b\w+\b)")
_MACRO_WORD_NAME = re.compile(r"\w+")
_MACRO_DELIMITERS = re.compile(_QUOTED_TEXT + r"|(?P<delimiter>[()[\]{},])")
_ARGUMENT_CLOSERS = {"(": ")", "[": "]", "{": "}"}
_ENUM_PATTERN = r"^[^\S\r\n]*enum\b[^{};]*\{(?P<members>[^}]*)\}[^\S\r\n]*;?"
_ENUM_DECLARATION = re.compile(_ENUM_PATTERN, re.MULTILINE)
_ENUM_OR_LITERAL = re.compile(_QUOTED_TEXT + "|" + _ENUM_PATTERN, re.MULTILINE)
_TYPEDEF_DECLARATION = re.compile(r"^\s*typedef\s+([^;]+?)\s+(\w+)\s*(?:;|$)")
_CONST_DECLARATION = re.compile(r"^\s*const\s+(\w+)\s+(\w+)\s*=\s*")
_STATEMENT_END = re.compile(_QUOTED_TEXT + r"|(?P<end>;)")
_CONDITIONAL = re.compile(r"#(ifdef|ifndef|if|elif|else|endif)(?!\w)(.*)")
_FUNCTION_MACRO = re.compile(r"^(\w+)\(([^)]*)\)\s+(.*)", re.DOTALL)


def _source_lines(text):
    """Yield the first physical line, line count, and source of each logical line."""
    if '"""' not in text:
        for index, line in enumerate(text.split("\n")):
            yield index, 1, line
        return

    first = start = 0
    for token in _SOURCE_LINE_TOKENS.finditer(text):
        if token.lastgroup != "newline":
            continue
        line = text[start:token.start()]
        width = line.count("\n") + 1
        yield first, width, line
        first += width
        start = token.end()
    line = text[start:]
    yield first, line.count("\n") + 1, line


def _substitute_macro_words(text, replacements):
    return _MACRO_WORDS.sub(lambda token: replacements.get(token.group("word"), token.group()), text)


def _code_words(text):
    return {word for token in _MACRO_WORDS.finditer(text)
            if (word := token.group("word")) is not None}


def _replace_word(text, word, replacement):
    pattern = re.compile(_QUOTED_TEXT + r"|(?P<word>\b" + re.escape(word) + r"\b)")
    return pattern.sub(lambda token: replacement if token.lastgroup == "word" else token.group(), text)


def _function_macro(text):
    if match := _FUNCTION_MACRO.fullmatch(text):
        name, arguments, body = match.groups()
        parameters = tuple(value.strip() for value in arguments.split(",") if value.strip())
        return name, (parameters, body)
    return None


def _macro_arguments(line, start):
    """Find the arguments and closing position of an invocation."""
    closers = [")"]
    args = []
    for token in _MACRO_DELIMITERS.finditer(line, start):
        delimiter = token.group("delimiter")
        if delimiter is None:
            continue
        if delimiter in _ARGUMENT_CLOSERS:
            closers.append(_ARGUMENT_CLOSERS[delimiter])
        elif delimiter == ",":
            if len(closers) == 1:
                args.append(line[start:token.start()].strip())
                start = token.end()
        elif delimiter != closers.pop():
            return None
        elif not closers:
            args.append(line[start:token.start()].strip())
            return args, token.end()
    return None


def _expand_function_macro(line, name, params, body, pattern):
    parts = []
    start = 0
    for call in pattern.finditer(line):
        if call.lastgroup != "call" or call.start() < start:
            continue
        invocation = _macro_arguments(line, call.end())
        if invocation is None:
            break
        args, end = invocation
        arguments = {
            param: _expand_function_macro(arg, name, params, body, pattern)
            for param, arg in zip(params, args)
        }
        expanded = _substitute_macro_words(body, arguments)
        if any(token.lastgroup == "call" for token in pattern.finditer(expanded)):
            raise ValueError(f"recursive function macro: {name}")
        parts.extend((line[start:call.start()], expanded))
        start = end
    if not parts:
        return line
    parts.append(line[start:])
    return "".join(parts)


class SourceError(ValueError):
    """A diagnostic located in the original source or an included file."""

    def __init__(self, path, line, column, detail):
        self.path = path
        self.line = line
        self.column = column
        self.detail = detail
        location = f"{path or '<input>'}:{line}"
        if column is not None:
            location += f":{column}"
        super().__init__(f"{location}: error: {detail}")


def read_utf8_source(path):
    try:
        with open(path, encoding="utf-8-sig") as source:
            return source.read()
    except UnicodeDecodeError as error:
        prefix = error.object[:error.start].decode("utf-8")
        prefix = prefix.replace("\r\n", "\n").replace("\r", "\n")
        line = prefix.count("\n") + 1
        column = len(prefix) - prefix.rfind("\n")
        raise SourceError(path, line, column, "invalid UTF-8") from error


@dataclass
class _ConditionalBranch:
    parent_active: bool
    line: int
    column: int
    selected: bool
    saw_else: bool = False


@dataclass(frozen=True)
class _NormalizedSource:
    text: str
    offsets: list[int]
    line_starts: list[int]
    origins: list

    def location(self, offset):
        if not 0 <= offset < len(self.offsets):
            return None
        position = self.offsets[offset]
        line = bisect_right(self.line_starts, position) - 1
        origin = self.origins[line] if line < len(self.origins) else None
        if origin is None:
            return None
        path, source_line, unchanged = origin
        column = position - self.line_starts[line] + 1 if unchanged else None
        return path, source_line, column


class _ConditionalDirectives:
    """Share definitions across files while keeping each file's branches local."""

    def __init__(self, source_path=None, defined=None, values=None, functions=None):
        self.active = True
        self._pending_definition = None
        self._source_path = source_path
        self._branches = []
        self._defined = set() if defined is None else defined
        self._values = {} if values is None else values
        self._functions = {} if functions is None else functions

    @property
    def continued_define(self):
        return self._pending_definition is not None

    def child(self, source_path):
        return _ConditionalDirectives(source_path, self._defined, self._values, self._functions)

    def finish(self):
        if self._branches:
            branch = self._branches[-1]
            raise SourceError(self._source_path, branch.line, branch.column,
                              "conditional directive has no matching #endif")

    def _condition(self, expression, line, column):
        try:
            return evaluate_condition(expression, self._values, self._defined, self._functions)
        except RecursionError as error:
            raise SourceError(self._source_path, line, column, "conditional expression is too deeply nested") from error
        except ValueError as error:
            raise SourceError(self._source_path, line, column, str(error)) from error

    def _define(self, body):
        if body.endswith("\\"):
            self._pending_definition = body[:-1].rstrip()
            return
        self._pending_definition = None
        if self.active and (fields := body.split(None, 1)):
            name, function, _ = fields[0].partition("(")
            self._defined.add(name)
            if function:
                self._values.pop(name, None)
                if definition := _function_macro(body):
                    self._functions[name] = definition[1]
            else:
                self._values[name] = fields[1] if len(fields) > 1 else ""
                self._functions.pop(name, None)

    def keep(self, stripped, line_number, column):
        if self.continued_define:
            self._define(self._pending_definition + " " + stripped)
            return self.active
        if conditional := _CONDITIONAL.fullmatch(stripped):
            directive, expression = conditional.groups()
            self._branch(directive, expression.strip(), line_number, column)
            return False
        if stripped.startswith("#define"):
            self._define(stripped[len("#define"):].strip())
        elif self.active and stripped.startswith("#undef"):
            directive = "#undefine" if stripped.startswith("#undefine") else "#undef"
            name = stripped[len(directive):].strip()
            self._defined.discard(name)
            self._values.pop(name, None)
            self._functions.pop(name, None)
        return self.active

    def _branch(self, directive, expression, line, column):
        if directive in {"if", "ifdef", "ifndef"}:
            if directive == "if":
                selected = self.active and self._condition(expression, line, column)
            else:
                if not re.fullmatch(r"\w+", expression):
                    raise SourceError(self._source_path, line, column, f"#{directive} expects a macro name")
                selected = self.active and (expression in self._defined) == (directive == "ifdef")
            self._branches.append(_ConditionalBranch(self.active, line, column, selected))
            self.active = selected
            return
        if not self._branches:
            raise SourceError(self._source_path, line, column, f"#{directive} has no matching #ifdef or #ifndef or #if")
        if directive in {"else", "endif"} and expression:
            raise SourceError(self._source_path, line, column, f"unexpected text after #{directive}")
        branch = self._branches[-1]
        if directive == "endif":
            self.active = self._branches.pop().parent_active
            return
        if branch.saw_else:
            detail = "duplicate #else in conditional block" if directive == "else" else "#elif after #else"
            raise SourceError(self._source_path, line, column, detail)
        eligible = branch.parent_active and not branch.selected
        if directive == "else":
            branch.saw_else = True
            self.active = eligible
        else:
            self.active = eligible and self._condition(expression, line, column)
        branch.selected |= self.active


class Preprocesser:
    """预处理器 —— 处理 #include / #define / #ifdef / 注释 / 空格"""

    def __init__(self, *, strict_includes=False, include_dirs=(), warning_handler=None, overlays=None):
        self.strict_includes = strict_includes
        self._include_dirs = tuple(include_dirs)
        self._warning_handler = warning_handler
        self._overlays = {os.path.normcase(os.path.abspath(path)): text for path, text in (overlays or {}).items()}
        self._diagnostic_source = None
        # 标准库搜索路径（相对于项目根目录）
        self._lib_dirs = []
        self._included_files = set()  # 防止重复 include
        self.native_headers = {}
        self.native_constants = {}

    def _warn(self, path, line, column, detail):
        if self._warning_handler is not None:
            self._warning_handler(path, line, column, detail)
        else:
            print(f"{path or '<input>'}:{line}:{column}: warning: {detail}", file=sys.stderr)

    def set_lib_dirs(self, dirs):
        """设置标准库搜索路径列表"""
        self._lib_dirs = list(dirs)

    # ─────────────────────────────────────────────
    #  注释处理
    # ─────────────────────────────────────────────
    def process_note(self, text, *, source_path=None):
        """Blank comments while preserving quoted text and source positions."""
        def replace(match):
            if match.group("unclosed") is not None or match.group("unclosed_multiline") is not None:
                index = match.start()
                line = text.count("\n", 0, index) + 1
                column = index - text.rfind("\n", 0, index)
                detail = ("unterminated multiline text literal" if match.group("unclosed_multiline") is not None
                          else "unterminated block comment")
                raise SourceError(source_path, line, column, detail)
            comment = match.group("comment")
            return _NON_NEWLINE.sub(" ", comment) if comment is not None else match.group(0)

        return _SOURCE_TOKENS.sub(replace, text)

    def plain_source_location(self, source, normalized, offset):
        """Map an unexpanded source position through normalization."""
        offsets = []
        if self.normalize_code(self.process_note(source), offsets=offsets) != normalized:
            return None
        if not 0 <= offset < len(offsets):
            return None
        location = offsets[offset]
        return source.count("\n", 0, location) + 1, location - source.rfind("\n", 0, location)

    def statement_locations(self, normalized, offsets):
        source = self._diagnostic_source
        if source is None or source.text != normalized:
            return {}
        locations = {}
        for offset in offsets:
            if location := source.location(offset):
                path, line, _ = location
                locations[offset] = str(path), line
        return locations

    def source_location(self, normalized, offset):
        """Locate a diagnostic in the original source or an included file."""
        source = self._diagnostic_source
        return source.location(offset) if source is not None and source.text == normalized else None

    def normalize_code(self, text, *, offsets=None):
        """Normalize tokens without changing quoted strings or losing source columns."""
        parts = []
        space = None
        end = 0
        for token in _NORMALIZATION_TOKEN.finditer(text):
            tag = token.lastgroup
            value = token[0]
            start = token.start()
            positions = None
            if tag == "space":
                space = start
                continue
            if (tag == "literal" and token.group("string") is not None and start > 0 and text[start - 1] == "f"
                    and (start < 2 or not (text[start - 2].isalnum() or text[start - 2] == "_"))):
                value, positions = self._normalize_interpolation(value, start)
            elif tag == "literal" and token.group("string") is None and token.group("multiline") is None:
                character = character_literal(value)
                if character is not None:
                    value = str(character)
            elif tag == "else_if":
                value = "elif"
            elif tag == "logical":
                value = "~and~" if value == "&&" else "~or~"
            if space is not None and parts:
                left, right = parts[-1][-1], value[0]
                separates_words = (left.isalnum() or left == "_") and (right.isalnum() or right == "_")
                assertion = parts[-1] == "assert" and (len(parts) == 1 or parts[-2] in {"{", "}", ";"})
                if separates_words or assertion:
                    parts.append(" ")
                    if offsets is not None:
                        offsets.append(space)
            space = None
            parts.append(value)
            end = token.end()
            if offsets is not None:
                offsets.extend(positions if positions is not None else
                               range(start, end) if value == token[0] else [start] * len(value))
        if offsets is not None:
            offsets.append(end)
        return "".join(parts)

    def _normalize_interpolation(self, literal, start):
        pieces, positions = [], []
        cursor = 0
        for match in re.finditer(r"\\.|\{\{|\}\}|\{([^{}\r\n]+)\}", literal):
            if match[1] is None:
                continue
            first, last = match.span(1)
            pieces.append(literal[cursor:first])
            positions.extend(range(start + cursor, start + first))
            local = []
            pieces.append(self.normalize_code(match[1], offsets=local))
            positions.extend(start + first + offset for offset in local[:-1])
            cursor = last
        pieces.append(literal[cursor:])
        positions.extend(range(start + cursor, start + len(literal)))
        return "".join(pieces), positions

    @property
    def included_files(self):
        return frozenset(self._included_files)

    def _resolve_include_path(self, raw_path, source_dir=None, *, allow_overlay=True):
        """解析 include 路径，支持 <lib> 和 "path" 格式"""
        raw_path = raw_path.strip()

        def exists(path, physical):
            return (allow_overlay and self._overlays and os.path.normcase(os.path.abspath(path)) in self._overlays
                    or physical(path))

        if raw_path.startswith('<') and raw_path.endswith('>'):
            # 标准库路径 <stdio.y> → 在 lib_dirs 中搜索
            lib_name = raw_path[1:-1]
            for lib_dir in (*self._include_dirs, *self._lib_dirs):
                full_path = os.path.join(lib_dir, lib_name)
                if exists(full_path, os.path.exists):
                    return full_path
            # 兼容旧格式：<lib/lib.txt> 直接作为相对路径
            if exists(lib_name, os.path.exists):
                return lib_name
            return None
        elif raw_path.startswith('"') and raw_path.endswith('"'):
            # 用户路径 "path/to/file.y"
            path = raw_path[1:-1]
            if source_dir is not None:
                relative = os.path.join(source_dir, path)
                if exists(relative, os.path.isfile):
                    return relative
            if exists(path, os.path.exists):
                return path
            for directory in self._include_dirs:
                candidate = os.path.join(directory, path)
                if exists(candidate, os.path.isfile):
                    return candidate
            return None
        else:
            # 兼容旧格式：#include<lib/lib.txt> 没有空格
            if exists(raw_path, os.path.exists):
                return raw_path
            return None

    def _embed_definition(self, directive, source_dir, source_path, line, column):
        def error(message):
            return SourceError(source_path, line, column, message)

        match = _EMBED_DIRECTIVE.fullmatch(directive)
        if match is None:
            raise error('expected #embed NAME "file" or #embed_text NAME "file"')
        kind, name, spelling = match.groups()
        relative = Path(spelling)
        windows = PureWindowsPath(spelling)
        if (not source_dir or relative.is_absolute() or windows.anchor or ":" in spelling
                or ".." in windows.parts or ".." in relative.parts):
            raise error("embedded resource requires a relative path within the source directory")
        try:
            root = Path(source_dir).resolve()
            resource = (root / relative).resolve()
            if not resource.is_relative_to(root):
                raise error("embedded resource resolves outside the source directory")
            if not resource.is_file():
                raise error(f"embedded resource is not a file: {spelling}")
            with resource.open("rb") as stream:
                data = stream.read(_EMBED_LIMIT + 1)
        except OSError as cause:
            raise error(f"could not read embedded resource {spelling!r}: {cause}") from cause
        if len(data) > _EMBED_LIMIT:
            raise error(f"embedded resource exceeds {_EMBED_LIMIT} bytes")
        self._included_files.add(str(resource))
        if kind == "embed_text":
            try:
                literal = "u8" + json.dumps(data.decode("utf-8"), ensure_ascii=False)
            except UnicodeDecodeError as cause:
                raise error(f"embedded text is not UTF-8: {spelling}") from cause
        else:
            encoded = "".join(f"\\x{byte:02x}" for byte in data)
            literal = f'b"{encoded}"'
        return f"#define {name} {literal}"

    def process_include(self, text, source_dir=None, *, source_path=None, _conditions=None, _origins=None):
        lines = _source_lines(self.process_note(text, source_path=source_path))
        code = []
        for first, width, line in lines:
            line_number = first + 1
            stripped = line.strip()
            include = stripped.startswith("#include")
            column = len(line) - len(line.lstrip()) + 1 if stripped.startswith("#") else 1
            directive = True
            if _conditions is not None:
                directive = not _conditions.continued_define
                include = include and directive
                if not _conditions.keep(stripped, line_number, column):
                    continue
                if directive and stripped.startswith("#error") and (error := re.fullmatch(r"#error(?:\s+(.*))?", stripped)):
                    detail = error.group(1) or "explicit #error directive"
                    raise SourceError(source_path, line_number, column, detail)
            if directive and re.match(r"#embed(?:_text)?\b", stripped):
                line = self._embed_definition(stripped, source_dir, source_path, line_number, column)
            if directive and (native_constant := _NATIVE_CONSTANT_DIRECTIVE.fullmatch(stripped)):
                try:
                    declaration = parse_native_constant(native_constant.group(1) or "")
                except ValueError as error:
                    raise SourceError(source_path, line_number, column, str(error)) from error
                self.native_constants[declaration] = None
                continue
            if include:
                if native := _NATIVE_INCLUDE.fullmatch(stripped):
                    language, header = native.groups()
                    if re.fullmatch(r'"[^"\r\n]+"', header):
                        resolved = self._resolve_include_path(header, source_dir, allow_overlay=False)
                        if resolved is None or not os.path.isfile(resolved):
                            raise SourceError(source_path, line_number, column, f"native header not found: {header}")
                        header = os.path.abspath(resolved)
                    elif not re.fullmatch(r"<[^<>\r\n]+>", header):
                        raise SourceError(source_path, line_number, column, "expected a native header in < > or quotes")
                    self.native_headers[language, header] = None
                    continue
                raw_path = stripped[len("#include"):].strip()
                file_path = self._resolve_include_path(raw_path, source_dir)
                location = f"{source_path or '<input>'}:{line_number}:{column}"

                if file_path is None:
                    detail = f"include file not found: {raw_path}"
                    if self.strict_includes:
                        raise SourceError(source_path, line_number, column, detail)
                    self._warn(source_path, line_number, column, detail)
                    continue

                # 防止重复包含
                abs_path = os.path.abspath(file_path)
                if abs_path in self._included_files:
                    continue
                self._included_files.add(abs_path)

                try:
                    overlay = self._overlays.get(os.path.normcase(abs_path))
                    content = read_utf8_source(abs_path) if overlay is None else overlay
                except SourceError as error:
                    raise ValueError(f"{location}: include file is not UTF-8: {abs_path}\n{error}") from error
                except OSError as error:
                    detail = f"could not read include file {abs_path}: {error}"
                    if self.strict_includes:
                        raise SourceError(source_path, line_number, column, detail) from error
                    self._warn(source_path, line_number, column, detail)
                    continue
                code.append(self.process_include(
                    content, os.path.dirname(abs_path), source_path=abs_path,
                    _conditions=None if _conditions is None else _conditions.child(abs_path),
                    _origins=_origins,
                ))
            else:
                code.append(line + "\n")
                if _origins is not None:
                    _origins.extend((source_path, number, True) for number in range(line_number, line_number + width))
        if _conditions is not None:
            _conditions.finish()
        return "".join(code)

    # ─────────────────────────────────────────────
    #  #define 处理（支持函数式宏、多行宏、#undef）
    # ─────────────────────────────────────────────
    def process_define(self, text, *, _include_origins=None, _output_origins=None):
        simple_macros = {}  # name → replacement_text
        ordered_macros = None
        func_macros = {}    # name → (param_list, body_template)
        lines = list(_source_lines(text))
        code = ""
        i = 0
        while i < len(lines):
            first, width, original = lines[i]
            line = original
            origin = (_include_origins[first] if _include_origins is not None and first < len(_include_origins)
                      else None)
            while declaration := _CONST_DECLARATION.match(line):
                start = declaration.end()
                end = next((token for token in _STATEMENT_END.finditer(line, start)
                            if token.lastgroup == "end"), None)
                if end is None:
                    break
                kind, name = declaration.groups()
                value = line[start:end.start()].strip()
                if not value:
                    break
                if kind in {"int", "double", "bool"}:
                    try:
                        integer = evaluate_constant(value, simple_macros, func_macros)
                    except (ValueError, RecursionError) as error:
                        detail = str(error) if isinstance(error, ValueError) else "constant expression is too deeply nested"
                        if origin is None:
                            raise ValueError(detail) from error
                        path, line_number, exact = origin
                        column = len(original) - len(line) + start + 1 if exact else None
                        raise SourceError(path, line_number, column, f"constant {name!r}: {detail}") from error
                    value = ("true" if integer else "false") if kind == "bool" else str(integer)
                simple_macros[name] = value
                func_macros.pop(name, None)
                ordered_macros = None
                line = line[end.end():]
            stripped = line.strip()

            # ── #define ──
            if stripped.startswith("#define"):
                define_body = stripped[len("#define"):].strip()

                # 处理多行宏（\ 续行）
                while define_body.endswith("\\") and i + 1 < len(lines):
                    define_body = define_body[:-1].strip()  # 去掉 \
                    i += 1
                    define_body += " " + lines[i][2].strip()

                # 判断是函数式宏还是简单宏
                # 函数式宏: NAME(a,b) body
                if macro := _function_macro(define_body):
                    name, function = macro
                    func_macros[name] = function
                else:
                    # 简单宏: NAME value
                    parts = define_body.split(None, 1)
                    if len(parts) >= 2:
                        simple_macros[parts[0]] = parts[1]
                        ordered_macros = None
                    elif len(parts) == 1:
                        # #define FLAG （无值，用于 #ifdef 检查）
                        simple_macros[parts[0]] = ""
                        ordered_macros = None

            # ── #undef / #undefine ──
            elif stripped.startswith("#undef") or stripped.startswith("#undefine"):
                if stripped.startswith("#undefine"):
                    name = stripped[len("#undefine"):].strip()
                else:
                    name = stripped[len("#undef"):].strip()
                simple_macros.pop(name, None)
                ordered_macros = None
                func_macros.pop(name, None)

            # ── 普通代码行：执行宏替换 ──
            else:
                if ordered_macros is None:
                    ordered_macros = [
                        (name, simple_macros[name], _MACRO_WORD_NAME.fullmatch(name) is not None)
                        for name in sorted(simple_macros, key=len, reverse=True) if simple_macros[name]
                    ]
                try:
                    expanded = self._expand_macros(line, ordered_macros, func_macros)
                except ValueError as error:
                    if origin is None:
                        raise
                    path, line_number, _ = origin
                    raise SourceError(path, line_number, None, str(error)) from error
                code += expanded + "\n"
                if _output_origins is not None:
                    output_width = expanded.count("\n") + 1
                    if output_width == width:
                        physical = list(_include_origins[first:first + width]) if _include_origins is not None else []
                        physical.extend([None] * (width - len(physical)))
                        _output_origins.extend(self._preserve_origin(item, original == expanded) for item in physical)
                    else:
                        _output_origins.extend([self._preserve_origin(origin, False)] * output_width)

            i += 1
        return code

    def _expand_macros(self, line, simple_macros, func_macros):
        for name, (params, body) in func_macros.items():
            pattern = re.compile(_QUOTED_TEXT + r"|(?P<call>\b" + re.escape(name) + r"\()")
            line = _expand_function_macro(line, name, params, body, pattern)
        words = _code_words(line) if len(simple_macros) > 1 else None
        for name, value, whole_word in simple_macros:
            if words is not None and whole_word and name not in words:
                continue
            expanded = _replace_word(line, name, value)
            if words is not None and expanded != line:
                # Earlier substitutions can add a later macro name or change quoting.
                words = _code_words(expanded)
            line = expanded
        return line

    # ─────────────────────────────────────────────
    #  条件编译 #ifdef / #ifndef / #else / #endif
    # ─────────────────────────────────────────────
    def process_conditional(self, text):
        """Apply conditionals to source whose includes have already been resolved."""
        conditions = _ConditionalDirectives()
        result = []
        for first, _, line in _source_lines(text):
            number = first + 1
            clean = line.lstrip()
            if conditions.keep(clean.rstrip(), number, len(line) - len(clean) + 1):
                result.append(line)
        conditions.finish()
        return "\n".join(result)

    # ─────────────────────────────────────────────
    #  连续减法/除法左结合化
    # ─────────────────────────────────────────────
    def process_chain_ops(self, text):
        """将连续减法 a-b-c 转为 (a-b)-c，连续除法同理。
        只处理赋值右侧的表达式中的连续运算符。
        """
        import re
        # 对每个语句(;分隔)做处理
        result = []
        for stmt in text.split(";"):
            # 找赋值号位置（排除 == <= >= !=）
            eq_pos = -1
            i = 0
            while i < len(stmt):
                if stmt[i] == '=' and (i == 0 or stmt[i-1] not in '<>!=') and (i+1 >= len(stmt) or stmt[i+1] != '='):
                    eq_pos = i
                    break
                i += 1
            if eq_pos >= 0:
                left = stmt[:eq_pos+1]
                right = stmt[eq_pos+1:]
                right = self._parenthesize_chain(right, "-")
                right = self._parenthesize_chain(right, "/")
                stmt = left + right
            result.append(stmt)
        return ";".join(result)

    def _parenthesize_chain(self, expr, op):
        """对表达式中连续的op运算符添加括号实现左结合。
        例如 10-3-2 → (10-3)-2
        """
        if expr.count(op) < 2:
            return expr
        # 找到所有顶层op的位置（不在括号/方括号内）
        positions = []
        depth = 0
        i = 0
        while i < len(expr):
            c = expr[i]
            if c in ('(', '['):
                depth += 1
            elif c in (')', ']'):
                depth -= 1
            elif c == op and depth == 0:
                # 排除负号/除法：前面是运算符或赋值号或开头
                if i == 0:
                    i += 1
                    continue
                prev = expr[i-1]
                if prev in ('(', ',', '+', '-', '*', '/', '%', '<', '>', '!', '&', '|', '^', '='):
                    i += 1
                    continue
                positions.append(i)
            i += 1
        if len(positions) < 2:
            return expr
        # 从左到右，每遇到第二个op就给前面的部分加括号
        # 10-3-2: positions=[2,4] → "(10-3)-2"
        result = expr
        offset = 0
        for k in range(1, len(positions)):
            pos = positions[k] + offset
            result = "(" + result[:pos] + ")" + result[pos:]
            offset += 2
        return result

    # ─────────────────────────────────────────────
    #  enum 枚举类型
    # ─────────────────────────────────────────────
    def process_enum(self, text, *, _origins=None):
        """Translate enum members into integer constants in declaration order."""
        def definitions(declaration):
            body = declaration.group("members")
            if body is None:
                return [(declaration.group(), declaration.start())]
            invocation = _macro_arguments(body + ")", 0)
            if invocation is None:
                return [(declaration.group(), declaration.start())]
            previous = None
            result = []
            cursor = 0
            for member in invocation[0]:
                if not member:
                    continue
                position = body.index(member, cursor)
                cursor = position + len(member)
                name, separator, assigned = member.partition("=")
                name = name.strip()
                if not _MACRO_WORD_NAME.fullmatch(name) or not name[0].isalpha():
                    return [(declaration.group(), declaration.start())]
                value = " ".join(assigned.splitlines()) if separator else f"{previous} + 1" if previous else "0"
                result.append((f"const int {name} = {value};\n", declaration.start("members") + position))
                previous = name
            return result

        pattern = _ENUM_OR_LITERAL if '"""' in text else _ENUM_DECLARATION
        if _origins is None:
            return pattern.sub(lambda declaration: "".join(code for code, _ in definitions(declaration)),
                                         text)
        declarations = tuple(match for match in pattern.finditer(text) if match.group("members") is not None)
        if not declarations:
            return text
        line_starts = [0, *(match.end() for match in re.finditer("\n", text))]
        records = list(_origins) + [None] * (len(line_starts) - len(_origins))
        chunks = []
        mapped = []
        cursor = source_line = 0
        for declaration in declarations:
            line = bisect_right(line_starts, declaration.start()) - 1
            members = definitions(declaration)
            unchanged = records[source_line:line]
            if unchanged and cursor != line_starts[source_line]:
                unchanged[0] = self._preserve_origin(unchanged[0], False)
            mapped.extend(unchanged)
            for code, position in members:
                member_line = bisect_right(line_starts, position) - 1
                mapped.extend([self._preserve_origin(records[member_line], False)] * code.count("\n"))
            chunks.extend((text[cursor:declaration.start()], "".join(code for code, _ in members)))
            cursor = declaration.end()
            source_line = bisect_right(line_starts, cursor) - 1
        suffix = records[source_line:]
        if suffix and cursor != line_starts[source_line]:
            suffix[0] = self._preserve_origin(suffix[0], False)
        mapped.extend(suffix)
        _origins[:] = mapped
        chunks.append(text[cursor:])
        return "".join(chunks)

    @staticmethod
    def _preserve_origin(origin, identical):
        if origin is None:
            return None
        path, line, exact = origin
        return path, line, exact and identical

    def process_typedef(self, text, *, _origins=None):
        """Resolve declared aliases without changing quoted text."""
        typedefs = {}
        result = []
        for first, width, original in _source_lines(text):
            line = original
            while declaration := _TYPEDEF_DECLARATION.match(line):
                type_name, alias = declaration.groups()
                typedefs[alias] = _substitute_macro_words(type_name.strip(), typedefs)
                line = line[declaration.end():]
            for alias, type_name in typedefs.items():
                line = _replace_word(line, alias, type_name)
            result.append(line)
            if _origins is not None and line != original:
                last = min(first + width, len(_origins))
                for index in range(first, last):
                    _origins[index] = self._preserve_origin(_origins[index], False)
        return "\n".join(result)

    def process(self, text, source_path=None, *, track_locations=False):
        """完整预处理流水线"""
        self._included_files.clear()
        self.native_headers.clear()
        self.native_constants.clear()
        self._diagnostic_source = None
        include_origins = [] if track_locations else None
        source_dir = os.path.dirname(os.path.abspath(source_path)) if source_path is not None else None
        if source_path is not None:
            self._included_files.add(os.path.abspath(source_path))
        included = self.process_include(
            text, source_dir, source_path=source_path, _conditions=_ConditionalDirectives(source_path),
            _origins=include_origins,
        )
        text = self.process_enum(included, _origins=include_origins)
        text = self.process_typedef(text, _origins=include_origins)
        if include_origins is not None:
            origins = []
            text = self.process_define(text, _include_origins=include_origins, _output_origins=origins)
            offsets = []
            normalized = self.normalize_code(text, offsets=offsets)
            line_starts = [0, *(token.end() for token in re.finditer("\n", text))]
            self._diagnostic_source = _NormalizedSource(normalized, offsets, line_starts, origins)
            return normalized
        return self.normalize_code(self.process_define(text))
