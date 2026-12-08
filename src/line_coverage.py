"""Aggregate VM statement entries into a portable LCOV line report."""

from collections import Counter, defaultdict
from threading import Lock


class LineCoverage:
    def __init__(self, locations):
        self.locations = dict(locations)
        self._hits = Counter()
        self._lock = Lock()
        if any("\r" in path or "\n" in path for path, _ in self.locations.values()):
            raise ValueError("LCOV source paths cannot contain a line ending")

    def merge(self, hits):
        with self._lock:
            self._hits.update(hits)

    def lcov(self):
        by_path = defaultdict(dict)
        with self._lock:
            hits = self._hits.copy()
        for pc, (path, line) in self.locations.items():
            lines = by_path[path]
            lines[line] = max(lines.get(line, 0), hits[pc])

        return _render(by_path)


def _render(by_path):
    output = []
    for path, lines in sorted(by_path.items()):
        output.append(f"SF:{path}\n")
        output.extend(f"DA:{line},{count}\n" for line, count in sorted(lines.items()))
        output.extend((f"LF:{len(lines)}\n", f"LH:{sum(count > 0 for count in lines.values())}\n",
                       "end_of_record\n"))
    return "".join(output)


def merge_reports(reports):
    """Combine the line records emitted by this runtime in independent tests."""
    by_path = defaultdict(Counter)
    for report in reports:
        path = None
        for record in report.read_text(encoding="utf-8").split("\n"):
            if not record:
                continue
            kind, _, value = record.partition(":")
            if kind == "SF":
                if path is not None or not value:
                    raise ValueError(f"invalid source record in {report}")
                path = value
            elif kind == "DA":
                number, count = map(int, value.split(","))
                if path is None or number < 1 or count < 0:
                    raise ValueError(f"invalid line counter in {report}")
                by_path[path][number] += count
            elif record == "end_of_record" and path is not None:
                path = None
            elif kind not in {"LF", "LH"} or path is None:
                raise ValueError(f"invalid coverage record in {report}")
        if path is not None:
            raise ValueError(f"incomplete coverage section in {report}")
    return _render(by_path), frozenset(by_path)
