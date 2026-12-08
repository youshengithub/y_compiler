"""Build and read static catalogs of versioned Y library bundles."""

import json
from collections import defaultdict
from functools import cache
from itertools import groupby
from pathlib import Path
from shutil import copyfile, copyfileobj
import tomllib
from urllib.request import urlopen

from .artifacts import artifact_url, replace_output, work_directory
from .cli import save_ir
from .library_bundle import _CHECKSUM, bundle_digest, bundle_identity, install_bundle, stage_bundle
from .library_manager import (
    LOCK_NAME, LibraryVersionConflict, RegistryResolutionError, _NAME, _dependencies, _identity, _library_reference,
    _read_lock, edit_dependencies, read_library_manifest, registry_lock_pins, resolve_libraries,
)
from .library_versions import VERSION as _VERSION, matches_version, parse_requirement, release_precedence
from .native import cache_entry_lock
from .project import _project_options


_CATALOG = "index.json"
_MAX_CATALOG = 8 * 1024 * 1024


class _BuildAmbiguity(RegistryResolutionError):
    """A release fits the graph, but multiple builds remain compatible."""


def index_source(value, *, base=None):
    if value is None:
        return None
    if isinstance(value, str):
        if not value:
            raise ValueError("a bundle index requires a folder or an HTTP(S) URL")
        if "://" in value or value.lower().startswith(("http:", "https:")):
            return value.rstrip("/")
    return ((base if base is not None else Path.cwd()) / value).resolve()


def _open_index_entry(index, name):
    if isinstance(index, Path):
        if not index.is_dir():
            raise ValueError(f"library catalog folder does not exist or is not a directory: {index}")
        path = index / name
        if not path.is_file():
            raise ValueError(f"library catalog entry does not exist or is not a file: {path}")
        return path.open("rb")
    artifact_url(index, "a bundle index")
    return urlopen(f"{index}/{name}", timeout=30)


def download_bundle(index, digest, directory):
    package = directory / f"{digest}.ylib"
    with _open_index_entry(index, package.name) as source, package.open("xb") as output:
        copyfileobj(source, output)
    if bundle_digest(package) != digest:
        raise ValueError(f"downloaded bundle SHA-256 does not match: {package.name}")
    return package


def _read_catalog(source):
    data = source.read(_MAX_CATALOG + 1)
    if len(data) > _MAX_CATALOG:
        raise ValueError("library catalog is too large")
    document = json.loads(data)
    entries = document.get("libraries") if isinstance(document, dict) and document.get("format") == 1 else None
    if not isinstance(entries, list):
        raise ValueError("invalid library catalog")
    catalog = {}
    for entry in entries:
        if (not isinstance(entry, dict) or entry.keys() != {"name", "version", "sha256"}
                or not all(isinstance(item, str) for item in entry.values())
                or not _NAME.fullmatch(entry["name"]) or not _VERSION.fullmatch(entry["version"])
                or not _CHECKSUM.fullmatch(entry["sha256"])):
            raise ValueError("invalid library catalog entry")
        identity = entry["name"], entry["version"]
        if identity in catalog:
            raise ValueError(f"duplicate library catalog entry {'@'.join(identity)}")
        catalog[identity] = entry["sha256"]
    return catalog


def _entries(catalog):
    return [{"name": name, "version": version, "sha256": digest}
            for (name, version), digest in sorted(catalog.items())]


def export_index(directory, bundles):
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    catalog_path = directory / _CATALOG
    with cache_entry_lock(catalog_path, required=True):
        if catalog_path.is_symlink():
            raise ValueError("library catalog must be a regular file")
        if catalog_path.is_file():
            with catalog_path.open("rb") as current:
                catalog = _read_catalog(current)
        else:
            catalog = {}
        with work_directory(".yc-index-", parent=directory) as staging:
            exports = {}
            for number, bundle in enumerate(bundles):
                pending = staging / f"{number}.ylib"
                copyfile(bundle, pending)
                name, version = bundle_identity(pending)
                if not _VERSION.fullmatch(version):
                    raise ValueError(f"library {name!r} has an invalid catalog version {version!r}")
                digest = bundle_digest(pending)
                if catalog.setdefault((name, version), digest) != digest:
                    raise ValueError(f"the catalog already contains different contents for {name}@{version}")
                destination = directory / f"{digest}.ylib"
                if destination.is_symlink() or (destination.exists() and bundle_digest(destination) != digest):
                    raise ValueError(f"catalog bundle does not match its digest: {destination}")
                if not destination.exists():
                    exports[destination] = pending
            content = json.dumps({"format": 1, "libraries": _entries(catalog)}, indent=2) + "\n"
            if len(content.encode("utf-8")) > _MAX_CATALOG:
                raise ValueError("library catalog is too large")
            for destination, pending in exports.items():
                replace_output(pending, destination)
            save_ir(catalog_path, content, newline="\n")
    return catalog_path


def _fetch_catalog(index):
    with _open_index_entry(index, _CATALOG) as source:
        return _read_catalog(source)


def search_index(index, query):
    entries = _entries(_fetch_catalog(index_source(index)))
    return [entry for entry in entries if not query or query.casefold() in entry["name"].casefold()]


def outdated_index_libraries(index, manifest, project):
    catalog = _fetch_catalog(index_source(index))
    store = manifest.parent / ".y" / "libraries"
    direct = set(project.direct_dependencies)
    installed = {}
    for library in project.libraries:
        release = release_precedence(library.version)
        if library.name in direct and release and library.manifest.is_relative_to(store):
            installed[library.name] = library.version, release
    latest = {}
    for name, version in catalog:
        ranking = release_precedence(version)
        if name not in installed or ranking is None or not ranking[1] or ranking <= installed[name][1]:
            continue
        previous = latest.get(name)
        if previous is None or previous[0] < ranking:
            latest[name] = ranking, [version]
        elif previous[0] == ranking:
            previous[1].append(version)
    return [{"name": name, "installed": installed[name][0], "available": sorted(latest[name][1])}
            for name in sorted(latest)]


def _version_groups(catalog, name, constraint):
    ranked = {}
    for package, version in catalog:
        if package == name and constraint.matches(version):
            rank = release_precedence(version)
            ranked.setdefault(rank, []).append(version)
    if not ranked:
        selection = name if constraint.text is None else f"{name}@{constraint.text}"
        kind = "version" if constraint.prerelease_cores else "stable version"
        raise ValueError(f"no {kind} matches {selection!r} in the catalog; specify name@version")
    for rank in sorted(ranked, reverse=True):
        yield sorted(ranked[rank])


def _version_selector(package):
    name, explicit, version = package.partition("@")
    if not _NAME.fullmatch(name):
        raise ValueError("use a library name, optionally followed by @version or @range")
    return name, parse_requirement(version if explicit else None)


def _choose_version_groups(catalog, name, constraint):
    version = constraint.exact
    if version is not None:
        if (name, version) not in catalog:
            raise ValueError(f"library {f'{name}@{version}'!r} was not found in the catalog")
        return ((version,),)
    return _version_groups(catalog, name, constraint)


class _CatalogPlan:
    def __init__(self, manifest, index, directory, *, prefer_locked=True):
        self.manifest = manifest
        self.index = index_source(index)
        self.directory = directory
        self.catalog = _fetch_catalog(self.index)
        self.versions = defaultdict(set)
        for name, version in self.catalog:
            self.versions[name].add(version)
        self.archives = {}
        self.paths = {}
        self.staged_digests = {}
        self.published = {}
        self.read_manifest = cache(read_library_manifest)
        self.preferred = {}
        if prefer_locked and (manifest.parent / LOCK_NAME).is_file():
            _, locked = _read_lock(manifest)
            pins = registry_lock_pins(manifest, locked=locked)
            rows = locked.get("libraries") if pins else ()
            if not isinstance(rows, (list, tuple)):
                raise ValueError("invalid library lock")
            versions = {row["name"]: row["version"] for row in rows if isinstance(row, dict)
                        and isinstance(row.get("name"), str) and isinstance(row.get("version"), str)}
            for name, path in pins.items():
                version = versions.get(name)
                if version is None:
                    raise ValueError(f"missing locked version for registry library {name!r}")
                if path.is_file():
                    document = self.read_manifest(path)
                    if _identity(document, path) != (name, version):
                        raise ValueError(f"installed registry library does not match the lock: {name}@{version}")
                    self.preferred[name] = version, path
                elif self.catalog.get((name, version)) == path.relative_to(manifest.parent).parts[2]:
                    self.preferred[name] = version, None

    def install(self, name, version):
        identity = name, version
        if identity not in self.paths:
            digest = self.catalog[identity]
            if digest not in self.archives:
                self.archives[digest] = download_bundle(self.index, digest, self.directory)
            root = self.directory / str(len(self.paths))
            staged = stage_bundle(self.archives[digest], root, expected_digest=digest, expected_identity=identity)
            self.paths[identity] = staged
            self.staged_digests[staged] = digest
        return self.paths[identity]

    def publish(self, path):
        digest = self.staged_digests.get(path)
        if digest is None:
            return path
        if digest not in self.published:
            self.published[digest] = install_bundle(self.manifest, self.archives[digest], expected_digest=digest)
        return self.published[digest]

    @staticmethod
    def _explain(name, requirements):
        return "\n".join(f"  {origin} requires {name}@{requirement}" for requirement, origin in requirements)

    def _candidates(self, name, requirements):
        preferred = self.preferred.get(name)
        acceptable = [version for version in self.versions[name]
                      if all(matches_version(version, requirement) for requirement in requirements)]
        if preferred and all(matches_version(preferred[0], requirement) for requirement in requirements):
            if preferred[0] in acceptable:
                acceptable.remove(preferred[0])
        else:
            preferred = None

        # Exact requirements yield at most one match. Ranges order eligible releases by SemVer precedence.
        if len(acceptable) > 1:
            acceptable.sort(key=lambda version: (release_precedence(version), version), reverse=True)
        return preferred, acceptable

    def resolve(self, document):
        chosen = {}
        candidates_for = cache(self._candidates)

        @cache
        def project_options(path):
            return _project_options(path, self.read_manifest(path))

        def read_project(path, _document):
            return project_options(path)

        def remaining_options():
            requirements = {}

            def selected(name, requirement, origin):
                requirements.setdefault(name, {})[requirement, origin] = None
                if name in chosen and matches_version(chosen[name][0], requirement):
                    return chosen[name][1]
                return None

            resolve_libraries(self.manifest, document, read_project, registry=selected,
                              read_manifest=self.read_manifest)
            pending = []
            for name, constraints in requirements.items():
                if name in chosen:
                    version = chosen[name][0]
                    if any(not matches_version(version, requirement) for requirement, _ in constraints):
                        raise RegistryResolutionError(
                            f"incompatible registry requirements for {name!r}. Tried {version}.\n"
                            f"{self._explain(name, constraints)}"
                        )
                    continue
                preferred, versions = candidates_for(name, frozenset(requirement for requirement, _ in constraints))
                if not preferred and not versions:
                    previews = any(parse_requirement(requirement).prerelease_cores for requirement, _ in constraints)
                    releases = sorted(
                        ((rank, version) for version in self.versions[name]
                         if (rank := release_precedence(version)) is not None and (previews or rank[1])),
                        reverse=True,
                    )
                    available = ", ".join(version for _, version in releases[:5]) or "none"
                    raise RegistryResolutionError(
                        f"no compatible version for {name!r}. Recent {'versions' if previews else 'stable versions'} "
                        f"are {available}.\n"
                        f"{self._explain(name, constraints)}"
                    )
                pending.append((len(versions) + bool(preferred), name, preferred, versions))
            return requirements, pending

        def alternatives(preferred, versions):
            if preferred:
                yield preferred[0], (preferred,)
            for release, group in groupby(versions, key=lambda version: version.split("+", 1)[0]):
                yield release, ((version, None) for version in group)

        def search():
            forced = []
            try:
                while True:
                    requirements, pending = remaining_options()
                    if not pending:
                        return {name: chosen[name][1] for name in requirements}
                    singles = [option for option in pending if option[0] == 1]
                    if not singles:
                        break
                    # Single-candidate packages add constraints without creating a branch.
                    for _, name, preferred, versions in singles:
                        version, path = preferred if preferred else (versions[0], None)
                        chosen[name] = version, path or self.install(name, version)
                        forced.append(name)
                _, name, preferred, versions = min(pending, key=lambda option: (option[0], option[1]))
                first_conflict = None
                for release, group in alternatives(preferred, versions):
                    result = None
                    for version, path in group:
                        chosen[name] = version, path or self.install(name, version)
                        try:
                            compatible = search()
                        except LibraryVersionConflict as error:
                            if first_conflict is None:
                                first_conflict = error
                            continue
                        finally:
                            chosen.pop(name)
                        if result is not None:
                            # An ambiguous child still makes this build compatible.
                            return _BuildAmbiguity(
                                f"multiple builds match {name}@{release}. Use an exact version.\n"
                                f"{self._explain(name, requirements[name])}"
                            )
                        result = compatible
                    if result is not None:
                        return result
                raise first_conflict
            finally:
                for name in forced:
                    chosen.pop(name)

        try:
            result = search()
        except RecursionError as error:
            raise ValueError("library dependency graph is too deep") from error
        if isinstance(result, _BuildAmbiguity):
            raise result
        return result


def resolve_index_libraries(manifest, index, document, *, prefer_locked=True, dry_run=False):
    resolve_libraries(manifest, document, _project_options, allow_unresolved=True)
    with work_directory(".yc-library-download-", parent=manifest.parent) as stage:
        plan = _CatalogPlan(manifest, index, stage, prefer_locked=prefer_locked)
        choices = plan.resolve(document)
        if not dry_run:
            return {name: plan.publish(path) for name, path in choices.items()}


def _plan_index_changes(manifest, index, requests, document, fixed, *, addition=False, dry_run=False):
    installed = _dependencies(document, manifest)
    trial = {name: fixed.get(name, reference) for name, reference in installed.items() if name not in requests}
    resolve_libraries(manifest, document | {"dependencies": trial}, _project_options, allow_unresolved=True)
    first_conflict = None
    names = tuple(requests)
    with work_directory(".yc-library-download-", parent=manifest.parent) as directory:
        plan = _CatalogPlan(manifest, index, directory)
        paths = {}

        def search(level):
            nonlocal first_conflict
            if level == len(names):
                try:
                    pins = plan.resolve(document | {"dependencies": trial})
                except _BuildAmbiguity as error:
                    return error
                except LibraryVersionConflict as error:
                    if first_conflict is None:
                        first_conflict = error
                    return None
                return paths.copy(), pins
            name = names[level]
            try:
                for versions in _choose_version_groups(plan.catalog, name, requests[name]):
                    found = None
                    for version in versions:
                        paths[name] = plan.install(name, version)
                        trial[name] = _library_reference(manifest, paths[name])[1]
                        candidate = search(level + 1)
                        if candidate is None:
                            continue
                        if found is not None:
                            release = version.split("+", 1)[0]
                            return _BuildAmbiguity(
                                f"multiple builds match {name}@{release}. Use an exact version."
                            )
                        found = candidate
                    if found is not None:
                        return found
                return None
            finally:
                trial.pop(name, None)
                paths.pop(name, None)

        chosen = search(0)
        if isinstance(chosen, _BuildAmbiguity):
            raise chosen
        if chosen is not None:
            selected_paths, pins = chosen
            if dry_run:
                return {name: _library_reference(manifest, selected_paths[name])[1] for name in names}, None
            changes = {name: _library_reference(manifest, plan.publish(selected_paths[name]))[1] for name in names}
            return changes, {name: plan.publish(path) for name, path in pins.items()}
    if addition and requests[names[0]].exact is not None:
        raise first_conflict
    raise ValueError(f"no compatible combination of the requested library versions. {first_conflict}")


def plan_index_upgrades(manifest, index, selectors, document, local, *, dry_run=False):
    installed = _dependencies(document, manifest)
    requests = {}
    for selector in selectors:
        name, constraint = _version_selector(selector)
        if name in requests or name in local:
            raise ValueError(f"library {name!r} was specified more than once")
        if name not in installed:
            raise ValueError(f"direct dependency {name!r} is not declared")
        requests[name] = constraint
    return _plan_index_changes(manifest, index, requests, document, local, dry_run=dry_run)


def add_index_library(manifest, index, package, *, update=False):
    name, constraint = _version_selector(package)
    original = manifest.read_bytes()
    document = tomllib.loads(original.decode("utf-8-sig"))
    changes, pins = _plan_index_changes(manifest, index, {name: constraint}, document, {}, addition=True)
    edit_dependencies(manifest, changes, update=update, expected_manifest=original, registry_pins=pins)
    return name, changes[name]["version"]
