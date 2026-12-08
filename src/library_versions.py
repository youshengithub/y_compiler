"""Match catalog versions against Y dependency requirements."""

from dataclasses import dataclass
from functools import lru_cache
from operator import ge, gt, le, lt
import re


VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]*")
_SEMVER_CORE = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
_SEMVER_IDENTIFIERS = r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
_BUILD_METADATA = rf"(?:\+{_SEMVER_IDENTIFIERS})?"
_SEMVER = _SEMVER_CORE + rf"(?:-({_SEMVER_IDENTIFIERS}))?" + _BUILD_METADATA
_RELEASE = re.compile(_SEMVER)
_CLAUSE = re.compile(r"(>=|<=|>|<|~|\^)[ \t]*" + _SEMVER)
_COMPARISONS = {">=": ge, ">": gt, "<=": le, "<": lt}


def _core_rank(numbers):
    return tuple((len(number), number) for number in numbers)


def _release_rank(numbers, prerelease):
    identifiers = []
    for identifier in prerelease.split(".") if prerelease is not None else ():
        if identifier.isdigit():
            if len(identifier) > 1 and identifier.startswith("0"):
                raise ValueError("a numeric prerelease identifier cannot start with zero")
            identifiers.append((0, (len(identifier), identifier)))
        else:
            identifiers.append((1, identifier))
    return _core_rank(numbers), prerelease is None, tuple(identifiers)


@lru_cache(maxsize=1024)
def release_precedence(version):
    release = _RELEASE.fullmatch(version)
    if release is None:
        return None
    *numbers, prerelease = release.groups()
    try:
        return _release_rank(numbers, prerelease)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class VersionRange:
    text: str | None
    exact: str | None = None
    bounds: tuple = ()
    prefixes: tuple = ()
    prerelease_cores: frozenset = frozenset()

    def matches(self, version):
        if self.exact is not None:
            return version == self.exact
        rank = release_precedence(version)
        if rank is None:
            return False
        core, stable, _ = rank
        if not stable and core not in self.prerelease_cores:
            return False
        return (all(compare(rank, boundary) for compare, boundary in self.bounds)
                and all(core[:len(prefix)] == prefix for prefix in self.prefixes))


@lru_cache(maxsize=512)
def parse_requirement(text):
    if text is None:
        return VersionRange(None)
    if VERSION.fullmatch(text):
        return VersionRange(text, exact=text)
    bounds = []
    prefixes = []
    prerelease_cores = set()
    for clause in text.split(","):
        match = _CLAUSE.fullmatch(clause.strip())
        if match is None:
            raise ValueError("use an exact version or comma-separated ranges with ^, ~, >=, >, <= or <")
        operator, *numbers, prerelease = match.groups()
        boundary = _release_rank(numbers, prerelease)
        core, stable, _ = boundary
        if not stable:
            prerelease_cores.add(core)
        if operator in _COMPARISONS:
            bounds.append((_COMPARISONS[operator], boundary))
        else:
            shared = 2 if operator == "~" else next((index for index, number in enumerate(numbers, 1)
                                                     if number != "0"), 3)
            bounds.append((ge, boundary))
            prefixes.append(core[:shared])
    return VersionRange(text, bounds=tuple(bounds), prefixes=tuple(prefixes),
                        prerelease_cores=frozenset(prerelease_cores))


def matches_version(version, requirement):
    return parse_requirement(requirement).matches(version)
