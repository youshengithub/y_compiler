"""Tk implementation shared by GUI calls in the reference VM."""

from pathlib import Path

from ..ir import MEMORY_SIZE


GUI_SCRIPT = Path(__file__).resolve().parents[1] / "runtime" / "gui_commands.tcl"


class GuiServices:
    def __init__(self):
        self.root = None
        self.attempted = False

    @staticmethod
    def _text(memory, start, length):
        if not 0 <= length <= 1024 or not 0 <= start <= MEMORY_SIZE - length:
            raise ValueError("invalid GUI text span")
        points = memory[start:start + length]
        if any(not 1 <= point <= 0x10FFFF or 0xD800 <= point <= 0xDFFF for point in points):
            raise ValueError("invalid GUI character")
        return "".join(map(chr, points))

    def _open(self):
        if self.attempted:
            return self.root
        self.attempted = True
        try:
            import tkinter
        except ImportError:
            return None
        try:
            root = tkinter.Tk()
        except tkinter.TclError:
            return None
        try:
            root.tk.eval(GUI_SCRIPT.read_text(encoding="utf-8"))
        except (OSError, tkinter.TclError):
            root.destroy()
            return None
        self.root = root
        return root

    def invoke(self, service, memory, args):
        a, b, c, text = args[0], 0, 0, ""
        if service == 48:
            start, length, a, b = args
            if not 1 <= a <= 4096 or not 1 <= b <= 4096:
                return -1
            text = self._text(memory, start, length)
        elif a <= 0:
            return -1
        elif service == 49:
            a, b, c, start, length = args
            if (not 1 <= b <= 8 or (b == 2 and c <= 0) or (3 <= b <= 5 and c < 0)
                    or (b in (6, 8) and c != 0) or (b == 7 and c not in (0, 1, 3))):
                return -1
            text = self._text(memory, start, length)
        elif service in (53, 59, 114):
            text = self._text(memory, *args[1:])
        elif service == 113:
            a, b, start, length, destination, c = args
            if b not in (0, 1):
                return -1
            if not 1 <= c <= MEMORY_SIZE or not 0 <= destination <= MEMORY_SIZE - c:
                return -2
            text = self._text(memory, start, length)
        elif service == 56:
            destination, b = args[1:]
            if not 1 <= b <= MEMORY_SIZE or not 0 <= destination <= MEMORY_SIZE - b:
                return -2
        elif service == 58:
            b = args[1]
            if b not in (0, 1):
                return -1
        elif service in (62, 63):
            b = args[1]
            if b < 0:
                return -1
            if service == 63:
                destination, c = args[2:]
                if not 1 <= c <= MEMORY_SIZE or not 0 <= destination <= MEMORY_SIZE - c:
                    return -2
        elif service == 101:
            b, c = args[1:]
            if not 0 <= b <= c or not 1 <= c <= 2_147_483_647:
                return -1
        elif service == 108:
            b = args[1]
            if b not in (0, 1):
                return -1
        elif service == 123:
            b = args[1]
            if b < 0:
                return -1
        elif service == 106:
            b = args[1]
            if not 0 <= b <= 2_147_483_647:
                return -1
        if (root := self._open()) is None:
            return -1
        from tkinter import TclError

        try:
            result = root.tk.call("yc::call", service, a, b, c, text)
            if service == 113 and result in (-3, "-3"):
                return 0
            if service not in (56, 63, 113) or result in (-1, -2, "-1", "-2"):
                return int(result)
            points = [int(point) for point in root.tk.splitlist(result)]
            if any(not 1 <= point <= 0x10FFFF or 0xD800 <= point <= 0xDFFF for point in points):
                return -1
            memory[destination:destination + len(points) + 1] = [*points, 0]
            return len(points)
        except TclError:
            return -1

    def close(self):
        if self.root is not None:
            self.root.destroy()
            self.root = None
