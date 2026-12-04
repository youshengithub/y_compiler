from bisect import bisect_right
import re
import os
import sys


_QUOTED_TEXT = (
    r'(?P<string>"(?:\\[^\r\n]|[^"\\\r\n])*")'
    r"|'(?:\\[^\r\n]|[^'\\\r\n])*'"
)
_LITERALS = re.compile(_QUOTED_TEXT)
_SOURCE_TOKENS = re.compile(
    r'^[^\S\r\n]*#include[^\S\r\n]*<[^>\r\n]*>|'
    + _QUOTED_TEXT
    + r'|(?P<comment>//[^\r\n]*|/\*[\s\S]*?(?:\*/|(?P<unclosed>\Z)))',
    re.MULTILINE,
)
_NON_NEWLINE = re.compile(r"[^\r\n]")

_MACRO_WORDS = re.compile(_QUOTED_TEXT + r"|(?P<word>\b\w+\b)")
_MACRO_WORD_NAME = re.compile(r"\w+")
_MACRO_DELIMITERS = re.compile(_QUOTED_TEXT + r"|(?P<delimiter>[()[\]{},])")
_ARGUMENT_CLOSERS = {"(": ")", "[": "]", "{": "}"}
_ENUM_DECLARATION = re.compile(r"^[^\S\r\n]*enum\b[^{};]*\{([^}]*)\}[^\S\r\n]*;?", re.MULTILINE)
_TYPEDEF_DECLARATION = re.compile(r"^\s*typedef\s+([^;]+?)\s+(\w+)\s*(?:;|$)")
_CONST_DECLARATION = re.compile(r"^\s*const\s+\w+\s+(\w+)\s*=\s*")
_STATEMENT_END = re.compile(_QUOTED_TEXT + r"|(?P<end>;)")


def _substitute_macro_words(text, replacements):
    return _MACRO_WORDS.sub(lambda token: replacements.get(token.group("word"), token.group()), text)


def _code_words(text):
    return {word for token in _MACRO_WORDS.finditer(text)
            if (word := token.group("word")) is not None}


def _replace_word(text, word, replacement):
    pattern = re.compile(_QUOTED_TEXT + r"|(?P<word>\b" + re.escape(word) + r"\b)")
    return pattern.sub(lambda token: replacement if token.lastgroup == "word" else token.group(), text)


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


class _ConditionalDirectives:
    """Share definitions across files while keeping each file's branches local."""

    def __init__(self, source_path=None, defined=None):
        self.active = True
        self.continued_define = False
        self._source_path = source_path
        self._branches = []
        self._defined = set() if defined is None else defined

    def child(self, source_path):
        return _ConditionalDirectives(source_path, self._defined)

    def finish(self):
        if self._branches:
            _, opening_line, opening_column, _ = self._branches[-1]
            raise SourceError(self._source_path, opening_line, opening_column,
                              "conditional directive has no matching #endif")

    def keep(self, stripped, line_number, column):
        if self.continued_define:
            self.continued_define = stripped.endswith("\\")
            return self.active
        if stripped.startswith(("#ifdef", "#ifndef")):
            directive = "#ifdef" if stripped.startswith("#ifdef") else "#ifndef"
            name = stripped[len(directive):].strip()
            if not re.fullmatch(r"\w+", name):
                raise SourceError(self._source_path, line_number, column,
                                  f"{directive} expects a macro name")
            self._branches.append((self.active, line_number, column, False))
            self.active = self.active and (name in self._defined) == (directive == "#ifdef")
            return False
        if stripped in ("#else", "#endif"):
            if not self._branches:
                raise SourceError(self._source_path, line_number, column,
                                  f"{stripped} has no matching #ifdef or #ifndef")
            parent_active, opening_line, opening_column, saw_else = self._branches[-1]
            if stripped == "#else":
                if saw_else:
                    raise SourceError(self._source_path, line_number, column,
                                      "duplicate #else in conditional block")
                self._branches[-1] = (parent_active, opening_line, opening_column, True)
                self.active = parent_active and not self.active
            else:
                self._branches.pop()
                self.active = parent_active
            return False
        if stripped.startswith("#define"):
            self.continued_define = stripped.endswith("\\")
            fields = stripped[len("#define"):].split(None, 1)
            if self.active and fields:
                self._defined.add(fields[0].split("(", 1)[0])
        elif self.active and stripped.startswith("#undef"):
            directive = "#undefine" if stripped.startswith("#undefine") else "#undef"
            self._defined.discard(stripped[len(directive):].strip())
        return self.active


class Preprocesser:
    """预处理器 —— 处理 #include / #define / #ifdef / 注释 / 空格"""

    def __init__(self, *, strict_includes=False, include_dirs=(), warning_handler=None):
        self.strict_includes = strict_includes
        self._include_dirs = tuple(include_dirs)
        self._warning_handler = warning_handler
        self._diagnostic_source = None
        # 标准库搜索路径（相对于项目根目录）
        self._lib_dirs = []
        self._included_files = set()  # 防止重复 include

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
            if match.group("unclosed") is not None:
                index = match.start()
                line = text.count("\n", 0, index) + 1
                column = index - text.rfind("\n", 0, index)
                raise SourceError(source_path, line, column, "unterminated block comment")
            comment = match.group("comment")
            return _NON_NEWLINE.sub(" ", comment) if comment is not None else match.group(0)

        return _SOURCE_TOKENS.sub(replace, text)

    def plain_source_location(self, source, normalized, offset):
        """Map a syntax position when the source changed only through removed whitespace."""
        original = self.process_note(source)
        position = 0
        location = None
        for current, char in enumerate(normalized):
            while (position < len(original) and original[position].isspace()
                   and original[position] != char):
                position += 1
            if position == len(original) or original[position] != char:
                return None
            if current == offset:
                location = position
            position += 1
        if original[position:].strip():
            return None
        if offset == len(normalized):
            location = len(original.rstrip())
        if location is None:
            return None
        return source.count("\n", 0, location) + 1, location - source.rfind("\n", 0, location)

    def _source_segments(self, normalized):
        if self._diagnostic_source is None:
            return None
        text, origins = self._diagnostic_source
        lines = text.split("\n")
        segments = [self.normalize_code(line) for line in lines]
        # Segments must recreate the parser input before using line provenance.
        if "".join(segments) != normalized:
            return None
        return segments, lines, origins

    def statement_locations(self, normalized, offsets):
        resolved = self._source_segments(normalized)
        if resolved is None:
            return {}
        segments, _, origins = resolved
        candidates = iter(sorted(set(offsets)))
        offset = next(candidates, None)
        positions = {}
        end = 0
        for segment, origin in zip(segments, origins):
            end += len(segment)
            while offset is not None and offset < end:
                if origin is not None:
                    path, line, _ = origin
                    positions[offset] = str(path), line
                offset = next(candidates, None)
        return positions

    def source_location(self, normalized, offset):
        """Locate a diagnostic, omitting columns altered by preprocessing."""
        resolved = self._source_segments(normalized)
        if resolved is None:
            return None
        segments, lines, origins = resolved
        start = 0
        for segment, original, origin in zip(segments, lines, origins):
            end = start + len(segment)
            if start <= offset < end or (segment and offset == end == len(normalized)):
                if origin is None:
                    return None
                path, line, unchanged = origin
                match = self.plain_source_location(original, segment, offset - start) if unchanged else None
                return path, line, match[1] if match is not None else None
            start = end
        return None

    def normalize_code(self, text):
        """Apply expression rewrites only to code outside string literals."""
        def rewrite(code):
            return self.process_space(self.process_char_literals(code))

        parts = []
        start = 0
        for literal in _LITERALS.finditer(text):
            if literal.lastgroup == "string":
                parts.extend((rewrite(text[start:literal.start()]), literal.group()))
                start = literal.end()
        parts.append(rewrite(text[start:]))
        return "".join(parts)

    # ─────────────────────────────────────────────
    #  #include 处理（支持 <lib> 和 "path" 两种形式）
    # ─────────────────────────────────────────────
    def _resolve_include_path(self, raw_path, source_dir=None):
        """解析 include 路径，支持 <lib> 和 "path" 格式"""
        raw_path = raw_path.strip()

        if raw_path.startswith('<') and raw_path.endswith('>'):
            # 标准库路径 <stdio.y> → 在 lib_dirs 中搜索
            lib_name = raw_path[1:-1]
            for lib_dir in (*self._include_dirs, *self._lib_dirs):
                full_path = os.path.join(lib_dir, lib_name)
                if os.path.exists(full_path):
                    return full_path
            # 兼容旧格式：<lib/lib.txt> 直接作为相对路径
            if os.path.exists(lib_name):
                return lib_name
            return None
        elif raw_path.startswith('"') and raw_path.endswith('"'):
            # 用户路径 "path/to/file.y"
            path = raw_path[1:-1]
            if source_dir is not None:
                relative = os.path.join(source_dir, path)
                if os.path.isfile(relative):
                    return relative
            if os.path.exists(path):
                return path
            for directory in self._include_dirs:
                candidate = os.path.join(directory, path)
                if os.path.isfile(candidate):
                    return candidate
            return None
        else:
            # 兼容旧格式：#include<lib/lib.txt> 没有空格
            if os.path.exists(raw_path):
                return raw_path
            return None

    def process_include(self, text, source_dir=None, *, source_path=None, _conditions=None, _origins=None):
        lines = self.process_note(text, source_path=source_path).split("\n")
        code = []
        for line_number, line in enumerate(lines, 1):
            stripped = line.strip()
            include = stripped.startswith("#include")
            column = len(line) - len(line.lstrip()) + 1 if stripped.startswith("#") else 1
            if _conditions is not None:
                directive = not _conditions.continued_define
                include = include and directive
                if not _conditions.keep(stripped, line_number, column):
                    continue
                if directive and stripped.startswith("#error") and (error := re.fullmatch(r"#error(?:\s+(.*))?", stripped)):
                    detail = error.group(1) or "explicit #error directive"
                    raise SourceError(source_path, line_number, column, detail)
            if include:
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
                    content = read_utf8_source(abs_path)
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
                    _origins.append((source_path, line_number, True))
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
        lines = text.split("\n")
        code = ""
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()

            # ── #define ──
            if stripped.startswith("#define"):
                define_body = stripped[len("#define"):].strip()

                # 处理多行宏（\ 续行）
                while define_body.endswith("\\") and i + 1 < len(lines):
                    define_body = define_body[:-1].strip()  # 去掉 \
                    i += 1
                    define_body += " " + lines[i].strip()

                # 判断是函数式宏还是简单宏
                # 函数式宏: NAME(a,b) body
                func_match = re.match(r'^(\w+)\(([^)]*)\)\s+(.*)', define_body)
                if func_match:
                    macro_name = func_match.group(1)
                    params = [p.strip() for p in func_match.group(2).split(",") if p.strip()]
                    body = func_match.group(3)
                    func_macros[macro_name] = (params, body)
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
                origin = _include_origins[i] if _include_origins is not None and i < len(_include_origins) else None
                try:
                    expanded = self._expand_macros(line, ordered_macros, func_macros)
                except ValueError as error:
                    if origin is None:
                        raise
                    path, line_number, _ = origin
                    raise SourceError(path, line_number, None, str(error)) from error
                code += expanded + "\n"
                if _output_origins is not None:
                    _output_origins.append(self._preserve_origin(origin, line == expanded))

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
        for number, line in enumerate(text.split("\n"), 1):
            clean = line.lstrip()
            if conditions.keep(clean.rstrip(), number, len(line) - len(clean) + 1):
                result.append(line)
        conditions.finish()
        return "\n".join(result)

    # ─────────────────────────────────────────────
    #  空格处理
    # ─────────────────────────────────────────────
    def remove_spaces_outside_quotes(self, text):
        """删除不在引号内的空格（引号内空格用占位符替代）"""
        in_quotes = False
        result = []
        for char in text:
            if char == '"':
                in_quotes = not in_quotes
            if char == ' ' and in_quotes:
                result.append('\x00')  # 占位符
            else:
                result.append(char)
        return ''.join(result)

    def remove_spaces_around_symbols(self, s):
        """只保留 "字母数字 字母数字" 之间的空格"""
        result = []
        i = 0
        while i < len(s):
            if s[i].isspace():
                if result and result[-1].isalnum():
                    j = i + 1
                    while j < len(s) and s[j].isspace():
                        j += 1
                    if j < len(s) and s[j].isalnum():
                        result.append(' ')
                i += 1
                while i < len(s) and s[i].isspace():
                    i += 1
            else:
                result.append(s[i])
                i += 1
        return ''.join(result)

    def process_space(self, text):
        pre = self.remove_spaces_outside_quotes(text.replace('\n', '').replace('\t', ''))
        next = self.remove_spaces_around_symbols(pre)
        ans = next.replace('\x00', ' ')
        # 合并 else if → elif（方便语法解析）
        ans = ans.replace('else if', 'elif')
        # 将 && || 替换为特殊 token，避免与位运算 & | 冲突
        ans = ans.replace('&&', '~and~')
        ans = ans.replace('||', '~or~')
        return ans

    # ─────────────────────────────────────────────
    #  字符字面量 'A' → 65
    # ─────────────────────────────────────────────
    def process_char_literals(self, text):
        """将 'X' 字符字面量替换为对应的 ASCII 值"""
        # 处理转义字符
        escape_map = {
            r"'\n'": "10", r"'\t'": "9", r"'\r'": "13",
            r"'\0'": "0", r"'\\'": "92", r"'\''": "39",
            r"'\"'": "34",
        }
        for pat, val in escape_map.items():
            text = text.replace(pat, val)
        # 处理普通单字符 'X'
        result = []
        i = 0
        while i < len(text):
            if text[i] == "'" and i + 2 < len(text) and text[i+2] == "'":
                # 'X' → ord(X)
                result.append(str(ord(text[i+1])))
                i += 3
            else:
                result.append(text[i])
                i += 1
        return ''.join(result)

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
    #  enum 枚举类型（预处理展开为 #define）
    # ─────────────────────────────────────────────
    def process_enum(self, text, *, _origins=None):
        """Expand enum members into definitions and preserve following code."""
        def definitions(declaration):
            value = 0
            result = []
            for member in declaration.group(1).split(","):
                if not member.strip():
                    continue
                name, separator, assigned = member.partition("=")
                if separator:
                    value = int(assigned.strip())
                result.append(f"#define {name.strip()} {value}\n")
                value += 1
            return "".join(result)

        if _origins is None:
            return _ENUM_DECLARATION.sub(definitions, text)
        declarations = tuple(_ENUM_DECLARATION.finditer(text))
        if not declarations:
            return text
        line_starts = [0, *(match.end() for match in re.finditer("\n", text))]
        records = list(_origins) + [None] * (len(line_starts) - len(_origins))
        chunks = []
        mapped = []
        cursor = source_line = 0
        for declaration in declarations:
            line = bisect_right(line_starts, declaration.start()) - 1
            replacement = definitions(declaration)
            unchanged = records[source_line:line]
            if unchanged and cursor != line_starts[source_line]:
                unchanged[0] = self._preserve_origin(unchanged[0], False)
            mapped.extend(unchanged)
            enum_line = self._preserve_origin(records[line], False)
            mapped.extend([enum_line] * replacement.count("\n"))
            chunks.extend((text[cursor:declaration.start()], replacement))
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
        for i, original in enumerate(text.split("\n")):
            line = original
            while declaration := _TYPEDEF_DECLARATION.match(line):
                type_name, alias = declaration.groups()
                typedefs[alias] = _substitute_macro_words(type_name.strip(), typedefs)
                line = line[declaration.end():]
            for alias, type_name in typedefs.items():
                line = _replace_word(line, alias, type_name)
            result.append(line)
            if _origins is not None and i < len(_origins):
                _origins[i] = self._preserve_origin(_origins[i], line == original)
        return "\n".join(result)

    def process_const(self, text, *, _origins=None):
        """Expand scalar constants while preserving the next statement."""
        result = []
        mapped = [] if _origins is not None else None
        for i, original in enumerate(text.split("\n")):
            line = original
            origin = _origins[i] if _origins is not None and i < len(_origins) else None
            while declaration := _CONST_DECLARATION.match(line):
                start = declaration.end()
                end = next((token for token in _STATEMENT_END.finditer(line, start)
                            if token.lastgroup == "end"), None)
                if end is None or not line[start:end.start()].strip():
                    break
                result.append(f"#define {declaration.group(1)} {line[start:end.start()].strip()}")
                if mapped is not None:
                    mapped.append(self._preserve_origin(origin, False))
                line = line[end.end():]
            result.append(line)
            if mapped is not None:
                mapped.append(self._preserve_origin(origin, line == original))
        if mapped is not None:
            _origins[:] = mapped
        return "\n".join(result)

    def process(self, text, source_path=None, *, track_locations=False):
        """完整预处理流水线"""
        self._included_files.clear()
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
        text = self.process_const(text, _origins=include_origins)
        if include_origins is not None:
            origins = []
            text = self.process_define(text, _include_origins=include_origins, _output_origins=origins)
            self._diagnostic_source = text, origins
        else:
            text = self.process_define(text)    # #define 宏替换
        return self.normalize_code(text)
