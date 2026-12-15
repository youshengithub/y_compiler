"""Trace Y source through the compiler and export an offline interactive lesson."""

import argparse
from io import StringIO
from pathlib import Path
import sys
from string import Template

from .cli import ROOT, check_output, compile_source
from .frontend.modules import ModuleSources
from .frontend.preprocessor import SourceError, read_utf8_source
from .ir import HOST_SERVICE_IDS, REGISTERS, DebugArray, DebugObject, static_target
from .native import NativeError, emit_c
from .parse_tree import _pack_units, _write_report
from .parse_tree_html import _hash, _script_json, viewer_template
from .project import find_project, load_project, manifest_path
from .vm.runner import ExecutionError, Runner


def _layout(name, variable):
    kind = getattr(variable, "kind", "int")
    if getattr(variable, "length_slot", None) is not None:
        kind += "[]"
    kind += "".join(f"[{n}]" for n in getattr(variable, "shape", ()))
    return {"name": name, "type": kind, "slot": getattr(variable, "slot", variable)}


class _Recorder(Runner):
    """Observe the VM at its normal instruction breakpoints, including the final transition."""

    def __init__(self, limit, *, stdin=""):
        self.output = StringIO()
        super().__init__(verbose=False, stdin=StringIO(stdin), stdout=self.output, stderr=self.output)
        self.limit = limit
        self.events = []
        self.previous_pc = None
        self.reason = None
        self.step_mode = True
        self._cells = []
        self._cells_base = 0
        self.frame_states = []
        self._frame_states_index = {}
        self._activations = {0: 0}
        self._activation = 0
        self._frame_observer = self._observe_frame

    def _observe_frame(self, base, entered, pc):
        if entered:
            self._activation += 1
            self._activations[base] = self._activation
        else:
            self._activations.pop(base, None)

    def _frame_variable(self, pc, name, base, top, budget, depth=0):
        budget[0] -= 1
        selection = self.debug_selection(pc, name, frame_base=base)
        if selection is None:
            return {"name": name, "value": "不可用"}
        variable = selection.variable
        result = {"name": name, "type": _layout(name, variable)["type"]}
        try:
            shape = self._debug_shape(variable, selection.base, name) if isinstance(variable, (DebugArray, DebugObject)) else ()
            remaining = shape[len(selection.coordinates):]
            if shape:
                result["type"] = getattr(variable, "kind", "int") + "".join(f"[{n}]" for n in remaining)
            storage = selection.base + (variable if isinstance(variable, int) else variable.slot)
            result["storage"] = storage
            if remaining:
                start = self.memory[storage] if variable.indirect else storage
                result.update(slot=start, shape=list(remaining), value=" × ".join(map(str, remaining)) + " 个元素")
                count = min(remaining[0], 12, max(0, budget[0])) if depth < 2 else 0
                result["children"] = [self._frame_variable(pc, f"{name}[{index}]", base, top, budget, depth + 1)
                                      for index in range(count) if budget[0] > 0]
                result["more"] = remaining[0] - len(result["children"])
            else:
                slot, _, item = self._variable_location(pc, name, frame_base=base)
                if slot is None or not 0 <= slot < top:
                    result["value"] = "尚未分配"
                    return result
                result.update(slot=slot, value=(self.debug_object_text(item, slot) if isinstance(item, DebugObject)
                                               else self.debug_value_text(getattr(item, "kind", "int"), self.memory[slot]))[:120])
                if isinstance(item, DebugObject):
                    result["children"] = [self._frame_variable(pc, f"{name}.{field}", base, top, budget, depth + 1)
                                          for field in list(item.fields)[:12] if budget[0] > 0 and depth < 2]
                    result["more"] = len(item.fields) - len(result["children"])
        except (ValueError, IndexError):
            result["value"] = "当前无法读取"
        return result

    def _record_frames(self, pc, top):
        base, end = int(self.memory[REGISTERS["EBP"]]), top
        result, seen = [], set()
        while 0 <= base <= top and base not in seen and len(result) < 64:
            seen.add(base)
            budget = [64]
            visible = self.debug_scope_variables(pc)
            variables = [self._frame_variable(pc, name, base, top, budget) for name in list(visible)[:24]
                         if budget[0] > 0]
            frame = {"id": self._activations.get(base, -1), "name": self._function_name_at(pc) or "全局",
                     "base": base, "end": end, "variables": variables, "more": len(visible) - len(variables)}
            key = repr(frame)
            index = self._frame_states_index.get(key)
            if index is None:
                index = len(self.frame_states)
                self.frame_states.append(frame)
                self._frame_states_index[key] = index
            result.append(index)
            if base == 0:
                break
            caller = self._caller(base)
            if caller is None:
                break
            end = base - 7
            destination, base = caller
            pc = destination - 1
        self.events[-1]["frames"] = result
        if len(result) == 64 and self._caller(self.frame_states[result[-1]]["base"]) is not None:
            self.events[-1]["framesTruncated"] = True

    def _blocked(self, name, args):
        return name in {"HOST", "NCALL", "FCALL", "IN"}

    def _debug(self, pc, name, args):
        if self.previous_pc is not None:
            self._record(pc)
        if len(self.events) >= self.limit:
            self.reason = f"录制到第 {self.limit} 条指令，已达到步数上限。"
        elif self._blocked(name, args):
            self.reason = f"在 PC {pc} 停止。教学回放不执行宿主调用、外部函数或输入指令。"
        elif self.output.tell() >= 8192:
            self.reason = "输出已达到 8192 个字符，停止录制。"
        if self.reason:
            return False
        self.previous_pc = pc
        return True

    def _record(self, next_pc):
        # Keep 64-bit values as strings. JavaScript numbers cannot represent every Y integer.
        registers = {name: str(int(self.memory[index])) for name, index in REGISTERS.items()}
        top = max(0, min(self.max_memory, self.memory[REGISTERS["ESP"]]))
        scope_pc = self.previous_pc if next_pc is None else next_pc
        values, arrays = [], {}
        for name, variable in self.debug_scope_variables(scope_pc).items():
            if len(values) == 24:
                break
            if isinstance(variable, DebugArray) and not variable.indirect and variable.kind == "int":
                # Show whole small arrays, including cells below the 16-slot stack preview.
                if len(arrays) < 3 and len(variable.shape) == 1 and 0 < variable.shape[0] <= 12:
                    selection = self.debug_selection(scope_pc, name)
                    if selection is not None:
                        start = selection.base + variable.slot
                        end = start + variable.shape[0]
                        if 0 <= start and end <= top:
                            arrays[name] = [str(int(n)) for n in self.memory[start:end]]
                continue
            if isinstance(variable, DebugArray) or getattr(variable, "shape", ()):
                continue
            try:
                slot, _, item = self._variable_location(scope_pc, name)
                if slot is None or not 0 <= slot < top:
                    continue
                if isinstance(item, DebugObject):
                    value = self.debug_object_text(item, slot)
                else:
                    value = self.debug_value_text(getattr(item, "kind", "int"), self.memory[slot])
                values.append([name, slot, value[:120]])
            except ValueError:
                # A borrowed reference can be unbound during the function prologue.
                continue
        self.events.append({
            "pc": self.previous_pc, "next": next_pc, "registers": registers, "values": values,
            "frame": self._function_name_at(scope_pc), "base": max(0, top - 16),
            "memory": [str(int(value)) for value in self.memory[max(0, top - 16):top]],
            "written": min(self.output.tell(), 8192),
        })
        if arrays:
            self.events[-1]["arrays"] = arrays
        # Keep at most 1000 visible cells. Store changes instead of 1000 values per step.
        start = max(0, top - 1000)
        cells = self.memory[start:top]
        reset = (len(self.events) - 1) % 256 == 0
        changes = []
        if reset or start != self._cells_base or cells != self._cells:
            for offset, value in enumerate(cells):
                previous = start + offset - self._cells_base
                if reset or not 0 <= previous < len(self._cells) or self._cells[previous] != value:
                    changes.append([start + offset, str(int(value))])
        self.events[-1]["cells"] = {"base": start, "size": top - start, "changes": changes, "reset": reset}
        self._cells = cells
        self._cells_base = start
        self._record_frames(scope_pc, top)
        self.previous_pc = None

    def _run(self, lines, instructions, resources, coverage_hits):
        status = super()._run(lines, instructions, resources, coverage_hits)
        if self.previous_pc is not None:
            self._record(None)
        return status

    def replay(self, ir, instructions, symbols, variables, locations, blocks):
        self.set_debug(symbols=symbols, variables=variables, locations=locations, blocks=blocks)
        try:
            status = self.RUN(ir, instructions=instructions)
        except ExecutionError as error:
            return {"error": str(error), "pc": self._pc, "steps": self.events, "frameStates": self.frame_states,
                    "output": self.output.getvalue()[:8192]}
        return {"steps": self.events, "frameStates": self.frame_states, "output": self.output.getvalue()[:8192],
                "stopped": self.reason, "exit": None if self.reason else status or 0}


def _normalized_lines(source, processor, text):
    """Keep the actual expanded text and group consecutive characters by their source line."""
    lines = []
    start = 0
    previous = None
    for offset in range(len(text)):
        location = processor.source_location(text, offset)
        key = location[:2] if location else (None, None)
        if key != previous:
            if previous is not None:
                lines.append((*previous, text[start:offset]))
            start, previous = offset, key
    if previous is not None:
        lines.append((*previous, text[start:]))
    return [{"text": value, "file": Path(path).name if path else None,
             "line": number, "entry": bool(path and Path(path) == source)} for path, number, value in lines]


def _instructions(ir, instructions, locations, symbols, source):
    # Source anchors belong only to the enclosing function. Use the same rule as DebugView.
    lines = [code.strip() for raw in ir.splitlines() if (code := raw.partition("//")[0]).strip()]
    scopes = [""] * len(lines)
    for name, (start, end) in sorted(symbols.items(), key=lambda pair: pair[1][0]):
        scopes[start:end] = [name] * (end - start)
    anchor = None
    rows = []
    for pc, ((op, args), code) in enumerate(zip(instructions, lines, strict=True)):
        if pc in locations:
            anchor = pc
        row = {"code": code, "scope": scopes[pc]}
        if anchor is not None and scopes[anchor] == scopes[pc]:
            path, line = locations[anchor]
            row.update(file=Path(path).name, line=line, entry=Path(path) == source)
        target = static_target(op, args, pc)
        if target is not None:
            row["target"] = target
        rows.append(row)
    return rows


def build_lesson(source, *, run=False, max_steps=1000, recorder=None, project=None, include_dirs=(), strict=False,
                 title=None, focus=None, inputs=None, source_text=None):
    source = source.resolve()
    original = read_utf8_source(source) if source_text is None else source_text
    lesson = {"title": title or source.name, "file": source.name, "source": original,
              "focus": focus, "warnings": [], "ir": [], "layout": [], "types": [], "calls": []}
    symbols, variables, locations, declarations, overloads = {}, {}, {}, {}, {}
    instructions, blocks = [], []

    def syntax(compiler, processor, text, valid, roots):
        if isinstance(processor, ModuleSources):
            entry = processor.sources[-1]
            processor, text, roots = entry.preprocessor, entry.text, entry.statements
        tree = _pack_units([(source, source.name, text, processor, roots)])
        tree["units"][0]["path"] = source.name
        tree["entry"] = next((i for i, path in enumerate(tree["files"]) if Path(path) == source), None)
        tree["files"] = [Path(path).name for path in tree["files"]]
        lesson.update(tree=tree, normalized=_normalized_lines(source, processor, text), parsed=valid)

    def warning(path, line, column, detail):
        lesson["warnings"].append(f"{path}:{line}:{column or '?'}  {detail}")

    try:
        ir = compile_source(source, source_text=original, project=project, include_dirs=include_dirs,
                            strict_includes=strict, included_files=inputs, syntax_handler=syntax,
                            track_parse_matches=True, symbols=symbols, variables=variables, locations=locations,
                            blocks=blocks, parsed=instructions, declaration_types=declarations,
                            selected_overloads=overloads, warning_handler=warning, compact_ir=True)
    except (SourceError, NativeError) as error:
        lesson["error"] = str(error)
        if isinstance(error, SourceError) and error.path and Path(error.path) == source:
            lesson["focus"] = error.line
        return lesson

    lesson["ir"] = _instructions(ir, instructions, locations, symbols, source)
    lesson["types"] = [{"name": name, "line": line, "kinds": sorted(kinds)}
                       for (path, line, _, name), kinds in declarations.items() if Path(path) == source]
    lesson["calls"] = [{"line": line, "column": column, "targets": sorted(
        f"{Path(target).name}:{number}" for target, number, _ in targets)}
        for (path, line, column), targets in overloads.items() if Path(path) == source and targets]
    for scope, names in variables.items():
        for name, variable in names.items():
            lesson["layout"].append(dict(_layout(name, variable), scope=scope))
    for block in blocks:
        for name, variable in block.variables.items():
            lesson["layout"].append(dict(_layout(name, variable), scope=f"PC {block.start}–{block.end - 1}"))
    try:
        lowered = {}
        lesson["c"] = emit_c(ir, instructions=instructions, instruction_lines=lowered)
        for pc, lines in lowered.items():
            lesson["ir"][pc]["c"] = lines
    except NativeError as error:
        lesson["nativeError"] = str(error)
    if run:
        vm = recorder if recorder is not None else _Recorder(max_steps)
        lesson["vm"] = vm.replay(ir, instructions, symbols, variables, locations, blocks)
    return lesson


class _ClassroomRecorder(_Recorder):
    """Only bundled lessons can use a fixed input and the VM's cell copy operation."""

    def _blocked(self, name, args):
        if name == "IN" and self.streams[0].getvalue():
            return False
        if name == "HOST" and args[0] == HOST_SERVICE_IDS["array_move"]:
            return False
        return super()._blocked(name, args)


def _lesson_pair(topic, spec, max_steps, inputs):
    path = ROOT / "examples" / f"lesson_{spec.key}.y"
    text = read_utf8_source(path)
    if text.count(spec.before) != 1:
        raise ValueError(f"{path.name}: expected a single match for {spec.before!r}")
    focus = text.count("\n", 0, text.index(spec.before)) + 1

    def compile_example(code):
        recorder = _ClassroomRecorder(max_steps, stdin=spec.stdin)
        item = build_lesson(path, source_text=code, title=spec.title, focus=focus, run=True,
                            recorder=recorder, inputs=inputs)
        for part in (item, item.get("vm", {})):
            if part.get("error"):
                part["error"] = part["error"].replace(str(path), path.name)
        return item

    original = compile_example(text)
    variant = compile_example(text.replace(spec.before, spec.after, 1))
    if spec.algorithm:
        trace = spec.algorithm
        for item in (original, variant):
            markers = [i for i, line in enumerate(item["source"].splitlines(), 1) if trace.anchor in line]
            if len(markers) != 1:
                raise ValueError(f"{path.name}: expected one line matching {trace.anchor!r}")
            pc = next((i for i, row in enumerate(item["ir"]) if row.get("entry")
                       and row["line"] == markers[0] and row["code"].startswith(trace.opcode)), None)
            if pc is None:
                raise ValueError(f"{path.name}: cannot locate algorithm step at line {markers[0]}")
            item["algorithm"] = dict(trace._asdict(), key=spec.key, pc=pc)
    if spec.failure:
        phase, expected = spec.failure
        error = variant.get("error") if phase == "compile" else variant.get("vm", {}).get("error")
        if error and expected in error:
            variant["expectedError"] = phase
        elif not variant.get("vm", {}).get("stopped"):
            raise ValueError(f"{path.name}: expected {phase} diagnostic {expected!r}, got {error!r}")
    original.update(key=spec.key, topic=topic, experiment=spec.experiment, variant=variant,
                    hint=spec.hint, question=spec.question, answer=spec.answer, stage=spec.stage,
                    stdin=spec.stdin, before=spec.before, after=spec.after)
    return original


def bundled_lessons(max_steps, inputs):
    from .lessons import COURSE

    return [_lesson_pair(topic, spec, max_steps, inputs) for topic, group in COURSE for spec in group]


def render(lessons, *, web_script="", web_style=""):
    def asset(extension):
        return Path(__file__).with_suffix(extension).read_text(encoding="utf-8")

    template, tree_style_hash, tree_script_hash, explain = viewer_template()
    style = asset(".css") + web_style
    viewer = explain + "\nconst treeTemplate = " + _script_json(template) + ";"
    script = asset(".js").replace("/* tree-viewer */", viewer, 1) + web_script
    data = _script_json(lessons)
    return Template(asset(".html")).substitute(style=style, script=script, data=data,
                                                tree_style_hash=tree_style_hash, tree_script_hash=tree_script_hash,
                                                workers="worker-src 'self';" if web_script else "",
                                                style_hash=_hash(style), script_hash=_hash(script))


def main(argv):
    parser = argparse.ArgumentParser(prog="yc learn", description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, help="Y source (default: all classroom lessons)")
    parser.add_argument("--run", action="store_true", help="execute the source in the teaching VM and save a replay")
    parser.add_argument("--max-steps", type=int, default=100000, help="maximum replay instructions, 1–100000")
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("--build-profile", metavar="NAME", help="use a project profile")
    parser.add_argument("-I", "--include-dir", action="append", type=Path, default=[])
    parser.add_argument("--strict-includes", action="store_true")
    parser.add_argument("-o", "--output", type=Path, help="standalone HTML file")
    args = parser.parse_args(argv)
    if not 1 <= args.max_steps <= 100000:
        parser.error("--max-steps must be between 1 and 100000")
    try:
        source = args.source
        inputs = {ROOT / "src/frontend/grammar.txt"}
        if source or args.project:
            manifest = manifest_path(args.project) if args.project else find_project(source)
            if args.build_profile and not manifest:
                parser.error("--build-profile requires a yproject.toml")
            project = load_project(manifest, profile=args.build_profile) if manifest else None
            if project:
                inputs.add(manifest)
                source = source or project.source
            if not source:
                parser.error("choose a Y source file or set project.source in yproject.toml")
            inputs.add(source)
            includes = [path.resolve() for path in args.include_dir]
            if project:
                includes.extend(project.include_dirs)
            lessons = [build_lesson(source, run=args.run, max_steps=args.max_steps, project=project,
                                    include_dirs=includes, strict=args.strict_includes or bool(project and project.strict_includes),
                                    inputs=inputs)]
        else:
            if args.build_profile or args.include_dir or args.strict_includes:
                parser.error("choose a source file or --project to use project and include options")
            lessons = bundled_lessons(args.max_steps, inputs)
        output = (args.output or Path("output") / (f"{source.stem}.learn.html" if source else "learn.html")).resolve()
        if output.suffix.lower() not in (".htm", ".html"):
            raise ValueError("the lesson output must have an .html or .htm extension")
        for path in inputs:
            check_output(Path(path), output)
        _write_report(output, render(lessons))
        print(output)
        for lesson in lessons + [entry["variant"] for entry in lessons if "variant" in entry]:
            vm = lesson.get("vm", {})
            problem = lesson.get("error") or vm.get("error") or vm.get("stopped")
            if problem and not lesson.get("expectedError"):
                print(problem, file=sys.stderr)
                return 1
        return 0
    except (OSError, NativeError, ValueError, RecursionError) as error:
        print(f"yc learn: {error}", file=sys.stderr)
        return 1
