"""Load project paths and native build options from yproject.toml."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import isfinite
from pathlib import Path, PurePosixPath
import re
import tomllib
from typing import TYPE_CHECKING

from .artifacts import portable_path
from .native import (
    ABI_TARGETS, CPP_STANDARDS, LINUX_LIBCS, NATIVE_SANITIZERS, OPT_LEVELS, TARGETS,
    is_native_library_path, select_native_abi,
)
from .targets import PROJECT_TARGETS

if TYPE_CHECKING:
    from .library_manager import LocalLibrary


_PROJECT_KEYS = {"name", "source", "entry", "target", "output", "include_dirs", "strict_includes"}
_NATIVE_KEYS = {
    "compiler", "cpp_standard", "sources", "libraries", "runtime_libraries", "c_headers", "cpp_headers", "include_dirs",
    "optimization", "cache_dir", "timeout", "debug", "windows_gui", "gui_backend", "defines", "packages",
    "pkg_config", "pkg_config_static", "sanitizers", "rpaths", "linux_libc",
}
_LIBRARY_NATIVE_KEYS = (
    "native_source", "native_lib", "native_runtime_library", "native_c_header", "native_cpp_header",
    "native_include_dir", "native_package",
)
_BINDING_LISTS = {
    "symbols": "symbol", "enums": "enum", "constants": "constant", "overloads": "overload", "c_strings": "c_string",
    "text_outputs": "text_output", "pointer_args": "pointer_arg", "buffer_args": "buffer_arg", "packed_args": "packed_arg",
    "owned_text_results": "owned_text_result", "status_results": "status_result",
    "argument_values": "argument_value", "discard_outputs": "discard_output",
    "variadics": "variadic",
}
_BINDING_KEYS = {
    "header", "include_as", "language", "output", "prefix", "all", "namespace", "skip_unsupported", "exports", "resources",
    *_BINDING_LISTS,
}
_BINDING_RESOURCE_KEYS = {"acquire", "release", "output", "methods", "release_status", "release_on_error",
                          "receiver", "method"}
_MODULE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*")
_ENTRY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:::[A-Za-z][A-Za-z0-9_]*)*")


@dataclass(frozen=True, slots=True)
class Project:
    source: Path | None
    target: str | None
    output: Path | None
    include_dirs: tuple[Path, ...]
    strict_includes: bool
    native_options: dict
    profiles: tuple[str, ...] = ()
    libraries: tuple[LocalLibrary, ...] = ()
    direct_dependencies: tuple[str, ...] = ()
    library_index: str | None = None
    library_manifests: tuple[tuple[str, Path], ...] = ()
    registry_libraries: tuple[tuple[str, Path], ...] = ()
    wheel_url: str | None = None
    bindings: dict = field(default_factory=dict)
    modules: dict[str, Path] = field(default_factory=dict)
    entry: str | None = None
    native_targets: dict = field(default_factory=dict)
    name: str | None = None
    assets: dict[PurePosixPath, Path] = field(default_factory=dict)

    def artifact_name(self, source):
        if self.name is not None and self.source == source.resolve():
            return self.name
        return source.stem

    def native_options_for(self, target):
        return self.native_targets.get(target, self.native_options)

    def native_selection(self, platform, compiler=None, linux_libc=None):
        options = self.native_options_for(platform)
        if platform not in TARGETS or not any(ABI_TARGETS.get(target) == platform for target in self.native_targets):
            return platform, options
        initial_compiler = compiler or options.get("cc")
        initial_libc = linux_libc or options.get("linux_libc")
        selection, inferred_libc = select_native_abi(platform, initial_compiler, initial_libc)
        selected = self.native_abi_options(platform, selection)
        final_compiler = compiler or selected.get("cc")
        final_libc = linux_libc or selected.get("linux_libc") or inferred_libc
        if (final_compiler, final_libc) != (initial_compiler, initial_libc or inferred_libc):
            verified, _ = select_native_abi(platform, final_compiler, final_libc)
            if verified != selection:
                raise ValueError(f"native target {selection!r} settings select {verified!r}; "
                                 "set the compiler and libc in the platform settings")
        if final_libc is not None:
            selected = selected | {"linux_libc": final_libc}
        return selection, selected

    def native_abi_options(self, platform, selection):
        for library in self.libraries:
            variants = library.native_targets
            supported = [target for target in variants if ABI_TARGETS.get(target) == platform]
            if supported and platform not in variants and selection not in variants:
                raise ValueError(f"library {library.name!r} has no native inputs for {selection!r}; "
                                 f"available targets: {', '.join(sorted(supported))}")
        return self.native_targets.get(selection, self.native_options_for(platform))

    @property
    def binding_files(self):
        paths = []
        for recipe in self.bindings.values():
            if not recipe["header"].startswith("<"):
                paths.append(Path(recipe["header"]))
            if output := recipe.get("output"):
                paths.append(output)
        return tuple(dict.fromkeys(paths))


def manifest_path(path):
    return (path / "yproject.toml" if path.is_dir() else path).resolve()


def find_project(path, *, root=None):
    path = Path(path).resolve()
    directory = path if path.is_dir() else path.parent
    for parent in (directory, *directory.parents):
        manifest = parent / "yproject.toml"
        if manifest.is_file():
            return manifest
        if parent == root:
            break
    return None


def _table(document, key, allowed):
    values = document.get(key, {})
    if not isinstance(values, dict):
        raise ValueError(f"{key} must be a table")
    extra = values.keys() - allowed
    if extra:
        raise ValueError(f"unknown setting {key}.{min(extra)}")
    return values


def _string(value, field):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError(f"{field} must be a nonempty string")
    return value


def entry_name(value, field):
    name = _string(value, field)
    if not _ENTRY_NAME.fullmatch(name):
        raise ValueError(f"{field} must be a Y function name")
    return name


def _strings(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list of strings")
    return [_string(item, field) for item in value]


def _flag(value, field):
    if type(value) is not bool:
        raise ValueError(f"{field} must be true or false")
    return value


def _binding_resources(section, location):
    if not isinstance(section, dict):
        raise ValueError(f"{location} must be a table")
    resources = {}
    for name in section:
        fields = _table(section, name, _BINDING_RESOURCE_KEYS)
        label = f"{location}.{name}"
        resource = {key: _string(fields.get(key), f"{label}.{key}") for key in ("acquire", "release")}
        for key in ("receiver", "method"):
            if key in fields:
                resource[key] = _string(fields[key], f"{label}.{key}")
        if "output" in fields:
            position = fields["output"]
            if type(position) is not int or position < 1:
                raise ValueError(f"{label}.output must be a positive argument number")
            resource["output"] = position
        for key in ("release_status", "release_on_error"):
            if key in fields:
                resource[key] = _flag(fields[key], f"{label}.{key}")
        methods = fields.get("methods", {})
        if not isinstance(methods, dict):
            raise ValueError(f"{label}.methods must be a table")
        resource["methods"] = {symbol: _string(alias, f"{label}.methods.{symbol}")
                               for symbol, alias in methods.items()}
        resources[name] = resource
    return resources


def _binding_recipes(base, document):
    sections = document.get("bindings", {})
    if not isinstance(sections, dict):
        raise ValueError("bindings must be a table")
    recipes = {}
    for name in sections:
        fields = _table(sections, name, _BINDING_KEYS)
        location = f"bindings.{name}"
        header = _string(fields.get("header"), f"{location}.header")
        options = {"header": header if header.startswith("<") else str((base / header).resolve())}
        for key in ("include_as", "prefix", "namespace"):
            if key in fields:
                options[key] = _string(fields[key], f"{location}.{key}")
        for key in ("all", "skip_unsupported"):
            if key in fields:
                options[key] = _flag(fields[key], f"{location}.{key}")
        for key, option in _BINDING_LISTS.items():
            if key in fields:
                options[option] = _strings(fields[key], f"{location}.{key}")
        if "exports" in fields:
            exports = fields["exports"]
            if not isinstance(exports, dict):
                raise ValueError(f"{location}.exports must be a table")
            options["exports"] = [f"{symbol}={_string(alias, f'{location}.exports.{symbol}')}"
                                  for symbol, alias in exports.items()]
        if "resources" in fields:
            options["resources"] = _binding_resources(fields["resources"], f"{location}.resources")
        if "language" in fields:
            options["language"] = _choice(fields["language"], f"{location}.language", ("c", "cpp"))
        if "output" in fields:
            options["output"] = (base / _string(fields["output"], f"{location}.output")).resolve()
        if options.get("all") and options.get("symbol"):
            raise ValueError(f"{location} accepts either all=true or symbols")
        recipes[name] = options
    return recipes


def _module_paths(base, document):
    modules = document.get("modules", {})
    if not isinstance(modules, dict):
        raise ValueError("modules must be a table")
    paths = {}
    for name, path in modules.items():
        if not _MODULE_NAME.fullmatch(name) or name.partition(".")[0] == "std":
            raise ValueError(f"invalid or reserved module name {name!r}")
        paths[name] = (base / _string(path, f"modules.{name}")).resolve()
    return paths


def application_name(value):
    name = portable_path(value, label="project.name")
    if len(name.parts) != 1:
        raise ValueError("project.name requires a single file name")
    return name.name


def _asset_paths(base, document):
    assets = document.get("assets", {})
    if not isinstance(assets, dict):
        raise ValueError("assets must be a table")
    return {portable_path(destination, label="application asset path"):
            (base / _string(source, f"assets.{destination}")).resolve()
            for destination, source in assets.items()}


def _choice(value, field, options):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or value not in options:
        raise ValueError(f"{field} must be one of {', '.join(options)}")
    return value


def load_project(path, *, profile=None, document=None, registry_pins=None):
    if document is None:
        document = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    project = _project_options(path, document, profile)
    libraries = manifests = registry = ()
    if "dependencies" in document:
        from .library_manager import resolve_project_libraries

        libraries, manifests, registry = resolve_project_libraries(path, document, pins=registry_pins)
    native = _merge_library_options(project.native_options, libraries)
    targets = set(project.native_targets)
    for library in libraries:
        targets.update(library.native_targets)
    targets.update(ABI_TARGETS[target] for target in tuple(targets) if target in ABI_TARGETS)
    native_targets = {
        target: _merge_library_options(_with_native_target(project.native_options,
                                                           _select_variant(project.native_targets, target)),
                                       libraries, target)
        for target in (*TARGETS, *ABI_TARGETS)
        if target in targets
    }
    include_dirs = list(project.include_dirs)
    for library in libraries:
        include_dirs.extend(library.include_dirs)
    return replace(project, include_dirs=tuple(dict.fromkeys(include_dirs)), native_options=native, libraries=libraries,
                   direct_dependencies=tuple(document.get("dependencies", ())), library_manifests=manifests,
                   registry_libraries=registry, native_targets=native_targets)


def _with_native_target(options, variant):
    if not variant:
        return options
    selected = options | variant
    for key, value in variant.items():
        if isinstance(value, list) and key in options:
            selected[key] = list(dict.fromkeys([*options[key], *value]))
    return selected


def _select_variant(variants, target):
    return variants.get(ABI_TARGETS.get(target), {}) | variants.get(target, {})


def _merge_library_options(options, libraries, target=None):
    native = options.copy()
    definitions = []
    for library in libraries:
        selected = _with_native_target(library.native_options, _select_variant(library.native_targets, target))
        definitions.extend(selected.get("native_define", ()))
        for key in _LIBRARY_NATIVE_KEYS:
            if inputs := selected.get(key):
                native[key] = list(dict.fromkeys([*native.get(key, ()), *inputs]))
    if definitions:
        native["native_define"] = [*definitions, *native.get("native_define", ())]
    return native


def _project_options(path, document, profile=None):
    extra = document.keys() - {
        "project", "native", "profiles", "dependencies", "library", "tests", "registry", "bindings", "modules", "assets",
    }
    if extra:
        raise ValueError(f"unknown project section {min(extra)}")
    project = _table(document, "project", _PROJECT_KEYS)
    native = _table(document, "native", _NATIVE_KEYS | {"targets"})
    registry = _table(document, "registry", {"index", "wheel_url"})
    library_index = _string(registry["index"], "registry.index") if "index" in registry else None
    wheel_url = _string(registry["wheel_url"], "registry.wheel_url") if "wheel_url" in registry else None
    profiles = document.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ValueError("profiles must be a table")
    if profile is not None:
        if profile not in profiles:
            available = ", ".join(sorted(profiles)) or "none"
            raise ValueError(f"unknown build profile {profile!r}; available profiles: {available}")
        settings = _table(profiles, profile, {"project", "native"})
        project = project | _table(settings, "project", _PROJECT_KEYS)
        native = native | _table(settings, "native", _NATIVE_KEYS | {"targets"})
    base = path.parent
    name = application_name(project["name"]) if "name" in project else None
    source = (base / _string(project["source"], "project.source")).resolve() if "source" in project else None
    entry = entry_name(project["entry"], "project.entry") if "entry" in project else None
    if entry is not None and source is None:
        raise ValueError("project.entry requires project.source")
    target = _choice(project["target"], "project.target", PROJECT_TARGETS) if "target" in project else None
    output = (base / _string(project["output"], "project.output")).resolve() if "output" in project else None
    include_paths = _strings(project.get("include_dirs", []), "project.include_dirs")
    include_dirs = tuple((base / item).resolve() for item in include_paths)
    strict = _flag(project.get("strict_includes", False), "project.strict_includes")
    variants = native.get("targets", {})
    if not isinstance(variants, dict):
        raise ValueError("native.targets must be a table")
    target_options = {}
    for selector in variants:
        if selector not in (*TARGETS, *ABI_TARGETS):
            raise ValueError(f"unknown native target {selector!r}")
        target_options[selector] = _native_options(base, _table(variants, selector, _NATIVE_KEYS),
                                                   f"native.targets.{selector}")
    return Project(source, target, output, include_dirs, strict, _native_options(base, native), tuple(sorted(profiles)),
                   library_index=library_index, wheel_url=wheel_url, bindings=_binding_recipes(base, document),
                   modules=_module_paths(base, document), entry=entry, native_targets=target_options,
                   name=name, assets=_asset_paths(base, document))


def _native_options(base, native, field="native"):
    options = {}
    if "defines" in native:
        options["native_define"] = _strings(native["defines"], f"{field}.defines")
    if "packages" in native:
        options["native_package"] = _strings(native["packages"], f"{field}.packages")
    if "rpaths" in native:
        options["native_rpath"] = _strings(native["rpaths"], f"{field}.rpaths")
    if "sanitizers" in native:
        options["native_sanitizer"] = [_choice(name, f"{field}.sanitizers", NATIVE_SANITIZERS)
                                       for name in _strings(native["sanitizers"], f"{field}.sanitizers")]
    for key, option in (("sources", "native_source"), ("include_dirs", "native_include_dir")):
        if key in native:
            options[option] = [(base / item).resolve() for item in _strings(native[key], f"{field}.{key}")]
    for key, option in (("c_headers", "native_c_header"), ("cpp_headers", "native_cpp_header")):
        if key in native:
            headers = _strings(native[key], f"{field}.{key}")
            options[option] = [_header(base, header) for header in headers]
    if "libraries" in native:
        names = _strings(native["libraries"], f"{field}.libraries")
        options["native_lib"] = [str((base / name).resolve()) if is_native_library_path(name) else name
                                 for name in names]
    if "runtime_libraries" in native:
        paths = (base / item for item in _strings(native["runtime_libraries"], f"{field}.runtime_libraries"))
        options["native_runtime_library"] = [path.parent.resolve() / path.name for path in paths]
    for key, option in (("compiler", "cc"), ("pkg_config", "pkg_config")):
        if key in native:
            executable = _string(native[key], f"{field}.{key}")
            options[option] = str((base / executable).resolve()) if "/" in executable or "\\" in executable else executable
    if "cache_dir" in native:
        options["cache_dir"] = (base / _string(native["cache_dir"], f"{field}.cache_dir")).resolve()
    for key, option, choices in (
        ("cpp_standard", "cpp_standard", CPP_STANDARDS),
        ("optimization", "opt_level", OPT_LEVELS),
        ("gui_backend", "gui_backend", ("tk", "win32")),
        ("linux_libc", "linux_libc", LINUX_LIBCS),
    ):
        if key in native:
            options[option] = _choice(native[key], f"{field}.{key}", choices)
    for key, option in (("debug", "native_debug"), ("windows_gui", "windows_gui"), ("pkg_config_static", "pkg_config_static")):
        if key in native:
            options[option] = _flag(native[key], f"{field}.{key}")
    if "timeout" in native:
        timeout = native["timeout"]
        try:
            valid_timeout = type(timeout) in {float, int} and timeout > 0 and isfinite(timeout)
        except OverflowError:
            valid_timeout = False
        if not valid_timeout:
            raise ValueError(f"{field}.timeout must be positive and finite")
        options["cc_timeout"] = timeout
    return options


def _header(base, name):
    if name.startswith("<") and name.endswith(">"):
        return name
    path = base / name
    if path.is_file() or "/" in name or "\\" in name:
        return str(path.resolve())
    return name
