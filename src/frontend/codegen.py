import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import accumulate
from math import prod
from ..ir import MEMORY_SIZE
from .call_layout import NamedCall
from .tokens import *

class _LoweringState:
    def __init__(self):
        self.loops = []
        self.methods = []
        self.parameters = False
        self.copy_inferred = False
        self.text_length = False
        self.default_argument_entries = {}


_current_state = ContextVar("y_lowering_state", default=None)
_COMPOUND_OPERATIONS = {"+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "%": "MOD"}
_INFERRED_COPY = "$inferred_copy"
_TEXT_LENGTH = "$text_length"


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
            bound = tk.muti_dimension[0] if len(tk.muti_dimension) == 1 and tk.has_known_array_length else 0
            if tk.is_param_array:
                base = f"~{tk.start_pos}"
            stride = area_tree.find_type(tk.type).size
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
    return address, token, area_tree.find_type(token.type).size


def _index_constant(index):
    return re.fullmatch(r"[+-]?[0-9]+", index) is not None


def _check_index(name, index, bound):
    if not 0 <= index < bound:
        raise ValueError(f"array index {index} out of range for {name!r} (dimension size {bound})")


def _dynamic_matrix(operand):
    return operand.count("[") > 1 and any(not _index_constant(index)
                                          for index in y_token.trans_token(operand)[1:])


def _matrix_address(area_tree, name, *indices):
    address, token, stride = _matrix_layout(area_tree, name, len(indices))
    offset = 0
    for index, bound in zip(map(int, indices), token.muti_dimension):
        _check_index(name, index, bound)
        offset = offset * bound + index
    if token.is_param_array:
        address = f"~{address[1:]}"
    return f"{address}:{offset * stride}"


def _matrix_index_code(area_tree, operand, expressions=()):
    name, *prefix = y_token.trans_token(operand)
    indices = [(index, "") for index in prefix] + list(expressions)
    address, token, stride = _matrix_layout(area_tree, name, len(indices))
    offset = _subscript_offset(area_tree, name, indices, token.muti_dimension, stride,
                               not token.has_known_array_length)
    load = "MOV" if token.is_param_array else "ADDR"
    return offset + f"{load} EBX {address}\nADD EAX EBX\n"


def _subscript_offset(area_tree, name, indices, dimensions, stride, unbounded):
    code = ["MOV EAX 0\n"]
    for (index, computed), bound in zip(indices, dimensions):
        if computed.strip() not in {"", "NOP"}:
            code.extend(("PUSH EAX\n", computed))
            if not unbounded:
                code.append(f"CHECKIDX EAX {bound}\n")
            code.extend(("MOV EBX EAX\nPOP EAX\n", f"MUL EAX {bound}\nADD EAX EBX\n"))
        else:
            operand_address = _addr(area_tree, index)
            if isinstance(bound, int) and _index_constant(index):
                if not unbounded or len(dimensions) > 1:
                    _check_index(name, int(index), bound)
            elif not unbounded:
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
    owner = area_tree.find_type(kind)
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
    if member.private_owner is not None and class_owner(area_tree) != member.private_owner:
        raise ValueError(f"field {kind + '.' + field!r} is private")
    return member


def _object_access(area_tree, path, expressions=(), *, partial=False):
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
        slice_parameter = getattr(token, "is_slice", False)
        if slice_parameter:
            dimensions = (slice_length(area_tree, token),)
        if not subscripts and (final or not dimensions):
            continue
        count = len(subscripts)
        if count != len(dimensions) and not (partial and final and count < len(dimensions)):
            raise ValueError(f"wrong number of array indices for {name!r}")
        stride = area_tree.find_type(kind).size * prod(dimensions[count:])
        code.extend(("PUSH EAX\n",
                     _subscript_offset(area_tree, name, subscripts, dimensions, stride,
                                       not (slice_parameter or token.has_known_array_length)),
                     "POP EBX\nADD EAX EBX\n"))
    return kind, "".join(code)


def _slice_symbol(area, operand):
    token = area.find_token(operand.partition("[")[0].partition(".")[0])
    return token if getattr(token, "is_slice", False) else None


def slice_length(area, token):
    if token is None:
        return "EBX"
    prefix = "$" if token.frame_area is area.find_top_father() else "%"
    return f"{prefix}{token.start_pos + 1}"


def _computed_address(area_tree, operand):
    if "]." in operand or "[" in operand and _slice_symbol(area_tree, operand) is not None:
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
    stride = area_tree.find_type(token.type).size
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
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:::[A-Za-z][A-Za-z0-9_]*)*(?:\.[A-Za-z][A-Za-z0-9_]*)*", index):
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
        if _slice_symbol(area_tree, name) is not None:
            raise ValueError("select a slice element before calling a method")
        value = _object_location(area_tree, name)
        if value is None:
            raise ValueError(f"undefined method receiver {name!r}")
        kind, address, _ = value
        push = _push_address(address)
    structure = area_tree.find_type(kind)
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


def resource_cleanup(area, name):
    owner, receiver = _method_receiver(area, name)
    return _call_code(f"{owner}.close", receiver)


def _indirect_call_code(slot, target, arguments):
    return f"MOV {slot} {target}\nFRAME\n{arguments}CALLI {slot}\n"


@dataclass(frozen=True)
class ResultCall:
    label: str
    destination: str | None = None
    defaults: tuple[tuple[int, ...], int] | None = None
    target: str | None = None
    named: NamedCall | None = None


def _call_arguments(result, defaults):
    prefix = _push_address(result) if result is not None else ""
    if defaults is None:
        return prefix, ""
    flags, missing = defaults
    return prefix + "".join(f"PUSH {word}\n" for word in flags), "PUSH 0\n" * missing


def _named_call_arguments(area, arguments, layout):
    offsets = tuple(accumulate(layout.widths, initial=0))
    slots = tuple(slot for index in layout.indices for slot in range(offsets[index], offsets[index + 1]))
    start = reserve_temporary(area, offsets[-1])
    captured = arguments + "".join(f"POP {_offset_cell(start, slot)}\n" for slot in reversed(slots))
    supplied = set(slots)
    ordered = "".join(f"PUSH {_offset_cell(start, slot) if slot in supplied else 0}\n"
                      for slot in range(offsets[-1]))
    return captured, ordered


def _function_code(label, body):
    statements = body.splitlines()
    for index, line in enumerate(statements):
        instruction, separator, comment = line.partition("//")
        if instruction.split() == ["JMP", "END"]:
            statements[index] = f"RET{separator}{comment}"
    epilogue = "RET\n"
    skip = sum(bool(line.partition("//")[0].strip()) for line in statements) + 2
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


def default_argument_entry(label, layout, *, aggregate_result=False):
    _state().default_argument_entries[label] = layout, aggregate_result
    return label + ".$with_arguments"


def declaration_helpers():
    state = _state()
    helpers = [_function_code(_INFERRED_COPY, "HOST array_move\n")] if state.copy_inferred else []
    if state.text_length:
        helpers.append(_function_code(_TEXT_LENGTH, "HOST text_length\n"))
    for label, (layout, aggregate_result) in state.default_argument_entries.items():
        implicit = int("." in label) + int(aggregate_result)
        flags, _ = _call_arguments(None, layout.positional(layout.count))
        arguments = "".join(f"PUSH ${slot}\n" for slot in range(implicit)) + flags
        arguments += "".join(f"PUSH ${slot}\n" for slot in range(implicit, layout.frame_size + implicit))
        helpers.append(_function_code(label + ".$with_arguments", _call_code(label, arguments)))
    return "".join(helpers)


def _copy_cells(arguments, count):
    _state().copy_inferred = True
    return _call_code(_INFERRED_COPY, arguments + f"PUSH {count}\n")


def _inferred_copy(read_address, address, count):
    return _copy_cells(f"ADDR EAX {address}\nPUSH EAX\n{read_address}PUSH EAX\n", count)


def try_result(area, expression, incoming, outgoing, return_slot, cleanup):
    source = reserve_temporary(area, 1)
    failure = reserve_temporary(area, outgoing.width)
    destination = _offset_cell(failure, outgoing.error.start_pos)
    copy_error = _copy_result_error(source, incoming, destination)
    return_error = f"CLEAR {failure} {outgoing.width}\n" + copy_error
    return_error += _copy_cells(f"PUSH ${return_slot}\nADDR EAX {failure}\nPUSH EAX\n", outgoing.width)
    return_error += f"MOV EAX ${return_slot}\n"
    if cleanup:
        return_error += "PUSH EAX\n" + cleanup + "POP EAX\n"
    return_error += "JMP END\n"
    return _result_branch(expression, source, incoming, return_error)


def catch_result(area, expression, incoming, destination, label, checkpoint, cleanup):
    source = reserve_temporary(area, 1)
    stack, pending_frame = checkpoint
    restore = f"MOV ESP {stack}\nMOV ETP {pending_frame}\n"
    failure = restore + _copy_result_error(source, incoming, destination) + cleanup + f"JMP {label}\n"
    return _result_branch(expression, source, incoming, failure)


def _copy_result_error(source, incoming, destination):
    read = f"MOV EAX {source}\nADD EAX {incoming.error.start_pos}\n"
    return _inferred_copy(read, destination, incoming.error.size)


def _result_branch(expression, source, incoming, failure):
    failure_lines = sum(bool(line.partition("//")[0].strip()) for line in failure.splitlines())
    code = expression + f"MOV {source} EAX\nADD EAX {incoming.succeeded.start_pos}\nLEA EAX EAX\nEQUAL EAX 0\n"
    code += f"JPIF {failure_lines + 1}\n" + failure
    code += f"MOV EAX {source}\nADD EAX {incoming.payload.start_pos}\n"
    if incoming.payload.type in SCALAR_TYPES and not incoming.payload.muti_dimension:
        code += "LEA EAX EAX\n"
    return code


def move_resource_return(area, resource, return_slot, width, result):
    source = f"ADDR EAX {_addr(area, resource.name)}\n"
    if result is not None:
        success = reserve_temporary(area, result.width)
        payload = _offset_cell(success, result.payload.start_pos)
        flag = _offset_cell(success, result.succeeded.start_pos)
        source = (f"CLEAR {success} {result.width}\n"
                  + _inferred_copy(source, payload, result.payload.size)
                  + f"MOV {flag} 1\nADDR EAX {success}\n")
    return _copy_cells(f"PUSH ${return_slot}\n{source}PUSH EAX\n", width) + f"MOV EAX ${return_slot}\nJMP END\n"


def result_entry(area, label, layout, error_offset, message_offset=None):
    result = reserve_temporary(area, layout.width)
    status = _offset_cell(result, layout.payload.start_pos) if layout.payload.size else 0
    succeeded = _offset_cell(result, layout.succeeded.start_pos)
    error = _offset_cell(result, layout.error.start_pos + error_offset)
    failure = "".join(f"ERR {ord(character)}\n" for character in "Y error ")
    failure += f"ERRNUM {error}\n"
    if message_offset is not None:
        message = _offset_cell(result, layout.error.start_pos + message_offset)
        detail = f"TLEN {message}\nEQUAL EAX 0\nJPNIF 4\nERR 58\nERR 32\nTERR {message}\n"
        skip_detail = detail.count("\n") + 1
        failure += f"TVALID {message}\nEQUAL EAX 0\nJPNIF {skip_detail}\n" + detail
    failure += "ERR 10\nEXIT 1\n"
    failure_lines = failure.count("\n")
    return (_call_code(label, _push_address(result)) + f"EQUAL {succeeded} 0\nJPIF {failure_lines + 1}\n"
            + failure + f"EXIT {status}\n")


def reserve_temporary(area, width):
    frame = area.find_top_father()
    start = max(frame.current_pos, frame.temporary_end, frame.parameter_end)
    end = start + max(1, width)
    if end >= MEMORY_SIZE - 1:
        raise ValueError("temporary storage exceeds the VM frame capacity")
    frame.temporary_end = end
    if not in_parameters():
        frame.current_pos = end
    return f"${start}"


def allocate_frame_temporaries(code, frame):
    if not frame.temporary_end:
        return code
    initialize = "".join(f"MOV {slot} 0\n" for slot in frame.text_scope_slots)
    return f"ALLOC {frame.temporary_end}\n{initialize}{code}"


def prepare_structure(area):
    if area.structure_layout is None:
        fields = [item for item in area.vars if item.kind == token_type.variable]
        layout = y_token()
        layout.set_as_structure(area.name, area.clac_current_pos(), [], fields)
        if area.field_initializers:
            layout.field_initializer = f"{area.name}.$fields"
        area.structure_layout = layout
    return area.structure_layout


def _offset_cell(address, offset):
    if address.startswith("@"):
        frame, _, base = address.rpartition(":")
        return f"{frame}:{int(base) + offset}"
    return f"{address[0]}{int(address[1:]) + offset}"


def record_text_cells(area, kind, address):
    def offsets(field_type, start):
        if field_type == "text":
            yield start
        elif field_type not in SCALAR_TYPES:
            for member in area.find_type(field_type).vars:
                stride = area.find_type(member.type).size
                for index in range(prod(member.muti_dimension)):
                    yield from offsets(member.type, start + member.start_pos + index * stride)

    return tuple(_offset_cell(address, offset) for offset in offsets(kind, 0))


def release_record_text(cells):
    return "".join(f"LESS {cell} 0\nJPIF 5\nMOV EAX 0\nSUB EAX {cell}\nTCLOSE EAX\nMOV {cell} 0\n"
                   for cell in cells)


def retain_record_text(cells, label):
    # Only negative text cells have an owner. Literals are valid for the whole run.
    code = []
    for index, cell in enumerate(cells):
        code.append(f"LESS {cell} 0\nJPIF 6\nTJOIN {cell} 0\nGREATER EAX 0\n"
                    f"JPIF {label}.{index}\nTVIEW EAX\nMOV {cell} EAX\n")
    code.append(f"MOV EAX 0\nJMP {label}.done\n")
    # Each failure enters the rollback after the last cell that was copied.
    for index in range(len(cells) - 1, 0, -1):
        code.append(f"LABEL {label}.{index}\n" + release_record_text((cells[index - 1],)))
    code.append(f"LABEL {label}.0\nMOV EAX -1\nLABEL {label}.done\n")
    return "".join(code) if cells else "MOV EAX 0\n"


def _string_initializer(text, address):
    return "".join(f"MOV {_offset_cell(address, index)} {ord(character)}\n"
                   for index, character in enumerate(text + "\0"))


def text_literal(value):
    return f"TEXT {value.encode('utf-8').hex() or '-'}\n"


def byte_span_literal(area, data):
    span = reserve_temporary(area, 3)
    return (f"BLOB {data.hex() or '-'}\nMOV {span} EAX\n"
            f"MOV {_offset_cell(span, 1)} 0\nMOV {_offset_cell(span, 2)} {len(data)}\nADDR EAX {span}\n")


def string_argument(area, text):
    address = reserve_temporary(area, len(text) + 1)
    return _string_initializer(text, address) + f"ADDR EAX {address}\n"


def _value_initializer(area, operands, expression, address):
    if expression.strip() not in {"", "NOP"}:
        return expression + f"MOV {address} EAX\n"
    return f"MOV {address} {_addr(area, operands[0])}\n"


def value_into_eax(area, operands, expression):
    if expression.strip() not in {"", "NOP"}:
        return expression
    return f"MOV EAX {_addr(area, operands[0])}\n"


def _clip_slice_bound(length):
    return (f"LESS EAX 0\nJPIF 2\nADD EAX {length}\n"
            f"LESS EAX 0\nJPIF 2\nMOV EAX 0\nGREATER EAX {length}\nJPIF 2\nMOV EAX {length}\n")


def format_text(area, operation, pattern, arguments, slots=None):
    slots = [(index,) for index in range(len(arguments))] if slots is None else slots
    count = sum(map(len, slots))
    start = reserve_temporary(area, 1 + 2 * count)
    code = [_value_initializer(area, *pattern, start)]
    for (tag, operands, expression), (index, *repeated) in zip(arguments, slots, strict=True):
        tag_slot = _offset_cell(start, 1 + 2 * index)
        value_slot = _offset_cell(start, 2 + 2 * index)
        code.extend((f"MOV {tag_slot} {tag}\n", _value_initializer(area, operands, expression, value_slot)))
        for occurrence in repeated:
            code.append(f"MOV {_offset_cell(start, 1 + 2 * occurrence)} {tag}\n")
            code.append(f"MOV {_offset_cell(start, 2 + 2 * occurrence)} {value_slot}\n")
    if count:
        code.append(f"ADDR EBX {_offset_cell(start, 1)}\n{operation} {start} EBX {count}\n")
    else:
        code.append(f"{operation} {start} 0 0\n")
    return "".join(code)


def _comparison_value(condition, *, true_value=1, false_value=0):
    return condition + f"MOV EAX {false_value}\nJPIF 2\nMOV EAX {true_value}\n"


def boolean_expression(area, operands, expression, *, real=False, invert=False):
    opcode = "FEQUAL" if real else "EQUAL"
    condition = value_into_eax(area, operands, expression) + f"{opcode} EAX 0\n"
    return _comparison_value(condition) if invert else _comparison_value(condition, true_value=0, false_value=1)


def text_comparison(area, operands, expressions, relation):
    left, right = (value_into_eax(area, arguments, expression)
                   for arguments, expression in zip(operands, expressions, strict=True))
    code = left + "PUSH EAX\n" + right + "POP EBX\n"
    if relation in {"==", "!="}:
        return code + "TEQUAL EBX EAX\n" + ("RF\n" if relation == "!=" else "")
    opcode = {"<": "LESS", ">": "GREATER", "<=": "LE", ">=": "GE"}[relation]
    return code + f"TCMP EBX EAX\n{opcode} EAX 0\n"


def real_expression(area, opcode, operands, expressions, real_operands, *, reverse=False):
    parts = []
    for arguments, expression, is_real in zip(operands, expressions, real_operands, strict=True):
        part = value_into_eax(area, arguments, expression)
        if not is_real:
            part += "I2F EAX EAX\n"
        parts.append(part)
    if opcode == "FNEG":
        return parts[0] + "FNEG EAX EAX\n"
    if len(parts) == 1:
        code = parts[0] + f"{opcode} EAX 0\n"
    else:
        code = _evaluate_pair(parts[0], parts[1]) + f"{opcode} EAX EBX\n"
    return code + ("RF\n" if reverse else "")


def _array_initializer(area, address, array, expressions):
    offset = 0
    code = []
    for (node, kind), expression in zip(array.elements, expressions, strict=True):
        count = area.find_type(kind.storage_name).size * prod(kind.dimensions)
        destination = _offset_cell(address, offset)
        if node.name == "STRING":
            code.append(_string_initializer(node.oplist[0], destination))
        elif kind.aggregate:
            code.append(_inferred_copy(expression, destination, count))
        else:
            if array.storage_name == "real" and kind.storage_name != "real":
                expression = value_into_eax(area, node.oplist, expression) + "I2F EAX EAX\n"
            elif array.storage_name == "bool" and kind.storage_name != "bool":
                expression = boolean_expression(area, node.oplist, expression, real=kind.storage_name == "real")
            code.append(_value_initializer(area, node.oplist, expression, destination))
        offset += count
    return "".join(code)


def _loop_index(area, name, position):
    variable = y_token()
    variable.set_as_variable(name, 1, "int", position)
    variable.readonly = True
    area.append_var(variable, export_block_alias=False)


def prepare_array_loop(area, name, array, source, *, reference=False, index_name=None):
    shape = array.dimensions[1:]
    length = slice_length(area, array.slice_token) if array.is_slice else array.dimensions[0]
    kind = area.find_type(array.storage_name)
    count = kind.size * prod(shape)
    storage = 1 if reference else count
    frame = area.find_top_father()
    start = frame.current_pos
    loop_cells = 3 if array.is_slice else 2
    item_pos = start + loop_cells
    end = item_pos + storage
    if end >= MEMORY_SIZE - 1:
        raise ValueError("array loop exceeds the VM frame capacity")
    frame.add_current_pos(loop_cells)
    if index_name is not None:
        _loop_index(area, index_name, start + 1)
    item = y_token()
    item.set_as_variable(name, storage, array.storage_name, item_pos, list(shape))
    item.inferred_type = array.name
    item.is_param_ref = reference
    area.append_var(item, storage, export_block_alias=False)

    base, index, destination = f"${start}", f"${start + 1}", f"${item_pos}"
    initialize = f"ALLOC {end}\n{source}MOV {base} EAX\nMOV {index} 0\n"
    if array.is_slice:
        limit = f"${start + 2}"
        initialize += f"MOV {limit} {length}\n"
        length = limit
    condition = f"LESS {index} {length}\n"
    step = f"ADD {index} 1\n"
    address = f"MOV EAX {index}\nMUL EAX {count}\nADD EAX {base}\n"
    if reference:
        bind = address + f"MOV {destination} EAX\n"
    elif shape or kind.name not in SCALAR_TYPES:
        bind = _inferred_copy(address, destination, count)
    else:
        bind = address + f"LEA EAX EAX\nMOV {destination} EAX\n"
    return initialize, condition, step, bind


def prepare_slice_batch_loop(area, name, array, source, width, *, overlapping, index_name=None):
    frame = area.find_top_father()
    start = frame.current_pos
    hidden = 6 if index_name is not None else 5
    slot = start + hidden
    end = slot + 2
    if end >= MEMORY_SIZE - 1:
        raise ValueError("slice iteration exceeds the VM frame capacity")
    frame.add_current_pos(hidden)
    if index_name is not None:
        _loop_index(area, index_name, start + 5)
    view = y_token()
    view.set_as_variable(name, 2, array.storage_name, slot)
    view.is_param_array = view.is_slice = True
    view.readonly = array.readonly
    area.append_var(view, 2, export_block_alias=False)

    base, limit, position, size, total = (f"${start+offset}" for offset in range(5))
    destination, count = f"${slot}", f"${slot+1}"
    length = slice_length(area, array.slice_token) if array.is_slice else array.dimensions[0]
    stride = area.find_type(array.storage_name).size
    initialize = (f"ALLOC {end}\n{source}MOV {base} EAX\nMOV {total} {length}\n"
                  f"{width}MOV {size} EAX\nMOV {position} 0\nMOV {limit} 0\n"
                  f"LESS 0 {size}\nJPIF {4 if overlapping else 2}\nMOV {limit} {total}\n")
    if overlapping:
        initialize += f"SUB {limit} {size}\nADD {limit} 1\n"
    if index_name is not None:
        initialize += f"MOV ${start+5} 0\n"
    condition = f"LESS {position} {limit}\n"
    bind = f"MOV EAX {position}\nMUL EAX {stride}\nADD EAX {base}\nMOV {destination} EAX\n"
    if overlapping:
        bind += f"MOV {count} {size}\n"
    else:
        bind += (f"MOV {count} {total}\nSUB {count} {position}\n"
                 f"LESS {size} {count}\nJPIF 2\nMOV {count} {size}\n")
    step = f"ADD {position} {1 if overlapping else count}\n"
    if index_name is not None:
        step += f"ADD ${start+5} 1\n"
    return initialize, condition, step, bind


def prepare_text_loop(area, name, source, *, index_name=None):
    frame = area.find_top_father()
    start = frame.current_pos
    hidden = 3 + int(index_name is not None)
    end = start + hidden + 1
    if end >= MEMORY_SIZE - 1:
        raise ValueError("text loop exceeds the VM frame capacity")
    frame.add_current_pos(hidden)
    if index_name is not None:
        _loop_index(area, index_name, start + 3)
    item = y_token()
    item.set_as_variable(name, 1, "int", start + hidden)
    area.append_var(item, 1, export_block_alias=False)

    handle, cursor, length = (f"${start + offset}" for offset in range(3))
    initialize = (f"ALLOC {end}\n{source}MOV {handle} EAX\nMOV {cursor} 0\n"
                  f"TBYTELEN {handle}\nMOV {length} EAX\n")
    step = ""
    if index_name is not None:
        index = f"${start + 3}"
        initialize += f"MOV {index} 0\n"
        step = f"ADD {index} 1\n"
    bind = f"TSTEP {handle} {cursor}\nMOV {cursor} EBX\nMOV ${start + hidden} EAX\n"
    return initialize, f"LESS {cursor} {length}\n", step, bind


def prepare_byte_loop(area, name, source, *, index_name=None):
    frame = area.find_top_father()
    start = frame.current_pos
    end = start + 6
    if end >= MEMORY_SIZE - 1:
        raise ValueError("byte loop exceeds the VM frame capacity")
    frame.add_current_pos(5)
    if index_name is not None:
        _loop_index(area, index_name, start + 3)
    item = y_token()
    item.set_as_variable(name, 1, "int", start + 5)
    area.append_var(item, 1, export_block_alias=False)

    span, index, length, destination = (f"${start + offset}" for offset in (0, 3, 4, 5))
    initialize = (f"ALLOC {end}\n" + _inferred_copy(source, span, 3)
                  + f"MOV {index} 0\nBSIZE {span}\nMOV {length} EAX\n")
    bind = f"BGET {span} {index}\nMOV {destination} EAX\n"
    return initialize, f"LESS {index} {length}\n", f"ADD {index} 1\n", bind


def prepare_integer_range_loop(area, name, source, *, index_name=None):
    frame = area.find_top_father()
    start = frame.current_pos
    hidden = 3 + int(index_name is not None)
    end = start + hidden + 1
    if end >= MEMORY_SIZE - 1:
        raise ValueError("range loop exceeds the VM frame capacity")
    frame.add_current_pos(hidden)
    if index_name is not None:
        _loop_index(area, index_name, start + 3)
    item = y_token()
    item.set_as_variable(name, 1, "int", start + hidden)
    area.append_var(item, 1, export_block_alias=False)

    cursor, stop, stride = (f"${start + offset}" for offset in range(3))
    initialize = f"ALLOC {end}\n" + _inferred_copy(source, cursor, 3) + f"RSTEP 0 {stride} 0\n"
    condition = f"GREATER {stride} 0\nJPIF 3\nLESS {cursor} {stop}\nJMP 2\nGREATER {cursor} {stop}\n"
    step = f"RSTEP {cursor} {stride} {stop}\nMOV {cursor} EAX\n"
    if index_name is not None:
        index = f"${start + 3}"
        initialize += f"MOV {index} 0\n"
        step += f"ADD {index} 1\n"
    return initialize, condition, step, f"MOV ${start + hidden} {cursor}\n"


def prepare_list_loop(area, name, element_type, source, *, index_name=None, record_snapshot=None, borrow_item=False):
    owner, receiver = _method_receiver(area, source) if source is not None else (None, "")
    frame = area.find_top_father()
    start = frame.current_pos
    managed_text = element_type == "text" and record_snapshot is None and not borrow_item
    aggregate = element_type not in SCALAR_TYPES
    width = area.find_type(element_type).size if aggregate else 1
    hidden = 1 + int(managed_text)
    end = start + hidden + width
    if end >= MEMORY_SIZE - 1:
        raise ValueError("list loop exceeds the VM frame capacity")
    frame.add_current_pos(hidden)
    if index_name is not None:
        _loop_index(area, index_name, start)
    item = y_token()
    item.set_as_variable(name, width, element_type, start + hidden)
    if managed_text or record_snapshot is not None or borrow_item:
        item.borrow_origins = frozenset({item})
        item.iteration_snapshot = True
    if record_snapshot is not None or borrow_item:
        item.readonly = True
    area.append_var(item, width, export_block_alias=False)
    if source is None:
        return ("", "", "", ""), ""
    index = f"${start}"
    initialize = f"ALLOC {end}\nMOV {index} 0\n"
    condition = _call_code(f"{owner}.size", receiver) + f"LESS {index} EAX\n"
    step = f"ADD {index} 1\n"
    destination = f"${start + hidden}"
    result = _push_address(destination) if aggregate else ""
    bind = _call_code(f"{owner}.iteration_value", receiver + result + f"PUSH {index}\n")
    cleanup = ""
    if managed_text:
        snapshot = f"${start + 1}"
        bind += f"MOV {snapshot} EAX\nTVIEW {snapshot}\n"
        cleanup = f"TCLOSE {snapshot}\n"
    if not aggregate:
        bind += f"MOV {destination} EAX\n"
    if record_snapshot is not None:
        cells = record_text_cells(area, element_type, destination)
        bind += retain_record_text(cells, record_snapshot) + "EQUAL EAX 0\nJPNIF 2\nTVIEW -1\n"
        cleanup = release_record_text(cells)
    return (initialize, condition, step, bind), cleanup


def Complie(name, rule, oplist, codelist, area_tree, *, structure_name=False, inferred=None, real_storage=False,
            aggregate_result=None, default_arguments=None, array_argument=None, object_argument_width=None,
            constructor=None, private_member=False, const_method=False, method_label=None, indirect_call=False,
            managed_binding=False, named_call=None):
    code = ""
    if name == "VAR":
        operand = oplist[0]
        if "]." in operand or "[" in operand and _slice_symbol(area_tree, operand) is not None:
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
                    find_var = _object_field(area_tree, find_type.name, i[0])

                if find_var is None:
                    raise ValueError(f"undefined variable {i[0]!r}")

                find_type = area_tree.find_type(find_var.type)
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
        elif rule in {"$FLOATBITS$", "$REAL_LITERAL$", "$UTF8_LITERAL$", "$BYTE_LITERAL$"}:
            code = "".join(codelist)
        elif rule == "$VAR$":
            if address := _computed_address(area_tree, oplist[0]):
                code = address + "LEA EAX EAX\n"
        elif rule in {"$ARRIDX$", "$RESULT_ACCESS$", "$TRY_RESULT$", "$COLLECTION_SLICE$", "$INTERPOLATED_TEXT$",
                      "$TEXT_INDEX$", "$TEXT_SECTION$"}:
            for i in codelist:
                code += i
        elif rule in {"($OP$)", "($VALUE$)", "($TEXT_LITERAL$)"}:
            for i in codelist:
                code += i
        elif rule == "$CALL$":
            for i in codelist:
                code += i
        elif rule == "$TERNARY$":
            for i in codelist:
                code += i
        pass

    elif name in {"TERNARY", "AGGREGATE_CONDITIONAL"}:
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
        reference = rule.startswith(REFERENCE_RULES)
        reference_alias = reference and "=" in rule
        reference_parameter = reference and not reference_alias
        slice_parameter = rule.endswith("$SLICE_NAME$")
        const_parameter = rule.startswith(("$CONST_SLICE_TYPE$", "$CONST_REF_TYPE$"))
        view = slice_parameter or (inferred is not None and inferred.is_slice)
        if slice_parameter and not in_parameters():
            raise ValueError("array slices must be declared as function parameters")
        if view and area_tree.is_structure:
            raise ValueError("class fields require owned array storage")
        var = (y_token.trans_token(oplist[1].removesuffix("[]")) if slice_parameter
               else y_token.trans_token(oplist[1]))
        if inferred is not None:
            type_name = inferred.storage_name
            dimensions = list(inferred.dimensions)
        else:
            type_name = oplist[0].split()[-1] if reference else oplist[0]
            dimensions = [int(i) for i in var[1:]]
        if reference_parameter and not in_parameters():
            raise ValueError("ref requires a function parameter")
        if any(dimension <= 0 for dimension in dimensions):
            raise ValueError(f"array {var[0]!r} requires positive dimensions")
        num = prod(dimensions)
        find_type = area_tree.find_type(type_name)
        if find_type is None:
            raise ValueError(f"undefined type {type_name!r}")
        parameter = (bool(dimensions) or slice_parameter) and (in_parameters() or reference_alias)
        object_parameter = in_parameters() and not parameter and type_name not in SCALAR_TYPES
        start_pos = area_tree.clac_current_pos()
        required = find_type.size * num
        if view:
            required = 2
        elif parameter or reference or object_parameter:
            required = 1
        elif rule == "$TYPE$$EMPTY$$TOKEN$=$STRING$" and type_name != "text":
            required = max(required, len(oplist[2]) + 1)
        if start_pos + required >= MEMORY_SIZE - 1:
            raise ValueError(f"declaration {var[0]!r} exceeds the VM frame capacity ({MEMORY_SIZE} cells)")

        field = area_tree.is_structure
        address = f"@0:{start_pos}" if field else f"${start_pos}"
        t = y_token()
        t.set_as_variable(var[0], required, type_name, start_pos, dimensions)
        t.managed_resource = managed_binding
        if inferred is not None:
            t.borrow_origins = inferred.borrow_origins
        if private_member:
            t.private_owner = area_tree.name
        t.is_param_array = parameter or view
        t.is_slice = view
        t.readonly = const_parameter or (view and inferred is not None and inferred.readonly)
        t.is_param_ref = (reference or object_parameter) and not dimensions
        t.is_fixed_array_parameter = reference and bool(dimensions)
        if inferred is None:
            area_tree.append_var(t, required, export_block_alias=not managed_binding)

        initializer = ""
        uninitialized = reference_parameter or slice_parameter or rule == "$TYPE$$EMPTY$$TOKEN$"
        if uninitialized:
            if not in_parameters() and not view:
                if type_name == "text":
                    initializer = f"MOV {address} 0\n" if num == 1 else f"CLEAR {address} {num}\n"
                else:
                    initializer = _initialize_fields(find_type, address, num)
        elif reference_alias:
            if codelist:
                initializer = codelist[-1] + f"MOV {address} EAX\n"
        elif view:
            length = slice_length(area_tree, inferred.slice_token)
            initializer = codelist[-1] + f"MOV {address} EAX\nMOV {_offset_cell(address, 1)} {length}\n"
        elif inferred is not None and inferred.elements is not None:
            initializer = _array_initializer(area_tree, address, inferred, codelist)
        elif rule in {"$TYPE$$EMPTY$$TOKEN$=$OPN$", "$TYPE$$EMPTY$$TOKEN$=$OP$", "$TYPE$$EMPTY$$TOKEN$=$VALUE$"}:
            expression = codelist[-1] if codelist else ""
            if inferred is not None and inferred.aggregate:
                initializer = _inferred_copy(expression, address, required)
            else:
                initializer = _value_initializer(area_tree, oplist[2:], expression, address)
        elif rule == "$TYPE$$EMPTY$$TOKEN$=$STRING$":
            if type_name == "text" and not dimensions:
                initializer = codelist[-1] + f"MOV {address} EAX\n"
            elif type_name in {"int", "double"}:
                initializer = _string_initializer(oplist[2], address)
            else:
                raise ValueError("a string initializer requires numeric storage")
        else:
            raise ValueError(f"unsupported declaration for {var[0]!r}")

        if inferred is not None:
            t.inferred_type = inferred.name
            t.function_target = inferred.function_target
            area_tree.append_var(t, required, export_block_alias=not managed_binding)
        flags = area_tree.default_argument_flags if in_parameters() else None
        if initializer and flags is not None:
            first, layout, scratch = flags
            word, bit = layout.presence_test(start_pos - first - layout.mask_words)
            skip = initializer.count("\n") + 1
            initializer = (f"MOV {scratch} ${first + word}\nAND {scratch} {bit}\nEQUAL {scratch} 0\n"
                           f"JPIF {skip}\n" + initializer)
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
        code = _comparison_value(codelist[0])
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
            elif "[" not in oplist[0] and _slice_symbol(area_tree, oplist[0]) is not None:
                code = f"MOV EAX {_addr(area_tree, oplist[0])}\n"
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

    elif name == "RESULT_ACCESS":
        aggregate, operations = oplist
        code = codelist[0]
        step_codes = iter(codelist[1:])
        for step in operations:
            if isinstance(step, int):
                if step:
                    code += f"ADD EAX {step}\n"
                continue
            if isinstance(step, ResultCall):
                arguments = next(step_codes)
                if step.target is not None:
                    implicit, _ = _call_arguments(step.destination, None)
                    code += _indirect_call_code(step.target, "EAX", implicit + arguments)
                else:
                    implicit, padding = _call_arguments(step.destination, step.defaults)
                    if step.named is None:
                        receiver = "PUSH EAX\n"
                    else:
                        saved_receiver = reserve_temporary(area_tree, 1)
                        captured, arguments = _named_call_arguments(area_tree, arguments, step.named)
                        code += f"MOV {saved_receiver} EAX\n" + captured
                        receiver = f"PUSH {saved_receiver}\n"
                    code += _call_code(step.label, receiver + implicit + arguments + padding)
                continue
            if step.save_bound:
                code += f"MOV {step.bound} EBX\n"
            operands = step.expression.oplist
            offset = _subscript_offset(
                area_tree, "return value", [(operands[0] if operands else "", next(step_codes))],
                (step.bound,), step.stride, False,
            )
            code += "PUSH EAX\n" + offset + "POP EBX\nADD EAX EBX\n"
        if not aggregate and not isinstance(operations[-1], ResultCall):
            code += "LEA EAX EAX\n"

    elif name == "INFERRED_ASSIGNMENT":
        destination, source = codelist
        count = area_tree.find_type(inferred.storage_name).size * prod(inferred.dimensions)
        code = source + "PUSH EAX\n" + destination + "POP EBX\n"
        code += _copy_cells("PUSH EAX\nPUSH EBX\n", count)

    elif name == "ARRAY_TEMPORARY":
        array = oplist[0]
        count = area_tree.find_type(array.storage_name).size * prod(array.dimensions)
        scratch = reserve_temporary(area_tree, count)
        code = _array_initializer(area_tree, scratch, array, codelist) + f"ADDR EAX {scratch}\n"

    elif name == "ARRAY_LITERAL_ASSIGNMENT":
        destination, *elements = codelist
        count = area_tree.find_type(inferred.storage_name).size * prod(inferred.dimensions)
        start = area_tree.clac_current_pos()
        if start + count >= MEMORY_SIZE - 1:
            raise ValueError("array assignment exceeds the VM frame capacity")
        area_tree.find_top_father().add_current_pos(count)
        scratch = f"${start}"
        code = f"ALLOC {start + count}\n" + _array_initializer(area_tree, scratch, inferred, elements)
        code += _copy_cells(f"{destination}PUSH EAX\nADDR EAX {scratch}\nPUSH EAX\n", count)

    elif name == "EQUAL":
        rhs_code = codelist[-1] if codelist else ""
        rhs_has_code = rhs_code.strip() not in ("", "NOP")
        lhs, _, _ = rule.partition("=")
        operation = _COMPOUND_OPERATIONS.get(lhs[-1:])
        target = lhs[:-1] if operation else lhs
        if real_storage and operation:
            if operation == "MOD":
                raise ValueError("remainder assignment requires integer operands")
            operation = "F" + operation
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
        amount = 1
        if real_storage:
            operation = "F" + operation
            amount = 4607182418800017408
        if "$ARRIDX$" in rule:
            code = _index_address(codelist[0])
        else:
            code = _computed_address(area_tree, oplist[0]) or ""
        if code:
            code += f"MOV EBX EAX\nLEA EAX EAX\n{operation} EAX {amount}\nSEA EBX EAX\n"
        else:
            address = _addr(area_tree, oplist[0])
            code = f"MOV EAX {address}\n{operation} EAX {amount}\nMOV {address} EAX\n"

    elif name == "BREAK":
        code = "JMP BREAK_PLACEHOLDER\n"

    elif name == "CONTINUE":
        code = "JMP CONTINUE_PLACEHOLDER\n"

    elif name == "SENTENCE":
        for i in codelist:
            code += i
    elif name == "INFERRED_ADDRESS":
        _, code = _object_access(area_tree, oplist[0], zip(oplist[1:], codelist), partial=True)
    elif name == "COLLECTION_LENGTH":
        owner, receiver = _method_receiver(area_tree, oplist[0])
        code = _call_code(f"{owner}.size", receiver)

    elif name == "ARRAY_LENGTH":
        code = "".join(codelist) + f"MOV EAX {oplist[0]}\n"
    elif name == "TEXT_LENGTH":
        opcode, *expression = oplist
        code = value_into_eax(area_tree, expression, codelist[0]) + f"{opcode} EAX\n"
    elif name == "RANGE_LENGTH":
        code = codelist[0] + "RLEN EAX\n"
    elif name == "BYTE_SPAN_LENGTH":
        # Length is the third cell in the packed span descriptor.
        code = codelist[0] + "ADD EAX 2\nLEA EAX EAX\n"
    elif name == "SLICE_VIEW":
        length, width, start_operands, count_operands, range_syntax = oplist
        base = reserve_temporary(area_tree, 3)
        total = _offset_cell(base, 1)
        start = _offset_cell(base, 2)
        source, start_code, count_code = codelist
        code = source + f"MOV {base} EAX\nMOV {total} {length}\n"
        clip = _clip_slice_bound(total) if range_syntax else ""
        code += value_into_eax(area_tree, start_operands, start_code) + clip + f"MOV {start} EAX\n"
        code += value_into_eax(area_tree, count_operands, count_code)
        if range_syntax:
            code += clip + f"SUB EAX {start}\nLESS EAX 0\nJPIF 2\nMOV EAX 0\n"
        code += f"SLICE {base} {total} {start} EAX {width}\n"
    elif name == "REAL_CAST":
        operation, *operands = oplist
        code = value_into_eax(area_tree, operands, codelist[0])
        if operation:
            code += f"{operation} EAX EAX\n"
    elif name == "ARRIDX":
        array = oplist[0]
        index_code = codelist[0]
        if "]." in array or _slice_symbol(area_tree, array) is not None:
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
        area_tree.readonly_receiver = parent.is_structure and not structure_name and const_method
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
        code = _function_code(label, allocate_frame_temporaries("".join(codelist), area_tree))
        area_tree = area_tree.father
        # 解析形参
        t = y_token()
        par = []
        for i in codelist[0].split("\n"):
            if i != "" and len(i.split("//")) == 2:
                par.append(i.split("//")[1])
        t.set_as_function(oplist[0], oplist[1], par)
        if inferred is not None:
            t.inferred_type = inferred.name
        area_tree.append_var(t)
        pass

    elif name == "CALL":
        if named_call is not None:
            evaluated, ordered = _named_call_arguments(area_tree, "".join(codelist), named_call)
        else:
            evaluated, ordered = "", None
        if constructor is not None:
            structure, init = constructor
            address = aggregate_result
            initialize = f"CLEAR {address} {structure.size}\n" if structure.size else ""
            initialize += _initialize_fields(structure, address, 1)
            if init is None:
                code = initialize
            else:
                count, padding = _call_arguments(None, default_arguments)
                arguments = _push_address(address) + count + ("".join(codelist) if ordered is None else ordered) + padding
                code = _call_code(init, arguments + initialize)
            code += f"ADDR EAX {address}\n"
        elif rule == "$TOKEN$.$CALL$":
            result_argument, padding = _call_arguments(aggregate_result, default_arguments)
            code = "".join(codelist)
            receiver = _method_receiver(area_tree, oplist[0])
            if receiver is not None:
                owner, push = receiver
                method = oplist[1]
                label = method_label or f"{owner}.{method}"
                if ordered is not None:
                    code = _call_code(label, push + result_argument + ordered + padding)
                else:
                    prefix, marker, arguments = code.partition("FRAME\n")
                    plain_jump = f"CALL @{method}\n"
                    if marker and arguments.endswith(plain_jump):
                        code = (prefix + marker + push + result_argument + arguments[:-len(plain_jump)]
                                + padding + f"CALL @{label}\n")
        else:
            result_argument, padding = _call_arguments(aggregate_result, default_arguments)
            arguments = ("".join(item for item in codelist if item.strip() not in {"", "NOP"})
                         if ordered is None else ordered)
            if indirect_call:
                target_slot = reserve_temporary(area_tree, 1)
                target = _addr(area_tree, oplist[0])
                code = _indirect_call_code(target_slot, target, result_argument + arguments)
            else:
                code = _call_code(oplist[0], result_argument + arguments + padding)
        code = evaluated + code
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
                if line.strip() and not line.startswith("ALLOC")
            )
            if filtered.strip():
                code += filtered + "\n"
        code += "NOP\n"
        area_tree.current_pos = max(area_tree.current_pos, area_tree.temporary_end)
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
        if rule in ("$VALUE$", "$VALUE$,$tARG$", "$STRING$", "$STRING$,$tARG$",
                    "$ARRAY_LITERAL$", "$ARRAY_LITERAL$,$tARG$",
                    "$OP$", "$OPN$", "$OP$,$tARG$", "$OPN$,$tARG$"):
            expression = codelist[0] if codelist else ""
            if object_argument_width is not None:
                # Each argument gets its own snapshot before evaluating the next argument.
                destination = reserve_temporary(area_tree, object_argument_width)
                code = _inferred_copy(expression, destination, object_argument_width) + _push_address(destination)
            elif expression.strip() not in ("", "NOP"):
                code = expression + "PUSH EAX\n"
            else:
                code = _push_argument(area_tree, oplist[0])
            if array_argument is not None:
                length, terminated = array_argument
                if terminated:
                    _state().text_length = True
                    code += _call_code(_TEXT_LENGTH, f"PUSH EAX\nPUSH {length}\n") + "PUSH EAX\n"
                else:
                    code += f"PUSH {length}\n"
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

    elif name == "AGGREGATE_RETURN":
        slot, count = oplist
        code = _copy_cells(f"PUSH ${slot}\n{codelist[0]}PUSH EAX\n", count)
        code += f"MOV EAX ${slot}\nJMP END\n"

    elif name == "RETURN":
        if "$VALUE$" in rule or "$OP$" in rule or "$STRING$" in rule:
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

        t = prepare_structure(area_tree)
        t.functions = [item for item in area_tree.vars if item.kind == token_type.function]
        if t.field_initializer is not None:
            code += _function_code(t.field_initializer, "".join(area_tree.field_initializers))
        area_tree = area_tree.father
        if area_tree.find_type(t.name) is not None:
            raise ValueError(f"type {t.name!r} is already defined")
        area_tree.append_var(t)

    elif name == "ASM":
        code += oplist[0].replace("\\n", "\n")
        pass

    return code, area_tree
