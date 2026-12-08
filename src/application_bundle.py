"""Build and publish an application with its declared native runtime libraries."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
from shutil import copyfile
import sys
import tomllib

from .artifacts import replace_output, work_directory
from .library_manager import LOCK_NAME
from .native import LINUX_LIBCS, TARGETS, WINDOWS, NativeError, host_target
from .project import find_project, load_project, manifest_path


_METADATA = "application.json"


def _copy_assets(directory, assets):
    if not assets:
        return
    occupied = {path.relative_to(directory).as_posix().casefold(): path for path in directory.rglob("*")}
    for name in (_METADATA, ".yc-runtime.lock"):
        occupied[name.casefold()] = directory / name
    for relative, source in assets.items():
        for parent in reversed(relative.parents):
            if parent.name == "":
                continue
            destination = directory / parent
            key = parent.as_posix().casefold()
            if key in occupied and (occupied[key].as_posix() != destination.as_posix() or not destination.is_dir()):
                raise ValueError(f"application asset directory conflicts with another output: {parent}")
            destination.mkdir(exist_ok=True)
            occupied[key] = destination
        key = relative.as_posix().casefold()
        if key in occupied:
            raise ValueError(f"application asset conflicts with another output: {relative}")
        if not source.is_file():
            raise ValueError(f"application asset {relative} requires an existing file: {source}")
        destination = directory / relative
        copyfile(source, destination)
        occupied[key] = destination


def _inventory(directory):
    files = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"application files must be regular files: {path}")
        if path.is_file() and path != directory / _METADATA:
            with path.open("rb") as source:
                files[path.relative_to(directory).as_posix()] = file_digest(source, "sha256").hexdigest()
    return files


def _published(directory, metadata, files):
    if directory.is_symlink() or not directory.is_dir():
        return False
    try:
        return (directory.joinpath(_METADATA).read_text(encoding="utf-8") == metadata
                and _inventory(directory) == files)
    except OSError:
        return False


def stage_application_files(directory, assets, target, variant, executable, packages=()):
    (directory / ".yc-runtime.lock").unlink(missing_ok=True)
    _copy_assets(directory, assets)
    files = _inventory(directory)
    state = {"format": 1, "target": target, "program": executable, "files": files}
    if variant != target:
        state["nativeVariant"] = variant
    if packages:
        state["systemPackages"] = packages
    metadata = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    (directory / _METADATA).write_text(metadata, encoding="utf-8", newline="\n")
    return metadata, files


def main(argv):
    from .cli import main as compile_program, save_ir

    parser = argparse.ArgumentParser(prog="yc build", description=__doc__)
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("--build-profile", metavar="NAME")
    parser.add_argument("--target", choices=("native", *TARGETS), help="native application target")
    parser.add_argument("--cc", help="override the project C compiler")
    parser.add_argument("--linux-libc", choices=LINUX_LIBCS, help="choose a Linux system library for Zig")
    parser.add_argument("--locked", action="store_true", help="require the project dependency lock")
    parser.add_argument("--no-cache", action="store_true", help="build without reusing cached objects")
    parser.add_argument("-o", "--output", type=Path, help="directory in which to publish complete applications")
    args = parser.parse_args(argv)
    manifest = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
    try:
        if manifest is None:
            raise ValueError("no yproject.toml found")
        original = manifest.read_bytes()
        lock = manifest.parent / LOCK_NAME
        original_lock = lock.read_bytes() if lock.is_file() else None
        project = load_project(manifest, profile=args.build_profile,
                               document=tomllib.loads(original.decode("utf-8-sig")))
        if project.source is None:
            raise ValueError("set project.source to the application entry file")
        target = args.target or project.target
        if target not in TARGETS:
            target = host_target()
        selection, options = project.native_selection(target, args.cc, args.linux_libc)
        name = project.artifact_name(project.source)
        executable = name + (".exe" if target == WINDOWS else "")
        destination = (args.output or manifest.parent / "output" / "dist").resolve()
        destination.mkdir(parents=True, exist_ok=True)

        with work_directory(".yc-app-", parent=destination) as staging:
            app = staging / "app"
            app.mkdir()
            command = ["--project", str(manifest), "--target", target, "-o", str(app / executable)]
            if args.build_profile is not None:
                command.extend(("--build-profile", args.build_profile))
            if args.cc is not None:
                command.extend(("--cc", args.cc))
            if args.linux_libc is not None:
                command.extend(("--linux-libc", args.linux_libc))
            if args.no_cache:
                command.append("--no-cache")
            if args.locked or original_lock is not None:
                command.append("--locked")
            if status := compile_program(command, announce_native=False):
                return status
            if manifest.read_bytes() != original or (lock.read_bytes() if lock.is_file() else None) != original_lock:
                raise ValueError("project dependencies changed during the build")

            metadata, files = stage_application_files(app, project.assets, target, selection, executable,
                                                     options.get("native_package"))
            identity = sha256(metadata.encode("utf-8")).hexdigest()[:16]
            published = destination / f"{name}-{target}-{identity}"
            if not _published(published, metadata, files):
                if published.exists() or published.is_symlink():
                    raise ValueError(f"application output already exists with different contents: {published}")
                try:
                    replace_output(app, published)
                except OSError:
                    if not _published(published, metadata, files):
                        raise
            recent = {"directory": published.name, "program": executable}
            save_ir(destination / f"{name}-{target}.json", json.dumps(recent, ensure_ascii=False, indent=2) + "\n")
        print(published)
    except (NativeError, OSError, ValueError) as error:
        print(f"yc build: {error}", file=sys.stderr)
        return 1
    return 0
