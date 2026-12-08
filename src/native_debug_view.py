"""Read Y source and frame metadata while a native program is paused."""

from collections import defaultdict
from os.path import normcase, realpath
from pathlib import Path

from .frontend.modules import display_module_names
from .ir import (DYNAMIC_TEXT_OPERATIONS, MEMORY_SIZE, REGISTERS, DebugArray, DebugObject, DebugReference, parse_ir, read_debug_blocks,
                 read_debug_locations, read_debug_symbols, read_debug_variables)
from .vm import debug_expression
from .vm.debug_view import DebugView, debug_variant_kind


class NativeDebugView(DebugView):
    def __init__(self, metadata):
        text = Path(metadata).read_text(encoding="utf-8")
        self._debug_ir = parse_ir(text)
        count = len(self._debug_ir)
        symbols = read_debug_symbols(text, count)
        locations = read_debug_locations(text, count)
        self.set_debug_information(symbols=symbols, locations=locations,
                                   variables=read_debug_variables(text, symbols), blocks=read_debug_blocks(text, count))
        self._worker_frame = None
        self.max_memory = MEMORY_SIZE
        self.memory = None
        self.source_instructions = defaultdict(list)
        for instruction, (source, line) in locations.items():
            self.source_instructions[normcase(realpath(source)), line].append(instruction)

    def select_frame(self, memory, current, source, line):
        self.memory = memory
        if source:
            path = normcase(realpath(source))
            candidates = self.source_instructions.get((path, line))
            anchor = self.debug_source(current)
            if candidates and (anchor is None or (normcase(realpath(anchor[0])), anchor[1]) != (path, line)):
                return min(candidates, key=lambda instruction: abs(instruction - current))
        return current

    def matches(self, instruction, condition):
        return bool(debug_expression.evaluate(condition, lambda name: self.scalar_debug_value(instruction, name)))


def _editor_variable(variable, type_names, byte_types):
    if isinstance(variable, int):
        return {"slot": variable, "kind": "int"}
    value = {"slot": variable.slot, "kind": display_module_names(variable.kind, type_names)}
    if variable.readonly:
        value["readonly"] = True
    if isinstance(variable, DebugReference):
        value["indirect"] = True
    if isinstance(variable, (DebugArray, DebugObject)):
        value.update(shape=variable.shape, indirect=variable.indirect, lengthSlot=variable.length_slot)
    if isinstance(variable, DebugObject):
        value.update(width=variable.width,
                     fields=[[name, _editor_variable(member, type_names, byte_types)]
                             for name, member in variable.fields.items()])
        if presentation := byte_types.get(variable.kind):
            value["bytes"] = presentation
        if variant := debug_variant_kind(variable):
            value["variant"] = variant
    return value


def editor_metadata(symbols, variables, locations, blocks, instructions=(), *, type_names=None, byte_types=None):
    type_names = type_names or {}
    byte_types = byte_types or {}

    def editor_variables(variables):
        return [[name, _editor_variable(variable, type_names, byte_types)] for name, variable in variables.items()]

    return {
        "frameRegister": REGISTERS["EBP"], "stackRegister": REGISTERS["ESP"], "memorySize": MEMORY_SIZE,
        "directScalarWrites": True,
        "locations": [[pc, *location] for pc, location in sorted(locations.items())],
        "functions": [{"start": bounds[0], "end": bounds[1],
                       "variables": editor_variables(variables.get(name, {}))}
                      for name, bounds in sorted(symbols.items(), key=lambda item: item[1][0], reverse=True)],
        "globals": editor_variables(variables.get("", {})),
        "blocks": [{"start": block.start, "end": block.end,
                    "variables": editor_variables(block.variables)}
                   for block in sorted(blocks, key=lambda block: block.depth)],
        "textLiterals": {str(pc + 1): args[0].value[:257] for pc, (name, args) in enumerate(instructions) if name == "TEXT"},
        "ownedText": any(name in DYNAMIC_TEXT_OPERATIONS for name, _ in instructions),
    }
