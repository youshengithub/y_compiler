"""GDB commands for inspecting Y frames in a native executable."""

import sys

import gdb

from .native_debug_view import NativeDebugView
from .vm import debug_expression


class _NativeMemory:
    def __init__(self, cells):
        self.cells = cells

    def __getitem__(self, index):
        return int(self.cells[index])


class _NativeView(NativeDebugView):
    def select_frame(self, frame=None):
        if frame is None:
            frame = gdb.selected_frame()
        try:
            memory = _NativeMemory(frame.read_var("y_mem"))
            current = int(frame.read_var("y_pc"))
        except (ValueError, gdb.error) as error:
            raise gdb.GdbError("Select a native Y execution frame before using this command.") from error
        location = frame.find_sal()
        source = location.symtab.fullname() if location.symtab is not None else None
        return super().select_frame(memory, current, source, location.line)


class _YCommand(gdb.Command):
    def __init__(self, name, kind, view, operation):
        super().__init__(name, kind)
        self.view = view
        self.operation = operation

    def invoke(self, arguments, from_tty):
        arguments = arguments.strip()
        if self.operation == "print" and not arguments:
            raise gdb.GdbError("Usage: y-print VARIABLE")
        current = self.view.select_frame()
        if self.operation == "print":
            self.view._print_variable(current, arguments, sys.stdout)
        elif self.operation == "locals":
            self.view._print_locals(current, sys.stdout)
        else:
            self.view._backtrace(current, sys.stdout)


class _YBreakpoint(gdb.Breakpoint):
    def __init__(self, source, line, condition, view):
        super().__init__(source=source, line=line)
        self.condition_tree = debug_expression.parse(condition)
        self.view = view

    def stop(self):
        try:
            instruction = self.view.select_frame(gdb.newest_frame())
            return self.view.matches(instruction, self.condition_tree)
        except (OSError, ValueError, gdb.error) as error:
            gdb.write(f"Y breakpoint condition could not be evaluated: {error}\n", gdb.STDERR)
            return True


def install(metadata, breakpoints=()):
    view = _NativeView(metadata)
    _YCommand("y-backtrace", gdb.COMMAND_STACK, view, "backtrace")
    _YCommand("y-locals", gdb.COMMAND_DATA, view, "locals")
    _YCommand("y-print", gdb.COMMAND_DATA, view, "print")
    for source, line, condition in breakpoints:
        _YBreakpoint(source, line, condition, view)
