"""LLDB commands for inspecting Y frames in a native executable."""

from io import StringIO
import sys

import lldb

from .native_debug_view import NativeDebugView
from .vm import debug_expression


_conditions = {}


class _NativeMemory:
    def __init__(self, process, address):
        self.process = process
        self.address = address
        self.byte_order = "big" if process.GetTarget().GetByteOrder() == lldb.eByteOrderBig else "little"

    def __getitem__(self, index):
        error = lldb.SBError()
        value = self.process.ReadMemory(self.address + index * 8, 8, error)
        if error.Fail() or len(value) != 8:
            raise OSError(f"Could not read Y memory at cell {index}")
        return int.from_bytes(value, self.byte_order, signed=True)


def _frame_data(frame):
    cells = frame.FindVariable("y_mem")
    counter = frame.FindVariable("y_pc")
    address, current = cells.GetValueAsUnsigned(), counter.GetValueAsSigned(-1)
    if not address or current < 0:
        raise ValueError("Select a native Y execution frame before using this command.")
    entry = frame.GetLineEntry()
    memory = _NativeMemory(frame.GetThread().GetProcess(), address)
    return _view.select_frame(memory, current, entry.GetFileSpec().fullpath, entry.GetLine())


def _render(operation, arguments, context, result):
    with StringIO() as output:
        try:
            instruction = _frame_data(context.GetFrame())
            if operation == "print":
                if not arguments.strip():
                    result.SetError("Usage: y-print VARIABLE")
                    return
                _view._print_variable(instruction, arguments.strip(), output)
            elif operation == "locals":
                _view._print_locals(instruction, output)
            else:
                _view._backtrace(instruction, output)
        except (OSError, ValueError) as error:
            result.SetError(str(error))
            return
        result.PutCString(output.getvalue())


def y_backtrace(_debugger, arguments, context, result, _internal):
    _render("backtrace", arguments, context, result)


def y_locals(_debugger, arguments, context, result, _internal):
    _render("locals", arguments, context, result)


def y_print(_debugger, arguments, context, result, _internal):
    _render("print", arguments, context, result)


def stop_for_y_condition(frame, location, _internal):
    try:
        return _view.matches(_frame_data(frame), _conditions[location.GetBreakpoint().GetID()])
    except (OSError, ValueError) as error:
        print(f"Y breakpoint condition could not be evaluated: {error}", file=sys.stderr)
        return True


def install(debugger, metadata, breakpoints=()):
    global _view
    _view = NativeDebugView(metadata)
    for name in ("y_backtrace", "y_locals", "y_print"):
        debugger.HandleCommand(f"command script add -f {__name__}.{name} {name.replace('_', '-')}")
    target = debugger.GetSelectedTarget()
    for source, line, condition in breakpoints:
        breakpoint = target.BreakpointCreateByLocation(lldb.SBFileSpec(source), line, 0, 0, lldb.SBFileSpecList(), False)
        if not breakpoint.GetNumLocations():
            raise ValueError(f"no instruction for {source}:{line}")
        _conditions[breakpoint.GetID()] = debug_expression.parse(condition)
        breakpoint.SetScriptCallbackFunction(f"{__name__}.stop_for_y_condition")
