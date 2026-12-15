"""Y compiler and resumable VM running in a browser worker's private file system."""

from contextlib import ExitStack
import json
from pathlib import Path

from src.ir import HOST_PARSE_REAL_TEXT, HOST_STDIN_READ_LINE_TEXT
from src.learn import _Recorder, build_lesson
from src.vm.runner import ExecutionError


# Only VM operations backed by the in-memory console and pure value operations.
_LOCAL = frozenset({26, 27, 28, 112, 115, 116, 124, 125, 126, HOST_PARSE_REAL_TEXT, HOST_STDIN_READ_LINE_TEXT})
_ENTRY = Path("main.y").resolve()


class BrowserVM(_Recorder):
    def __init__(self, limit, stdin, breaks, action):
        super().__init__(limit, stdin=stdin)
        self.resources = ExitStack()
        self.machine = None
        self.lines = breaks
        self.action = action
        self.targets = set()
        self._sent_frames = 0

    def _blocked(self, name, args):
        return name in {"NCALL", "FCALL"} or (name == "HOST" and args[0] not in _LOCAL)

    def _debug(self, pc, name, args):
        if not super()._debug(pc, name, args):
            if self._blocked(name, args):
                self.reason = f"在 PC {pc} 停止。网页版不执行外部函数或系统调用（{name} {args[0]}）。"
            return False
        if pc in self.targets or self.action == "step" or (
                self.action in {"debug", "line"} and pc in self.source_targets):
            return self.PAUSE
        return True

    def replay(self, ir, instructions, symbols, variables, locations, blocks):
        self.set_debug(symbols=symbols, variables=variables, locations=locations, blocks=blocks)
        self.source_targets = {pc for pc in self._source_anchors if Path(locations[pc][0]) == _ENTRY}
        self.machine = self._execute(ir, instructions, self.resources, None)
        return self.advance(self.action, self.lines)

    def advance(self, action, lines):
        if self.machine is None:
            raise ValueError("程序已结束，请重新运行。")
        self.action = action
        self.targets.clear()
        missing = []
        for number in lines:
            try:
                self.targets.update(self.breakpoint_indices(f"{_ENTRY}:{number}"))
            except ValueError:
                missing.append(number)
        start = len(self.events)
        result = {"start": start, "missing": missing}
        try:
            pc = next(self.machine)
            result.update(paused=pc, reason="breakpoint" if pc in self.targets else action)
        except StopIteration as done:
            if self.previous_pc is not None:
                self._record(None)
            result.update(stopped=self.reason, exit=None if self.reason else done.value or 0)
        except ExecutionError as error:
            result.update(error=str(error), pc=self._pc)
        finally:
            if "paused" not in result:
                self.close()
        result.update(steps=self.events[start:], output=self.output.getvalue()[:8192])
        result.update(frameStart=self._sent_frames, frameStates=self.frame_states[self._sent_frames:])
        self._sent_frames = len(self.frame_states)
        return result

    def close(self):
        if self.machine is not None:
            self.machine.close()
            self.machine = None
        self.resources.close()


class Lab:
    def __init__(self):
        self.vm = None

    def request(self, message):
        action = message["action"]
        lines = message.get("breaks", [])
        if action in {"continue", "step", "line"}:
            if self.vm is None:
                raise ValueError("没有暂停的程序。")
            return {"update": self.vm.advance(action, lines)}
        if action not in {"compile", "run", "debug"}:
            raise ValueError("未知的实验室操作。")
        if self.vm is not None:
            self.vm.close()
            self.vm = None
        source = message["source"]
        stdin = message.get("stdin", "")
        if len(source) > 32768 or source.count("\n") >= 1000 or len(stdin) > 8192:
            raise ValueError("课堂程序最多 1000 行、32768 个字符，标准输入最多 8192 个字符。")
        if not source.strip():
            raise ValueError("请先输入 Y 源码。")
        limit = message.get("limit", 100000)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100000:
            raise ValueError("请将指令上限设置在 1 到 100000 之间。")
        if action != "compile":
            self.vm = BrowserVM(limit, stdin, lines, action)
        lesson = build_lesson(_ENTRY, source_text=source, strict=True, run=self.vm is not None, recorder=self.vm)
        return {"lesson": lesson}

    def handle(self, request):
        result = self.request(json.loads(request))
        reply = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(reply) > 128_000_000:
            if self.vm is not None:
                self.vm.close()
            raise ValueError("这份可视化记录过大，请减少代码或运行步数。")
        return reply
