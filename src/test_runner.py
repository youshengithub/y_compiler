"""Run project tests through the normal Y compiler and runtime."""

import argparse
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from fnmatch import fnmatchcase
from functools import partial
import json
from math import isfinite
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryFile
from threading import Event
from time import monotonic, sleep
import tomllib
from xml.etree import ElementTree

from .cli import ROOT, check_output, save_ir
from .artifacts import portable_path, work_directory
from .library_manager import LOCK_NAME
from .native import NativeError, _TEST_COMPILER_SESSION, _WAIT_UNREAPED, _run_toolchain, _stop_process_group, _wait_unreaped
from .project import find_project, load_project, manifest_path


_STREAMS = ("stdin", "stdout", "stderr")
_FIXTURE_KEYS = tuple(f"{stream}_file" for stream in _STREAMS)
_KEYS = {"source", "target", *_STREAMS, *_FIXTURE_KEYS, "args", "status", "timeout"}
_WATCH_SUFFIXES = {".y", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inc", ".inl"}
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _fixture_path(root, name, key):
    path = (root / portable_path(name, label=key)).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{key} must stay inside the test project")
    return path


def _decode_stream(data, *, errors="replace"):
    return data.decode("utf-8", errors=errors).replace("\r\n", "\n").replace("\r", "\n")


def _first_difference(expected, actual):
    return next((index for index, (left, right) in enumerate(zip(expected, actual)) if left != right),
                min(len(expected), len(actual)))


def _binary_difference(stream, expected, actual):
    offset = _first_difference(expected, actual)
    return (f"{stream} differs at byte {offset}: expected {expected[offset:offset+16]!r} "
            f"({len(expected)} bytes total), got {actual[offset:offset+16]!r} ({len(actual)} bytes total)")


def _text_difference(stream, expected, actual):
    if max(len(expected), len(actual)) <= 240:
        return f"{stream} expected {expected!r}, got {actual!r}"
    offset = _first_difference(expected, actual)
    line = expected.count("\n", 0, offset) + 1
    line_start = expected.rfind("\n", 0, offset) + 1
    context = slice(max(line_start, offset - 16), offset + 16)
    return (f"{stream} differs at line {line}, column {offset - line_start + 1}: "
            f"expected {expected[context]!r}, got {actual[context]!r}")


def _run_test_step(arguments, *, cwd, stdin, timeout, cancelled):
    if os.name == "nt":
        from .windows_job import run_test_step

        return run_test_step(arguments, cwd=cwd, stdin=stdin, timeout=timeout, cancelled=cancelled)
    return _run_toolchain(arguments, cwd=cwd, stdin=stdin, timeout=timeout, cancelled=cancelled)


def _compile_case(command, cwd, target, timeout, cancelled):
    if target != "native" or not _WAIT_UNREAPED:
        return _run_test_step(command, cwd=cwd, stdin=subprocess.DEVNULL, timeout=timeout, cancelled=cancelled)
    environment = os.environ | {_TEST_COMPILER_SESSION: str(os.getpid())}
    with TemporaryFile() as stdout, TemporaryFile() as stderr, subprocess.Popen(
        command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
        env=environment, start_new_session=True,
    ) as process:
        deadline = monotonic() + timeout

        def check_timeout():
            if cancelled is not None and cancelled.is_set():
                raise KeyboardInterrupt
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            return remaining

        try:
            state = _wait_unreaped(process.pid, check_timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt, OSError):
            _stop_process_group(process.pid)
            raise
        # A failed compiler may leave a child behind. Keep the group leader unreaped
        # until cleanup so its PID cannot be reused by an unrelated process group.
        if state.si_code != os.CLD_EXITED or state.si_status:
            _stop_process_group(process.pid)
        status = process.wait()
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(command, status, stdout.read(), stderr.read())


def _execute(manifest, name, case, profile, locked, output, target_override=None, *, cwd=None, cc=None,
             coverage=None, vm_libraries=(), report_inputs=False, cancelled=None):
    if not isinstance(case, dict) or case.keys() - _KEYS:
        raise ValueError(f"tests.{name} has unknown or invalid settings")
    source = case.get("source")
    if not isinstance(source, str) or not source:
        raise ValueError(f"tests.{name}.source must be a source path")
    target = case.get("target", "vm")
    if target not in ("vm", "native", "both"):
        raise ValueError(f"tests.{name}.target must be vm, native, or both")
    target = target_override or target
    timeout = case.get("timeout", 60)
    if type(timeout) not in {int, float} or not 0 < timeout or not isfinite(timeout):
        raise ValueError(f"tests.{name}.timeout must be positive and finite")
    args = case.get("args", [])
    if not isinstance(args, list) or any(not isinstance(argument, str) for argument in args):
        raise ValueError(f"tests.{name}.args must be a list of strings")
    status = case.get("status", 0)
    if type(status) is not int or not 0 <= status <= 255:
        raise ValueError(f"tests.{name}.status must be an integer in 0..255")
    cwd = (manifest.parent if cwd is None else cwd).resolve()
    fixtures = {}
    for stream, key in zip(_STREAMS, _FIXTURE_KEYS):
        if stream in case and not isinstance(case[stream], str):
            raise ValueError(f"tests.{name}.{stream} must be a string")
        if key in case:
            if stream in case:
                raise ValueError(f"tests.{name} specifies both {stream} and {key}")
            path = _fixture_path(cwd, case[key], key)
            try:
                fixtures[stream] = path.read_bytes()
            except OSError as error:
                raise ValueError(f"tests.{name}.{key} could not read {case[key]!r}: {error}") from error
    backends = ("vm", "native") if target == "both" else (target,)
    failures = []
    for backend in backends:
        try:
            diagnostics = _execute_backend(manifest, profile, locked, output, cwd, cc, backend, timeout, case, fixtures,
                                           coverage=coverage, vm_libraries=vm_libraries, report_inputs=report_inputs,
                                           cancelled=cancelled)
        except OSError as error:
            diagnostics = [str(error)]
        failures.extend(f"{backend}: {diagnostic}" if target == "both" else diagnostic for diagnostic in diagnostics)
    return failures


def _execute_backend(manifest, profile, locked, output, cwd, cc, target, timeout, case, fixtures, *, coverage=None,
                     vm_libraries=(), report_inputs=False, cancelled=None):
    if cancelled is not None and cancelled.is_set():
        raise KeyboardInterrupt
    driver = ([str(ROOT / "main.py")] if __package__ == "src" else
              ["-m", __package__.rpartition(".")[0] + ".main"])
    compiler = [sys.executable, *driver]
    command = [*compiler, str(cwd / case["source"])]
    if manifest is not None:
        command.extend(("--project", str(manifest)))
    if profile is not None:
        command.extend(("--build-profile", profile))
    if locked:
        command.append("--locked")
    if report_inputs:
        command.extend(("--source-dependencies", str(output / f"{target}-sources.json")))
    if target == "vm":
        artifact = output / "test.ir"
        command.extend(("--target", "ir", "--source-locations", "-o", str(artifact)))
        if not os.environ.get("Y_CACHE_DIR"):
            command.extend(("--cache-dir", str(output.parent / "ir-cache")))
        run = [*compiler, "--from-ir", str(artifact), "--target", "vm",
               *(f"--arg={argument}" for argument in case.get("args", ()))]
        run.extend(f"--vm-library={library}" for library in vm_libraries)
        if coverage is not None:
            run.extend(("--coverage", str(coverage)))
    else:
        artifact = output / ("test.exe" if os.name == "nt" else "test")
        command.extend(("--target", "native", "-o", str(artifact)))
        if cc is not None:
            command.extend(("--cc", cc))
        run = [str(artifact), *case.get("args", ())]
    start = monotonic()
    try:
        prepared = _compile_case(command, cwd, target, timeout, cancelled)
    except subprocess.TimeoutExpired:
        return [f"compilation timed out after {timeout:g} seconds"]
    if prepared.returncode:
        return [f"compilation failed with exit status {prepared.returncode}", _decode_stream(prepared.stderr).strip()[-1200:]]
    remaining = timeout - (monotonic() - start)
    if remaining <= 0:
        return [f"test timed out after {timeout:g} seconds"]
    try:
        data = fixtures["stdin"] if "stdin" in fixtures else case.get("stdin", "").encode("utf-8", errors="replace")
        completed = _run_test_step(run, cwd=cwd, stdin=data, timeout=remaining, cancelled=cancelled)
    except subprocess.TimeoutExpired:
        return [f"timed out after {timeout:g} seconds"]
    failures = []
    if target == "vm" and coverage is not None and not coverage.is_file():
        failures.append("the VM did not write a coverage report")
    status = case.get("status", 0)
    if completed.returncode != status:
        failures.append(f"expected exit status {status}, got {completed.returncode}")
        if completed.stderr and not case.get("stderr") and "stderr" not in fixtures:
            diagnostic = _decode_stream(completed.stderr)
            if "stderr" not in case or len(diagnostic) > 240:
                failures.append(diagnostic.strip()[-1200:])
    for stream in ("stdout", "stderr"):
        data = getattr(completed, stream)
        if stream in fixtures:
            if data != fixtures[stream]:
                failures.append(_binary_difference(stream, fixtures[stream], data))
        elif stream in case:
            try:
                actual = _decode_stream(data, errors="strict")
            except UnicodeDecodeError as error:
                failures.append(f"{stream} is not valid UTF-8 at byte {error.start}; "
                                f"use {stream}_file for binary output")
            else:
                if actual != case[stream]:
                    failures.append(_text_difference(stream, case[stream], actual))
    return failures


_DOC_EXAMPLE = re.compile(r"^\s*%\s*yc-doctest:\s*(.+?)\s*=>\s*(.+?)\s*$")


def _interruptible_result(future):
    while not future.done():
        # Older Windows Python versions cannot interrupt an indefinite
        # threading wait with Ctrl+C.
        wait((future,), timeout=0.1)
    return future.result()


@contextmanager
def _case_results(cases, jobs, run):
    count = min(jobs, len(cases))
    indexed = enumerate(cases)
    if count <= 1:
        yield map(run, indexed)
        return
    cancelled = Event()
    with ThreadPoolExecutor(max_workers=count) as executor:
        try:
            run_case = partial(run, cancelled=cancelled)
            scheduled = [executor.submit(run_case, entry) for entry in indexed]
            yield map(_interruptible_result, scheduled)
        except KeyboardInterrupt:
            cancelled.set()
            executor.shutdown(wait=True, cancel_futures=True)
            raise


def doctest_main(argv):
    parser = argparse.ArgumentParser(prog="yc doctest",
                                     description="Run marked handbook examples and check their recorded output")
    parser.add_argument("root", type=Path, nargs="?", default=Path("manual book"))
    parser.add_argument("--target", choices=("vm", "native", "both"), default="vm")
    parser.add_argument("--cc")
    parser.add_argument("--timeout", type=float, default=60, metavar="SECONDS",
                        help="maximum time per example and backend, including compilation")
    parser.add_argument("--match", action="append", default=[], metavar="PATTERN",
                        help="select examples by relative source path (may be repeated)")
    parser.add_argument("--list", action="store_true", help="list selected examples without running them")
    parser.add_argument("--jobs", type=int, default=1, metavar="N",
                        help="run up to N independent examples in parallel")
    parser.add_argument("--work-dir", type=Path, default=Path("output"))
    args = parser.parse_args(argv)
    if not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be positive and finite")
    if args.jobs < 1:
        parser.error("--jobs requires a positive number")
    root = args.root.resolve()
    cases = {}
    try:
        for document in sorted(root.rglob("*.tex")):
            for line_number, line in enumerate(document.read_text(encoding="utf-8-sig").splitlines(), 1):
                found = _DOC_EXAMPLE.fullmatch(line)
                if found is None:
                    continue
                source, record = (root / portable_path(name, label="doctest path") for name in found.groups())
                if not source.resolve().is_relative_to(root) or not record.resolve().is_relative_to(root):
                    raise ValueError(f"{document}:{line_number}: doctest paths must stay inside the handbook")
                if source.suffix != ".y" or record.suffix != ".txt" or source in cases:
                    raise ValueError(f"{document}:{line_number}: expected a unique .y example and its .txt record")
                cases[source] = record
        if not cases:
            raise ValueError(f"no marked examples under {root}")
        selected = [(source.relative_to(root).as_posix(), record) for source, record in cases.items()]
        if args.match:
            selected = [(name, record) for name, record in selected
                        if any(fnmatchcase(name, pattern) for pattern in args.match)]
            if not selected:
                raise ValueError("no marked examples match " + ", ".join(map(repr, args.match)))
        if args.list:
            for name, _ in selected:
                print(name)
            return 0
        examples = [(name, record.read_text(encoding="utf-8-sig")) for name, record in selected]
        args.work_dir.mkdir(parents=True, exist_ok=True)
        failed = 0
        with work_directory("yc-doctest-", parent=args.work_dir) as staging:
            def run(entry, *, cancelled=None):
                index, (name, expected) = entry
                output = staging / str(index)
                output.mkdir()
                case = {"source": name, "stdout": expected, "stderr": "",
                        "target": args.target, "timeout": args.timeout}
                failures = _execute(None, name, case, None, False, output, cwd=root,
                                    cc=args.cc, cancelled=cancelled)
                return name, failures

            with _case_results(examples, args.jobs, run) as results:
                for name, failures in results:
                    print(f"{'FAIL' if failures else 'PASS'} {name}", flush=True)
                    for failure in failures:
                        print(f"  {failure}")
                    failed += bool(failures)
        print(f"{len(examples) - failed}/{len(examples)} examples passed")
        return int(failed != 0)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        print(f"yc doctest: {error}", file=sys.stderr)
        return 1


def _select(manifest, args):
    project = load_project(manifest, profile=args.build_profile)
    document = tomllib.loads(manifest.read_text(encoding="utf-8-sig"))
    cases = document.get("tests", {})
    if not isinstance(cases, dict):
        raise ValueError("tests must be a table")
    if project.source is not None:
        default = {"source": str(project.source)}
        cases = {name: default | case if isinstance(case, dict) else case for name, case in cases.items()}
    reports = [path for path in (args.junit, args.coverage) if path is not None]
    if reports:
        _, protected = _watch_inputs(manifest, project, cases.items())
        protected.update((manifest, manifest.parent / LOCK_NAME, *args.vm_library))
        if project.source is not None:
            protected.add(project.source)
        for report in reports:
            label = "JUnit" if report == args.junit else "coverage"
            for path in protected:
                try:
                    check_output(path, report)
                except NativeError as error:
                    raise ValueError(f"{label} report would overwrite a project input: {path}") from error
        if len(reports) == 2:
            try:
                check_output(*reports)
            except NativeError as error:
                raise ValueError("JUnit and coverage reports need different output paths") from error
    selected = [(name, case) for name, case in cases.items() if not args.names or (
        name in args.names if args.exact else any(fnmatchcase(name, pattern) for pattern in args.names)
    )]
    if not selected and not args.describe:
        raise ValueError("no matching tests in yproject.toml")
    vm_option = "--coverage" if args.coverage is not None else "--vm-library" if args.vm_library else None
    if vm_option and not any(
            (args.target or case.get("target", "vm")) in ("vm", "both")
            for _, case in selected if isinstance(case, dict)):
        raise ValueError(f"{vm_option} requires at least one VM test")
    return project, selected


def _write_junit(output, manifest, results):
    project = _INVALID_XML.sub("\ufffd", manifest.parent.name)
    failures = sum(not result["passed"] for result in results)
    suite = ElementTree.Element("testsuite", name=project, tests=str(len(results)), failures=str(failures),
                                errors="0", skipped="0")
    for result in results:
        name = _INVALID_XML.sub("\ufffd", result["name"])
        case = ElementTree.SubElement(suite, "testcase", name=name, classname=project)
        if result["failures"]:
            details = [_INVALID_XML.sub("\ufffd", line) for line in result["failures"]]
            ElementTree.SubElement(case, "failure", message=details[0]).text = "\n".join(details)
    ElementTree.indent(suite)
    save_ir(output, ElementTree.tostring(suite, encoding="unicode", xml_declaration=True) + "\n", newline="\n")


def _run_round(manifest, selected, args, *, watch_sources=None):
    if args.describe:
        items = []
        for name, case in selected:
            settings = case if isinstance(case, dict) else {}
            source = settings.get("source")
            target = settings.get("target", "vm")
            items.append({"name": name,
                          "source": str((manifest.parent / source).resolve()) if isinstance(source, str) and source else None,
                          "target": target if isinstance(target, str) else None})
        print(json.dumps(items, ensure_ascii=True))
        return 0
    if args.list:
        names = [name for name, _ in selected]
        print(json.dumps(names, ensure_ascii=True) if args.json else "\n".join(names))
        return 0
    reports = [(label, path) for label, path in (("JUnit", args.junit), ("coverage", args.coverage)) if path is not None]
    with work_directory("yc-project-tests-") as staging:
        def run(entry, *, cancelled=None):
            index, (name, case) = entry
            try:
                output = staging / str(index)
                output.mkdir()
                coverage = output / "coverage.info" if args.coverage is not None else None
                failures = _execute(manifest, name, case, args.build_profile, args.locked, output, args.target,
                                    coverage=coverage, vm_libraries=args.vm_library,
                                    report_inputs=bool(reports) or watch_sources is not None,
                                    cancelled=cancelled)
            except (OSError, OverflowError, ValueError) as error:
                failures = [str(error)]
            return {"name": name, "passed": not failures, "failures": failures}

        with _case_results(selected, args.jobs, run) as pending:
            results = list(pending)
        if reports or watch_sources is not None:
            paths = set()
            for artifact in staging.glob("*/*-sources.json"):
                paths.update(map(Path, json.loads(artifact.read_text(encoding="utf-8"))))
            if watch_sources is not None:
                # Record new inputs before emitting the result. A user may edit a
                # dependency immediately after seeing the first completed round.
                watch_sources.update(_watch_file_states(paths))
            if args.coverage is not None:
                from .line_coverage import merge_reports

                coverage, covered_paths = merge_reports(sorted(staging.glob("*/coverage.info")))
                paths.update(map(Path, covered_paths))
            for label, report in reports:
                for path in sorted(paths):
                    try:
                        check_output(path, report)
                    except NativeError as error:
                        raise ValueError(f"{label} report would overwrite an included source: {path}") from error
            if args.coverage is not None:
                save_ir(args.coverage, coverage, newline="\n")
    if args.junit is not None:
        _write_junit(args.junit, manifest, results)
    if args.json:
        print(json.dumps(results, ensure_ascii=True), flush=True)
    else:
        for result in results:
            print(f"{'PASS' if result['passed'] else 'FAIL'} {result['name']}")
            for failure in result["failures"]:
                print(f"  {failure}")
        sys.stdout.flush()
    return int(any(not result["passed"] for result in results))


def _test_input_paths(root, case):
    if not isinstance(case, dict):
        return
    if isinstance(source := case.get("source"), str) and source:
        yield (root / source).resolve()
    for key in _FIXTURE_KEYS:
        if key in case:
            try:
                yield _fixture_path(root, case[key], key)
            except (OSError, ValueError):
                pass


def _watch_inputs(manifest, project, selected):
    directories = set(project.include_dirs)
    files = {*project.modules.values(), *project.binding_files, *project.assets.values()}
    if project.source is not None:
        files.add(project.source)
    for library in project.libraries:
        files.add(library.manifest)
        files.update(library.modules.values())
        files.update(library.binding_files)
    for options in (project.native_options, *project.native_targets.values()):
        directories.update(options.get("native_include_dir", ()))
        for name in ("native_source", "native_c_header", "native_cpp_header", "native_lib", "native_runtime_library"):
            files.update(path for item in options.get(name, ()) if (path := Path(item)).is_absolute())
    for _, case in selected:
        test_inputs = tuple(_test_input_paths(manifest.parent, case))
        files.update(test_inputs)
        if isinstance(case, dict) and isinstance(case.get("source"), str) and case["source"]:
            directories.add(test_inputs[0].parent)
    return directories, files


def _watch_snapshot(manifest, directories, files, outputs):
    observed = {manifest, manifest.parent / LOCK_NAME, *files}
    for folder in {manifest.parent, *directories}:
        for directory, children, entries in os.walk(folder):
            children[:] = [name for name in children if not name.startswith(".")
                           and name not in {"node_modules", "__pycache__"}]
            for entry in entries:
                path = Path(directory) / entry
                if path.suffix.lower() not in _WATCH_SUFFIXES or path in outputs:
                    continue
                if outputs:
                    with suppress(OSError, RuntimeError):
                        if path.is_symlink() and path.resolve() in outputs:
                            continue
                observed.add(path)
    return _watch_file_states(observed)


def _watch_file_states(paths):
    snapshot = {}
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            snapshot[path] = None
        else:
            snapshot[path] = stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
    return snapshot


def main(argv):
    parser = argparse.ArgumentParser(prog="yc test", description="Run tests from yproject.toml")
    parser.add_argument("names", nargs="*", help="test names or patterns")
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("--build-profile", metavar="NAME")
    parser.add_argument("--locked", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--exact", action="store_true", help="match test names literally")
    parser.add_argument("--junit", type=Path, metavar="PATH", help="write the test results as JUnit XML")
    parser.add_argument("--coverage", type=Path, metavar="PATH", help="merge VM source line coverage as LCOV")
    parser.add_argument("--vm-library", type=Path, action="append", default=[], metavar="FILE",
                        help="explicit local C library for the VM test runs (may be repeated)")
    parser.add_argument("--target", choices=("vm", "native", "both"), help="override the test runtime")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="list selected tests without running them")
    mode.add_argument("--describe", action="store_true", help="list test names, sources and runtimes as JSON")
    mode.add_argument("--watch", action="store_true", help="rerun the selected tests when inputs change")
    parser.add_argument("--jobs", type=int, default=1, metavar="N", help="run up to N independent tests in parallel")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs requires a positive number")
    if (args.list or args.describe) and args.junit is not None:
        parser.error("--junit requires running the tests")
    if (args.list or args.describe) and args.coverage is not None:
        parser.error("--coverage requires running the tests")
    if (args.list or args.describe) and args.vm_library:
        parser.error("--vm-library requires running the tests")
    args.vm_library = tuple(path.absolute() for path in args.vm_library)
    manifest = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
    if manifest is None:
        print("yc test: no yproject.toml found", file=sys.stderr)
        return 1
    directories, files = (), set()
    known_sources = set()
    try:
        report_paths = set()
        if args.watch:
            for report in (args.junit, args.coverage):
                if report is not None:
                    report_paths.update((report.absolute(), report.resolve()))
        outputs = report_paths
        while True:
            if args.watch and not args.json:
                print("Y tests running", flush=True)
            try:
                project, selected = _select(manifest, args)
                error = None
                if args.watch:
                    directories, files = _watch_inputs(manifest, project, selected)
                    outputs = report_paths if project.output is None else report_paths | {project.output}
            except (OSError, ValueError) as failure:
                error = failure
            watch_sources = None
            if args.watch:
                watch_sources = {}
                explicit_files = files.union(args.vm_library)
                snapshot = _watch_snapshot(manifest, directories, explicit_files, outputs)
                previous_sources = _watch_file_states(known_sources - outputs - snapshot.keys())
            if error is not None:
                print(f"yc test: {error}", file=sys.stderr)
                status = 1
            else:
                status = _run_round(manifest, selected, args, watch_sources=watch_sources)
            if not args.watch:
                return status
            # A successful round can drop inputs it no longer uses. Keep prior
            # inputs through a failure so that recreating a file can fix it.
            if status == 0:
                known_sources = set(watch_sources)
            else:
                known_sources.update(watch_sources)
            active_sources = known_sources - outputs
            for path in active_sources - snapshot.keys():
                snapshot[path] = previous_sources.get(path, watch_sources.get(path))
            watched_files = explicit_files.union(active_sources)
            if not args.json:
                print("Y tests waiting for changes", flush=True)
            while True:
                sleep(0.25)
                if _watch_snapshot(manifest, directories, watched_files, outputs) != snapshot:
                    break
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        print(f"yc test: {error}", file=sys.stderr)
        return 1
