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
        self.external = False

    @property
    def external_generation(self):
        return self._generation if self.enabled and self.external else None

    def snapshot(self, *, enabled=None, external=False, after=0):
        with self._lock:
            if enabled is not None:
                if enabled and not self.enabled:
                    self._events.clear()
                    self._start = monotonic_ns()
                    self._total = 0
                    self._generation += 1
                    self.external = external
                    after = 0
                self.enabled = enabled
            return {"enabled": self.enabled, "external": self.external, "generation": self._generation, "total": self._total,
                    "discarded": self._total - len(self._events),
                    "events": [event for event in self._events if event["id"] > after]}

    def record(self, kind, thread_id, thread_name, *, function=None, location=None, detail=None,
               resource=None, duration_us=None, failed=False, generation=None):
        with self._lock:
            if not self.enabled or (generation is not None and generation != self._generation):
                return
            self._total += 1
            elapsed_us = (monotonic_ns() - self._start) // 1000
            event = {"id": self._total, "ms": elapsed_us // 1000, "us": elapsed_us, "kind": kind,
                     "threadId": thread_id, "threadName": thread_name}
            if function:
                event["function"] = function
            if location:
                event["source"], event["line"] = location
            if detail:
                event["detail"] = detail
            if resource is not None:
                event["resource"] = resource
            if duration_us is not None:
                event["durationUs"] = duration_us
            if failed:
                event["failed"] = True
            self._events.append(event)
