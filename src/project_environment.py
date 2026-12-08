"""Create and select isolated, project-local installations of Y."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
from shutil import copyfile, copyfileobj, rmtree, which
import subprocess
import sys
import tomllib
from urllib.parse import unquote
from urllib.request import urlopen

from .artifacts import artifact_url, is_windows_reserved, new_work_directory, work_directory
from .cli import save_ir
from .native import cache_entry_lock
from .project import _project_options, find_project, manifest_path


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ENV_LOCK_NAME = "y.env.lock.json"
_LOCK_FIELDS = ("name", "python", "y", "wheelSha256")
_PYTHON_RELEASE = re.compile(r"(Python [0-9]+\.[0-9]+)\.[0-9]+")
_PYTHON_REQUEST = re.compile(r"([0-9]+\.[0-9]+)(\.[0-9]+)?")
_PIP_RELEASE = re.compile(r"pip ([0-9]+)\.([0-9]+)\b")


def _name(value):
    if not _NAME.fullmatch(value) or is_windows_reserved(value):
        raise ValueError("environment names use letters, digits, dashes and underscores")
    return value


def _interpreter(directory):
    return directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _wheel_hash(wheel):
    with wheel.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def _locked_wheel(directory, expected):
    directory = directory.resolve(strict=True)
    if not directory.is_dir():
        raise ValueError(f"wheel directory is not a directory: {directory}")
    for wheel in sorted(directory.glob("y_compiler-*.whl")):
        if wheel.is_file() and _wheel_hash(wheel) == expected["wheelSha256"]:
            return wheel
    raise ValueError(f"no Y compiler wheel in {directory} matches y.env.lock.json")


def _wheel_filename(url):
    origin = artifact_url(url, "a compiler wheel")
    filename = unquote(origin.path.rsplit("/", 1)[-1])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*\.whl", filename):
        raise ValueError("the compiler wheel URL must end with the original .whl filename")
    return filename


def _locked_python(version, minor):
    if not minor:
        return version
    match = _PYTHON_RELEASE.fullmatch(version)
    if match is None:
        raise ValueError(f"a Python minor-version lock requires a stable Python release, found {version}")
    return match[1]


def _locked_metadata(record, *, minor=False):
    metadata = {"format": 1, **{key: record[key] for key in _LOCK_FIELDS}}
    if minor:
        metadata.update(python=_locked_python(record["python"], minor), pythonPolicy="minor")
    return metadata


def _check_output(command, cwd, *, timeout=180):
    completed = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                               encoding="utf-8", errors="replace", timeout=timeout)
    if completed.returncode:
        raise ValueError((completed.stderr or completed.stdout).strip()[-1800:]
                         or f"command failed with status {completed.returncode}")
    return completed.stdout.strip()


def _python_version(executable, cwd):
    executable = str(Path(executable).resolve())
    return executable, _check_output([executable, "-I", "--version"], cwd, timeout=10)


def _wheel_installer(executable, cwd):
    candidates = (sys.executable, getattr(sys, "_base_executable", None), executable)
    for python in dict.fromkeys(filter(None, candidates)):
        try:
            version = _check_output([python, "-E", "-P", "-m", "pip", "--isolated", "--version"], cwd, timeout=10)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        release = _PIP_RELEASE.match(version)
        if release is not None and tuple(map(int, release.groups())) >= (22, 3):
            return python
    raise ValueError("environment creation requires pip 22.3 or newer in the current or base Python installation")


def _path_executable(name):
    if os.name == "nt":
        # An implicit search must not execute a copy shipped in the current project directory.
        for directory in os.get_exec_path():
            folder = Path(directory)
            if folder.is_absolute() and folder.name.casefold() != "windowsapps":
                executable = folder / f"{name}.exe"
                if executable.is_file():
                    return str(executable)
        return None
    return which(name, path=os.pathsep.join(item for item in os.get_exec_path() if Path(item).is_absolute()))


def _python_candidates(version, minor, cwd):
    for name in (f"python{version}", f"python{minor}", "python3", "python"):
        if executable := _path_executable(name):
            yield executable
    if uv := _path_executable("uv"):
        try:
            executable = _check_output([uv, "--no-config", "python", "find", "--offline", "--no-python-downloads", version],
                                       cwd, timeout=10)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return
        if Path(executable).is_absolute() and Path(executable).is_file():
            yield executable


def _select_python(request, expected, cwd):
    locked_release = expected["python"].removeprefix("Python ") if expected else None
    release = request if request is not None else locked_release
    wanted = _PYTHON_REQUEST.fullmatch(release or "")
    if request is not None and wanted is None:
        if (executable := which(request)) is None or Path(executable).parent.name.casefold() == "windowsapps":
            raise ValueError(f"Python interpreter {request!r} was not found")
        return _python_version(executable, cwd)
    default = _python_version(sys.executable, cwd)
    if wanted is None:
        return default

    locked = _PYTHON_REQUEST.fullmatch(locked_release or "")
    if wanted[2] is None and locked is not None and locked[2] is not None and wanted[1] == locked[1]:
        release, wanted = locked_release, locked
    required = f"Python {release}"
    minor = wanted[2] is None

    def matches(version):
        if not minor:
            return version == required
        parsed = _PYTHON_RELEASE.fullmatch(version)
        return parsed is not None and parsed[1] == required

    seen = {default[0]}
    if matches(default[1]):
        return default
    for candidate in _python_candidates(release, wanted[1], cwd):
        path = str(Path(candidate).resolve())
        if path in seen:
            continue
        seen.add(path)
        try:
            executable, version = _python_version(path, cwd)
            if matches(version):
                return executable, version
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    if request is not None:
        raise ValueError(f"Python {request} was not found locally; provide an interpreter path with --python")
    return default


def _installed_y(interpreter, cwd):
    installed = _check_output([str(interpreter), "-I", "-m", "ycompiler.main", "--version"], cwd)
    if not installed.startswith("y_compiler "):
        raise ValueError("the installed wheel did not report a Y compiler version")
    return installed.removeprefix("y_compiler ")


class ProjectEnvironments:
    def __init__(self, project):
        self.project = project
        self.root = project.parent / ".y" / "environments"
        if self.root != self.root.resolve():
            raise ValueError("environment storage must be inside the project without linked directories")
        self.active_file = self.root / "active"
        self.lock_file = project.parent / ENV_LOCK_NAME

    def active(self):
        if self.active_file != self.active_file.resolve():
            raise ValueError("the active environment selector must be a regular local file")
        if self.active_file.is_file():
            return _name(self.active_file.read_text(encoding="utf-8").strip())
        return None

    def record(self, name):
        settings = self.root / f"{_name(name)}.json"
        if settings != settings.resolve():
            raise ValueError(f"environment {name!r} must have local metadata")
        if not settings.is_file():
            raise ValueError(f"environment {name!r} does not exist")
        document = json.loads(settings.read_text(encoding="utf-8"))
        if (not isinstance(document, dict) or document.get("name") != name or document.get("format") != 1
                or any(not isinstance(document.get(key), str) or not document[key]
                       for key in ("directory", "basePython", *_LOCK_FIELDS))
                or not re.fullmatch(r"[a-f0-9]{64}", document["wheelSha256"])):
            raise ValueError(f"invalid environment metadata in {settings.name}")
        folder = self.root / document["directory"]
        if folder.parent != self.root or folder != folder.resolve() or not _interpreter(folder).is_file():
            raise ValueError(f"environment {name!r} has no intact local interpreter")
        return document, _interpreter(folder)

    def select(self, name):
        if self.active_file != self.active_file.resolve():
            raise ValueError("the active environment selector must be a regular local file")
        if name is None:
            self.active_file.unlink(missing_ok=True)
        else:
            self.record(name)
            save_ir(self.active_file, name + "\n")

    def info(self, name, active):
        record, interpreter = self.record(name)
        return {**record, "interpreter": str(interpreter), "active": name == active}

    def locked(self):
        if self.lock_file != self.lock_file.resolve():
            raise ValueError("the Y environment lock must be a regular local file")
        if not self.lock_file.is_file():
            raise ValueError("no y.env.lock.json found; run yc env lock")
        record = json.loads(self.lock_file.read_text(encoding="utf-8"))
        fields = {"format", *_LOCK_FIELDS}
        if (not isinstance(record, dict) or record.keys() - {"pythonPolicy"} != fields or record["format"] != 1
                or any(not isinstance(record[key], str) or not record[key] for key in _LOCK_FIELDS)
                or not re.fullmatch(r"[a-f0-9]{64}", record["wheelSha256"])
                or ("pythonPolicy" in record and (record["pythonPolicy"] != "minor"
                    or not re.fullmatch(r"Python [0-9]+\.[0-9]+", record["python"])))):
            raise ValueError("invalid y.env.lock.json")
        _name(record["name"])
        return record

    def lock(self, name=None, *, minor=False):
        name = name or self.active()
        if name is None:
            raise ValueError("no active Y environment; run yc env create or yc env use")
        record, _ = self.record(name)
        if self.lock_file != self.lock_file.resolve():
            raise ValueError("the Y environment lock must be a regular local file")
        save_ir(self.lock_file, json.dumps(_locked_metadata(record, minor=minor), indent=2, ensure_ascii=True) + "\n")

    def check(self):
        expected = self.locked()
        if self.active() != expected["name"]:
            raise ValueError(f"the active environment must be {expected['name']!r}; run yc env sync")
        self.verify_record(expected)

    def verify_record(self, expected):
        record, interpreter = self.record(expected["name"])
        self.verify_installation(expected, record, interpreter)
        return record

    def verify_installation(self, expected, record, interpreter):
        if _locked_metadata(record, minor="pythonPolicy" in expected) != expected:
            raise ValueError("the installed Y environment does not match y.env.lock.json")
        self.verify_versions(expected, interpreter)

    def verify_versions(self, expected, interpreter):
        cwd = self.project.parent
        python = _check_output([str(interpreter), "-I", "--version"], cwd)
        if _locked_python(python, "pythonPolicy" in expected) != expected["python"] or _installed_y(interpreter, cwd) != expected["y"]:
            raise ValueError("the installed Python or Y version does not match y.env.lock.json")

    def create(self, name, wheel, python, *, expected=None):
        name = _name(name)
        wheel = wheel.resolve(strict=True)
        if wheel.suffix.lower() != ".whl" or not wheel.is_file():
            raise ValueError("environment creation requires a Y compiler wheel")
        checksum = _wheel_hash(wheel)
        if expected is not None and checksum != expected["wheelSha256"]:
            raise ValueError("the wheel SHA-256 does not match y.env.lock.json")
        executable, version = _select_python(python, expected, self.project.parent)
        minor = expected is not None and "pythonPolicy" in expected
        if expected is not None and _locked_python(version, minor) != expected["python"]:
            raise ValueError(f"y.env.lock.json requires {expected['python']}, found {version}")
        selection = {"wheelSha256": checksum, "basePython": executable, "python": version}
        self.root.mkdir(parents=True, exist_ok=True)
        settings = self.root / f"{name}.json"
        if settings != settings.resolve():
            raise ValueError(f"environment {name!r} must have local metadata")
        with cache_entry_lock(settings):
            reusable = False
            if settings.is_file():
                try:
                    existing, installed_python = self.record(name)
                    if any(existing.get(key) != value for key, value in selection.items()):
                        raise ValueError(f"environment {name!r} already uses a different wheel or Python")
                    if expected is not None:
                        if _locked_metadata(existing, minor=minor) != expected:
                            raise ValueError(f"environment {name!r} does not match y.env.lock.json")
                        self.verify_versions(expected, installed_python)
                    reusable = True
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    if expected is None:
                        raise
            if not reusable:
                installer = _wheel_installer(executable, self.project.parent)
                # A virtual environment keeps absolute paths internally. Publish its record once it works.
                directory = new_work_directory(f"{name}-", self.root)
                interpreter = _interpreter(directory)
                published = False
                try:
                    staged_wheel = directory / wheel.name
                    copyfile(wheel, staged_wheel)
                    if _wheel_hash(staged_wheel) != checksum:
                        raise ValueError("the Y compiler wheel changed during installation")
                    _check_output([executable, "-I", "-m", "venv", "--without-pip", str(directory)], self.project.parent)
                    _check_output([installer, "-E", "-P", "-m", "pip", "--isolated", "--python", str(directory),
                                   "install", "--ignore-installed", "--no-index", "--no-deps", "--no-input",
                                   "--disable-pip-version-check",
                                   str(staged_wheel)], self.project.parent)
                    staged_wheel.unlink()
                    installed = _installed_y(interpreter, self.project.parent)
                    record = {"format": 1, "name": name, "directory": directory.name,
                              "y": installed, **selection}
                    if expected is not None and _locked_metadata(record, minor=minor) != expected:
                        raise ValueError("the installed Y compiler does not match y.env.lock.json")
                    if expected is not None and self.locked() != expected:
                        raise ValueError("y.env.lock.json changed during installation")
                    if settings != settings.resolve():
                        raise ValueError(f"environment {name!r} must have local metadata")
                    save_ir(settings, json.dumps(record, indent=2, ensure_ascii=True) + "\n")
                    published = True
                finally:
                    if not published and directory.resolve().parent == self.root:
                        rmtree(directory, ignore_errors=True)
            self.select(name)
        return self.record(name)[0]

    def listed(self):
        active = self.active()
        return [self.info(settings.stem, active) for settings in sorted(self.root.glob("*.json"))]

    def sync(self, wheel=None, wheel_dir=None, python=None, wheel_url=None):
        expected = self.locked()
        filename = _wheel_filename(wheel_url) if wheel_url is not None else None
        if wheel_dir is not None:
            wheel = _locked_wheel(wheel_dir, expected)
        if wheel is not None:
            return self.create(expected["name"], wheel, python, expected=expected)
        failure = None
        if python is None:
            try:
                record = self.verify_record(expected)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                failure = error
            else:
                self.select(expected["name"])
                return record
        if wheel_url is None:
            document = tomllib.loads(self.project.read_text(encoding="utf-8-sig"))
            wheel_url = _project_options(self.project, document).wheel_url
        if wheel_url is None:
            if failure is None:
                raise ValueError("--python requires --wheel, --wheel-dir, --wheel-url or a project registry.wheel_url")
            raise ValueError(f"{failure}. Provide the locked wheel with --wheel, --wheel-dir or --wheel-url.") from failure
        filename = filename or _wheel_filename(wheel_url)
        with work_directory(".yc-environment-download-", parent=self.project.parent) as folder:
            downloaded = folder / filename
            with urlopen(wheel_url, timeout=30) as source, downloaded.open("xb") as target:
                copyfileobj(source, target)
            return self.create(expected["name"], downloaded, python, expected=expected)

    def run(self, name, arguments, *, locked=False):
        name = name or self.active()
        if name is None:
            raise ValueError("no active Y environment; run yc env create or yc env use")
        record, interpreter = self.record(name)
        if locked:
            self.verify_installation(self.locked(), record, interpreter)
        environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONHOME", "PYTHONPATH"}}
        environment["VIRTUAL_ENV"] = str(interpreter.parent.parent)
        environment["PATH"] = os.pathsep.join((str(interpreter.parent), environment.get("PATH", os.defpath)))
        return subprocess.call([str(interpreter), "-I", "-m", "ycompiler.main", *arguments],
                               cwd=self.project.parent, env=environment)


def add_environment_sync_arguments(parser):
    wheel_source = parser.add_mutually_exclusive_group()
    wheel_source.add_argument("--wheel", type=Path, help="rebuild from this local Y compiler wheel")
    wheel_source.add_argument("--wheel-dir", type=Path, help="find the locked wheel in a local release directory")
    wheel_source.add_argument("--wheel-url", help="download a compiler wheel to verify against y.env.lock.json")
    parser.add_argument("--python", help="installed Python executable or version for a rebuild")


def main(argv):
    parser = argparse.ArgumentParser(prog="yc env", description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", type=Path, help="project directory or yproject.toml")
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("create", parents=[common], help="install a wheel in a project environment")
    create.add_argument("name")
    create.add_argument("--wheel", type=Path, required=True)
    create.add_argument("--python", help="installed Python executable or version")
    use = commands.add_parser("use", parents=[common], help="select an installed environment")
    use_selection = use.add_mutually_exclusive_group(required=True)
    use_selection.add_argument("name", nargs="?")
    use_selection.add_argument("--default", action="store_true", help="use the configured compiler")
    lock = commands.add_parser("lock", parents=[common], help="write a portable lock for an installed environment")
    lock.add_argument("--name", help="pin this environment instead of the active one")
    lock.add_argument("--python-minor", action="store_true", help="allow stable Python releases with the same major and minor version")
    sync = commands.add_parser("sync", parents=[common], help="install and select the locked environment")
    add_environment_sync_arguments(sync)
    commands.add_parser("check", parents=[common], help="verify the active selection against the environment lock")
    listing = commands.add_parser("list", parents=[common], help="list installed project environments")
    listing.add_argument("--json", action="store_true")
    current = commands.add_parser("current", parents=[common], help="show the active environment and interpreter")
    current.add_argument("--json", action="store_true")
    run = commands.add_parser("run", parents=[common], help="run yc with a project environment")
    run.add_argument("--name", help="choose an environment for this invocation")
    run.add_argument("--locked", action="store_true", help="verify y.env.lock.json before running the command")
    run.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    manifest = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
    try:
        if manifest is None or not manifest.is_file():
            raise ValueError("no yproject.toml found")
        environments = ProjectEnvironments(manifest)
        if args.action in {"create", "sync"}:
            record = (environments.create(args.name, args.wheel, args.python) if args.action == "create"
                      else environments.sync(args.wheel, args.wheel_dir, args.python, args.wheel_url))
            print(f"{record['name']}  Y {record['y']}  {record['python']}")
        elif args.action == "use":
            environments.select(args.name)
        elif args.action == "lock":
            environments.lock(args.name, minor=args.python_minor)
            print(environments.lock_file)
        elif args.action == "check":
            environments.check()
        elif args.action == "current":
            active = environments.active()
            if args.json:
                print(json.dumps(environments.info(active, active) if active else None, ensure_ascii=True))
            elif active:
                record = environments.info(active, active)
                print(f"{record['name']}  Y {record['y']}  {record['python']}\n{record['interpreter']}")
            else:
                print("No project environment selected.")
        elif args.action == "list":
            items = environments.listed()
            if args.json:
                print(json.dumps(items, ensure_ascii=True))
            else:
                for record in items:
                    marker = "*" if record["active"] else " "
                    print(f"{marker} {record['name']}  Y {record['y']}  {record['python']}")
        else:
            arguments = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
            return environments.run(args.name, arguments, locked=args.locked)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"yc env: {error}", file=sys.stderr)
        return 1
    return 0
