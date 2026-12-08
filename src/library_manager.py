"""Resolve local Y libraries and verify a project's dependency lock."""

import argparse
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys
import tomllib

from .artifacts import replace_output, work_directory
from .library_versions import parse_requirement
from .native import cache_entry_lock
from .project import _project_options, find_project, load_project, manifest_path


LOCK_NAME = "y.lock.json"
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
_SOURCE_EXTENSIONS = {".y", ".h", ".hpp", ".hh", ".hxx", ".inc", ".inl"}
_INLINE_DEPENDENCIES = re.compile(r"""(?m)^[ \t]*(?:dependencies|"dependencies"|'dependencies')[ \t]*=[ \t]*\{""")
_TOML_DELIMITER = re.compile(r""""(?:\\.|[^"\\])*"|'[^']*'|#[^\n]*|[{}]""")
_TOML_TABLE = re.compile(r"(?m)^[ \t]*(\[[^\]\r\n]+\])[ \t]*(?:#[^\r\n]*)?(?:\r?\n|$)")


@dataclass(frozen=True, slots=True)
class LocalLibrary:
    name: str
    version: str
    manifest: Path
    include_dirs: tuple[Path, ...]
    native_options: dict
    dependencies: tuple[str, ...] = ()
    binding_files: tuple[Path, ...] = ()
    modules: dict[str, Path] = field(default_factory=dict)
    native_targets: dict = field(default_factory=dict)


class LibraryVersionConflict(ValueError):
    """A selection violates a version, package identity, or cycle constraint."""


class RegistryResolutionError(LibraryVersionConflict):
    """A registry requirement cannot use the current selection."""


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{label} must be a nonempty string")
    return value


def _dependencies(document, path):
    dependencies = document.get("dependencies", {})
    if not isinstance(dependencies, dict):
        raise ValueError(f"{path}: dependencies must be a table")
    return dependencies


def _identity(document, path):
    identity = document.get("library")
    if not isinstance(identity, dict) or identity.keys() != {"name", "version"}:
        raise ValueError(f"{path}: a dependency requires [library] with name and version")
    name = _text(identity["name"], f"{path}: library.name")
    if not _NAME.fullmatch(name):
        raise ValueError(f"{path}: invalid library name {name!r}")
    return name, _text(identity["version"], f"{path}: library.version")


def read_library_manifest(path):
    return tomllib.loads(path.read_text(encoding="utf-8-sig"))


def resolve_libraries(root, document, read_project, *, bundle_root=None, manifest_paths=None, registry=None,
                      allow_unresolved=False, read_manifest=read_library_manifest):
    ordered = []
    resolved = {}
    visited = set()
    active = [root.resolve()]
    chain = []

    def visit(name, reference, parent):
        if not _NAME.fullmatch(name):
            raise ValueError(f"invalid library name {name!r}")
        if not isinstance(reference, dict) or not reference or reference.keys() - {"path", "version"}:
            raise ValueError(f"dependencies.{name} requires a path or a version requirement")
        wanted = _text(reference["version"], f"dependencies.{name}.version") if "version" in reference else None
        origin = " -> ".join(("project", *chain))
        from_registry = "path" not in reference
        if from_registry:
            try:
                constraint = parse_requirement(wanted)
            except ValueError as error:
                raise ValueError(f"dependencies.{name}.version: {error}") from error
            if registry is None:
                if allow_unresolved:
                    return
                raise RegistryResolutionError(f"{origin} requires {name}@{wanted}; run yc lib lock")
            path = registry(name, wanted, origin)
            if path is None:
                return
        else:
            specified = _text(reference["path"], f"dependencies.{name}.path")
            if bundle_root is not None and (Path(specified).is_absolute() or PureWindowsPath(specified).drive
                                            or "\\" in specified):
                raise ValueError(f"bundled dependency {name!r} requires a relative path with forward slashes")
            candidate = parent.parent / specified
            path = manifest_path(candidate)
            if bundle_root is not None:
                expected = Path(os.path.abspath(candidate))
                if candidate.is_dir():
                    expected /= "yproject.toml"
                if path != expected or not path.is_relative_to(bundle_root):
                    raise ValueError(f"dependency {name!r} has no portable path within the bundle")

        def verify_version(version):
            if from_registry:
                if not constraint.matches(version):
                    raise RegistryResolutionError(f"{origin} requires {name}@{wanted}, found {name}@{version}")
            elif wanted is not None and wanted != version:
                try:
                    matches = parse_requirement(wanted).matches(version)
                except ValueError:
                    # Older local manifests may use arbitrary exact labels.
                    matches = False
                if not matches:
                    raise LibraryVersionConflict(
                        f"{origin} selects library {name!r} from {path}. "
                        f"It requires version {wanted!r}, found {version!r}."
                    )

        if path in active:
            cycle = " -> ".join([*chain, name])
            raise LibraryVersionConflict(f"cyclic library dependency: {cycle}")
        previous, previous_origin = resolved.get(name, (None, None))
        if (name, path) in visited:
            verify_version(previous.version)
            return
        contents = read_manifest(path)
        identified, version = _identity(contents, path)
        if identified != name:
            raise ValueError(f"{path}: expected library {name!r}, found {identified!r}")
        verify_version(version)
        if manifest_paths is not None:
            manifest_paths.append((name, path))
        project = read_project(path, contents)
        fallback = path.parent / "lib"
        include_dirs = project.include_dirs or (fallback if fallback.is_dir() else path.parent,)
        dependencies = _dependencies(contents, path)
        library = LocalLibrary(name, version, path, include_dirs, project.native_options, tuple(dependencies),
                               project.binding_files, project.modules, project.native_targets)
        if previous is None:
            resolved[name] = library, origin
        elif previous.version != version or _library_digest(previous) != _library_digest(library):
            reason = (f"Versions {previous.version} and {version} differ." if previous.version != version
                      else f"Both packages declare version {version} with different contents.")
            raise LibraryVersionConflict(
                f"incompatible dependency contents or versions for library {name!r}. {reason}\n"
                f"  {previous_origin} selects {name}@{previous.version} from {previous.manifest}\n"
                f"  {origin} selects {name}@{version} from {path}"
            )
        active.append(path)
        chain.append(f"{name}@{version}")
        for nested, spec in reversed(tuple(dependencies.items())):
            visit(nested, spec, path)
        active.pop()
        chain.pop()
        visited.add((name, path))
        if previous is None:
            ordered.append(library)

    for name, spec in reversed(tuple(_dependencies(document, root).items())):
        visit(name, spec, root)
    # Keep each static archive after all libraries that may reference it.
    return tuple(reversed(ordered))


def _portable_path(path, base):
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:
        return path.as_posix()


def _library_digest(library):
    files, _ = library_inputs(library)
    digest = sha256()
    entries = sorted((_portable_path(path, library.manifest.parent), path) for path in files)
    for name, path in entries:
        digest.update(name.encode("utf-8") + b"\0")
        with path.open("rb") as source:
            digest.update(file_digest(source, "sha256").digest())
    return digest.hexdigest()


def library_inputs(library):
    files = {library.manifest}
    directories = dict.fromkeys(library.include_dirs)
    for options in (library.native_options, *library.native_targets.values()):
        directories.update(dict.fromkeys(options.get("native_include_dir", ())))
        directories.update(dict.fromkeys(Path(path).parent for path in options.get("native_source", ())))
        for key in ("native_source", "native_lib", "native_runtime_library", "native_c_header", "native_cpp_header"):
            for item in options.get(key, ()):
                path = Path(item)
                if path.is_absolute() and path.is_file():
                    files.add(path)
                elif path.is_absolute():
                    raise ValueError(f"library {library.name!r} native input does not exist: {path}")
    for directory in directories:
        if not directory.is_dir():
            raise ValueError(f"library {library.name!r} include directory does not exist: {directory}")
        files.update(path for path in directory.rglob("*")
                     if path.suffix.lower() in _SOURCE_EXTENSIONS and path.is_file())
    for path in library.binding_files:
        if not path.is_file():
            raise ValueError(f"library {library.name!r} binding file does not exist: {path}")
        files.add(path)
    for name, path in library.modules.items():
        if not path.is_file():
            raise ValueError(f"library {library.name!r} module {name!r} does not exist: {path}")
        files.add(path)
    return files, directories


def _stored_bundles(entries):
    from .library_bundle import _CHECKSUM

    expected = {}
    for name, path in entries:
        parts = PurePosixPath(path).parts
        if len(parts) >= 3 and parts[:2] == (".y", "libraries") and _CHECKSUM.fullmatch(parts[2]):
            expected.setdefault(parts[2], set()).add(name)
    return expected


def lock_state(manifest, project, *, version=2):
    state = {"format": version, "libraries": [
        {"name": library.name, "version": library.version,
         "manifest": _portable_path(library.manifest, manifest.parent), "sha256": _library_digest(library)}
        for library in project.libraries
    ]}
    if version == 2:
        expected = _stored_bundles((name, _portable_path(path, manifest.parent))
                                   for name, path in project.library_manifests)
        state["bundles"] = [{"sha256": digest, "libraries": sorted(names)}
                            for digest, names in sorted(expected.items())]
        if project.registry_libraries:
            state["registry"] = {name: _portable_path(path, manifest.parent)
                                 for name, path in sorted(project.registry_libraries)}
    return state


def _read_lock(manifest):
    target = manifest.parent / LOCK_NAME
    if not target.is_file():
        raise ValueError(f"{target} is missing; run yc lib lock")
    return target, json.loads(target.read_text(encoding="utf-8"))


def registry_lock_pins(manifest, *, locked=None):
    from .library_bundle import _CHECKSUM, _portable

    target = manifest.parent / LOCK_NAME
    if locked is None:
        if not target.is_file():
            return {}
        _, locked = _read_lock(manifest)
    if not isinstance(locked, dict) or "registry" not in locked:
        return {}
    pins = locked["registry"]
    if locked.get("format") != 2 or not isinstance(pins, dict):
        raise ValueError(f"invalid registry selections in {target}")
    paths = {}
    for name, reference in pins.items():
        if not _NAME.fullmatch(name):
            raise ValueError(f"invalid registry selection for {name!r} in {target}")
        relative = _portable(reference)
        parts = relative.parts
        if len(parts) < 4 or parts[:2] != (".y", "libraries") or not _CHECKSUM.fullmatch(parts[2]):
            raise ValueError(f"invalid registry path for {name!r} in {target}")
        path = manifest.parent / relative
        if path.resolve() != path:
            raise ValueError(f"registry path for {name!r} must be inside the project without linked directories")
        paths[name] = path
    return paths


def resolve_project_libraries(manifest, document, *, pins=None):
    paths = []
    used = {}

    def selected(name, requirement, origin):
        nonlocal pins
        if pins is None:
            pins = registry_lock_pins(manifest)
        path = pins.get(name)
        if path is None:
            raise RegistryResolutionError(f"{origin} requires {name}@{requirement}; run yc lib lock")
        if not path.is_file():
            raise RegistryResolutionError(f"missing locked library {name!r}; run yc lib sync or yc lib lock")
        used[name] = path
        return path

    libraries = resolve_libraries(manifest, document, _project_options, manifest_paths=paths, registry=selected)
    return libraries, tuple(paths), tuple(used.items())


def verify_lock(manifest, project):
    target, actual = _read_lock(manifest)
    version = 1 if isinstance(actual, dict) and actual.get("format") == 1 else 2
    expected = lock_state(manifest, project, version=version)
    if actual != expected:
        changes = _lock_changes(actual, expected)
        detail = f" ({', '.join(changes)})" if changes else ""
        raise ValueError(f"{target} does not match the local libraries{detail}. Run yc lib lock to update it.")


def _locked_bundles(manifest):
    from .library_bundle import _CHECKSUM

    target, locked = _read_lock(manifest)
    version = locked.get("format") if isinstance(locked, dict) else None
    entries = locked.get("libraries") if version in (1, 2) else None
    if not isinstance(entries, list) or any(not isinstance(entry, dict) or any(
            not isinstance(entry.get(field), str) for field in ("name", "manifest", "version", "sha256"))
            for entry in entries):
        raise ValueError(f"invalid library lock {target}")
    expected = _stored_bundles((entry["name"], entry["manifest"]) for entry in entries)
    if "registry" in locked:
        pins = registry_lock_pins(manifest, locked=locked)
        for digest, names in _stored_bundles((name, _portable_path(path, manifest.parent))
                                            for name, path in pins.items()).items():
            expected.setdefault(digest, set()).update(names)
    if version == 2:
        bundle_rows = locked.get("bundles")
        if not isinstance(bundle_rows, list) or any(
                not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str)
                or not _CHECKSUM.fullmatch(entry["sha256"]) or not isinstance(entry.get("libraries"), list)
                or any(not isinstance(name, str) for name in entry["libraries"]) for entry in bundle_rows):
            raise ValueError(f"invalid bundle list in {target}")
        archived = {entry["sha256"]: set(entry["libraries"]) for entry in bundle_rows}
        if len(archived) != len(bundle_rows) or any(names - archived.get(digest, set()) for digest, names in expected.items()):
            raise ValueError(f"invalid bundle list in {target}")
        expected = archived
    else:
        # A legacy lock lists each library once, even if a direct dependency
        # points to a second copy of that library in another bundle.
        document = tomllib.loads(manifest.read_text(encoding="utf-8-sig"))
        direct = _stored_bundles((name, reference["path"]) for name, reference in _dependencies(document, manifest).items()
                                 if isinstance(reference, dict) and isinstance(reference.get("path"), str))
        for digest, names in direct.items():
            expected.setdefault(digest, set()).update(names)
    return expected


def _bundle_files(directory):
    if not directory.is_dir():
        raise ValueError(f"library bundle folder is not a directory: {directory}")
    return (path for path in sorted(directory.iterdir()) if path.suffix.lower() == ".ylib" and path.is_file())


def sync_libraries(manifest, bundles, *, bundle_dirs=(), index=None, repair=False):
    from .library_bundle import _CHECKSUM, bundle_digest, install_bundle
    from .library_index import download_bundle, index_source

    expected = _locked_bundles(manifest)
    store = manifest.parent / ".y" / "libraries"
    available = {}
    for package in bundles:
        digest = bundle_digest(package)
        if digest not in expected:
            raise ValueError(f"{package.name} does not match any bundle in {LOCK_NAME}")
        available[digest] = package
    for directory in bundle_dirs:
        for package in _bundle_files(directory):
            if _CHECKSUM.fullmatch(package.stem) and package.stem not in expected:
                continue
            digest = bundle_digest(package)
            if package.stem in expected and digest != package.stem:
                raise ValueError(f"bundle does not match its filename SHA-256: {package}")
            if digest in expected:
                available.setdefault(digest, package)
    missing = [digest for digest in expected if digest not in available
               and (not (store / digest).is_dir() or repair and index is not None)]
    if missing and index is not None:
        index = index_source(index)
    if missing and index is None:
        labels = [f"{', '.join(sorted(expected[digest]))} ({digest})" for digest in missing]
        raise ValueError(f"provide the locked bundles with --bundle, --bundle-dir or --index: {'; '.join(labels)}")
    staging = work_directory(".yc-library-download-", parent=manifest.parent) if missing else nullcontext()
    repairs = [] if repair else None
    with staging as directory:
        for digest in missing:
            available[digest] = download_bundle(index, digest, directory)
        for digest, package in available.items():
            install_bundle(manifest, package, expected_digest=digest, repairs=repairs)
    verify_lock(manifest, load_project(manifest))
    return repairs or ()


def fetch_libraries(manifest, directory, index):
    from .library_bundle import bundle_digest
    from .library_index import download_bundle, index_source

    expected = _locked_bundles(manifest)
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    targets = {digest: directory / f"{digest}.ylib" for digest in expected}
    with cache_entry_lock(directory / ".yc-fetch"):
        missing = []
        for digest, target in targets.items():
            if target.is_symlink() or (target.exists() and (not target.is_file() or bundle_digest(target) != digest)):
                raise ValueError(f"bundle destination does not match its expected SHA-256: {target}")
            if not target.exists():
                missing.append(digest)
        if missing:
            if index is None:
                raise ValueError("yc lib fetch requires --index or a project registry.index")
            index = index_source(index)
            with work_directory(".yc-library-download-", parent=directory) as stage:
                downloaded = {digest: download_bundle(index, digest, stage) for digest in missing}
                for digest, bundle in downloaded.items():
                    replace_output(bundle, targets[digest])
    return tuple(targets.values())


def _lock_changes(actual, expected):
    if not isinstance(actual, dict) or actual.get("format") != expected["format"]:
        return ()
    entries = actual.get("libraries")
    if not isinstance(entries, list) or any(not isinstance(entry, dict) or not isinstance(entry.get("name"), str)
                                           for entry in entries):
        return ()
    locked = {entry["name"]: entry for entry in entries}
    current = {entry["name"]: entry for entry in expected["libraries"]}
    if len(locked) != len(entries):
        return ()
    changes = [f"{name} added" for name in sorted(current.keys() - locked.keys())]
    changes.extend(f"{name} removed" for name in sorted(locked.keys() - current.keys()))
    for name in sorted(locked.keys() & current.keys()):
        for key, label in (("version", "version"), ("manifest", "path"), ("sha256", "content")):
            if locked[name].get(key) != current[name][key]:
                changes.append(f"{name} {label} changed")
                break
    if not changes and tuple(locked) != tuple(current):
        changes.append("dependency order changed")
    if actual.get("bundles") != expected.get("bundles"):
        changes.append("locked bundle set changed")
    if actual.get("registry") != expected.get("registry"):
        changes.append("registry selections changed")
    return changes


def _print_library_tree(roots, libraries, *, as_json):
    if as_json:
        print(json.dumps({"roots": roots, "libraries": [
            {"name": library.name, "version": library.version, "manifest": str(library.manifest),
             "dependencies": list(library.dependencies)}
            for library in libraries
        ]}, ensure_ascii=True))
        return
    names = {library.name: library for library in libraries}
    visited = set()

    def visit(name, depth):
        library = names[name]
        shared = name in visited
        print(f"{'  ' * depth}{name} {library.version}" + (" (shared)" if shared else ""))
        if not shared:
            visited.add(name)
            for dependency in library.dependencies:
                visit(dependency, depth + 1)

    for name in roots:
        visit(name, 0)


def _print_library_paths(project, name, *, as_json):
    libraries = {library.name: library for library in project.libraries}
    if name not in libraries:
        raise ValueError(f"library {name!r} is not a project dependency")
    parents = {name: [] for name in libraries}
    for library in project.libraries:
        for dependency in library.dependencies:
            parents[dependency].append(library.name)
    # Search backward once so shared dependencies do not multiply the work.
    next_step = {name: None}
    pending = deque([name])
    while pending:
        child = pending.popleft()
        for parent in parents[child]:
            if parent not in next_step:
                next_step[parent] = child
                pending.append(parent)
    paths = []
    for root in project.direct_dependencies:
        if root not in next_step:
            continue
        chain = [root]
        while (child := next_step[chain[-1]]) is not None:
            chain.append(child)
        paths.append(chain)
    if as_json:
        print(json.dumps({"name": name, "version": libraries[name].version, "paths": paths}, ensure_ascii=True))
    else:
        for chain in paths:
            print(" -> ".join(f"{member} {libraries[member].version}" for member in chain))


def _matches_manifest(candidate, expected):
    try:
        parsed = tomllib.loads(candidate.removeprefix("\ufeff"))
    except tomllib.TOMLDecodeError:
        return False
    if expected.get("dependencies") == {}:
        parsed.setdefault("dependencies", {})
    return parsed == expected


def _inline_close(text, opening):
    depth = 0
    for token in _TOML_DELIMITER.finditer(text, opening):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
            if depth == 0:
                return token.start()
    return None


def _dependency_fields(dependency):
    return [f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in dependency.items()]


def _toml_with_dependency(text, name, dependency, expected):
    key = json.dumps(name)
    fields = _dependency_fields(dependency)
    newline = "\r\n" if "\r\n" in text else "\n"
    candidate = text + newline.join(("", "", f"[dependencies.{key}]", *fields, ""))
    if _matches_manifest(candidate, expected):
        return candidate
    for match in _INLINE_DEPENDENCIES.finditer(text):
        opening = match.end() - 1
        if (closing := _inline_close(text, opening)) is not None:
            separator = ", " if text[opening + 1:closing].strip() else ""
            candidate = text[:closing] + separator + f"{key} = {{ {', '.join(fields)} }}" + text[closing:]
            if _matches_manifest(candidate, expected):
                return candidate
    raise ValueError("could not add a dependency while preserving the existing manifest")


def _toml_remove_dotted_dependency(text, name):
    table = None
    retained = []
    for line in text.splitlines(keepends=True):
        if header := _TOML_TABLE.fullmatch(line):
            try:
                table = tomllib.loads(header[1])
            except tomllib.TOMLDecodeError:
                table = {}
        elif (table is None or table == {"dependencies": {}}) and "=" in line:
            try:
                assignment = tomllib.loads(line)
            except tomllib.TOMLDecodeError:
                assignment = {}
            if table is None:
                assignment = assignment.get("dependencies", {})
            if isinstance(assignment, dict) and name in assignment:
                if (comment := next((token for token in _TOML_DELIMITER.finditer(line)
                                     if token[0].startswith("#")), None)) is not None:
                    indent = len(line) - len(line.lstrip(" \t"))
                    retained.append(line[:indent] + line[comment.start():])
                continue
        retained.append(line)
    return "".join(retained)


def _toml_change_dependency(text, name, dependency, expected):
    fields = _dependency_fields(dependency) if dependency else []
    newline = "\r\n" if "\r\n" in text else "\n"
    table_headers = tuple(_TOML_TABLE.finditer(text))
    for index, header in enumerate(table_headers):
        try:
            defines = tomllib.loads(header[1]).get("dependencies", {})
        except tomllib.TOMLDecodeError:
            continue
        if name not in defines:
            continue
        end = table_headers[index + 1].start() if index + 1 < len(table_headers) else len(text)
        comments = "".join(line for line in text[header.end():end].splitlines(keepends=True)
                           if not line.strip() or line.lstrip().startswith("#"))
        replacement = header[0].rstrip("\r\n") + newline + newline.join(fields) + newline if fields else ""
        candidate = text[:header.start()] + replacement + comments + text[end:]
        if _matches_manifest(candidate, expected):
            return candidate

    key = re.escape(name)
    value = rf"(?:{key}|\"{key}\"|'{key}')[ \t]*=[ \t]*\{{"
    inline = f"{{ {', '.join(fields)} }}"
    for assignment in re.finditer(rf"(?m)^[ \t]*{value}", text):
        opening = assignment.end() - 1
        if (closing := _inline_close(text, opening)) is None:
            continue
        if fields:
            candidate = text[:opening] + inline + text[closing + 1:]
        else:
            tail = re.match(r"[ \t]*(#[^\r\n]*)?(\r?\n|$)", text[closing + 1:])
            if tail is None:
                continue
            retained = tail[0] if tail[1] else ""
            candidate = text[:assignment.start()] + retained + text[closing + 1 + tail.end():]
        if _matches_manifest(candidate, expected):
            return candidate

    entry = re.compile(rf"[{{,][ \t]*{value}")
    for group in _INLINE_DEPENDENCIES.finditer(text):
        opening = group.end() - 1
        if (closing := _inline_close(text, opening)) is None:
            continue
        for assignment in entry.finditer(text, opening, closing):
            value_start = assignment.end() - 1
            if (value_end := _inline_close(text, value_start)) is None or value_end >= closing:
                continue
            if fields:
                candidate = text[:value_start] + inline + text[value_end + 1:]
            elif after := re.match(r"[ \t]*,", text[value_end + 1:closing]):
                candidate = text[:assignment.start() + 1] + text[value_end + 1 + after.end():]
            else:
                start = assignment.start() + int(text[assignment.start()] == "{")
                candidate = text[:start] + text[value_end + 1:]
            if _matches_manifest(candidate, expected):
                return candidate
    dotted = _toml_remove_dotted_dependency(text, name)
    if dotted != text:
        if not fields and _matches_manifest(dotted, expected):
            return dotted
        if fields:
            try:
                return _toml_with_dependency(dotted, name, dependency, expected)
            except ValueError:
                pass
    raise ValueError(f"could not edit dependency {name!r} while preserving the existing manifest")


def _write_library_lock(manifest, project):
    from .cli import save_ir

    target = manifest.parent / LOCK_NAME
    if target.is_symlink():
        raise ValueError(f"{target} must be a regular project file")
    state = json.dumps(lock_state(manifest, project), ensure_ascii=False, indent=2)
    save_ir(target, state + "\n", newline="\n")
    return target


def lock_libraries(manifest, index, *, update=False):
    from .library_index import resolve_index_libraries

    with cache_entry_lock(manifest.parent / "output" / "project-edit"):
        original = manifest.read_bytes()
        document = tomllib.loads(original.decode("utf-8-sig"))
        try:
            project = load_project(manifest, document=document)
        except LibraryVersionConflict:
            if index is None:
                raise
        else:
            if not update or not project.registry_libraries:
                return _write_library_lock(manifest, project)
        if index is None:
            raise ValueError("yc lib lock --update requires --index or a project registry.index")
        pins = resolve_index_libraries(manifest, index, document, prefer_locked=not update)
        project = load_project(manifest, document=document, registry_pins=pins)
        if manifest.read_bytes() != original:
            raise ValueError(f"{manifest} changed while selecting library versions")
        return _write_library_lock(manifest, project)


def _load_dependency_plan(manifest, document, registry_pins, index, *, dry_run=False):
    try:
        return load_project(manifest, document=document, registry_pins=registry_pins), registry_pins
    except LibraryVersionConflict:
        if registry_pins is not None or index is None:
            raise
    from .library_index import resolve_index_libraries

    registry_pins = resolve_index_libraries(manifest, index, document, dry_run=dry_run)
    if dry_run:
        return None, None
    return load_project(manifest, document=document, registry_pins=registry_pins), registry_pins


def edit_dependencies(manifest, changes, *, update=False, require_existing=False, expected_manifest=None,
                      registry_pins=None, index=None):
    from .cli import save_ir

    with cache_entry_lock(manifest.parent / "output" / "project-edit"):
        original = manifest.read_bytes()
        if expected_manifest is not None and original != expected_manifest:
            raise ValueError(f"{manifest} changed while selecting library versions")
        text = original.decode("utf-8")
        bom = "\ufeff" if text.startswith("\ufeff") else ""
        text = text.removeprefix("\ufeff")
        document = tomllib.loads(text)
        previous = _dependencies(document, manifest)
        dependencies = previous.copy()
        edits = {}
        for name, dependency in changes.items():
            if (require_existing or dependency is None) and name not in previous:
                raise ValueError(f"direct dependency {name!r} is not declared")
            if dependency is not None and previous.get(name) == dependency:
                continue
            if dependency is None:
                del dependencies[name]
            else:
                if name in previous and not update:
                    raise ValueError(f"dependency {name!r} is already declared; use --update to change it")
                dependencies[name] = dependency
            edits[name] = dependency
        if not edits and registry_pins is None:
            return
        updated = document | {"dependencies": dependencies}
        project, registry_pins = _load_dependency_plan(manifest, updated, registry_pins, index)
        staged = previous.copy()
        candidate = text
        for name, dependency in edits.items():
            if dependency is None:
                del staged[name]
            else:
                staged[name] = dependency
            intermediate = document | {"dependencies": staged}
            change = _toml_change_dependency if name in previous else _toml_with_dependency
            candidate = change(candidate, name, dependency, intermediate)
        if manifest.read_bytes() != original:
            raise ValueError(f"{manifest} changed while editing dependencies")
        if (registry_pins is not None or index is not None) and project.registry_libraries:
            lock = manifest.parent / LOCK_NAME
            previous_lock = lock.read_bytes() if lock.is_file() else None
            _write_library_lock(manifest, project)
            try:
                if edits:
                    save_ir(manifest, bom + candidate, newline="")
            except OSError:
                if previous_lock is None:
                    lock.unlink()
                else:
                    save_ir(lock, previous_lock.decode("utf-8"), newline="")
                raise
        elif edits:
            save_ir(manifest, bom + candidate, newline="")


def edit_dependency(manifest, name, dependency, *, update=False):
    edit_dependencies(manifest, {name: dependency}, update=update)


def _library_reference(manifest, package):
    package = manifest_path(package)
    identity = tomllib.loads(package.read_text(encoding="utf-8-sig"))
    name, version = _identity(identity, package)
    relative = _portable_path(package.parent if package.name == "yproject.toml" else package, manifest.parent)
    return name, {"path": relative, "version": version}


def add_library(manifest, package, *, update=False, index=None):
    name, dependency = _library_reference(manifest, package)
    edit_dependencies(manifest, {name: dependency}, update=update, index=index)
    return name, dependency["version"]


def upgrade_libraries(manifest, packages, index, *, dry_run=False):
    from .library_bundle import bundle_digest, install_bundle, stage_bundle
    from .library_index import plan_index_upgrades

    original = manifest.read_bytes()
    document = tomllib.loads(original.decode("utf-8-sig"))
    previous = _dependencies(document, manifest)
    selectors = []
    changes = {}
    pins = None
    staging = work_directory(".yc-library-preview-", parent=manifest.parent) if dry_run else nullcontext()
    with staging as stage:
        for package in packages:
            path = Path(package)
            if path.suffix.lower() == ".ylib" and ("@" not in path.name or path.exists()):
                if stage is None:
                    library = install_bundle(manifest, path)
                else:
                    library = stage_bundle(path, stage / str(len(changes)),
                                           expected_digest=bundle_digest(path), expected_identity=None)
                name, dependency = _library_reference(manifest, library)
                if name in changes:
                    raise ValueError(f"library {name!r} was specified more than once")
                if name not in previous:
                    raise ValueError(f"direct dependency {name!r} is not declared")
                changes[name] = dependency
            else:
                selectors.append(package)
        if selectors:
            if index is None:
                raise ValueError("yc lib upgrade requires --index or a project registry.index for version selectors")
            selected, pins = plan_index_upgrades(manifest, index, selectors, document, changes, dry_run=dry_run)
            changes.update(selected)
        elif dry_run:
            updated = document | {"dependencies": previous | changes}
            _load_dependency_plan(manifest, updated, None, index, dry_run=True)
        if not dry_run:
            edit_dependencies(manifest, changes, update=True, require_existing=True, expected_manifest=original,
                              registry_pins=pins, index=index)
    return [(name, dependency["version"]) for name, dependency in changes.items()]


def _configured_index(manifest):
    if manifest is None:
        return None
    from .library_index import index_source

    document = tomllib.loads(manifest.read_text(encoding="utf-8-sig"))
    index = _project_options(manifest, document).library_index
    return index_source(index, base=manifest.parent)


def add_library_sync_arguments(parser):
    parser.add_argument("--bundle", type=Path, action="append", default=[], help="local .ylib bundle (may be repeated)")
    parser.add_argument("--bundle-dir", type=Path, action="append", default=[], help="folder of local .ylib bundles")
    parser.add_argument("--index", help="local folder or HTTP(S) base URL for a library catalog or locked bundles")
    parser.add_argument("--repair", action="store_true", help="restore modified locked library files and save a backup")


def main(argv):
    parser = argparse.ArgumentParser(prog="yc lib", description="Manage Y project libraries")
    parser.add_argument("action", choices=("add", "upgrade", "remove", "list", "tree", "why", "lock", "check",
                                           "pack", "sync", "fetch", "index", "search", "outdated"))
    parser.add_argument("packages", nargs="*", metavar="PACKAGE",
                        help="library path, indexed name or version selector, index directory, or search query")
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("-o", "--output", type=Path, help="bundle output path for pack or output directory for fetch")
    parser.add_argument("--json", action="store_true", help="emit machine-readable library details")
    parser.add_argument("--update", action="store_true",
                        help="replace an added declaration or resolve registry versions afresh when locking")
    parser.add_argument("--dry-run", action="store_true", help="preview compatible library upgrades")
    add_library_sync_arguments(parser)
    args = parser.parse_intermixed_args(argv)
    if args.action == "upgrade" and not args.packages:
        parser.error("yc lib upgrade requires one or more library selectors or .ylib files")
    if args.action != "upgrade" and len(args.packages) > 1:
        parser.error("only yc lib upgrade accepts multiple libraries")
    package_arg = next(iter(args.packages), None)
    if args.action not in {"search", "upgrade"} and (
            (args.action in {"add", "remove", "index", "why"}) != (package_arg is not None)):
        parser.error("supply a library for add, remove or why, or a directory for index")
    if args.output is not None and args.action not in {"pack", "fetch"}:
        parser.error("--output applies to yc lib pack and fetch")
    if args.action == "fetch" and args.output is None:
        parser.error("yc lib fetch requires --output")
    if args.update and args.action not in {"add", "lock"}:
        parser.error("--update applies to yc lib add and lock")
    if args.dry_run and args.action != "upgrade":
        parser.error("--dry-run applies to yc lib upgrade")
    if args.bundle and args.action not in {"sync", "index"}:
        parser.error("--bundle applies to yc lib sync and yc lib index")
    if args.bundle_dir and args.action not in {"sync", "index"}:
        parser.error("--bundle-dir applies to yc lib sync and yc lib index")
    if args.repair and args.action != "sync":
        parser.error("--repair applies to yc lib sync")
    if args.action == "index" and not (args.bundle or args.bundle_dir):
        parser.error("yc lib index requires at least one --bundle or --bundle-dir")
    if args.index is not None and args.action not in {"add", "upgrade", "search", "sync", "fetch", "outdated", "lock"}:
        parser.error("--index applies to yc lib add, upgrade, search, sync, fetch, outdated, and lock")
    path = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
    try:
        if args.action == "index":
            from .library_index import export_index

            bundles = args.bundle + [bundle for directory in args.bundle_dir for bundle in _bundle_files(directory)]
            if not bundles:
                raise ValueError("no .ylib bundles in the specified folders")
            print(export_index(Path(package_arg), bundles))
            return 0
        if args.action == "search":
            from .library_index import search_index

            index = args.index if args.index is not None else _configured_index(path)
            if index is None:
                raise ValueError("yc lib search requires --index or a project registry.index")
            entries = search_index(index, package_arg)
            if args.json:
                print(json.dumps(entries, ensure_ascii=True))
            else:
                for entry in entries:
                    print(f"{entry['name']}@{entry['version']}")
            return 0
        if path is None:
            raise ValueError("no yproject.toml found")
        if args.action == "upgrade":
            index = args.index if args.index is not None else _configured_index(path)
            changes = upgrade_libraries(path, args.packages, index, dry_run=args.dry_run)
            if args.json:
                print(json.dumps([{"name": name, "version": version} for name, version in changes]))
            else:
                for name, version in changes:
                    print(f"Would select {name}@{version}" if args.dry_run else f"{name} {version}")
            return 0
        if args.action == "sync":
            index = args.index if args.index is not None else _configured_index(path)
            for backup in sync_libraries(path, args.bundle, bundle_dirs=args.bundle_dir, index=index, repair=args.repair):
                print(f"Saved modified library to {backup}")
            return 0
        if args.action == "fetch":
            index = args.index if args.index is not None else _configured_index(path)
            for bundle in fetch_libraries(path, args.output, index):
                print(bundle)
            return 0
        if args.action == "pack":
            from .library_bundle import pack_library

            print(pack_library(path, args.output))
            return 0
        if args.action == "add":
            package = Path(package_arg)
            index = args.index if args.index is not None else _configured_index(path)
            local = (package.exists() or package.suffix.lower() == ".ylib"
                     or any(separator in package_arg for separator in ("/", "\\", ":")))
            if index is not None and not local:
                from .library_index import add_index_library

                name, version = add_index_library(path, index, package_arg, update=args.update)
            else:
                if package.suffix.lower() == ".ylib" and not package.is_dir():
                    from .library_bundle import install_bundle

                    package = install_bundle(path, package)
                name, version = add_library(path, package, update=args.update, index=index)
            print(f"{name} {version}")
            return 0
        if args.action == "remove":
            edit_dependency(path, package_arg, None)
            print(package_arg)
            return 0
        if args.action == "lock":
            index = args.index if args.index is not None else _configured_index(path)
            print(lock_libraries(path, index, update=args.update))
            return 0
        project = load_project(path)
        if args.action == "outdated":
            from .library_index import index_source, outdated_index_libraries

            index = args.index if args.index is not None else index_source(project.library_index, base=path.parent)
            if index is None:
                raise ValueError("yc lib outdated requires --index or a project registry.index")
            outdated = outdated_index_libraries(index, path, project)
            if args.json:
                print(json.dumps(outdated, ensure_ascii=True))
            elif outdated:
                for entry in outdated:
                    versions = ", ".join(entry["available"])
                    print(f"{entry['name']} {entry['installed']} -> {versions}")
            else:
                print("No newer stable versions found.")
            return 0
        if args.action == "check":
            verify_lock(path, project)
        elif args.action == "tree":
            _print_library_tree(project.direct_dependencies, project.libraries, as_json=args.json)
        elif args.action == "why":
            _print_library_paths(project, package_arg, as_json=args.json)
        elif args.json:
            print(json.dumps([{"name": library.name, "version": library.version, "manifest": str(library.manifest)}
                              for library in project.libraries], ensure_ascii=True))
        else:
            for library in project.libraries:
                print(f"{library.name} {library.version} {library.manifest.parent}")
    except (OSError, ValueError) as error:
        print(f"yc lib: {error}", file=sys.stderr)
        return 1
    return 0
