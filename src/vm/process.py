"""Blocking subprocess service shared by the VM's standard process API."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryFile


def run_process(arguments, timeout, stdout, stderr):
    if os.name == "nt" and Path(arguments[0]).suffix.lower() in {".bat", ".cmd"}:
        return None
    try:
        with TemporaryFile() as output, TemporaryFile() as errors:
            try:
                finished = subprocess.run(arguments, stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                                          timeout=timeout / 1000, check=False,
                                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                status, timed_out = finished.returncode, 0
            except subprocess.TimeoutExpired:
                status, timed_out = -1, 1
            lengths, truncated = [], []
            for file, destination in ((output, stdout), (errors, stderr)):
                file.seek(0)
                lengths.append(file.readinto(destination))
                truncated.append(int(bool(file.read(1))))
        return status, timed_out, *lengths, *truncated
    except (OSError, ValueError, OverflowError):
        return None
