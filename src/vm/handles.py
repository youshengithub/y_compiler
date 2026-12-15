"""Shared handle allocator and storage limit for VM values and host services."""

from itertools import count
from threading import Lock

from ..ir import I64_MAX

MAX_BUFFER_BYTES = 256 * 1024 * 1024


class SystemHandles:
    def __init__(self):
        self._files = count(1, 2)
        self._sockets = count(2, 2)
        self._lock = Lock()

    def claim(self, *, network=False):
        with self._lock:
            handle = next(self._sockets if network else self._files)
        if handle > I64_MAX - 2:
            raise OverflowError("host service handles exhausted")
        return handle

    def allocate(self, resource, *, network=False):
        try:
            return self.claim(network=network)
        except OverflowError:
            resource.close()
            raise
