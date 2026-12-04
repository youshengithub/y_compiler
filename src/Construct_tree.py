import re,itertools
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from itertools import chain
from .ir import DebugArray, DebugBlock, DebugReference, debug_variable_fits_memory
from .runner import Runner
from .token_ana import *
from .postprocesser import Postprocesser
from .preprocesser import Preprocesser
from . import Compile_tree

_KEYWORDS = frozenset((
    "struct", "class", "void", "in", "asm", "if", "do", "while", "for",
    "out", "outnum", "else", "elseif", "elif", "func", "return",
    "continue", "break", "switch", "case", "default",
))
_RESERVED = {"TOKEN": _KEYWORDS, "VAR": _KEYWORDS | {"int", "double"}}
_CAPTURE_GROUP = {"CONST", "REGS", "REF_TYPE", "TYPE", "STRING"}
_NO_MATCH = object()
_BINARY_OPERATORS = {
    "|": ("OR", 1), "^": ("XOR", 2), "&": ("AND", 3),
    "+": ("ADD", 4), "-": ("SUB", 4),
    "*": ("MUL", 5), "/": ("DIV", 5), "%": ("MOD", 5),
}


_CONTROL_ERRORS = {
    "BREAK": "break requires a loop or switch",
    "CONTINUE": "continue requires a loop",
    "RETURN": "return requires a function or method",
}


class SemanticError(ValueError):
    def __init__(self, message, offset):
        super().__init__(message)
        self.offset = offset


@lru_cache(maxsize=256)
def _regex_search(pattern):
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
    def __init__(self, source, components):
        self.source = source
        self.components = components
        self.memo = {}
        self.expressions = {}
        self.fail_position = 0
        self.fail_rule = ""
        self.fail_name = ""


    def expression(self, start, minimum=1):
        """Consume infix operators by precedence, with left associativity."""
        key = start, minimum
        cached = self.expressions.get(key)
        if cached is not None:
            return cached
        failure = False, start, [], []
        self.expressions[key] = failure
        matched, end, left, operands = self.components["UNARY"]._recognize(self, start)
        if not matched:
            return failure

        source = self.source
        while end < len(source):
            operator = source[end]
            candidate = _BINARY_OPERATORS.get(operator)
            if candidate is None:
                break
            opcode, precedence = candidate
            if precedence < minimum:
                break
            matched, right_end, right, args = self.expression(end + 1, precedence + 1)
            if not matched:
                break
            operands = operands + args
            left = [ASTNode(
                name=opcode, rule=f"${left[0].name}${operator}${right[0].name}$",
                oplist=operands, children=[left, right], source=source[start:right_end], offset=start,
            )]
            end = right_end
        result = True, end, left, operands
        self.expressions[key] = result
        return result


class Compoment:
    def __init__(self, name_, config_, repeat_, no_start, is_keywords, components=None,
                 *, expression=False):
        self.configs = config_
        self._rules = {rule: tuple(_rule_parts(rule)) for rule in config_}
        self.name = name_
        self.repeat = repeat_
        self.no_start = no_start
        self.is_keywords = is_keywords
        self.expression = expression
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
        for kind, part, remaining in self._rules[rule]:
            if kind == "@":
                # Match against a suffix to preserve the grammar's anchors.
                match = _regex_search(part)(source[cursor:])
                if match is None:
                    break
                end = cursor + match.end()
                if self.name in _RESERVED:
                    token = source[cursor:end]
                    if token in _RESERVED[self.name]:
                        return False, start, operands, children
                    operands.append(token)
                elif self.name in _CAPTURE_GROUP:
                    token = match.group()
                    operands.append(token[1:-1] if self.name == "STRING" else token)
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
            )
            return True, end, [node], operands
        success = False
        result = []
        operands = []
        alternatives = state.memo.get(self)
        if alternatives is None:
            alternatives = tuple((rule, {}) for rule in self._rules)
            state.memo[self] = alternatives
        while True:
            best = None
            for rule, cache in alternatives:
                cached = cache.get(cursor)
                if cached is _NO_MATCH:
                    continue
                if cached is None:
                    # An in-progress attempt also fails on immediate re-entry.
                    cache[cursor] = _NO_MATCH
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
            node = ASTNode(name=self.name, rule=rule, oplist=operands,
                           children=children, source=state.source[cursor:end], offset=cursor)
            result.append(node)
            if not self.repeat or cursor == end:
                return success, end, result, operands
            cursor = end


class Compiler:
    def __init__(self, *, trace=True, track_statements=False, track_blocks=False):
        self._track_statements = track_statements
        self._track_blocks = track_blocks
        self._blocks = {}
        self.syntax_diagnostic = ""
        self.syntax_position = None
        self.components = {}
        self.trace = trace
        self._function_arity = {}
        self._call_sites = []
        self._deferred = [[]]

    def _trace(self, *values):
        print(*values, file=None if self.trace is True else self.trace)

    def ana2(self, text, codes=()):
        state = _ParseState(text, self.components)
        self.syntax_diagnostic = ""
        self.syntax_position = None
        length = len(text)
        result = list(codes)
        cursor = 0

        while cursor != length:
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

    def revise_config(self,original_str):
        pattern = r"<(.*?)>"
        matches = re.findall(pattern, original_str)
        split_parts = [match.split('|') for match in matches]
        combinations = list(itertools.product(*split_parts))
        ans=[]
        for replace_tuple in combinations:
            replaced_str = original_str
            for item in replace_tuple:
                replaced_str = re.sub(r"<.*?>", item, replaced_str, count=1)  # 只替换第一个匹配的项
            ans.append(replaced_str)
        return ans
    def construct_componets(self,file_path): #仿佛可以对规则进行修改<$$|;>将进行排列组合
        with open(file_path, 'r') as file: #构造词类
            for line in file:
                line=line.replace(' ', '')
                if(line==""):continue
                # 格式: NAME:configs:attribute
                # 用rsplit从右侧分割，确保configs中可以包含冒号
                parts = line.rsplit(":", 1)  # 从右分割一次，得到 [name:configs, attribute]
                attribute = parts[1] if len(parts) > 1 else ""
                name_configs = parts[0]
                # 再分割第一个冒号得到 name 和 configs
                nc_parts = name_configs.split(":", 1)
                name = nc_parts[0]
                configs_str = nc_parts[1] if len(nc_parts) > 1 else ""
                configs=configs_str.split("#")
                if(configs[-1]==""):
                    configs=configs[0:-1]
                revised_configs=[]
                for config in configs:
                    revised_configs+=self.revise_config(config)
                if self.trace is not None:
                    self._trace(name,revised_configs)
                self.components[name] = Compoment(
                    name, revised_configs, "REPEAT" in attribute, "NO_START" in attribute,
                    "IS_KEYWORDS" in attribute, self.components,
                    expression="EXPRESSION" in attribute,
                )
    def Complie_file(self,text):
        state,codelists=self.ana2(text)
        if(state):
            with Compile_tree.compilation_context():
                return state, self.real_compile(codelists)
        else:
            return False,""
    def cut_str(self,i,limits=50):
        if(len(i)<limits): return i
        else: return i[:limits]+"..."
    @staticmethod
    def _flatten_method_call(node):
        root, child_group = node[3]
        child = child_group[0]
        if child[1] != "$TOKEN$.$CALL$":
            return node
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
        declarations = self._parameter_declarations(node)
        if any("=" in declaration[1] for declaration in declarations):
            # Keep the existing call behavior for parameter initializers.
            return None
        return len(declarations)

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

    def _argument_count(self, node):
        if node[1] == "$TOKEN$.$CALL$":
            node = node[3][1][0]
        if len(node[3]) == 1:
            return 0
        arguments = node[3][1][0]
        return sum(1 for _ in self._linked_items(arguments[3][0])) if arguments[3] else 0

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
    def _block_scope(self):
        parent = self.area_tree
        self.area_tree = parent.new_area(False)
        try:
            yield self.area_tree
        finally:
            self.area_tree = parent

    @contextmanager
    def _cleanup_scope(self):
        calls = []
        self._deferred.append(calls)
        try:
            yield calls
        finally:
            self._deferred.pop()

    def show_and_compile(self, node, code, prefix="", *, structure_name=False, method_target=False,
                         controls=None):
        codelists=[]
        if(isinstance(node, (tuple, ASTNode))):
            member_call = node[0] == "CALL" and node[1] == "$TOKEN$.$CALL$"
            if member_call:
                node = self._flatten_method_call(node)
            name=node[0]
            rule=node[1]
            oplist=node[2]
            code_list=node[3]
            offset = getattr(node, "offset", None)
            external_arity = self._external_arity(node, offset) if name == "EXTERN" else None
            if controls is None:
                controls = {}
            if name in _CONTROL_ERRORS and name not in controls:
                raise SemanticError(_CONTROL_ERRORS[name], offset)
            if name == "FUNC":
                controls = {"RETURN": len(self._deferred)}
            elif name in {"FOR", "WHILE", "DO"}:
                controls = controls | {"BREAK": len(self._deferred), "CONTINUE": len(self._deferred)}
            elif name == "SWITCH":
                controls = controls | {"BREAK": len(self._deferred)}
            if name == "DEFER" and self.area_tree.is_structure:
                raise SemanticError("defer requires an executable scope", offset)
            source_text=node[4]
            if self.trace is not None:
                self._trace(prefix+self.cut_str(name)+"-->"+self.cut_str(rule)+"-->"+
                            self.cut_str(str(oplist))+"-->"+self.cut_str(source_text))
            if name == "ARRIDX":
                indices = list(self._linked_items(code_list[1]))
                oplist = [oplist[0], *(index[2][0] for index in indices)]
                code_list = [[index] for index in indices]
            if code_list:
                context = Compile_tree.parameter_context() if name in ("PAR", "tPAR") else nullcontext()
                with context:
                    for index, group in enumerate(code_list):
                        child_code = ""
                        body = (name == "AREA" and index == 1 or name == "CASELIST" and
                                index == (len(code_list) - 1 if rule.startswith("default") else 2))
                        with self._cleanup_scope() if body else nullcontext() as calls:
                            for child in group:
                                creates_scope = (child[0] == "FOR"
                                                 or child[0] == "AREA" and name not in {"FUNC", "STRUCTURE"})
                                with self._block_scope() if creates_scope else nullcontext() as block:
                                    fragment = self.show_and_compile(
                                        child, "", prefix+" ",
                                        structure_name=name == "STRUCTURE" and child[0] == "FUNCNAME",
                                        method_target=member_call and child[0] == "CALL",
                                        controls=controls,
                                    )
                                if self._track_blocks and block is not None and block.vars:
                                    fragment = self._mark_block(fragment, block)
                                child_code += fragment
                        if calls:
                            child_code += "".join(reversed(calls))
                        codelists.append(child_code)
                code_list = codelists
            lowered_name = name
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
                self._deferred[-1].append(action)
                return code
            try:
                b_code, self.area_tree = Compile_tree.Complie(
                    lowered_name, rule, oplist, code_list, self.area_tree, structure_name=structure_name,
                )
            except ValueError as error:
                raise SemanticError(str(error), offset) from error
            if name in _CONTROL_ERRORS:
                actions = "".join(action for scope in reversed(self._deferred[controls[name]:])
                                  for action in reversed(scope))
                if actions:
                    if name == "RETURN":
                        body = b_code.removesuffix("JMP END\n")
                        b_code = body + "PUSH EAX\n" + actions + "POP EAX\nJMP END\n"
                    else:
                        b_code = actions + b_code
            if name in {"FUNC", "EXTERN"}:
                label = b_code.split("\n", 1)[0].removeprefix("ALLOC @")
                if label in self._function_arity:
                    raise SemanticError(f"duplicate function marker @{label}", offset)
                self._function_arity[label] = external_arity if name == "EXTERN" else self._parameter_count(node)
            elif name == "CALL" and not method_target:
                _, marker, target = b_code.rpartition("CALL @")
                if marker:
                    self._call_sites.append((target.strip(), self._argument_count(node), offset))
            if (self._track_statements and offset is not None and name == "SENTENCE"
                    and "$FUNC$" not in rule and "$EXTERN$" not in rule and "$STRUCTURE$" not in rule):
                b_code = self._mark_statement(b_code, offset)
            code+=b_code
            return code
        else:   assert(1==0)
    def call_offset(self, name):
        return next((offset for target, _, offset in self._call_sites
                     if target == name and offset is not None), None)

    @staticmethod
    def _variable_slots(tokens):
        variables = {}
        for token in tokens:
            if (token.kind == token_type.variable and token.type in {"int", "double"}
                    and token.name != "_this"):
                entry = token.start_pos
                if token.muti_dimension:
                    entry = DebugArray(entry, tuple(token.muti_dimension), token.is_param_array)
                elif token.is_param_ref:
                    entry = DebugReference(entry)
                if debug_variable_fits_memory(entry):
                    variables.setdefault(token.name, entry)
        return variables

    def debug_variables(self):
        def slots(area):
            return self._variable_slots(chain(area.vars, area._block_aliases.values()))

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
                variables = self._variable_slots(area.vars)
                if variables:
                    yield DebugBlock(start, end, area.level, variables)

    def real_compile(self,c_lists):
        area_tree=varea(None,True,"Main")
        area_tree.append_var(y_token(token_type.structure,"int",1))
        area_tree.append_var(y_token(token_type.structure,"double",1))
        code=""
        self.area_tree=area_tree
        self._function_arity.clear()
        self._blocks.clear()
        self._call_sites.clear()
        self._deferred = [[]]
        for i in c_lists:
            b_code=self.show_and_compile(i,"")
            code+=b_code
        for name, actual, offset in self._call_sites:
            expected = self._function_arity.get(name)
            if expected is not None and expected != actual:
                raise SemanticError(f"function {name!r} expects {expected} arguments, got {actual}", offset)
        if self.trace is not None:
            self._trace(area_tree)
        return code + "".join(reversed(self._deferred[0]))
if __name__=="__main__":
    a=Compiler()
    b=Runner()
    c=Postprocesser()
    d=Preprocesser()
    a.construct_componets("Config.txt")
    with open("code.txt", 'r', encoding='utf-8') as file:
        content = file.read()
    preprocessed_code=d.process(content)
    state,code=a.Complie_file(preprocessed_code)
    if state:print(code)
