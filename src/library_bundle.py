"""Package local Y libraries into reproducible, relocatable archives."""

from contextlib import contextmanager
from hashlib import file_digest, sha256
from io import BytesIO
from itertools import chain
import json
from os.path import abspath, commonpath
from pathlib import Path, PureWindowsPath
import re
from shutil import copyfileobj
import tomllib
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from .library_manager import LocalLibrary, _identity, library_inputs, read_library_manifest, resolve_libraries
from .artifacts import new_work_directory, portable_path, replace_output, work_directory
from .native import cache_entry_lock, is_native_library_path
from .project import _project_options


_METADATA = "bundle.json"
_DATA = "files"
_CHECKSUM = re.compile(r"[0-9a-f]{64}")
_MAX_METADATA = 8 * 1024 * 1024


class _BundleContentsMismatch(ValueError):
    pass


def _read_libraries(manifest, root=None):
    document = read_library_manifest(manifest)

    def options(path, document):
        project = _project_options(path, document)
        if root is None:
            return project
        source = document.get("project", {})
        native = document.get("native", {})
        path_inputs = list(source.get("include_dirs", ()))
        for settings in (native, *native.get("targets", {}).values()):
            for key in ("sources", "include_dirs", "runtime_libraries"):
                path_inputs.extend(settings.get(key, ()))
            for key in ("c_headers", "cpp_headers"):
                path_inputs.extend(item for item in settings.get(key, ()) if not item.startswith("<"))
            path_inputs.extend(item for item in settings.get("libraries", ()) if is_native_library_path(item))
        for recipe in document.get("bindings", {}).values():
            if not recipe["header"].startswith("<"):
                path_inputs.append(recipe["header"])
            if "output" in recipe:
                path_inputs.append(recipe["output"])
        path_inputs.extend(document.get("modules", {}).values())
        if "source" in source:
            path_inputs.append(source["source"])
        for item in path_inputs:
            candidate = path.parent / item
            resolved = candidate.resolve()
            if (PureWindowsPath(item).anchor or "\\" in item or not resolved.is_relative_to(root)
                    or Path(abspath(candidate)) != resolved):
                raise ValueError(f"{path.name}: bundle inputs require relative paths within the bundle: {item}")
        return project

    name, version = _identity(document, manifest)
    project = options(manifest, document)
    fallback = manifest.parent / "lib"
    includes = project.include_dirs or (fallback if fallback.is_dir() else manifest.parent,)
    library = LocalLibrary(name, version, manifest, includes, project.native_options,
                           binding_files=project.binding_files, modules=project.modules, native_targets=project.native_targets)
    return (library, *resolve_libraries(manifest, document, options, bundle_root=root, allow_unresolved=True))


def _portable(name, *, directory=False):
    return portable_path(name, label="bundle path", directory=directory)


def _relative(path, root):
    if path != path.resolve() or not path.is_relative_to(root):
        raise ValueError(f"bundle input resolves outside its portable path: {path}")
    return _portable(path.relative_to(root).as_posix(), directory=path.is_dir()).as_posix()


def _validate_bundle_tree(files, directories):
    paths = {}
    for entries, directory in ((files, False), (directories, True)):
        for path in entries:
            for node in chain((path,), path.parents):
                current = node.as_posix(), directory or node != path
                previous = paths.setdefault(current[0].casefold(), current)
                if previous == current:
                    continue
                if previous[0] == current[0]:
                    raise ValueError(f"bundle contains conflicting paths: {current[0]!r} is both a file and a directory")
                raise ValueError(
                    f"bundle contains conflicting paths {previous[0]!r} and {current[0]!r} "
                    "on case-insensitive filesystems"
                )


def _write_entry(archive, filename, source):
    entry = ZipInfo(filename)
    entry.create_system = 3
    entry.compress_type = ZIP_DEFLATED
    entry.external_attr = 0o100644 << 16
    digest = sha256()
    with archive.open(entry, "w", force_zip64=True) as stream:
        while data := source.read(128 * 1024):
            digest.update(data)
            stream.write(data)
    return digest.hexdigest()


def pack_library(manifest, output=None):
    libraries = _read_libraries(manifest)
    root = Path(commonpath(library.manifest.parent for library in libraries))
    libraries = _read_libraries(manifest, root)
    library = libraries[0]
    filename_part = re.sub(r"[^A-Za-z0-9._-]", "_", library.version)
    output = (output or manifest.parent / "output" / f"{library.name}-{filename_part}.ylib").resolve()
    if output.suffix.lower() != ".ylib":
        raise ValueError("library bundles use the .ylib extension")
    files = {}
    directories = set()
    for dependency in libraries:
        sources, folders = library_inputs(dependency)
        if source := _project_options(dependency.manifest, read_library_manifest(dependency.manifest)).source:
            sources.add(source)
        for path in sources:
            name = _relative(path, root)
            if path == output or (output.exists() and path.samefile(output)):
                raise ValueError("bundle output would overwrite a library input")
            files[name] = path
        directories.update(_relative(path, root) for path in folders)
    _validate_bundle_tree(map(_portable, files), (_portable(name, directory=True) for name in directories))
    output.parent.mkdir(parents=True, exist_ok=True)
    with work_directory(".yc-lib-", parent=output.parent) as stage:
        pending = stage / "package.ylib"
        with ZipFile(pending, "w") as archive:
            checksums = {}
            for name, path in sorted(files.items()):
                with path.open("rb") as source:
                    checksums[name] = _write_entry(archive, f"{_DATA}/{name}", source)
            metadata = {"format": 1, "manifest": _relative(manifest, root), "directories": sorted(directories),
                        "files": checksums}
            info = json.dumps(metadata, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            if len(info) > _MAX_METADATA:
                raise ValueError("bundle contains too many files")
            _write_entry(archive, _METADATA, BytesIO(info))
        replace_output(pending, output)
    return output


def _bundle_index(archive):
    if archive.getinfo(_METADATA).file_size > _MAX_METADATA:
        raise ValueError("bundle metadata is too large")
    metadata = json.loads(archive.read(_METADATA))
    if not isinstance(metadata, dict) or metadata.get("format") != 1:
        raise ValueError("unrecognized Y library bundle format")
    manifest = _portable(metadata["manifest"])
    files = metadata["files"]
    folders = metadata["directories"]
    if not isinstance(files, dict) or not isinstance(folders, list) or manifest.as_posix() not in files:
        raise ValueError("invalid library bundle manifest or file list")
    for name, checksum in files.items():
        if not isinstance(checksum, str) or not _CHECKSUM.fullmatch(checksum):
            raise ValueError(f"invalid checksum for bundle file {name!r}")
    directories = [_portable(name, directory=True) for name in folders]
    _validate_bundle_tree(map(_portable, files), directories)
    members = archive.namelist()
    expected = {_METADATA, *(f"{_DATA}/{name}" for name in files)}
    if len(members) != len(expected) or set(members) != expected:
        raise ValueError("bundle archive entries do not match its file list")
    return manifest, directories, files


def _validate_contents(root, files, directories):
    current = set()
    for path in root.rglob("*"):
        if path != path.resolve():
            raise ValueError(f"unexpected link in installed library: {path}")
        if path.is_file():
            current.add(path.relative_to(root).as_posix())
    if current != files.keys():
        raise _BundleContentsMismatch("installed library files do not match the bundle")
    for directory in directories:
        if not (root / directory).is_dir():
            raise _BundleContentsMismatch(f"installed library is missing directory {directory.as_posix()!r}")
    for name, expected in files.items():
        with (root / name).open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != expected:
                raise _BundleContentsMismatch(f"checksum mismatch for library file {name!r}")


def bundle_digest(package):
    with package.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def bundle_identity(package):
    try:
        with ZipFile(package) as archive:
            manifest, _, files = _bundle_index(archive)
            entry = archive.getinfo(f"{_DATA}/{manifest}")
            if entry.file_size > _MAX_METADATA:
                raise ValueError("bundle manifest is too large")
            data = archive.read(entry)
            if sha256(data).hexdigest() != files[manifest.as_posix()]:
                raise ValueError(f"checksum mismatch for library manifest {manifest}")
            return _identity(tomllib.loads(data.decode("utf-8-sig")), package)
    except (BadZipFile, KeyError, TypeError, RuntimeError) as error:
        raise ValueError(f"invalid library bundle {package.name!r}: {error}") from error


def _validate_library_root(root, manifest, expected_identity):
    library = _read_libraries(root / manifest, root)[0]
    if expected_identity is not None and (library.name, library.version) != expected_identity:
        raise ValueError(f"bundle contains {library.name}@{library.version}, expected {'@'.join(expected_identity)}")


@contextmanager
def _open_bundle(package, expected_digest):
    try:
        with package.open("rb") as source:
            digest = file_digest(source, "sha256").hexdigest()
            if expected_digest is not None and digest != expected_digest:
                raise ValueError(f"{package.name} changed while restoring the locked libraries")
            source.seek(0)
            with ZipFile(source) as archive:
                yield archive, digest, *_bundle_index(archive)
    except (BadZipFile, KeyError, TypeError, RuntimeError) as error:
        raise ValueError(f"invalid library bundle {package.name!r}: {error}") from error


def _extract_bundle(archive, root, manifest, directories, files, expected_identity):
    root.mkdir()
    for folder in directories:
        (root / folder).mkdir(parents=True, exist_ok=True)
    for name in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(f"{_DATA}/{name}") as packed, target.open("xb") as output:
            copyfileobj(packed, output)
    _validate_contents(root, files, directories)
    _validate_library_root(root, manifest, expected_identity)


def stage_bundle(package, root, *, expected_digest, expected_identity):
    with _open_bundle(package, expected_digest) as (archive, _, manifest, directories, files):
        _extract_bundle(archive, root, manifest, directories, files, expected_identity)
    return root / manifest


def _replace_damaged_bundle(root, destination):
    backups = destination.parent.parent / "library-backups"
    if backups != backups.resolve():
        raise ValueError("library backups must be inside the project without linked directories")
    backups.mkdir(exist_ok=True)
    directory = new_work_directory(destination.name[:12] + "-", backups)
    preserved = directory / "contents"
    try:
        destination.rename(preserved)
        try:
            root.rename(destination)
        except BaseException:
            try:
                preserved.rename(destination)
            except OSError as error:
                raise OSError(f"could not restore the previous library from {preserved}: {error}") from error
            raise
    finally:
        if not preserved.exists():
            directory.rmdir()
    return preserved


def install_bundle(project, package, *, expected_digest=None, expected_identity=None, repairs=None):
    if repairs is not None and expected_digest is None:
        raise ValueError("library repair requires a locked bundle SHA-256")
    base = project.parent / ".y" / "libraries"
    if base != base.resolve():
        raise ValueError("library store must be inside the project without linked directories")
    with _open_bundle(package, expected_digest) as (archive, digest, manifest, directories, files):
        base.mkdir(parents=True, exist_ok=True)
        destination = base / digest
        with cache_entry_lock(destination, required=True):
            if destination != destination.resolve():
                raise ValueError("installed library must be a regular directory")
            occupied = destination.exists()
            if destination.is_dir():
                try:
                    _validate_contents(destination, files, directories)
                except _BundleContentsMismatch:
                    if repairs is None:
                        raise
                else:
                    _validate_library_root(destination, manifest, expected_identity)
                    return destination / manifest
            elif occupied and (repairs is None or not destination.is_file()):
                raise ValueError(f"installed library must be a directory: {destination}")
            with work_directory(".install-", parent=base) as stage:
                root = stage / _DATA
                _extract_bundle(archive, root, manifest, directories, files, expected_identity)
                if occupied:
                    repairs.append(_replace_damaged_bundle(root, destination))
                else:
                    root.rename(destination)
    return destination / manifest
