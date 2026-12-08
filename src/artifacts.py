"""Publish completed artifacts from staging on the destination filesystem."""

from contextlib import contextmanager
import os
from pathlib import Path, PurePosixPath
import re
from shutil import rmtree
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

try:
    from ntpath import isreserved as is_windows_reserved
except ImportError:
    from pathlib import PureWindowsPath

    def is_windows_reserved(name):
        return PureWindowsPath(name).is_reserved()


_INVALID_FILE_CHARACTER = re.compile(r'[\\:<>"|?*\x00-\x1f]')


def portable_path(name, *, label="artifact path", directory=False):
    if directory and name == ".":
        return PurePosixPath(name)
    if not isinstance(name, str) or not name:
        raise ValueError(f"empty or invalid {label}")
    path = PurePosixPath(name)
    if path.is_absolute() or path.as_posix() != name or name == "." or any(
        part == ".." or _INVALID_FILE_CHARACTER.search(part) or part.endswith((".", " "))
        or is_windows_reserved(part) for part in path.parts
    ):
        raise ValueError(f"invalid {label} {name!r}")
    return path


def new_work_directory(prefix, parent):
    parent = Path(parent).resolve()
    if os.name != "nt":
        return Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    # Staged inputs and outputs must be accessible to the selected compiler and linker.
    while True:
        directory = parent / f"{prefix}{uuid4().hex[:12]}"
        try:
            directory.mkdir()
        except FileExistsError:
            continue
        return directory


@contextmanager
def work_directory(prefix, *, parent=None, ignore_cleanup_errors=False):
    parent = Path(tempfile.gettempdir() if parent is None else parent).resolve()
    directory = new_work_directory(prefix, parent)
    try:
        yield directory
    finally:
        for attempt in range(6):
            if not directory.is_dir() or directory.is_symlink() or directory.resolve().parent != parent:
                break
            try:
                rmtree(directory, ignore_errors=ignore_cleanup_errors)
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 5:
                    raise
                # The executable can remain briefly locked after the linker or child exits.
                time.sleep(0.05 * (attempt + 1))


def replace_output(staged, output):
    for attempt in range(4):
        try:
            os.replace(staged, output)
            return
        except PermissionError as error:
            # A concurrent Windows replace can briefly lock the destination.
            if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 3:
                raise
            time.sleep(0.015 * (attempt + 1))


def artifact_url(value, description):
    origin = urlsplit(value)
    if (origin.scheme not in {"http", "https"} or not origin.hostname or origin.username is not None
            or "?" in value or "#" in value or any(character.isspace() for character in value)):
        raise ValueError(f"{description} requires an HTTP(S) URL without credentials, spaces or a query")
    return origin
