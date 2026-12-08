"""Bounded event recorder used by an interactive Y VM debug session."""

from collections import deque
from threading import Lock
from time import monotonic_ns


class RuntimeTrace:
    def __init__(self, limit=256):
        self._events = deque(maxlen=limit)
        self._lock = Lock()
        self._start = 0
        self._total = 0
        self._generation = 0
        self.enabled = False

    def snapshot(self, *, enabled=None, after=0):
        with self._lock:
            if enabled is not None:
                if enabled and not self.enabled:
                    self._events.clear()
                    self._start = monotonic_ns()
                    self._total = 0
                    self._generation += 1
                    after = 0
                self.enabled = enabled
            return {"enabled": self.enabled, "generation": self._generation, "total": self._total,
                    "discarded": self._total - len(self._events),
                    "events": [event for event in self._events if event["id"] > after]}

    def record(self, kind, thread_id, thread_name, *, function=None, location=None, detail=None):
        with self._lock:
            if not self.enabled:
                return
            self._total += 1
            event = {"id": self._total, "ms": (monotonic_ns() - self._start) // 1_000_000, "kind": kind,
                     "threadId": thread_id, "threadName": thread_name}
            if function:
                event["function"] = function
            if location:
                event["source"], event["line"] = location
            if detail:
                event["detail"] = detail
            self._events.append(event)
