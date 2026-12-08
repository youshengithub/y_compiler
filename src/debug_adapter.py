"""Debug Adapter Protocol session for one Y VM program."""

from dataclasses import dataclass
from io import StringIO
from itertools import count
from math import prod
from os.path import normcase
from pathlib import Path
import re
import os
from string import Formatter
import sys
from threading import Condition, Lock, Thread, current_thread
from time import monotonic_ns

from .cli import compile_source
from .editor_protocol import MessageStream
from .frontend.tokens import ASTNode
from .ir import DebugArray, DebugObject, DebugReference, HOST_SERVICES, REGISTERS, debug_variable_is_real
from .native import NativeError
from .project import find_project, load_project, manifest_path
from .vm.debug_view import DebugSelection
from .vm.runner import ExecutionError, Runner, _Watch
from .vm.runtime_trace import RuntimeTrace


@dataclass
class _Breakpoint:
    id: int
    indices: tuple[int, ...]
    condition: tuple[str, str, str] | ASTNode | None
    ignore: int
    log: tuple[tuple[str, str | None], ...] | None


@dataclass(slots=True)
class _DataBreakpoint:
    id: int
    data_id: str
    condition: tuple[str, str, str] | ASTNode | None
    ignore: int


@dataclass(frozen=True, slots=True)
class _DataTarget:
    thread_id: int
    address: int
    frame: int | None
    name: str
    real: bool


class _Output:
    def __init__(self, adapter, category):
        self.adapter = adapter
        self.category = category

    def write(self, text):
        if text:
            self.adapter.event("output", category=self.category, output=text)
        return len(text)

    def flush(self):
        pass


class _DebugRunner(Runner):
    def __init__(self, adapter, thread_id, name, **options):
        super().__init__(**options)
        self.adapter = adapter
        self.thread_id = thread_id
        self.thread_name = name
        self.next_reason = None
        self.hit_breakpoints = []
        self.hit_data_breakpoints = []
        self.data_breakpoints = {}
        self.exception = None
        self.host_thread = None
        self.stop_id = 0
        self.activations = {self._worker_frame or 0: 1}
        self.activation_ids = count(2)
        self._frame_observer = self._track_frame
        self._wait_observer = self._trace_wait
        self._external_observer = self._trace_external
        self.trace_locations = {}

    def _track_frame(self, slot, entered, pc):
        if entered:
            self.activations[slot] = next(self.activation_ids)
        else:
            self.activations.pop(slot, None)
        if self.adapter.trace.enabled:
            self.adapter.record_trace("call" if entered else "return", self, pc)

    def _trace_wait(self, event, kind, handle):
        if self.adapter.trace.enabled:
            self.adapter.record_trace(event, self, self._pc, resource={"kind": kind, "handle": handle})

    def _trace_external(self, kind, target, started=None, failed=False):
        generation = self.adapter.trace.external_generation
        if generation is None:
            return None
        if started is None:
            return generation, monotonic_ns()
        if started[0] == generation:
            detail = HOST_SERVICES[target][0] if kind == "hostCall" and target in HOST_SERVICES else str(target)
            self.adapter.record_trace(kind, self, self._pc, detail, duration_us=(monotonic_ns() - started[1]) // 1000,
                                      failed=failed, generation=generation)
        return None

    def _new_worker(self, handle, memory, threads, system_handles):
        runner = _DebugRunner(self.adapter, next(self.adapter.thread_ids), f"Y worker {handle}",
                              **self._worker_options(memory, threads, system_handles))
        runner.set_debug(symbols=self.debug_symbols, variables=self.debug_variables,
                         locations=self.debug_locations, blocks=self.debug_blocks)
        return runner

    def _run_worker(self, text, instructions):
        self.host_thread = current_thread()
        self.adapter.attach(self)
        try:
            return 0, self.RUN(text, instructions=instructions)
        except ExecutionError as error:
            self.adapter.runtime_error(self, error)
            return -2, 0
        finally:
            self.adapter.detach(self)

    def _debug(self, pc, name, args):
        return self.adapter.stop_at(self, pc)

    def _should_break(self, pc):
        return self.adapter.hit(self, pc)

    def _watch_changed(self):
        with self.adapter.condition:
            self.hit_data_breakpoints = []
            return super()._watch_changed()

    def _watch_triggered(self, address, watch, current):
        point = self.data_breakpoints[address]
        try:
            if not self._breakpoint_condition(self._pc, point.condition):
                return False
        except ValueError as error:
            self.adapter.event("output", category="stderr", output=f"Data breakpoint condition: {error}\n")
        else:
            if point.ignore:
                point.ignore -= 1
                return False
        self.hit_data_breakpoints.append(point.id)
        return True

    def _watch_expired(self, address):
        point = self.data_breakpoints.pop(address)
        self.adapter.data_targets.pop(point.data_id, None)
        if not self.adapter.stopping:
            self.adapter.event("breakpoint", reason="changed", breakpoint={
                "id": point.id, "verified": False, "message": "The Y stack frame has returned.",
            })


class DebugAdapter:
    def __init__(self, transport):
        self.transport = transport
        self.sequence = count(1)
        self.send_lock = Lock()
        self.condition = Condition()
        self.runner = None
        self.worker = None
        self.launch_request = None
        self.breakpoints = {}
        self.active_breakpoints = {}
        self.breakpoint_ids = count(1)
        self.thread_ids = count(2)
        self.runners = {}
        self.paused = {}
        self.stopping = False
        self.break_on_error = True
        self.lines_start_at_one = True
        self.columns_start_at_one = True
        self.stack_frames = {}
        self.frame_ids = count(1)
        self.references = {}
        self.reference_ids = count(1)
        self.data_targets = {}
        self.trace = RuntimeTrace()

    def send(self, message):
        with self.send_lock:
            self.transport.send({"seq": next(self.sequence), **message})

    def event(self, event, **body):
        self.send({"type": "event", "event": event, "body": body})

    def response(self, request, *, body=None, error=None):
        message = {"type": "response", "request_seq": request["seq"], "command": request["command"],
                   "success": error is None}
        if error is not None:
            message["message"] = str(error)
        if body is not None:
            message["body"] = body
        self.send(message)

    def launch(self, arguments):
        program = arguments.get("program")
        cwd = Path(arguments.get("cwd") or Path.cwd()).resolve()
        source = (cwd / program).resolve() if program else None
        configured = arguments.get("project")
        manifest = manifest_path(cwd / configured) if configured else find_project(source or cwd)
        project = load_project(manifest, profile=arguments.get("buildProfile")) if manifest else None
        source = source or (project.source if project else None)
        if source is None:
            raise ValueError("set a Y program or project.source in the debug launch configuration")
        args = arguments.get("args", [])
        stdin = arguments.get("stdin", "")
        libraries = arguments.get("vmLibraries", [])
        if not isinstance(args, list) or any(not isinstance(item, str) for item in args) or not isinstance(stdin, str):
            raise ValueError("debug args must be a list of strings and stdin must be a string")
        if not isinstance(libraries, list) or any(not isinstance(item, str) or not item for item in libraries):
            raise ValueError("vmLibraries must be a list of local dynamic library paths")
        symbols, variables, locations, blocks, instructions = {}, {}, {}, [], []
        byte_types = {}
        self.code = compile_source(source, symbols=symbols, variables=variables, locations=locations,
                                   blocks=blocks, parsed=instructions, project=project, debug_byte_types=byte_types,
                                   include_dirs=project.include_dirs if project else (),
                                   strict_includes=project.strict_includes if project else False)
        self.instructions = instructions
        self.source = source
        self.cwd = cwd if arguments.get("cwd") else source.parent
        self.runner = _DebugRunner(self, 1, "Y VM", verbose=False, profile=False, program_args=args,
                                   stdin=StringIO(stdin), stdout=_Output(self, "stdout"), stderr=_Output(self, "stderr"),
                                   debug_byte_types=byte_types, foreign_libraries=[self.cwd / file for file in libraries])
        self.runner.set_debug(symbols=symbols, variables=variables, locations=locations, blocks=blocks)
        self.runner.step_mode = bool(arguments.get("stopOnEntry"))
        self.runner.next_reason = "entry" if self.runner.step_mode else None
        self.runners[1] = self.runner

    def set_breakpoints(self, arguments):
        if self.runner is None:
            raise ValueError("launch a Y program before setting breakpoints")
        source = Path(arguments["source"]["path"]).resolve()
        configured = []
        results = []
        for breakpoint in arguments.get("breakpoints", ()):
            line = breakpoint["line"]
            actual = line if self.lines_start_at_one else line + 1
            try:
                setting = self.breakpoint(f"{source}:{actual}", breakpoint)
            except ValueError as error:
                results.append({"line": line, "verified": False, "message": str(error)})
            else:
                configured.append(setting)
                results.append({"id": setting.id, "line": line, "verified": True})
        self.store_breakpoints(source, configured)
        return {"breakpoints": results}

    def set_function_breakpoints(self, arguments):
        if self.runner is None:
            raise ValueError("launch a Y program before setting breakpoints")
        configured = []
        results = []
        for breakpoint in arguments["breakpoints"]:
            name = breakpoint["name"]
            try:
                if name not in self.runner.debug_symbols:
                    raise ValueError(f"unknown debug function {name!r}")
                setting = self.breakpoint(name, breakpoint)
            except ValueError as error:
                results.append({"verified": False, "message": str(error)})
            else:
                configured.append(setting)
                results.append({"id": setting.id, "verified": True})
        self.store_breakpoints(None, configured)
        return {"breakpoints": results}

    def breakpoint_locations(self, arguments):
        if self.runner is None:
            return {"breakpoints": []}
        path = normcase(str(Path(arguments["source"]["path"]).resolve()))
        offset = int(not self.lines_start_at_one)
        start = arguments["line"] + offset
        end = arguments.get("endLine", arguments["line"]) + offset
        lines = self.runner._source_breakpoint_paths().get(path, {})
        return {"breakpoints": [{"line": line - offset} for line in sorted(lines) if start <= line <= end]}

    def loaded_sources(self, _arguments):
        if self.runner is None:
            return {"sources": []}
        paths = {self.source, *(Path(path) for path, _ in self.runner.debug_locations.values())}
        return {"sources": [{"path": str(path), "name": path.name} for path in sorted(paths)]}

    def breakpoint(self, target, options):
        indices = self.runner.breakpoint_indices(target, instruction_count=len(self.instructions))
        condition, ignore = self.breakpoint_condition(options)
        log = None
        if "logMessage" in options:
            log_parts = []
            for literal, expression, spec, conversion in Formatter().parse(options["logMessage"]):
                if expression == "" or spec or conversion:
                    raise ValueError("log points use {variable} placeholders and doubled literal braces")
                log_parts.append((literal, expression))
            log = tuple(log_parts)
        return _Breakpoint(next(self.breakpoint_ids), indices, condition, ignore, log)

    def breakpoint_condition(self, options):
        condition = None
        if expression := options.get("condition"):
            _, condition = self.runner._conditional_target(f"0 if {expression}", len(self.instructions))
        hit = options.get("hitCondition", "")
        if hit and (not hit.strip().isdecimal() or int(hit) < 1):
            raise ValueError("hit conditions require a positive hit count")
        return condition, int(hit) - 1 if hit else 0

    def store_breakpoints(self, source, configured):
        with self.condition:
            self.breakpoints[source] = configured
            active = {}
            for group in self.breakpoints.values():
                for point in group:
                    for index in point.indices:
                        active.setdefault(index, []).append(point)
            self.active_breakpoints = active
            for runner in self.runners.values():
                runner.breakpoints = set(active)

    def attach(self, runner):
        with self.condition:
            self.runners[runner.thread_id] = runner
            runner.breakpoints = set(self.active_breakpoints)
            runner.step_mode = self.stopping
            if not self.stopping:
                self.record_trace("threadStart", runner)
                self.event("thread", reason="started", threadId=runner.thread_id)

    def detach(self, runner):
        with self.condition:
            runner.data_breakpoints.clear()
            self._clear_pause(runner.thread_id)
            self.runners.pop(runner.thread_id, None)
            self.record_trace("threadExit", runner)
            if not self.stopping:
                self.event("thread", reason="exited", threadId=runner.thread_id)

    def threads(self):
        with self.condition:
            return {"threads": [{"id": runner.thread_id, "name": runner.thread_name}
                                for runner in self.runners.values()]}

    def record_trace(self, kind, runner, pc=None, detail=None, resource=None, duration_us=None, failed=False,
                     generation=None):
        if not self.trace.enabled:
            return
        function, location = None, None
        if pc is not None:
            site = runner.trace_locations.get(pc)
            if site is None:
                site = runner._function_name_at(pc), runner.debug_source(pc)
                if len(runner.trace_locations) < 512:
                    runner.trace_locations[pc] = site
            function, location = site
        self.trace.record(kind, runner.thread_id, runner.thread_name, function=function, location=location,
                          detail=detail, resource=resource, duration_us=duration_us, failed=failed, generation=generation)

    def runtime_trace(self, arguments):
        enabled, after = arguments.get("enabled"), arguments.get("after", 0)
        external = arguments.get("external", False)
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("Runtime recording requires a boolean enabled value.")
        if type(after) is not int or after < 0:
            raise ValueError("Runtime recording requires a nonnegative event ID.")
        if type(external) is not bool:
            raise ValueError("External call recording requires a boolean external value.")
        return self.trace.snapshot(enabled=enabled, external=external, after=after)

    def hit(self, runner, pc):
        with self.condition:
            runner.hit_breakpoints = []
            for breakpoint in self.active_breakpoints.get(pc, ()):
                try:
                    if not runner._breakpoint_condition(pc, breakpoint.condition):
                        continue
                except ValueError as error:
                    self.event("output", category="stderr", output=f"Breakpoint condition: {error}\n")
                    runner.hit_breakpoints.append(breakpoint.id)
                    continue
                if breakpoint.ignore:
                    breakpoint.ignore -= 1
                elif breakpoint.log is None:
                    runner.hit_breakpoints.append(breakpoint.id)
                else:
                    self.log_point(runner, pc, breakpoint.log)
            return bool(runner.hit_breakpoints)

    def log_point(self, runner, pc, parts):
        result = []
        for literal, expression in parts:
            result.append(literal)
            if expression is not None:
                try:
                    result.append(str(runner.evaluate_debug_expression(pc, expression.strip())))
                except ValueError as error:
                    result.append(f"<{error}>")
        self.event("output", category="console", output="".join(result) + "\n")

    def stop_at(self, runner, pc):
        with self.condition:
            if self.stopping:
                return False
            if runner.next_reason == "entry" and runner.debug_source(pc) is None:
                return True
            hits = [*runner.hit_breakpoints, *runner.hit_data_breakpoints]
            reason = "data breakpoint" if runner.hit_data_breakpoints else "breakpoint" if hits else "step"
            cause = runner.next_reason or reason
            runner.next_reason = None
            self.paused[runner.thread_id] = pc
            runner.stop_id += 1
            self.record_trace("pause", runner, pc, cause)
            runner.hit_breakpoints = []
            runner.hit_data_breakpoints = []
            self.event("stopped", reason=cause, threadId=runner.thread_id,
                       allThreadsStopped=self.paused.keys() == self.runners.keys(),
                       **({"hitBreakpointIds": hits} if hits else {}))
            self.condition.wait_for(lambda: runner.thread_id not in self.paused or self.stopping)
            return not self.stopping

    def _require_pause(self, thread_id=None):
        if not self.paused:
            raise ValueError("the Y program is not paused")
        if thread_id is None:
            thread_id = next(reversed(self.paused))
        if thread_id not in self.paused:
            raise ValueError(f"Y thread {thread_id!r} is not paused")
        return self.runners[thread_id], self.paused[thread_id]

    def _clear_pause(self, thread_id):
        self.paused.pop(thread_id, None)
        self.references = {identity: entry for identity, entry in self.references.items() if entry[0] != thread_id}
        self.stack_frames = {identity: entry for identity, entry in self.stack_frames.items()
                             if entry[0].thread_id != thread_id}
        installed = {point.data_id for point in self.runners[thread_id].data_breakpoints.values()}
        self.data_targets = {identity: target for identity, target in self.data_targets.items()
                             if target.thread_id != thread_id or identity in installed}

    def resume(self, command, thread_id, single_thread):
        with self.condition:
            runner, pc = self._require_pause(thread_id)
            resumed = (runner.thread_id,) if single_thread else tuple(self.paused)
            for identifier in resumed:
                active = self.runners[identifier]
                active.step_mode = False
                active.source_step_from = None
                active.source_step_frame = None
                active.return_break = None
                active.exception = None
                self.record_trace("resume", active, self.paused[identifier], command)
                self._clear_pause(identifier)
            if command in {"next", "stepIn"}:
                runner.source_step_from = runner.debug_source(pc) or ()
                if command == "next":
                    runner.source_step_frame = runner.memory[REGISTERS["EBP"]]
            elif command == "stepOut":
                frame = runner.memory[REGISTERS["EBP"]]
                if frame != runner._worker_frame:
                    runner.return_break = runner._caller(frame)
            self.condition.notify_all()

    def pause(self, thread_id):
        with self.condition:
            runner = self.runners.get(thread_id)
            if runner is None:
                raise ValueError(f"unknown Y thread {thread_id!r}")
            if thread_id not in self.paused:
                runner.next_reason = "pause"
                runner.step_mode = True

    def frames(self, thread_id=None):
        runner, pc = self._require_pause(thread_id)
        cached = [(identity, location, base) for identity, (owner, location, base) in self.stack_frames.items()
                  if owner is runner]
        if cached:
            return runner, cached
        frame = runner.memory[REGISTERS["EBP"]]
        frames = [(pc, frame)]
        while frame != runner._worker_frame and (caller := runner._caller(frame)) is not None:
            destination, frame = caller
            frames.append((destination - 1, frame))
        result = []
        for pc, frame in frames:
            identity = next(self.frame_ids)
            self.stack_frames[identity] = runner, pc, frame
            result.append((identity, pc, frame))
        return runner, result

    def stack_trace(self, arguments):
        runner, frames = self.frames(arguments.get("threadId"))
        start, count_ = arguments.get("startFrame", 0), arguments.get("levels", 0)
        result = []
        for index, (identity, pc, _) in enumerate(frames):
            if index < start or (count_ and index >= start + count_):
                continue
            path, line = runner.debug_source(pc) or (str(self.source), 1)
            path = Path(path)
            result.append({"id": identity, "name": runner._function_name_at(pc) or "main",
                           "source": {"name": path.name, "path": str(path)},
                           "line": line if self.lines_start_at_one else line - 1,
                           "column": 1 if self.columns_start_at_one else 0})
        return {"stackFrames": result, "totalFrames": len(frames)}

    def runtime_state(self, arguments):
        service = self.runner._threads if self.runner is not None else None
        waits = service.debug_waits() if service is not None else {}
        with self.condition:
            runners = self.runners.copy()
            paused = tuple(self.paused)
        host_ids = {runner.host_thread: thread_id for thread_id, runner in runners.items()
                    if runner.host_thread is not None}
        threads = []
        for thread_id, runner in runners.items():
            stopped = thread_id in paused
            item = {"id": thread_id, "name": runner.thread_name, "paused": stopped}
            if not stopped and runner.host_thread in waits:
                kind, handle, target = waits[runner.host_thread]
                item["wait"] = {"kind": kind, "handle": handle, "targetThreadId": host_ids.get(target)}
            threads.append(item)
        if arguments.get("threadsOnly"):
            return {"threads": threads}
        selected = arguments.get("threadId")
        if selected not in runners:
            selected = next(reversed(paused), None)
        result = {"threads": threads, "threadId": selected, "stackFrames": [], "totalFrames": 0}
        if selected in paused:
            runner = runners[selected]
            result["stopId"] = runner.stop_id
            result.update(self.stack_trace({"threadId": selected, "levels": 64}))
            end = runner.memory[REGISTERS["ESP"]]
            for frame in result["stackFrames"]:
                frame["slot"] = self.frame(frame["id"])[2]
                if frame["slot"] <= end <= runner.max_memory:
                    frame["endSlot"] = end
                end = frame["slot"] - 7  # The next frame ends where this frame's header begins.
                if frame["slot"] in runner.activations:
                    frame["activation"] = runner.activations[frame["slot"]]
        return result

    def reference(self, runner, kind, expand, select):
        identity = next(self.reference_ids)
        self.references[identity] = runner.thread_id, kind, expand, select
        return identity

    @staticmethod
    def variable_memory(runner, variable, base, coordinates, name, shape=None, address=None):
        if shape is None:
            shape = runner._debug_shape(variable, base, name) if isinstance(variable, (DebugArray, DebugObject)) else ()
        remaining = shape[len(coordinates):]
        length = getattr(variable, "width", 1) * prod(remaining)
        if not length:
            return None
        if address is None:
            address = runner._debug_element(variable, base, coordinates + (0,) * len(remaining), name)
        if address + length > runner.max_memory:
            raise ValueError(f"Debug variable {name!r} extends beyond VM memory.")
        result = {"slot": address, "length": length}
        if not coordinates and (isinstance(variable, DebugReference) or getattr(variable, "indirect", False)):
            result["referenceSlot"] = base + variable.slot
        return result

    def variable(self, runner, name, variable, base, coordinates=(), *, evaluate_name=None, strict=False,
                 lifetime=None, readonly=False, binding=None):
        item = {"name": name, "variablesReference": 0}
        if binding is not None:
            item["yBinding"] = binding
        if evaluate_name is not None:
            item["evaluateName"] = evaluate_name
        readonly = readonly or getattr(variable, "readonly", False)
        try:
            shape = runner._debug_shape(variable, base, name) if isinstance(variable, (DebugArray, DebugObject)) else ()
            if len(coordinates) < len(shape):
                runner._debug_index(shape, coordinates, name)
                size = shape[len(coordinates)]
                item["value"] = "".join(f"[{dimension}]" for dimension in shape[len(coordinates):])
                item["indexedVariables"] = size
                try:
                    if location := self.variable_memory(runner, variable, base, coordinates, name, shape):
                        item["yMemory"] = location
                except ValueError:
                    pass  # A variable may still expand one element at a time.

                def select(name):
                    subscript = re.fullmatch(r"\[([0-9]{1,9})\]", name)
                    if subscript is not None and (index := int(subscript[1])) < size:
                        return DebugSelection(variable, base, (*coordinates, index), name, lifetime, readonly)
                    return None

                item["variablesReference"] = self.reference(runner, "indexed", lambda start, end: [
                    self.variable(runner, f"[{index}]", variable, base, (*coordinates, index),
                                  evaluate_name=None if evaluate_name is None else f"{evaluate_name}[{index}]",
                                  lifetime=lifetime, readonly=readonly)
                    for index in range(start, min(end, size))
                ], select)
            else:
                address = runner._debug_element(variable, base, coordinates, name)
                if location := self.variable_memory(runner, variable, base, coordinates, name, shape, address):
                    item["yMemory"] = location
                if isinstance(variable, DebugObject):
                    item.update(type=variable.kind, value=runner.debug_object_text(variable, address))
                    item["namedVariables"] = len(variable.fields)
                    item["variablesReference"] = self.scope_reference(runner, variable.fields, address,
                                                                      prefix=evaluate_name, lifetime=lifetime,
                                                                      readonly=readonly)
                else:
                    kind = getattr(variable, "kind", "int")
                    item.update(type=kind, value=runner.debug_value_text(kind, runner.memory[address]))
                    readonly |= kind == "text"
        except ValueError as error:
            if strict:
                raise
            item["value"] = str(error)
        if readonly or isinstance(variable, DebugObject) or item["variablesReference"]:
            item["presentationHint"] = {"attributes": ["readOnly"]}
        return item

    def scope_reference(self, runner, variables, base, *, prefix="", shadowed=(), lifetime=None, readonly=False,
                        bindings=None):
        entries = sorted(variables.items())

        def select(name):
            if name in variables:
                return DebugSelection(variables[name], base, (), name, lifetime, readonly)
            return None

        return self.reference(runner, "named", lambda start, end: [
            self.variable(runner, name, variable, base, evaluate_name=(
                None if prefix is None or name in shadowed else f"{prefix}.{name}" if prefix else name
            ), lifetime=lifetime, readonly=readonly, binding=None if bindings is None else bindings.get(name))
            for name, variable in entries[start:end]
        ], select)

    def frame(self, frame_id):
        if type(frame_id) is not int or frame_id not in self.stack_frames:
            raise ValueError(f"unknown stack frame {frame_id!r}")
        return self.stack_frames[frame_id]

    def scopes(self, arguments):
        runner, pc, frame = self.frame(arguments["frameId"])
        visible = runner.debug_scope_variables(pc)
        bindings = {}
        # Iterate from outer to inner lexical blocks just as debug_scope_variables does.
        for index in range(len(runner.debug_blocks) - 1, -1, -1):
            block = runner.debug_blocks[index]
            if block.start <= pc < block.end:
                bindings.update(dict.fromkeys(block.variables, index))
        result = [{"name": "Locals", "variablesReference": self.scope_reference(runner, visible, frame, lifetime=frame,
                                                                                 bindings=bindings),
                   "namedVariables": len(visible), "expensive": False}]
        if runner._function_name_at(pc):
            globals_ = runner.debug_variables.get("", {})
            result.append({"name": "Globals",
                           "variablesReference": self.scope_reference(runner, globals_, 0, shadowed=visible),
                           "namedVariables": len(globals_), "expensive": False})
        return {"scopes": result}

    def variables(self, arguments):
        start = max(0, arguments.get("start", 0))
        count_ = arguments.get("count", 0) or 256
        reference = arguments["variablesReference"]
        if reference not in self.references:
            raise ValueError(f"unknown variable reference {reference!r}")
        thread_id, kind, expand, _ = self.references[reference]
        self._require_pause(thread_id)
        children = expand(start, start + count_) if arguments.get("filter") in {None, kind} else []
        return {"variables": children}

    def set_variable(self, arguments):
        reference, name = arguments["variablesReference"], arguments["name"]
        if reference not in self.references:
            raise ValueError(f"unknown variable reference {reference!r}")
        thread_id, _, _, select = self.references[reference]
        runner, _ = self._require_pause(thread_id)
        kind, value = runner.set_debug_value(select(name), arguments["value"])
        return {"type": kind, "value": value}

    def read_vm_slots(self, arguments):
        reference = arguments["variablesReference"]
        if reference not in self.references:
            raise ValueError(f"unknown variable reference {reference!r}")
        thread_id, _, _, select = self.references[reference]
        runner, _ = self._require_pause(thread_id)
        selection = select(arguments["name"])
        if selection is None:
            raise ValueError("Unknown Y debug variable.")
        offset, page = arguments.get("offset", 0), arguments.get("count", 16)
        if type(offset) is not int or offset < 0 or type(page) is not int or not 1 <= page <= 64:
            raise ValueError("VM slot reads require a nonnegative offset and a count of 1 to 64.")
        region = self.variable_memory(runner, selection.variable, selection.base, selection.coordinates, selection.name)
        if region is None or offset >= region["length"]:
            raise ValueError("VM slot offset is outside the variable's storage.")
        first = region["slot"] + offset
        last = min(first + page, region["slot"] + region["length"])
        words = [{"slot": slot, "hex": f"{runner.memory[slot] & 0xffffffffffffffff:016x}",
                  "value": str(runner.memory[slot])} for slot in range(first, last)]
        return {"region": region, "offset": offset, "words": words}

    def evaluation_frame(self, arguments):
        frame_id = arguments.get("frameId")
        if frame_id is not None:
            return self.frame(frame_id)
        runner, frames = self.frames()
        _, pc, base = frames[0]
        return runner, pc, base

    def set_expression(self, arguments):
        runner, pc, base = self.evaluation_frame(arguments)
        selection = runner.debug_selection(pc, arguments["expression"].strip(), frame_base=base)
        kind, value = runner.set_debug_value(selection, arguments["value"])
        return {"type": kind, "value": value, "variablesReference": 0}

    def evaluate(self, arguments):
        runner, pc, base = self.evaluation_frame(arguments)
        expression = arguments["expression"].strip()
        selection = runner.debug_selection(pc, expression, frame_base=base)
        if selection is not None:
            item = self.variable(runner, selection.name, selection.variable, selection.base, selection.coordinates,
                                 evaluate_name=expression, strict=True, lifetime=selection.frame,
                                 readonly=selection.readonly)
            item["result"] = item.pop("value")
            item.pop("name")
            item.pop("evaluateName")
            return item
        result = str(runner.evaluate_debug_expression(pc, expression, frame_base=base))
        return {"result": result, "variablesReference": 0}

    def data_breakpoint_info(self, arguments):
        name = arguments["name"]
        try:
            if reference := arguments.get("variablesReference"):
                if reference not in self.references:
                    raise ValueError(f"unknown variable reference {reference!r}")
                thread_id, _, _, select = self.references[reference]
                runner, _ = self._require_pause(thread_id)
                selection = select(name)
            elif (frame_id := arguments.get("frameId")) is not None:
                runner, pc, frame = self.frame(frame_id)
                selection = runner.debug_selection(pc, name, frame_base=frame)
            else:
                runner, _ = self._require_pause()
                selection = runner.debug_selection(-1, name, frame_base=0)
            if selection is None or isinstance(selection.variable, DebugObject):
                raise ValueError("Select a scalar Y variable, array element or object field.")
            address = runner._debug_element(selection.variable, selection.base, selection.coordinates, name)
        except ValueError as error:
            return {"dataId": None, "description": str(error)}
        identity = f"{runner.thread_id}:{selection.frame}:{address}"
        self.data_targets[identity] = _DataTarget(runner.thread_id, address, selection.frame, name,
                                                  debug_variable_is_real(selection.variable))
        return {"dataId": identity, "description": name, "accessTypes": ["write"], "canPersist": False}

    def set_data_breakpoints(self, arguments):
        points = {thread: {} for thread in self.runners}
        watches = {thread: {} for thread in self.runners}
        results = []
        for requested in arguments["breakpoints"]:
            try:
                data_id = requested["dataId"]
                target = self.data_targets.get(data_id)
                if target is None:
                    raise ValueError("The Y data breakpoint target is no longer available.")
                if requested.get("accessType", "write") != "write":
                    raise ValueError("A Y data breakpoint pauses when a value changes.")
                runner = self.runners[target.thread_id]
                previous = runner.data_breakpoints.get(target.address)
                if target.thread_id not in self.paused and (previous is None or previous.data_id != data_id):
                    raise ValueError("Pause the Y thread before setting a new data breakpoint.")
                if target.address in points[target.thread_id]:
                    raise ValueError("This Y memory cell already has a data breakpoint.")
                condition, ignore = self.breakpoint_condition(requested)
                identity = previous.id if previous is not None and previous.data_id == data_id else next(self.breakpoint_ids)
                points[target.thread_id][target.address] = _DataBreakpoint(identity, data_id, condition, ignore)
                if previous is not None and previous.data_id == data_id:
                    watch = runner.watchpoints[target.address]
                else:
                    watch = _Watch(runner.memory[target.address], target.frame, target.name, target.real)
                watches[target.thread_id][target.address] = watch
            except ValueError as error:
                results.append({"verified": False, "message": str(error)})
            else:
                results.append({"id": identity, "verified": True})
        for thread_id, runner in self.runners.items():
            runner.data_breakpoints = points[thread_id]
            runner.watchpoints = watches[thread_id]
        installed = {point.data_id for group in points.values() for point in group.values()}
        self.data_targets = {identity: target for identity, target in self.data_targets.items()
                             if identity in installed or target.thread_id in self.paused}
        return {"breakpoints": results}

    def runtime_error(self, runner, error):
        with self.condition:
            if self.stopping:
                return
            if self.break_on_error:
                runner.exception = str(error)
                runner.next_reason = "exception"
                self.stop_at(runner, runner._pc)
            if not self.stopping:
                self.event("output", category="stderr", output=str(error) + "\n")

    def execute(self):
        status = 0
        try:
            self.runner.host_thread = current_thread()
            self.record_trace("threadStart", self.runner)
            os.chdir(self.cwd)
            status = self.runner.Run_from_code(self.code, instructions=self.instructions) or 0
        except ExecutionError as error:
            self.runtime_error(self.runner, error)
            status = 1
        except (OSError, ValueError) as error:
            self.event("output", category="stderr", output=str(error) + "\n")
            status = 1
        finally:
            self.record_trace("threadExit", self.runner)
            self.stop_execution()
            trace = self.trace.snapshot(enabled=False)
            if trace["generation"]:
                self.event("y/traceFinished", **trace)
            self.event("exited", exitCode=status)
            self.event("terminated")

    def exception_info(self, arguments):
        runner, _ = self._require_pause(arguments.get("threadId"))
        if runner.exception is None:
            raise ValueError("the Y program is not stopped on an exception")
        return {"exceptionId": "Y runtime error", "description": runner.exception, "breakMode": "always"}

    def stop_execution(self):
        with self.condition:
            self.stopping = True
            for runner in self.runners.values():
                runner.step_mode = True
            self.paused.clear()
            self.references.clear()
            self.stack_frames.clear()
            self.data_targets.clear()
            self.condition.notify_all()

    def cancel(self):
        self.stop_execution()
        if self.worker is not None:
            self.worker.join(timeout=2)

    def run(self):
        handlers = {"setBreakpoints": self.set_breakpoints, "setFunctionBreakpoints": self.set_function_breakpoints,
                    "breakpointLocations": self.breakpoint_locations, "loadedSources": self.loaded_sources,
                    "stackTrace": self.stack_trace, "scopes": self.scopes, "y/runtimeState": self.runtime_state,
                    "y/runtimeTrace": self.runtime_trace,
                    "variables": self.variables, "setVariable": self.set_variable, "y/readVmSlots": self.read_vm_slots,
                    "evaluate": self.evaluate, "setExpression": self.set_expression, "exceptionInfo": self.exception_info,
                    "dataBreakpointInfo": self.data_breakpoint_info, "setDataBreakpoints": self.set_data_breakpoints}
        while (request := self.transport.read()) is not None:
            if request.get("type") != "request":
                continue
            command = request["command"]
            arguments = request.get("arguments", {})
            try:
                if command == "initialize":
                    self.lines_start_at_one = arguments.get("linesStartAt1", True)
                    self.columns_start_at_one = arguments.get("columnsStartAt1", True)
                    self.response(request, body={"supportsConfigurationDoneRequest": True,
                                                 "supportsTerminateRequest": True,
                                                 "supportsConditionalBreakpoints": True,
                                                 "supportsHitConditionalBreakpoints": True,
                                                 "supportsLogPoints": True,
                                                 "supportsFunctionBreakpoints": True,
                                                 "supportsBreakpointLocationsRequest": True,
                                                 "supportsLoadedSourcesRequest": True,
                                                 "supportsEvaluateForHovers": True,
                                                 "supportsExceptionInfoRequest": True,
                                                 "supportsSingleThreadExecutionRequests": True,
                                                 "supportsDataBreakpoints": True,
                                                 "supportsSetVariable": True,
                                                 "supportsSetExpression": True,
                                                 "exceptionBreakpointFilters": [
                                                     {"filter": "runtime", "label": "Y runtime errors", "default": True}
                                                 ]})
                elif command == "launch":
                    if self.runner is not None:
                        raise ValueError("this session has already launched a program")
                    self.launch(arguments)
                    self.launch_request = request
                    self.event("initialized")
                elif command == "configurationDone":
                    if self.launch_request is None or self.worker is not None:
                        raise ValueError("no Y launch is waiting for configuration")
                    self.response(request)
                    self.response(self.launch_request)
                    self.worker = Thread(target=self.execute, name="Y VM debugger", daemon=True)
                    self.worker.start()
                elif command == "threads":
                    self.response(request, body=self.threads())
                elif command in handlers:
                    with self.condition:
                        self.response(request, body=handlers[command](arguments))
                elif command in {"continue", "next", "stepIn", "stepOut"}:
                    with self.condition:
                        runner, _ = self._require_pause(arguments.get("threadId"))
                        single_thread = arguments.get("singleThread", False)
                        all_continued = not single_thread or len(self.paused) == 1
                        body = {"allThreadsContinued": all_continued} if command == "continue" else None
                        self.response(request, body=body)
                        self.resume(command, runner.thread_id, single_thread)
                elif command == "pause":
                    with self.condition:
                        self.pause(arguments.get("threadId", 1))
                        self.response(request)
                elif command in {"disconnect", "terminate"}:
                    self.response(request)
                    self.cancel()
                    if command == "disconnect":
                        return 0
                elif command == "setExceptionBreakpoints":
                    self.break_on_error = "runtime" in arguments.get("filters", ())
                    self.response(request, body={"breakpoints": []})
                else:
                    self.response(request, error=f"unsupported debug request {command!r}")
            except (IndexError, KeyError, NativeError, OSError, TypeError, ValueError) as error:
                self.response(request, error=error)
        self.cancel()
        return 0


def main():
    adapter = DebugAdapter(MessageStream(sys.stdin.buffer, sys.stdout.buffer))
    try:
        return adapter.run()
    except (OSError, ValueError) as error:
        adapter.cancel()
        print(f"yc debug-adapter: {error}", file=sys.stderr)
        return 1
