"""Restore a project's locked environment and Y libraries."""

import argparse
from pathlib import Path
from subprocess import TimeoutExpired
import sys

from .doctor import main as doctor
from .library_manager import LOCK_NAME, _configured_index, add_library_sync_arguments, sync_libraries
from .project import find_project, manifest_path
from .project_environment import ENV_LOCK_NAME, ProjectEnvironments, add_environment_sync_arguments


def main(argv):
    parser = argparse.ArgumentParser(prog="yc sync", description=__doc__)
    parser.add_argument("--project", type=Path, help="project directory or yproject.toml")
    parser.add_argument("--check-native", action="store_true", help="also verify the C and C++ tools")
    parser.add_argument("--build-profile", metavar="NAME", help="profile to use for the native probes")
    parser.add_argument("--from-directory", type=Path, help="restore whichever locks exist using an offline release directory")
    add_library_sync_arguments(parser)
    add_environment_sync_arguments(parser)
    args = parser.parse_args(argv)
    if args.build_profile is not None and not args.check_native:
        parser.error("--build-profile requires --check-native")
    if args.from_directory is not None and any(
            source is not None for source in (args.wheel, args.wheel_dir, args.wheel_url, args.index)):
        parser.error("--from-directory cannot be combined with --wheel, --wheel-dir, --wheel-url or --index")
    manifest = manifest_path(args.project) if args.project is not None else find_project(Path.cwd())
    try:
        if manifest is None or not manifest.is_file():
            raise ValueError("no yproject.toml found")
        library_lock = (manifest.parent / LOCK_NAME).exists()
        env_lock = (manifest.parent / ENV_LOCK_NAME).exists()
        if not library_lock and (args.bundle or args.bundle_dir or args.index is not None or args.repair):
            raise ValueError(f"no {LOCK_NAME} found; run yc lib lock")
        if not env_lock and any(item is not None for item in (args.wheel, args.wheel_dir, args.wheel_url, args.python)):
            raise ValueError(f"no {ENV_LOCK_NAME} found; run yc env lock")
        if not (library_lock or env_lock):
            raise ValueError("no project locks found; run yc lib lock or yc env lock")
        if library_lock:
            directories = list(args.bundle_dir)
            index = None
            if args.from_directory is None:
                index = args.index if args.index is not None else _configured_index(manifest)
            else:
                directories.append(args.from_directory)
            for backup in sync_libraries(manifest, args.bundle, bundle_dirs=directories, index=index, repair=args.repair):
                print(f"Saved modified library to {backup}", flush=True)
            print(f"Libraries verified against {LOCK_NAME}", flush=True)
        environments = None
        if env_lock:
            environments = ProjectEnvironments(manifest)
            record = environments.sync(args.wheel, args.from_directory or args.wheel_dir, args.python, args.wheel_url)
            print(f"{record['name']}  Y {record['y']}  {record['python']}", flush=True)
        if args.check_native:
            arguments = ["doctor", "--project", str(manifest), "--check-native", "--check-locks"]
            if args.build_profile is not None:
                arguments.extend(("--build-profile", args.build_profile))
            return environments.run(None, arguments, locked=True) if environments else doctor(arguments[1:])
    except (OSError, ValueError, TimeoutExpired) as error:
        print(f"yc sync: {error}", file=sys.stderr)
        return 1
    return 0
