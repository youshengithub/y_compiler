import re
from contextlib import contextmanager
from contextvars import ContextVar
from math import prod
from .ir import MEMORY_SIZE
from .token_ana import *

class _LoweringState:
    def __init__(self):
        self.loops = []
        self.methods = []
        self.parameters = False


_current_state = ContextVar("y_lowering_state", default=None)
_COMPOUND_OPERATIONS = {"+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "%": "MOD"}


def _state():
    state = _current_state.get()
    if state is None:
        state = _LoweringState()
        _current_state.set(state)
    return state


@contextmanager
def compilation_context():
    token = _current_state.set(_LoweringState())
    try:
        yield
    finally:
        _current_state.reset(token)


@contextmanager
def parameter_context():
    state = _state()
    before = state.parameters
    state.parameters = True
    try:
        yield
    finally:
        state.parameters = before


def in_parameters():
    return _state().parameters


def _push_method(struct_vars, this_pos, owner):
    _state().methods.append({"struct_vars": struct_vars, "this_pos": this_pos, "owner": owner})


def _pop_method():
    return _state().methods.pop()


def _in_method():
    return bool(_state().methods)


def _current_method_info():
    methods = _state().methods
    return methods[-1] if methods else None


def _push_loop():
    _state().loops.append({"break_placeholders": [], "continue_placeholders": []})


def _pop_loop():
    return _state().loops.pop()


def _in_loop():
    return bool(_state().loops)


def call_function():
    pass

def process_var(code, op):
    if op.isdigit():
        return "int", "", op
    else:
        index = code.rfind('/')
        if index == -1:
            raise ValueError(f"could not resolve variable {op!r}")
        return code[index+1:-1], code, "$EAX"

def _addr(area_tree, op):
    """把 oplist 的字符串元素翻译为 runner 能识别的操作数。"""
    s = str(op)
    if s == "" or s.isdigit():
        return s
    # 负数常量
    if len(s) > 1 and s[0] == '-' and s[1:].isdigit():
        return s
    # 已经是寄存器名
    if s in ("EAX", "EBX", "ESP", "EBP", "EIP", "EFG", "ETP"):
        return s
    if s[0] in ("$", "%", "@"):
        return s
    # 处理数组下标访问 a[0] 或 a[i]
    if s.count("[") > 1:
        if _dynamic_matrix(s):
            raise ValueError("this operation requires a directly addressable array element")
        return _matrix_address(area_tree, *y_token.trans_token(s))
    if '[' in s:
        # 解析变量名和下标
        bracket_pos = s.index('[')
        var_name = s[:bracket_pos]
        idx_str = s[bracket_pos+1:-1]  # 去掉 [ 和 ]
        if "." in var_name:
            return _indexed_field(area_tree, var_name, idx_str)
        tk = area_tree.find_token(var_name)
        if tk is not None and hasattr(tk, "start_pos"):
            base = _addr(area_tree, var_name)
            bound = tk.muti_dimension[0] if len(tk.muti_dimension) == 1 and not tk.is_param_array else 0
            if tk.is_param_array:
                base = f"~{tk.start_pos}"
            stride = area_tree.find_token(tk.type).size
            return _array_element_address(area_tree, var_name, base, idx_str, bound, stride)
        return s
    if "." in s:
        location = _object_location(area_tree, s)
        return s if location is None else location[1]
    tk = area_tree.find_token(s)
    if tk is not None and hasattr(tk, "start_pos"):
        if tk.is_param_ref:
            return f"@{tk.start_pos}:0"
        if area_tree.is_structure and tk.frame_area is area_tree:
            return f"@0:{tk.start_pos}"
        # 检查是否是结构体定义中的成员（在方法内通过 this 间接访问）
        if _in_method():
            method_info = _current_method_info()
            struct_vars = method_info["struct_vars"]
            for member in struct_vars:
                if member is tk:
                    # 这是结构体成员，需要通过 this 指针间接访问
                    this_pos = method_info["this_pos"]
                    return "@" + str(this_pos) + ":" + str(tk.start_pos)
        if tk.frame_area is not area_tree.find_top_father():
            return "%" + str(tk.start_pos)
        return "$" + str(tk.start_pos)
    if s == "this" and (_in_method() or area_tree.is_structure):
        return _object_location(area_tree, s)[1]
    raise ValueError(f"undefined variable {s!r}")


def _matrix_layout(area_tree, name, count):
    if "." in name:
        location = _object_location(area_tree, name)
        if location is None:
            raise ValueError(f"undefined variable {name!r}")
        _, address, token = location
    else:
        address = _addr(area_tree, name)
        token = area_tree.find_token(name)
    dimensions = token.muti_dimension
    if count != len(dimensions):
        raise ValueError(f"wrong number of array indices for {name!r}")
    return address, token.is_param_array, dimensions, area_tree.find_token(token.type).size


def _index_constant(index):
    return re.fullmatch(r"[+-]?[0-9]+", index) is not None


def _check_index(name, index, bound):
    if not 0 <= index < bound:
        raise ValueError(f"array index {index} out of range for {name!r} (dimension size {bound})")


def _dynamic_matrix(operand):
    return operand.count("[") > 1 and any(not _index_constant(index)
                                          for index in y_token.trans_token(operand)[1:])


def _matrix_address(area_tree, name, *indices):
    address, parameter, dimensions, stride = _matrix_layout(area_tree, name, len(indices))
    offset = 0
    for index, bound in zip(map(int, indices), dimensions):
        _check_index(name, index, bound)
        offset = offset * bound + index
    if parameter:
        address = f"~{address[1:]}"
    return f"{address}:{offset * stride}"


def _matrix_index_code(area_tree, operand, expressions=()):
    name, *prefix = y_token.trans_token(operand)
    indices = [(index, "") for index in prefix] + list(expressions)
    address, parameter, dimensions, stride = _matrix_layout(area_tree, name, len(indices))
    offset = _subscript_offset(area_tree, name, indices, dimensions, stride, parameter)
    load = "MOV" if parameter else "ADDR"
    return offset + f"{load} EBX {address}\nADD EAX EBX\n"


def _subscript_offset(area_tree, name, indices, dimensions, stride, parameter):
    code = ["MOV EAX 0\n"]
    for (index, computed), bound in zip(indices, dimensions):
        if computed.strip() not in {"", "NOP"}:
            code.extend(("PUSH EAX\n", computed))
            if not parameter:
                code.append(f"CHECKIDX EAX {bound}\n")
            code.extend(("MOV EBX EAX\nPOP EAX\n", f"MUL EAX {bound}\nADD EAX EBX\n"))
        else:
            operand_address = _addr(area_tree, index)
            if _index_constant(index):
                if not parameter or len(dimensions) > 1:
                    _check_index(name, int(index), bound)
            elif not parameter:
                code.append(f"CHECKIDX {operand_address} {bound}\n")
            code.append(f"MUL EAX {bound}\nADD EAX {operand_address}\n")
    if stride != 1:
        code.append(f"MUL EAX {stride}\n")
    return "".join(code)


def _resolve_break_continue(code, loop_info, step_lines=0, *, resolve_continue=True):
    """回填 break/continue 的 JMP 占位符
    step_lines: 步进代码的行数（FOR循环中continue需要跳到步进代码而非末尾JMP）
    """
    lines = code.split("\n")
    total_lines = len([l for l in lines if l != ""])
    result_lines = []
    line_idx = 0
    for line in lines:
        if line == "":
            result_lines.append(line)
            continue
        statement, separator, comment = line.partition("//")
        if statement == "JMP BREAK_PLACEHOLDER":
            # break 跳到循环末尾之后
            jump_offset = total_lines - line_idx
            result_lines.append(f"JMP {jump_offset}{separator}{comment}")
        elif resolve_continue and statement == "JMP CONTINUE_PLACEHOLDER":
            # continue: 跳到步进代码开头（距末尾 step_lines + 1 行之前）
            # FOR: step_lines > 0, continue 跳到 total_lines - step_lines - 1
            # WHILE/DO: step_lines = 0, continue 跳到回跳JMP（total_lines - 1）
            target_line = total_lines - step_lines - 1
            jump_offset = target_line - line_idx
            result_lines.append(f"JMP {jump_offset}{separator}{comment}")
        else:
            result_lines.append(line)
        line_idx += 1
    return "\n".join(result_lines)


def _push_address(address):
    if address.startswith("@"):
        frame, offset = address[1:].split(":")
        return f"MOV EAX ${frame}\nADD EAX {offset}\nPUSH EAX\n"
    if address.startswith("%"):
        return f"PUSH {address[1:]}\n"
    if address.startswith("$"):
        return f"MOV EAX EBP\nADD EAX {address[1:]}\nPUSH EAX\n"
    return f"PUSH {address}\n"


def _push_argument(area_tree, operand):
    location = _object_location(area_tree, operand) if "." in operand and "[" not in operand else None
    if location is not None:
        _, address, token = location
    else:
        address = _addr(area_tree, operand)
        token = area_tree.find_token(operand)
    if token is None or not getattr(token, "muti_dimension", None):
        return f"PUSH {address}\n"
    if token.is_param_array:
        return f"PUSH ${token.start_pos}\n"
    return _push_address(address)


def _object_location(area_tree, name):
    root, *fields = name.split(".")
    token = area_tree.find_token(root)
    if token is not None and hasattr(token, "start_pos"):
        kind = token.type
        address = _addr(area_tree, root)
    elif root == "this" and _in_method():
        current = _current_method_info()
        kind = current["owner"]
        address = f"@{current['this_pos']}:0"
    elif root == "this" and area_tree.is_structure:
        kind = area_tree.name
        address = "@0:0"
    else:
        return None

    offset = 0
    for field in fields:
        member = _object_field(area_tree, kind, field)
        offset += member.start_pos
        kind = member.type
        token = member
    if address.startswith("@"):
        frame, base = address[1:].split(":")
        address = f"@{frame}:{int(base) + offset}"
    elif offset:
        address = f"{address[0]}{int(address[1:]) + offset}"
    return kind, address, token


def _object_field(area_tree, kind, field):
    owner = area_tree.find_token(kind)
    if owner is not None:
        members = owner.vars
    elif area_tree.is_structure and area_tree.name == kind:
        members = (member for member in area_tree.vars if member.kind == token_type.variable)
    elif _in_method() and _current_method_info()["owner"] == kind:
        members = _current_method_info()["struct_vars"]
    else:
        members = ()
    member = next((part for part in members if part.name == field), None)
    if member is None:
        raise ValueError(f"type {kind!r} has no field {field!r}")
    return member


def _object_access(area_tree, path, expressions=()):
    root, *fields = y_token.trans_var(path)
    location = _object_location(area_tree, root[0])
    if location is None:
        raise ValueError(f"undefined variable {root[0]!r}")
    kind, address, token = location
    parameter = token is not None and token.is_param_array
    load = "MOV" if parameter else "ADDR"
    code = [f"{load} EAX {address}\n"]
    segments = [root, *fields]
    for position, (name, *indices) in enumerate(segments):
        if position:
            token = _object_field(area_tree, kind, name)
            kind = token.type
            if token.start_pos:
                code.append(f"ADD EAX {token.start_pos}\n")
        final = position == len(segments) - 1
        subscripts = [(index, "") for index in indices]
        if final:
            subscripts.extend(expressions)
        dimensions = token.muti_dimension if token is not None else ()
        if not subscripts and (final or not dimensions):
            continue
        if len(subscripts) != len(dimensions):
            raise ValueError(f"wrong number of array indices for {name!r}")
        stride = area_tree.find_token(kind).size
        code.extend(("PUSH EAX\n",
                     _subscript_offset(area_tree, name, subscripts, dimensions, stride, parameter and not position),
                     "POP EBX\nADD EAX EBX\n"))
    return kind, "".join(code)


def _computed_address(area_tree, operand):
    if "]." in operand:
        return _object_access(area_tree, operand)[1]
    if _dynamic_matrix(operand):
        return _matrix_index_code(area_tree, operand)
    return None


def _indexed_field(area_tree, name, index):
    location = _object_location(area_tree, name)
    if location is None:
        raise ValueError(f"undefined variable {name!r}")
    _, address, token = location
    if len(token.muti_dimension) != 1:
        raise ValueError(f"wrong number of array indices for {name!r}")
    stride = area_tree.find_token(token.type).size
    return _array_element_address(area_tree, name, address, index, token.muti_dimension[0], stride)


def _array_element_address(area_tree, name, base, index, bound, stride):
    if _index_constant(index):
        index = int(index)
        if bound:
            _check_index(name, index, bound)
        return f"{base}:{index * stride}"
    operand = f"{base}:{_index_slot(area_tree, index, base)}"
    if bound:
        operand += f"!{bound}"
    if stride != 1:
        operand += f"*{stride}"
    return operand


def _index_slot(area_tree, index, address):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*", index):
        raise ValueError(f"invalid array index {index!r}")
    slot = _addr(area_tree, index)
    if slot.startswith("@"):
        frame, offset = slot.split(":")
        if address.startswith(frame + ":"):
            return f"@{offset}"
        return f"{frame}.{offset}"
    return slot


def _method_receiver(area_tree, name):
    if "[" in name:
        kind, address_code = _object_access(area_tree, name)
        push = address_code + "PUSH EAX\n"
    else:
        value = _object_location(area_tree, name)
        if value is None:
            raise ValueError(f"undefined method receiver {name!r}")
        kind, address, _ = value
        push = _push_address(address)
    structure = area_tree.find_token(kind)
    if structure is None and area_tree.is_structure and area_tree.name == kind:
        return kind, push
    if structure is None and _in_method() and _current_method_info()["owner"] == kind:
        return kind, push
    if structure is None or structure.kind != token_type.structure:
        raise ValueError(f"type {kind!r} has no methods")
    return structure.name, push


def _evaluate_pair(left_code, right_code):
    """Keep the right subtree's value while the left subtree uses registers."""
    return right_code + "PUSH EAX\n" + left_code + "POP EBX\n"


def _index_operand(code):
    if code.startswith("MOV EAX ") and code.count("\n") == 1:
        return code.removeprefix("MOV EAX ").strip()
    return None


def _index_address(code):
    if operand := _index_operand(code):
        return f"ADDR EAX {operand}\n"
    return code.removesuffix("LEA EAX EAX\n")


def _call_code(label, arguments):
    return "FRAME\n" + arguments + f"CALL @{label}\n"


def _function_code(label, body):
    statements = body.splitlines()
    for index, line in enumerate(statements):
        instruction, separator, comment = line.partition("//")
        if instruction.split() == ["JMP", "END"]:
            statements[index] = f"RET{separator}{comment}"
    epilogue = "RET\n"
    skip = len(statements) + 2
    return (f"ALLOC @{label}\nJMP {skip}\n" +
            "".join(statement + "\n" for statement in statements) + epilogue)


def _initialize_fields(kind, address, count):
    if kind.field_initializer is None:
        return ""
    if count == 1:
        return _call_code(kind.field_initializer, _push_address(address))
    arguments = f"ADDR EAX {address}\nADD EAX EBX\nPUSH EAX\n"
    step = _call_code(kind.field_initializer, arguments)
    step += f"ADD EBX {kind.size}\nLESS EBX {kind.size * count}\n"
    back = -step.count("\n")
    return "MOV EBX 0\n" + step + f"JPNIF {back}\n"


def Complie(name, rule, oplist, codelist, area_tree, *, structure_name=False):
    code = ""
    if name == "VAR":
        operand = oplist[0]
        if "]." in operand:
            return code, area_tree
        if "." in operand and ("[" not in operand or (operand.startswith("this.") and _in_method())):
            if not _dynamic_matrix(operand):
                _addr(area_tree, operand)
            return code, area_tree
        if not oplist[0] in ["EAX", "EBX", "ESP", "EBP", "EIP", "EFG", "ETP"]:
            if "[" not in oplist[0] and "." not in oplist[0]:
                return code, area_tree
            var = y_token.trans_var(oplist[0])
            base = 0
            code += "MOV EAX 0\n"
            for id, i in enumerate(var):
                if id == 0:
                    find_var = area_tree.find_token(i[0])
                else:
                    find_flag = False
                    for v in find_type.vars:
                        if v.name == i[0]:
                            find_var = v
                            find_flag = True
                            break
                    if not find_flag:
                        raise ValueError(f"type {find_type.name!r} has no field {i[0]!r}")

                if find_var is None:
                    raise ValueError(f"undefined variable {i[0]!r}")

                find_type = area_tree.find_token(find_var.type)
                assert(find_type is not None)
                if len(i[1:]) != len(find_var.muti_dimension):
                    raise ValueError(f"wrong number of array indices for {i[0]!r}")
                base = find_var.start_pos
                if base != 0:
                    code += "ADD EAX " + str(base) + "\n"
                accumulate_demension = []
                current = 1
                for demension in reversed(find_var.muti_dimension):
                    accumulate_demension.append(current)
                    current *= demension
                accumulate_demension = [i * find_type.size for i in reversed(accumulate_demension)]
                for index in range(len(find_var.muti_dimension)):
                    if i[index+1].isdigit():
                        if int(i[index+1]) >= find_var.muti_dimension[index]:
                            raise ValueError(
                                f"array index {i[index + 1]} out of range for {i[0]!r} "
                                f"(dimension size {find_var.muti_dimension[index]})"
                            )
                        code += "MOV EBX " + i[index+1] + "\n"
                    else:
                        idx_var = area_tree.find_token(i[index+1])
                        if idx_var is None:
                            raise ValueError(f"undefined array index {i[index + 1]!r}")
                        code += "MOV EBX $" + str(idx_var.start_pos) + "\n"
                    code += "MUL EBX " + str(accumulate_demension[index]) + "\n"
                    code += "ADD EAX EBX\n"
            code = code[:-1] + "//" + find_type.name + "\n"

    elif name == "OPN":
        if rule == "$CONST$":
            pass
        elif rule == "$VAR$":
            if address := _computed_address(area_tree, oplist[0]):
                code = address + "LEA EAX EAX\n"
        elif rule == "$ARRIDX$":
            for i in codelist:
                code += i
        elif rule == "($OP$)":
            for i in codelist:
                code += i
        elif rule == "$CALL$":
            for i in codelist:
                code += i
        elif rule == "$TERNARY$":
            for i in codelist:
                code += i
        pass

    elif name == "TERNARY":
        # (COND)?true_val:false_val
        # codelist[0]=条件代码, codelist[1]=true表达式代码, codelist[2]=false表达式代码
        cond_code = codelist[0] if len(codelist) > 0 else ""
        true_code = codelist[1] if len(codelist) > 1 else ""
        false_code = codelist[2] if len(codelist) > 2 else ""
        cond_has = cond_code.strip() not in ("", "NOP")
        true_has = true_code.strip() not in ("", "NOP")
        false_has = false_code.strip() not in ("", "NOP")
        # 条件判断
        code = cond_code
        # true/false 分支代码块
        true_block = ""
        if true_has:
            true_block = true_code
        else:
            true_block = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
        false_block = ""
        if false_has:
            false_block = false_code
        else:
            false_block = "MOV EAX " + _addr(area_tree, oplist[-1]) + "\n"
        # JPIF 跳过 true_block + JMP（+2：JMP自身和true_block行数）
        code += "JPIF " + str(true_block.count("\n") + 2) + "\n"
        code += true_block
        code += "JMP " + str(false_block.count("\n") + 1) + "\n"
        code += false_block
        pass

    elif name == "TOKEN":
        pass
    elif name == "CONST":
        pass
    elif name == "AREA":
        for i in codelist:
            code += i
        if rule == "$AREA_S$$AREA_E$":
            code += "NOP\n"
    elif name == "REGS":
        pass

    elif name == "DIM":
        reference = rule == "$REF_TYPE$$EMPTY$$TOKEN$"
        type_name = oplist[0].split()[-1] if reference else oplist[0]
        var = y_token.trans_token(oplist[1])
        dimensions = [int(i) for i in var[1:]]
        if reference and (not in_parameters() or dimensions):
            raise ValueError("ref requires a non-array function parameter")
        if any(dimension <= 0 for dimension in dimensions):
            raise ValueError(f"array {var[0]!r} requires positive dimensions")
        num = prod(dimensions)
        find_type = area_tree.find_token(type_name)
        if find_type is None:
            raise ValueError(f"undefined type {type_name!r}")
        parameter = bool(dimensions) and in_parameters()
        start_pos = area_tree.clac_current_pos()
        required = find_type.size * num
        if parameter or reference:
            required = 1
        elif rule == "$TYPE$$EMPTY$$TOKEN$=$STRING$":
            required = max(required, len(oplist[2]) + 1)
        if start_pos + required >= MEMORY_SIZE - 1:
            raise ValueError(f"declaration {var[0]!r} exceeds the VM frame capacity ({MEMORY_SIZE} cells)")

        field = area_tree.is_structure
        address = f"@0:{start_pos}" if field else f"${start_pos}"
        t = y_token()
        t.set_as_variable(var[0], required, type_name, start_pos, dimensions)
        t.is_param_array = parameter
        t.is_param_ref = reference
        area_tree.append_var(t, required)

        initializer = ""
        uninitialized = reference or rule == "$TYPE$$EMPTY$$TOKEN$"
        if uninitialized:
            if not in_parameters():
                initializer = _initialize_fields(find_type, address, num)
        elif rule in {"$TYPE$$EMPTY$$TOKEN$=$OPN$", "$TYPE$$EMPTY$$TOKEN$=$OP$", "$TYPE$$EMPTY$$TOKEN$=$VALUE$"}:
            expression = codelist[-1] if codelist else ""
            if expression.strip() not in {"", "NOP"}:
                initializer = expression + f"MOV {address} EAX\n"
            else:
                initializer = f"MOV {address} {_addr(area_tree, oplist[2])}\n"
        elif rule == "$TYPE$$EMPTY$$TOKEN$=$STRING$":
            if type_name not in {"int", "double"}:
                raise ValueError("a string initializer requires numeric storage")
            initializer = "".join(f"MOV {address}:{i} {ord(character)}\n"
                                  for i, character in enumerate(oplist[2] + "\0"))
        else:
            raise ValueError(f"unsupported declaration for {var[0]!r}")

        if field:
            if initializer:
                area_tree.field_initializers.append(initializer)
        else:
            code = f"ALLOC {start_pos + required}//{type_name}\n"
            if required and not in_parameters() and (uninitialized or required > 1):
                code += f"CLEAR {address} {required}\n"
            code += initializer

    elif name in {"OP", "VALUE"}:
        for i in codelist:
            code += i
        pass
    elif name == "PREDICATE_VALUE":
        code = codelist[0] + "MOV EAX 0\nJPIF 2\nMOV EAX 1\n"
    elif name == "FACTOR":
        for i in codelist:
            code += i
    elif name == "UNARY":
        for i in codelist:
            code += i

    elif name == "ADD":
        left_code = codelist[0] if len(codelist) > 0 else ""
        right_code = codelist[1] if len(codelist) > 1 else ""
        left_has = left_code.strip() not in ("", "NOP")
        right_has = right_code.strip() not in ("", "NOP")
        if not left_has and not right_has:
            code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
            code += "ADD EAX " + _addr(area_tree, oplist[1]) + "\n"
        elif not left_has and right_has:
            # 右表达式(EAX)，左叶子 → ADD 交换律
            code = right_code
            code += "ADD EAX " + _addr(area_tree, oplist[0]) + "\n"
        elif left_has and not right_has:
            code = left_code
            code += "ADD EAX " + _addr(area_tree, oplist[-1]) + "\n"
        else:
            code = _evaluate_pair(left_code, right_code)
            code += "ADD EAX EBX\n"

    elif name == "SUB":
        # codelist[0]=左子树代码, codelist[1]=右子树代码（含空占位符）
        left_code = codelist[0] if len(codelist) > 0 else ""
        right_code = codelist[1] if len(codelist) > 1 else ""
        left_has = left_code.strip() not in ("", "NOP")
        right_has = right_code.strip() not in ("", "NOP")
        if not left_has and not right_has:
            # 两边都是叶子
            code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
            code += "SUB EAX " + _addr(area_tree, oplist[1]) + "\n"
        elif not left_has and right_has:
            # 左叶子，右表达式(EAX) → left - EAX
            code = right_code
            code += "MOV EBX " + _addr(area_tree, oplist[0]) + "\n"
            code += "SUB EBX EAX\n"
            code += "MOV EAX EBX\n"
        elif left_has and not right_has:
            # 左表达式(EAX)，右叶子
            code = left_code
            code += "SUB EAX " + _addr(area_tree, oplist[-1]) + "\n"
        else:
            code = _evaluate_pair(left_code, right_code)
            code += "SUB EAX EBX\n"

    elif name == "MUL":
        left_code = codelist[0] if len(codelist) > 0 else ""
        right_code = codelist[1] if len(codelist) > 1 else ""
        left_has = left_code.strip() not in ("", "NOP")
        right_has = right_code.strip() not in ("", "NOP")
        if not left_has and not right_has:
            code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
            code += "MUL EAX " + _addr(area_tree, oplist[1]) + "\n"
        elif not left_has and right_has:
            code = right_code
            code += "MUL EAX " + _addr(area_tree, oplist[0]) + "\n"
        elif left_has and not right_has:
            code = left_code
            code += "MUL EAX " + _addr(area_tree, oplist[-1]) + "\n"
        else:
            code = _evaluate_pair(left_code, right_code)
            code += "MUL EAX EBX\n"

    elif name == "DIV":
        left_code = codelist[0] if len(codelist) > 0 else ""
        right_code = codelist[1] if len(codelist) > 1 else ""
        left_has = left_code.strip() not in ("", "NOP")
        right_has = right_code.strip() not in ("", "NOP")
        if not left_has and not right_has:
            code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
            code += "DIV EAX " + _addr(area_tree, oplist[1]) + "\n"
        elif not left_has and right_has:
            # 左叶子 / 右表达式(EAX)
            code = right_code
            code += "MOV EBX " + _addr(area_tree, oplist[0]) + "\n"
            code += "DIV EBX EAX\n"
            code += "MOV EAX EBX\n"
        elif left_has and not right_has:
            code = left_code
            code += "DIV EAX " + _addr(area_tree, oplist[-1]) + "\n"
        else:
            code = _evaluate_pair(left_code, right_code)
            code += "DIV EAX EBX\n"

    elif(name=="AND" or name=="XOR" or name=="OR"):
        left_code = codelist[0] if len(codelist) > 0 else ""
        right_code = codelist[1] if len(codelist) > 1 else ""
        left_has = left_code.strip() not in ("", "NOP")
        right_has = right_code.strip() not in ("", "NOP")
        if not left_has and not right_has:
            code="MOV EAX "+_addr(area_tree,oplist[0])+"\n"
            code+=name+" EAX "+_addr(area_tree,oplist[1])+"\n"
        elif not left_has and right_has:
            code=right_code
            code+=name+" EAX "+_addr(area_tree,oplist[0])+"\n"
        elif left_has and not right_has:
            code=left_code
            code+=name+" EAX "+_addr(area_tree,oplist[-1])+"\n"
        else:
            code = _evaluate_pair(left_code, right_code)
            code+=name+" EAX EBX\n"

    elif name == "MOD":
        left_code = codelist[0] if len(codelist) > 0 else ""
        right_code = codelist[1] if len(codelist) > 1 else ""
        left_has = left_code.strip() not in ("", "NOP")
        right_has = right_code.strip() not in ("", "NOP")
        if not left_has and not right_has:
            code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
            code += "MOD EAX " + _addr(area_tree, oplist[1]) + "\n"
        elif not left_has and right_has:
            # 左叶子 % 右表达式(EAX)
            code = right_code
            code += "MOV EBX EAX\n"
            code += "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
            code += "MOD EAX EBX\n"
        elif left_has and not right_has:
            code = left_code
            code += "MOD EAX " + _addr(area_tree, oplist[-1]) + "\n"
        else:
            code = _evaluate_pair(left_code, right_code)
            code += "MOD EAX EBX\n"

    elif name == "NEG":
        operand = "".join(codelist)
        if operand.strip() not in {"", "NOP"}:
            code = operand + "MOV EBX EAX\n"
        else:
            code = f"MOV EBX {_addr(area_tree, oplist[0])}\n"
        code += "MOV EAX 0\nSUB EAX EBX\n"

    elif name == "NOT":
        operand = "".join(codelist)
        if operand.strip() in {"", "NOP"}:
            code = "NOT EAX " + _addr(area_tree, oplist[0]) + "\n"
        else:
            code = operand + "MOV EBX EAX\nNOT EAX EBX\n"

    elif name == "GETP":
        if rule == "&$VAR$":
            function = area_tree.find_token(oplist[0])
            if function is not None and function.kind == token_type.function:
                code = f"MOV EAX @{oplist[0]}\n"
            else:
                code = _computed_address(area_tree, oplist[0]) or f"ADDR EAX {_addr(area_tree, oplist[0])}\n"
        else:
            index_code = "".join(codelist)
            code = _index_address(index_code)

    elif name == "DEREF":
        expression = "".join(codelist)
        pointer = "EAX" if expression.strip() not in ("", "NOP") else _addr(area_tree, oplist[0])
        code = expression + f"LEA EAX {pointer}\n"

    elif name == "SETP":
        expression = "".join(codelist)
        pointer = "EAX" if expression.strip() not in ("", "NOP") else _addr(area_tree, oplist[0])
        code = expression + f"PUSH {pointer}\n"

    elif name == "EQUAL":
        rhs_code = codelist[-1] if codelist else ""
        rhs_has_code = rhs_code.strip() not in ("", "NOP")
        lhs, _, _ = rule.partition("=")
        operation = _COMPOUND_OPERATIONS.get(lhs[-1:])
        target = lhs[:-1] if operation else lhs
        if target == "$VAR$":
            address = _computed_address(area_tree, oplist[0])
        elif target == "$ARRIDX$" and operation:
            address = _index_address(codelist[0])
        else:
            address = None

        if address is not None:
            if operation:
                value = rhs_code if rhs_has_code else f"MOV EAX {_addr(area_tree, oplist[-1])}\n"
                code = (value + "PUSH EAX\n" + address + "POP EBX\nPUSH EAX\n"
                        + f"LEA EAX EAX\n{operation} EAX EBX\nPOP EBX\nSEA EBX EAX\n")
            elif rhs_has_code:
                code = rhs_code + "PUSH EAX\n" + address + "POP EBX\nSEA EAX EBX\n"
            else:
                code = address + f"SEA EAX {_addr(area_tree, oplist[-1])}\n"
        elif operation:
            destination = _addr(area_tree, oplist[0])
            if not rhs_has_code:
                value = _addr(area_tree, oplist[-1])
                code = f"MOV EAX {destination}\n{operation} EAX {value}\n"
            elif operation in {"ADD", "MUL"}:
                code = rhs_code + f"{operation} EAX {destination}\n"
            else:
                code = rhs_code + f"MOV EBX EAX\nMOV EAX {destination}\n{operation} EAX EBX\n"
            code += f"MOV {destination} EAX\n"
        elif ("=$OPN$" in rule or not rhs_has_code) and "$SETP$" not in rule and "$ARRIDX$" not in rule:
            code = "MOV " + _addr(area_tree, oplist[0]) + " " + _addr(area_tree, oplist[-1]) + "\n"
        elif "$ARRIDX$" in rule.split('=')[0]:
            # 数组表达式下标赋值: a[expr] = rhs
            arr_name = oplist[0]
            # ARRIDX 的索引表达式代码在 codelist[0] 中（ARRIDX 编译结果）
            # 但 ARRIDX 编译结果包含 LEA（读取值），我们需要的是地址
            # 直接从 codelist 获取索引代码
            idx_code = codelist[0] if len(codelist) > 0 else ""
            rhs_code_part = codelist[-1] if len(codelist) > 1 else ""
            rhs_has = rhs_code_part.strip() not in ("", "NOP")
            idx_has = idx_code.strip() not in ("", "NOP")
            
            if idx_has and (destination := _index_operand(idx_code)):
                # ARRIDX reads a simple indexed cell with one MOV. Its operand
                # is already the writable cell, not a value containing an address.
                if rhs_has:
                    code = rhs_code_part + f"MOV {destination} EAX\n"
                else:
                    code = f"MOV {destination} {_addr(area_tree, oplist[-1])}\n"
            elif idx_has:
                # 去掉 ARRIDX 生成的 LEA（获取地址而非值）
                addr_code = idx_code.removesuffix("LEA EAX EAX\n")
                if rhs_has:
                    # 先算右值
                    code = rhs_code_part
                    code += "PUSH EAX\n"
                    # 再算地址
                    code += addr_code  # EAX = 地址
                    code += "POP EBX\n"
                    code += "SEA EAX EBX\n"
                else:
                    code = addr_code  # EAX = 地址
                    code += "SEA EAX " + _addr(area_tree, oplist[-1]) + "\n"
            else:
                # 简单索引：走原始 _addr 路径
                idx_val = oplist[1] if len(oplist) > 1 else "0"
                full_ref = _addr(area_tree, arr_name + "[" + idx_val + "]")
                if rhs_has:
                    code = rhs_code_part
                    code += "MOV " + full_ref + " EAX\n"
                else:
                    code = "MOV " + full_ref + " " + _addr(area_tree, oplist[-1]) + "\n"
        elif "$VAR$" in rule.split('=')[0]:
            # 右侧 OP 代码是 codelist 的最后一个元素
            op_code = codelist[-1] if codelist else ""
            if op_code.strip() and op_code.strip() != "NOP":
                # 右侧有实际表达式代码（结果在 EAX），直接 MOV 到左值
                code = op_code
                code += "MOV " + _addr(area_tree, oplist[0]) + " EAX\n"
            else:
                # 右侧是简单常量/变量，直接 MOV
                code = "MOV " + _addr(area_tree, oplist[0]) + " " + _addr(area_tree, oplist[-1]) + "\n"
        elif "$SETP$" in rule.split('=')[0]:
            if not rhs_has_code:
                for i in codelist:
                    code += i
                code += "POP EBX\n"
                code += "SEA EBX " + _addr(area_tree, oplist[-1]) + "\n"
            else:
                for i in codelist:
                    code += i
                code += "POP EBX\n"
                code += "SEA EBX EAX\n"
        pass

    elif name in {"INCR", "DECR"}:
        operation = "ADD" if name == "INCR" else "SUB"
        if "$ARRIDX$" in rule:
            code = _index_address(codelist[0])
        else:
            code = _computed_address(area_tree, oplist[0]) or ""
        if code:
            code += f"MOV EBX EAX\nLEA EAX EAX\n{operation} EAX 1\nSEA EBX EAX\n"
        else:
            address = _addr(area_tree, oplist[0])
            code = f"MOV EAX {address}\n{operation} EAX 1\nMOV {address} EAX\n"

    elif name == "BREAK":
        code = "JMP BREAK_PLACEHOLDER\n"

    elif name == "CONTINUE":
        code = "JMP CONTINUE_PLACEHOLDER\n"

    elif name == "SENTENCE":
        for i in codelist:
            code += i
    elif name == "ARRIDX":
        array = oplist[0]
        index_code = codelist[0]
        if "]." in array:
            _, address = _object_access(area_tree, array, zip(oplist[1:], codelist))
            code = address + "LEA EAX EAX\n"
        elif "[" in array or len(codelist) > 1 or "[" in oplist[1]:
            indices = zip(oplist[1:], codelist)
            code = _matrix_index_code(area_tree, array, indices) + "LEA EAX EAX\n"
        elif index_code.strip() in {"", "NOP"}:
            address = _addr(area_tree, f"{array}[{oplist[1]}]")
            code = f"MOV EAX {address}\n"
        else:
            code = _matrix_index_code(area_tree, array, [(oplist[1], index_code)]) + "LEA EAX EAX\n"
    elif name == "COND_ATOM":
        if rule == "$JUDGE$":
            code = codelist[0]
        else:
            expr_code = codelist[0] if codelist else ""
            if expr_code.strip() not in ("", "NOP"):
                code = expr_code + "EQUAL EAX 0\nRF\n"
            else:
                code = "EQUAL " + _addr(area_tree, oplist[0]) + " 0\nRF\n"

    elif name == "JUDGE":
        # JUDGE 的子规则: $OP$==$OP$ / $OP$>=$OP$ / ($COND$) 等
        if rule.find("<=") != -1 or rule.find(">=") != -1 or rule.find("==") != -1 or rule.find("!=") != -1 or rule.find("<") != -1 or rule.find(">") != -1:
            # 比较运算：左OP codelist[0], 右OP codelist[1]
            left_code = codelist[0] if len(codelist) > 0 else ""
            right_code = codelist[1] if len(codelist) > 1 else ""
            left_has = left_code.strip() not in ("", "NOP")
            right_has = right_code.strip() not in ("", "NOP")

            if not left_has and not right_has:
                left_addr = _addr(area_tree, oplist[0])
                right_addr = _addr(area_tree, oplist[1]) if len(oplist) > 1 else _addr(area_tree, oplist[0])
            elif left_has and not right_has:
                code = left_code
                left_addr = "EAX"
                right_addr = _addr(area_tree, oplist[-1])
            elif not left_has and right_has:
                code = right_code
                left_addr = _addr(area_tree, oplist[0])
                right_addr = "EAX"
            else:
                code = _evaluate_pair(left_code, right_code)
                left_addr = "EAX"
                right_addr = "EBX"

            if rule.find("<=") != -1:
                cmp_code = "LE " + left_addr + " " + right_addr + "\n"
            elif rule.find(">=") != -1:
                cmp_code = "GE " + left_addr + " " + right_addr + "\n"
            elif rule.find("==") != -1:
                cmp_code = "EQUAL " + left_addr + " " + right_addr + "\n"
            elif rule.find("!=") != -1:
                cmp_code = "EQUAL " + left_addr + " " + right_addr + "\n"
                cmp_code += "RF\n"
            elif rule.find("<") != -1:
                cmp_code = "LESS " + left_addr + " " + right_addr + "\n"
            elif rule.find(">") != -1:
                cmp_code = "GREATER " + left_addr + " " + right_addr + "\n"
            else:
                cmp_code = ""
            code += cmp_code
        elif "$COND$" in rule:
            code = "".join(codelist)
            if rule.startswith("!"):
                code += "RF\n"
        else:
            # The scalar negation is true when its operand is zero.
            expr_code = codelist[0] if codelist else ""
            if expr_code.strip() not in ("", "NOP"):
                code = expr_code + "EQUAL EAX 0\n"
            else:
                code = "EQUAL " + _addr(area_tree, oplist[0]) + " 0\n"

    elif name in {"COND", "LOGICAL_AND"}:
        # Both operators retain left-to-right short-circuit evaluation.
        if rule.find("~and~") != -1:
            code = codelist[0]
            code += "JPIF " + str((codelist[1]).count("\n") + 1) + "\n"
            code += codelist[1]
        elif rule.find("~or~") != -1:
            code = codelist[0]
            code += "JPNIF " + str((codelist[1]).count("\n") + 1) + "\n"
            code += codelist[1]
        else:
            # 单纯的 $JUDGE$ 透传
            for i in codelist:
                code += i

    elif name == "IF":
        code = codelist[0]
        if len(codelist) >= 3:
            # if-else 或 if-elif
            code += "JPIF " + str((codelist[1]).count("\n") + 2) + "\n"
            code += codelist[1]
            code += "JMP " + str((codelist[2]).count("\n") + 1) + "\n"
            code += codelist[2]
        elif len(codelist) >= 2:
            code += "JPIF " + str((codelist[1]).count("\n") + 1) + "\n"
            code += codelist[1]
        pass

    elif name == "ELIF":
        # ELIF 结构类似 IF：JUDGE + AREA + 可选(递归ELIF 或 else AREA)
        code = codelist[0]  # JUDGE 条件代码
        if len(codelist) >= 3:
            # elif(cond){body} + 递归ELIF/else
            code += "JPIF " + str((codelist[1]).count("\n") + 2) + "\n"
            code += codelist[1]
            code += "JMP " + str((codelist[2]).count("\n") + 1) + "\n"
            code += codelist[2]
        elif len(codelist) >= 2:
            # elif(cond){body} 无else
            code += "JPIF " + str((codelist[1]).count("\n") + 1) + "\n"
            code += codelist[1]
        pass

    elif name == "DO":
        _push_loop()
        code = codelist[0] + codelist[1]
        code += "RF\n"
        code += "JPIF -" + str((codelist[0] + codelist[1]).count("\n") + 1) + "\n"
        loop_info = _pop_loop()
        code = _resolve_break_continue(code, loop_info)
        pass

    elif name == "WHILE":
        _push_loop()
        code = codelist[0]
        code += "JPIF " + str(codelist[1].count("\n") + 2) + "\n"
        code += codelist[1]
        code += "JMP -" + str((codelist[0] + codelist[1]).count("\n") + 1) + "\n"
        loop_info = _pop_loop()
        code = _resolve_break_continue(code, loop_info)
        pass

    elif name == "FOR":
        _push_loop()
        code = codelist[0] + codelist[1]
        code += "JPIF " + str((codelist[3] + codelist[2]).count("\n") + 2) + "\n"
        code += codelist[3] + codelist[2]
        code += "JMP -" + str((codelist[1] + codelist[3] + codelist[2]).count("\n") + 1) + "\n"
        loop_info = _pop_loop()
        step_lines = len([l for l in codelist[2].split("\n") if l.strip()])
        code = _resolve_break_continue(code, loop_info, step_lines=step_lines)
        pass

    elif name == "PRINT":
        # 支持 out($OP$) 和 out($OPN$)
        if len(codelist) > 0 and codelist[0].strip():
            code = codelist[0]
            code += "OUT EAX\n"
        else:
            code = "OUT " + _addr(area_tree, oplist[0]) + "\n"
        pass

    elif name == "OUTNUM":
        # 输出数字（需要转为字符串）
        if len(codelist) > 0 and codelist[0].strip():
            code = codelist[0]
            code += "OUTNUM EAX\n"
        else:
            code = "OUTNUM " + _addr(area_tree, oplist[0]) + "\n"
        pass

    elif name == "IN":
        code = "IN EAX\n"

    elif name == "FUNCNAME":
        parent = area_tree
        area_tree = parent.new_area(True, oplist[0])
        area_tree.is_structure = structure_name
        if parent.is_structure and not structure_name:
            this_pos = area_tree.clac_current_pos()
            this_token = y_token()
            this_token.set_as_variable("_this", 1, "int", this_pos, [])
            area_tree.append_var(this_token, 1)
            fields = [member for member in parent.vars if member.kind == token_type.variable]
            _push_method(fields, this_pos, parent.name)

    elif name == "FUNC":
        owner = area_tree.father
        label = oplist[1]
        if owner.is_structure:
            label = f"{owner.name}.{label}"
            _pop_method()
        code = _function_code(label, "".join(codelist))
        area_tree = area_tree.father
        # 解析形参
        t = y_token()
        par = []
        for i in codelist[0].split("\n"):
            if i != "" and len(i.split("//")) == 2:
                par.append(i.split("//")[1])
        t.set_as_function(oplist[0], oplist[1], par)
        area_tree.append_var(t)
        pass

    elif name == "CALL":
        if rule == "$TOKEN$.$CALL$":
            code = "".join(codelist)
            receiver = _method_receiver(area_tree, oplist[0])
            if receiver is not None:
                owner, push = receiver
                method = oplist[1]
                prefix, marker, arguments = code.partition("FRAME\n")
                plain_jump = f"CALL @{method}\n"
                if marker and arguments.endswith(plain_jump):
                    target = f"CALL @{owner}.{method}\n"
                    code = prefix + marker + push + arguments[:-len(plain_jump)] + target
        else:
            arguments = "".join(item for item in codelist if item.strip() not in {"", "NOP"})
            code = _call_code(oplist[0], arguments)
        pass

    elif name == "tPAR":
        for i in codelist:
            code += i
        pass

    elif name == "PAR":
        # 形参声明：只保留符号表注册，过滤掉ALLOC（空间由CALL端分配）
        for i in codelist:
            filtered = "\n".join(
                line for line in i.split("\n")
                if not line.startswith("ALLOC")
            )
            if filtered.strip():
                code += filtered + "\n"
        code += "NOP\n"
        # 标记数组形参为 is_param_array（指针语义）
        for v in area_tree.vars:
            if v.kind == token_type.variable and hasattr(v, 'muti_dimension') and len(v.muti_dimension) > 0:
                v.is_param_array = True
                # 数组形参只占 1 个位置（存储基地址），不需要 N 个位置
                # 但由于 DIM 已经分配了 N 个位置，这里调整大小
                # 实际不影响正确性：ALLOC 被过滤了，调用端只 PUSH 了 1 个值
        pass

    elif name == "ARG":
        # 实参处理：透传 tARG 的代码
        for i in codelist:
            code += i
        pass

    elif name == "tARG":
        if rule in ("$VALUE$", "$VALUE$,$tARG$", "$OP$", "$OPN$", "$OP$,$tARG$", "$OPN$,$tARG$"):
            expression = codelist[0] if codelist else ""
            if expression.strip() not in ("", "NOP"):
                code = expression + "PUSH EAX\n"
            else:
                code = _push_argument(area_tree, oplist[0])
            if len(codelist) > 1:
                code += codelist[1]
        else:
            code = "".join(codelist)

    elif name == "SWITCH":
        expression, cases = codelist
        if expression.strip() and expression.strip() != "NOP":
            # Preserve the selector across case bodies that use EAX or call functions.
            frame = area_tree.find_top_father()
            slot = frame.current_pos
            frame.add_current_pos(1)
            switch_var = f"${slot}"
            code = expression + f"ALLOC {slot}\nMOV {switch_var} EAX\n"
        else:
            switch_var = _addr(area_tree, oplist[0])
        cases = cases.replace("SWITCH_VAR", switch_var)
        code += _resolve_break_continue(cases, None, resolve_continue=False)

    elif name == "CASELIST":
        if rule.startswith("default"):
            code = codelist[-1]
        else:
            body = codelist[2]
            following = codelist[3] if len(codelist) == 4 else ""
            body_lines = sum(bool(line.strip()) for line in body.splitlines())
            code = f"EQUAL SWITCH_VAR {oplist[0]}\nJPIF {body_lines + 1}\n"
            code += body + following

    elif name == "RETURN":
        if "$VALUE$" in rule or "$OP$" in rule:
            real_codes = [c_item for c_item in codelist if c_item.strip() and c_item.strip() != "NOP"]
            if real_codes:
                for c_item in real_codes:
                    code += c_item
                # 表达式结果已在 EAX 中
            else:
                # OP 是简单常量/变量，需要显式 MOV EAX
                code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
        elif "$OPN$" in rule:
            code = "MOV EAX " + _addr(area_tree, oplist[0]) + "\n"
        else:
            pass
        code += "JMP END\n"
        pass

    elif name == "TYPE":
        pass

    elif name == "STRUCTURE":
        # 收集方法的 IR 代码（在 codelist 中）
        for i in codelist:
            if i.strip() and i.strip() != "NOP":
                code += i

        t = y_token()
        func = []
        vars_list = []
        struture = []
        for i in area_tree.vars:
            if i.kind == token_type.function:
                func.append(i)
            elif i.kind == token_type.structure:
                struture.append(i)
            else:
                vars_list.append(i)
        t.set_as_structure(oplist[0], area_tree.clac_current_pos(), func, vars_list)
        if area_tree.field_initializers:
            t.field_initializer = f"{t.name}.$fields"
            code += _function_code(t.field_initializer, "".join(area_tree.field_initializers))
        area_tree = area_tree.father
        if area_tree.find_token(t.name) is not None:
            raise ValueError(f"type {t.name!r} is already defined")
        area_tree.append_var(t)

    elif name == "ASM":
        code += oplist[0].replace("\\n", "\n")
        pass

    return code, area_tree
