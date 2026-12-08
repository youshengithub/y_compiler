"""Compare registry resolution against exhaustive small dependency graphs."""

from itertools import product
from random import Random
import re
import unittest
from unittest.mock import patch

from src.artifacts import work_directory
from src.library_index import _CatalogPlan
from src.library_manager import LibraryVersionConflict, RegistryResolutionError
from tests.harness import seeded_random


RANGES = {
    ">=1.0.0, <4.0.0": (1, 2, 3),
    "^1.0.0": (1,),
    "~2.0.0": (2,),
    "3.0.0": (3,),
    ">=2.0.0, <4.0.0": (2, 3),
    ">=1.0.0, <3.0.0": (1, 2),
}
VERSIONS = (1, 2, 3)
NAMES = ("app-ui", "cache", "codec", "core", "logging")


def plan_for(directory, manifests):
    root = directory / "project.toml"
    catalog = {(name, version): "test" for name, version in manifests}
    locations = {key: directory.joinpath(*key, "yproject.toml") for key in catalog}
    contents = {
        locations[name, version]: {
            "library": {"name": name, "version": version},
            "dependencies": {dependency: {"version": spec} for dependency, spec in dependencies.items()},
        }
        for (name, version), dependencies in manifests.items()
    }
    with patch("src.library_index._fetch_catalog", return_value=catalog):
        plan = _CatalogPlan(root, "http://127.0.0.1:1", directory, prefer_locked=False)
    plan.read_manifest = contents.__getitem__
    return plan, locations


def solve_with_packages(plan, locations, requirements):
    specification = {"dependencies": {name: {"version": value} for name, value in requirements.items()}}
    with patch.object(plan, "install", side_effect=lambda name, version: locations[name, version]):
        result = plan.resolve(specification)
    return {name: path.parent.name for name, path in result.items()}


def exhaustive_solutions(requirements, versions, choices=None):
    if choices is None:
        choices = [tuple(f"{major}.0.0" for major in VERSIONS)] * len(NAMES)
    solutions = set()
    for choice in product(*choices):
        selected = dict(zip(NAMES, choice, strict=True))
        matched = {}
        pending = list(requirements.items())
        while pending:
            name, spec = pending.pop()
            version = selected[name]
            number = int(version.split(".", 1)[0])
            if ((spec[0].isdigit() and version != spec)
                    or number not in RANGES[spec] or (name, version) not in versions):
                break
            if name not in matched:
                matched[name] = version
                pending.extend(versions[name, version].items())
        else:
            if not contains_cycle({name: versions[name, version] for name, version in matched.items()}):
                solutions.add(frozenset(matched.items()))
    return solutions


def contains_cycle(graph):
    visiting = set()
    finished = set()

    def visit(name):
        if name in visiting:
            return True
        if name in finished:
            return False
        visiting.add(name)
        if any(visit(dependency) for dependency in graph[name]):
            return True
        visiting.remove(name)
        finished.add(name)
        return False

    return any(visit(name) for name in graph)


class LibraryResolutionTests(unittest.TestCase):
    def test_latest_compatible_release_reports_ambiguous_transitive_builds(self):
        manifests = {
            ("adapter", "1.0.0"): {"codec": "1.0.0"},
            ("adapter", "2.0.0"): {"codec": "^2.0.0"},
            ("codec", "1.0.0"): {},
            ("codec", "2.0.0+native"): {},
            ("codec", "2.0.0+portable"): {},
        }
        with work_directory("yc build ambiguity ") as directory:
            plan, paths = plan_for(directory, manifests)
            with self.assertRaisesRegex(RegistryResolutionError, r"multiple builds match codec@2\.0\.0"):
                solve_with_packages(plan, paths, {"adapter": ">=1.0.0"})
            self.assertEqual(
                solve_with_packages(plan, paths, {"adapter": ">=1.0.0", "codec": "2.0.0+portable"}),
                {"adapter": "2.0.0", "codec": "2.0.0+portable"},
            )

    def test_ambiguity_at_a_parent_counts_a_build_with_ambiguous_dependencies_as_compatible(self):
        manifests = {
            ("adapter", "2.0.0+native"): {"codec": "^2.0.0"},
            ("adapter", "2.0.0+portable"): {"codec": "2.0.0+portable"},
            ("codec", "2.0.0+native"): {},
            ("codec", "2.0.0+portable"): {},
        }
        with work_directory("yc nested build ambiguity ") as directory:
            plan, paths = plan_for(directory, manifests)
            with self.assertRaisesRegex(RegistryResolutionError, r"multiple builds match adapter@2\.0\.0"):
                solve_with_packages(plan, paths, {"adapter": ">=2.0.0"})

    def test_build_variants_choose_the_best_feasible_parent_in_generated_graphs(self):
        random = seeded_random(137499)
        specs = tuple(RANGES)
        versions = ("1.0.0", "2.0.0", "3.0.0+native", "3.0.0+portable")
        root = {NAMES[0]: ">=1.0.0, <4.0.0"}
        counts = {"chosen": 0, "ambiguous": 0, "incompatible": 0}
        with work_directory("yc build graphs ") as directory:
            for case in range(84):
                manifests = {
                    (name, version): {candidate: random.choice(specs) for candidate in NAMES[index + 1:]
                                      if random.random() < 0.43}
                    for index, name in enumerate(NAMES) for version in versions if random.random() < 0.85
                }
                feasible = [dict(choice) for choice in exhaustive_solutions(root, manifests, [versions] * len(NAMES))]
                with self.subTest(case=case):
                    plan, paths = plan_for(directory, manifests)
                    if not feasible:
                        with self.assertRaises(LibraryVersionConflict):
                            solve_with_packages(plan, paths, root)
                        counts["incompatible"] += 1
                        continue

                    best = max(choice[NAMES[0]].split("+", 1)[0] for choice in feasible)
                    preferred = [choice for choice in feasible if choice[NAMES[0]].split("+", 1)[0] == best]
                    parent_builds = {choice[NAMES[0]] for choice in preferred}
                    try:
                        chosen = solve_with_packages(plan, paths, root)
                    except RegistryResolutionError as error:
                        match = re.match(r"multiple builds match (\S+?)@(\S+)\.", str(error))
                        self.assertIsNotNone(match, str(error))
                        name, release = match.groups()
                        builds = {choice[name] for choice in preferred
                                  if name in choice and choice[name].split("+", 1)[0] == release}
                        self.assertGreater(len(builds), 1, str(error))
                        if len(parent_builds) > 1:
                            self.assertEqual(name, NAMES[0])
                        counts["ambiguous"] += 1
                    else:
                        self.assertEqual(len(parent_builds), 1)
                        self.assertIn(chosen, preferred)
                        counts["chosen"] += 1
        self.assertTrue(all(counts.values()), counts)

    def test_random_shared_dependencies_match_exhaustive_search(self):
        random = Random(77129)
        specs = tuple(RANGES)
        accepted = rejected = 0
        with work_directory("yc resolver ") as directory:
            for case in range(58):
                requirements = {name: random.choice(specs)
                                for name in random.sample(NAMES[:3], random.randint(1, 3))}
                versions = {
                    (name, f"{major}.0.0"): {dependency: random.choice(specs) for dependency in NAMES[index + 1:]
                                            if random.random() < 0.57}
                    for index, name in enumerate(NAMES) for major in VERSIONS
                }
                possible = exhaustive_solutions(requirements, versions)
                with self.subTest(case=case, roots=requirements):
                    plan, locations = plan_for(directory, versions)
                    if possible:
                        result = solve_with_packages(plan, locations, requirements)
                        self.assertIn(frozenset(result.items()), possible)
                        reversed_plan, _ = plan_for(directory, dict(reversed(tuple(versions.items()))))
                        self.assertEqual(solve_with_packages(reversed_plan, locations, requirements), result)
                        accepted += 1
                    else:
                        with self.assertRaisesRegex(RegistryResolutionError, "requires"):
                            solve_with_packages(plan, locations, requirements)
                        rejected += 1
        self.assertGreater(accepted, 10)
        self.assertGreater(rejected, 10)

    def test_solver_backtracks_from_a_cycle_without_returning_abandoned_nodes(self):
        packages = {
            ("alpha", "1.1.0"): {"beta": "^1.0.0"},
            ("alpha", "1.0.0"): {},
            ("beta", "1.0.0"): {"alpha": "^1.0.0"},
        }
        with work_directory("yc cycle ") as directory:
            plan, locations = plan_for(directory, packages)
            self.assertEqual(solve_with_packages(plan, locations, {"alpha": "^1.0.0"}), {"alpha": "1.0.0"})

    def test_wide_dependency_graph_does_not_exhaust_the_search_stack(self):
        names = [f"component-{index:03d}" for index in range(530)]
        packages = {(name, "1.0.0"): {"runtime": "2.0.0"} for name in names}
        packages["runtime", "2.0.0"] = {}
        root = dict.fromkeys(names, "^1.0.0")
        with work_directory("yc wide dependency graph ") as directory:
            plan, locations = plan_for(directory, packages)
            self.assertEqual(solve_with_packages(plan, locations, root),
                             {**dict.fromkeys(names, "1.0.0"), "runtime": "2.0.0"})

    def test_solver_matches_exhaustive_search_with_missing_versions_and_cycles(self):
        random = seeded_random(235013)
        specs = tuple(RANGES)
        accepted = rejected = 0
        with work_directory("yc mixed graphs ") as directory:
            for case in range(72):
                requirements = {name: random.choice(specs)
                                for name in random.sample(NAMES, random.randint(1, 3))}
                records = {
                    (name, f"{major}.0.0"): {dependency: random.choice(specs) for dependency in NAMES
                                            if dependency != name and random.random() < 0.25}
                    for name in NAMES for major in VERSIONS if random.random() < 0.8
                }
                possible = exhaustive_solutions(requirements, records)
                with self.subTest(case=case, roots=requirements):
                    plan, locations = plan_for(directory, records)
                    if possible:
                        selected = solve_with_packages(plan, locations, requirements)
                        self.assertIn(frozenset(selected.items()), possible)
                        accepted += 1
                    else:
                        with self.assertRaises((RegistryResolutionError, LibraryVersionConflict)):
                            solve_with_packages(plan, locations, requirements)
                        rejected += 1
        self.assertGreater(accepted, 10)
        self.assertGreater(rejected, 10)

    def test_compatible_pins_are_preferred_and_incompatible_pins_are_ignored(self):
        packages = {
            ("alpha", "1.1.0"): {},
            ("alpha", "1.0.0"): {"support": "1.0.0"},
            ("support", "1.0.0"): {},
        }
        with work_directory("yc pinned ") as directory:
            plan, locations = plan_for(directory, packages)
            self.assertEqual(solve_with_packages(plan, locations, {"alpha": "^1.0.0"}), {"alpha": "1.1.0"})
            plan.preferred["alpha"] = ("1.0.0", locations["alpha", "1.0.0"])
            self.assertEqual(solve_with_packages(plan, locations, {"alpha": "^1.0.0"}),
                             {"alpha": "1.0.0", "support": "1.0.0"})
            self.assertEqual(solve_with_packages(plan, locations, {"alpha": ">=1.1.0"}), {"alpha": "1.1.0"})


if __name__ == "__main__":
    unittest.main()
