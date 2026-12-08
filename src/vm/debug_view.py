"""Inspect Y frames and variables using VM or native process memory."""

from bisect import bisect_right
from dataclasses import dataclass
import json
import re

from ..ir import DebugArray, DebugObject, DebugReference, DebugScalar, REGISTERS, debug_variable_is_real
from . import float64


EBP = REGISTERS["EBP"]
_DEBUG_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_DEBUG_COMPONENT = rf"{_DEBUG_IDENTIFIER}(?:\[[+-]?[0-9]{{1,19}}\])*"
_DEBUG_VARIABLE = rf"(?:{_DEBUG_IDENTIFIER}::)*{_DEBUG_COMPONENT}(?:\.{_DEBUG_COMPONENT})*"
_DEBUG_INDEX = re.compile(r"\[([+-]?[0-9]+)\]")


@dataclass(frozen=True, slots=True)
class DebugSelection:
    variable: int | DebugArray | DebugObject | DebugReference | DebugScalar
    base: int
    coordinates: tuple[int, ...]
    name: str
    frame: int | None
    readonly: bool = False


def _debug_text(value, real):
    return repr(float64.value(value)) if real else str(value)


def debug_scalar_text(kind, bits):
    if kind == "bool":
        return "true" if bits else "false"
    return _debug_text(bits, kind == "real")


def _is_debug_error(variable):
    return (isinstance(variable, DebugObject) and not variable.shape and variable.length_slot is None
            and isinstance(variable.fields.get("code"), int)
            and isinstance(message := variable.fields.get("message"), DebugScalar) and message.kind == "text")


def debug_variant_kind(variable):
    base, generic, _ = variable.kind.partition("<")
    name = base.rsplit("::", 1)[-1]
    fields = variable.fields

    def scalar(field, kind):
        value = fields.get(field)
        return isinstance(value, int) if kind == "int" else isinstance(value, DebugScalar) and value.kind == kind

    if name == "OptionalText" and scalar("owner", "int"):
        return "optional-text"
    if not generic and name == "Error" and _is_debug_error(variable):
        return "error"
    if generic and "payload" in fields:
        if name == "Option" and scalar("present", "bool"):
            return "option"
        if name == "Result" and scalar("succeeded", "bool") and _is_debug_error(fields.get("failure")):
            return "result"
    return None


class DebugView:
    def debug_object_text(self, variable, address):
        try:
            return self._debug_variant_text(variable, address, 0)
        except ValueError:
            return variable.kind

    def _debug_error_text(self, fields, address, label):
        code = self.memory[self._debug_element(fields["code"], address, (), "code")]
        message = self.memory[self._debug_element(fields["message"], address, (), "message")]
        return f'{label}({code}, {self.debug_value_text("text", message)})'

    def _debug_variant_text(self, variable, address, depth):
        variant = debug_variant_kind(variable) if depth < 3 else None
        fields = variable.fields

        def member(field, base=address):
            return self._debug_element(fields[field], base, (), field)

        if variant == "optional-text":
            owner = self.memory[member("owner")]
            return f'Some({self.debug_value_text("text", -owner)})' if owner > 0 else "None"
        if variant == "error":
            return self._debug_error_text(fields, address, "Error")
        if variant == "option":
            if not self.memory[member("present")]:
                return "None"
            return f'Some({self._debug_payload_text(fields["payload"], address, depth + 1)})'
        if variant == "result":
            if self.memory[member("succeeded")]:
                return f'Ok({self._debug_payload_text(fields["payload"], address, depth + 1)})'
            return self._debug_error_text(fields["failure"].fields, member("failure"), "Err")
        return variable.kind

    def _debug_payload_text(self, payload, base, depth):
        kind = getattr(payload, "kind", "int")
        if isinstance(payload, (DebugArray, DebugObject)):
            shape = self._debug_shape(payload, base, "payload")
            if shape:
                return kind + "".join(f"[{size}]" for size in shape)
        address = self._debug_element(payload, base, (), "payload")
        if isinstance(payload, DebugObject):
            if not payload.fields and kind.rsplit("::", 1)[-1] == "Unit":
                return ""
            return self._debug_variant_text(payload, address, depth)
        return self.debug_value_text(kind, self.memory[address])

    def debug_value_text(self, kind, value):
        if kind != "text":
            return debug_scalar_text(kind, value)
        text = self.debug_text_value(value)
        if text is None:
            return self.unavailable_debug_text(value)
        preview = json.dumps(text[:256], ensure_ascii=False)
        return preview + "…" if len(text) > 256 else preview

    def debug_text_value(self, value):
        if value == 0:
            return ""
        if 1 <= value <= len(self._debug_ir):
            instruction = self._debug_ir[value - 1]
            if isinstance(instruction, tuple) and instruction[0] == "TEXT":
                return instruction[1][0].value
        return None

    @staticmethod
    def unavailable_debug_text(value):
        return "<text view>" if value < 0 else "<invalid text>"

    def set_debug_information(self, *, symbols=None, variables=None, locations=None, blocks=None):
        self.debug_symbols = symbols if symbols is not None else {}
        self.debug_variables = variables if variables is not None else {}
        self.debug_blocks = sorted(blocks or (), key=lambda block: block.depth, reverse=True)
        self.debug_locations = locations if locations is not None else {}
        self._source_anchors = sorted(self.debug_locations)

    def _backtrace(self, pc, stream):
        print(f"  #0 IR instruction {pc}{self._function_at(pc)}{self._source_context(pc)}", file=stream)
        frame = self.memory[EBP]
        depth = 1
        while frame != self._worker_frame and (caller := self._caller(frame)):
            destination, parent = caller
            caller_location = self._source_context(destination - 1)
            print(f"  #{depth} return to IR instruction {destination}{self._function_at(destination)}"
                  f"{caller_location}", file=stream)
            frame = parent
            depth += 1

    @staticmethod
    def _source_label(location):
        if location is None:
            return ""
        path, line = location
        display = path if path.isprintable() else repr(path)
        return f" ({display}:{line})"

    def _source_context(self, pc):
        return self._source_label(self.debug_source(pc))

    def debug_source(self, pc):
        # The current source statement starts at the preceding anchor in this function.
        previous = bisect_right(self._source_anchors, pc)
        if previous:
            anchor = self._source_anchors[previous - 1]
            if self._function_name_at(anchor) == self._function_name_at(pc):
                return self.debug_locations[anchor]
        return None

    def _caller(self, frame):
        if 7 <= frame < self.max_memory:
            parent, destination = self.memory[frame - 6], self.memory[frame - 1]
            if 0 <= parent < frame and 0 < destination <= len(self._debug_ir):
                return destination, parent
        return None

    def _function_name_at(self, pc):
        function = max(((entry, name) for name, (entry, end) in self.debug_symbols.items()
                        if entry <= pc < end), default=None)
        return "" if function is None else function[1]

    def _function_at(self, pc):
        name = self._function_name_at(pc)
        return f" [{name}]" if name else ""

    def debug_selection(self, pc, name, *, frame_base=None):
        if re.fullmatch(_DEBUG_VARIABLE, name) is None:
            return None
        parts = name.split(".")
        symbol = parts[0].partition("[")[0]
        scope = self._function_name_at(pc)
        local = next((block.variables[symbol] for block in self.debug_blocks
                      if block.start <= pc < block.end and symbol in block.variables), None)
        if local is None and scope:
            local = self.debug_variables.get(scope, {}).get(symbol)
        frame = (self.memory[EBP] if frame_base is None else frame_base) if local is not None else None
        variable = local
        if variable is None:
            globals_ = self.debug_variables.get("", {})
            namespace = scope.partition("<")[0].rpartition("::")[0] if "::" not in symbol else ""
            while namespace:
                variable = globals_.get(f"{namespace}::{symbol}")
                if variable is not None:
                    break
                namespace = namespace.rpartition("::")[0]
            if variable is None:
                variable = globals_.get(symbol)
        if variable is None:
            return None
        base = frame if frame is not None else 0
        readonly = False
        for position, part in enumerate(parts):
            coordinates = tuple(map(int, _DEBUG_INDEX.findall(part)))
            label = part.partition("[")[0]
            readonly = readonly or getattr(variable, "readonly", False)
            if position == len(parts) - 1:
                return DebugSelection(variable, base, coordinates, label, frame, readonly)
            base = self._debug_element(variable, base, coordinates, label)
            if not isinstance(variable, DebugObject):
                raise ValueError(f"Debug variable {part!r} has no object fields.")
            field = parts[position + 1].partition("[")[0]
            if field not in variable.fields:
                raise ValueError(f"{variable.kind!r} has no debug field {field!r}.")
            variable = variable.fields[field]

    def _variable_location(self, pc, name, *, frame_base=None):
        selection = self.debug_selection(pc, name, frame_base=frame_base)
        if selection is None:
            return None, None, None
        address = self._debug_element(selection.variable, selection.base, selection.coordinates, selection.name)
        return address, selection.frame, selection.variable

    def scalar_debug_value(self, pc, operand, *, frame_base=None):
        if (register := REGISTERS.get(operand.upper())) is not None:
            return self.memory[register]
        address, _, variable = self._variable_location(pc, operand, frame_base=frame_base)
        if address is None:
            raise ValueError(f"Unknown debug variable {operand!r}.")
        if not 0 <= address < self.max_memory:
            raise ValueError(f"Debug variable {operand!r} has an invalid address.")
        if isinstance(variable, DebugObject):
            raise ValueError(f"Choose a field of {operand!r} for the comparison.")
        if getattr(variable, "kind", None) == "text":
            raise ValueError("Text values are available in the variable view.")
        bits = self.memory[address]
        return float64.value(bits) if debug_variable_is_real(variable) else bits

    @staticmethod
    def _debug_index(shape, coordinates, name):
        index = 0
        for coordinate, dimension in zip(coordinates, shape):
            if dimension == 0:
                raise ValueError(f"Array {name!r} is empty.")
            if not 0 <= coordinate < dimension:
                raise ValueError(f"Array index {coordinate} is outside 0..{dimension - 1} for {name!r}.")
            index = index * dimension + coordinate
        return index

    def _debug_element(self, variable, base, coordinates, name):
        address = base + (variable if isinstance(variable, int) else variable.slot)
        if not 0 <= address < self.max_memory:
            raise ValueError(f"Debug variable {name!r} has an invalid address.")
        indexed = isinstance(variable, (DebugArray, DebugObject))
        shape = self._debug_shape(variable, base, name) if indexed else ()
        if isinstance(variable, DebugReference) or (indexed and variable.indirect):
            address = self.memory[address]
        width = variable.width if isinstance(variable, DebugObject) else 1
        if shape:
            if len(coordinates) != len(shape):
                raise ValueError(f"Array {name!r} requires {len(shape)} index(es).")
            address += self._debug_index(shape, coordinates, name) * width
        elif coordinates:
            kind = "single object" if isinstance(variable, DebugObject) else "scalar"
            raise ValueError(f"Debug variable {name!r} is a {kind}.")
        if not 0 <= address < self.max_memory or address + width > self.max_memory:
            raise ValueError(f"Debug variable {name!r} has an invalid address.")
        return address

    def _debug_shape(self, variable, base, name):
        if variable.length_slot is None:
            return variable.shape
        slot = base + variable.length_slot
        if not 0 <= slot < self.max_memory or not 0 <= self.memory[slot] <= self.max_memory:
            raise ValueError(f"Slice {name!r} has an invalid length.")
        return (self.memory[slot], *variable.shape)

    def debug_scope_variables(self, pc):
        scope = self._function_name_at(pc)
        visible = self.debug_variables.get(scope, {}).copy()
        for block in reversed(self.debug_blocks):
            if block.start <= pc < block.end:
                visible.update(block.variables)
        return visible

    def _print_locals(self, pc, stream):
        visible = self.debug_scope_variables(pc)
        if not visible:
            print("No variables are available in this scope.", file=stream)
            return
        for name, variable in sorted(visible.items()):
            if isinstance(variable, (DebugArray, DebugObject)):
                try:
                    shape = "".join(f"[{size}]" for size in self._debug_shape(variable, self.memory[EBP], name))
                except ValueError as error:
                    print(error, file=stream)
                    continue
                if not shape and isinstance(variable, DebugObject) and debug_variant_kind(variable):
                    self._print_variable(pc, name, stream)
                    continue
                detail = f" ({variable.kind})" if isinstance(variable, DebugObject) else ""
                print(f"  {name}{shape}{detail}", file=stream)
            else:
                self._print_variable(pc, name, stream)

    def _print_variable(self, pc, name, stream):
        try:
            address, _, variable = self._variable_location(pc, name)
        except ValueError as error:
            print(error, file=stream)
            return
        if address is None:
            print(f"Unknown debug variable {name!r}.", file=stream)
        elif not 0 <= address < self.max_memory:
            print(f"Debug variable {name!r} has an invalid address.", file=stream)
        elif isinstance(variable, DebugObject):
            fields = ", ".join(sorted(variable.fields))
            value = self.debug_object_text(variable, address)
            print(f"  {name} [{address}] = {value} {{{fields}}}", file=stream)
        else:
            value = self.memory[address]
            kind = getattr(variable, "kind", "int")
            text = (self.debug_value_text(kind, value) if kind == "text"
                    else _debug_text(value, debug_variable_is_real(variable)))
            print(f"  {name} [{address}] = {text}", file=stream)
