"""Exercise a static library catalog through the public command line."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import rmtree
import subprocess
import sys
import unittest
from zipfile import ZipFile

from src.artifacts import work_directory
from src.library_bundle import bundle_digest, bundle_identity, pack_library
from src.library_index import export_index


ROOT = Path(__file__).resolve().parents[1]
_CLI_TIMEOUT = 60 * int(os.environ.get("Y_PROJECT_TEST_TIMEOUT_SCALE", "1"))


class LocalCatalogTests(unittest.TestCase):
    def setUp(self):
        self.workspace = self.enterContext(work_directory("yc catalog "))
        self.project = self.workspace / "app"
        self.project.mkdir()
        self.catalog = self.workspace / "离线 库"
        self.manifest = self.project / "yproject.toml"
        self.manifest.write_text(
            '[project]\nsource="main.y"\n[registry]\nindex="../离线 库"\n', encoding="utf-8"
        )
        (self.project / "main.y").write_text('#include <measure.y>\noutnum(measure());out(10);\n', encoding="utf-8")

    def bundle(self, name, version, source, dependencies=""):
        folder = self.workspace / f"{name}-{version}"
        (folder / "lib").mkdir(parents=True)
        (folder / "lib" / f"{name}.y").write_text(source, encoding="utf-8")
        (folder / "yproject.toml").write_text(
            f'[library]\nname="{name}"\nversion="{version}"\n{dependencies}', encoding="utf-8"
        )
        return pack_library(folder / "yproject.toml", self.workspace / f"{folder.name}.ylib")

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "main.py"), *map(str, args)],
                              cwd=self.workspace, capture_output=True, encoding="utf-8", timeout=_CLI_TIMEOUT)

    def successful_output(self, *args):
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_local_catalog_resolves_transitive_dependencies_and_restores_a_lock(self):
        core = self.bundle("core", "1.3.0", "int core(){return 42;}")
        next_core = self.bundle("core", "2.0.0", "int core(){return 99;}")
        measure = self.bundle(
            "measure", "1.2.0", '#include <core.y>\nint measure(){return core();}',
            '\n[dependencies]\ncore={version="^1.0.0"}\n',
        )
        export_index(self.catalog, [core, next_core, measure])

        listed = self.successful_output("lib", "search", "core", "--index", self.catalog.name)
        self.assertEqual(listed, "core@1.3.0\ncore@2.0.0\n")
        selected = self.successful_output("lib", "add", "measure", "--project", self.project.name)
        self.assertEqual(selected, "measure 1.2.0\n")
        locked = self.project / "y.lock.json"
        original_lock = locked.read_bytes()
        rows = json.loads(original_lock)["libraries"]
        self.assertEqual({row["name"]: row["version"] for row in rows}, {"measure": "1.2.0", "core": "1.3.0"})
        self.assertEqual(self.successful_output("run", "--vm", "--locked", "--project", self.project.name), "42\n")

        transfer = self.workspace / "transfer"
        self.successful_output("lib", "fetch", "-o", transfer, "--project", self.project.name)
        self.assertEqual(
            {path.name: sha256(path.read_bytes()).hexdigest() for path in transfer.glob("*.ylib")},
            {f"{digest}.ylib": digest for digest in (bundle_digest(core), bundle_digest(measure))},
        )

        rmtree(self.project / ".y" / "libraries")
        recovered = self.successful_output("sync", "--project", self.project.name)
        self.assertIn("Libraries verified against y.lock.json", recovered)
        self.assertEqual(self.successful_output("run", "--vm", "--locked", "--project", self.project.name), "42\n")
        self.assertEqual(locked.read_bytes(), original_lock)

    def test_local_catalog_reports_updates_and_rejects_changed_bundle_bytes(self):
        old = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        current = self.bundle("measure", "1.1.0", "int measure(){return 11;}")
        export_index(self.catalog, [old])
        self.assertEqual(self.successful_output("lib", "add", "measure", "--project", self.project.name),
                         "measure 1.0.0\n")
        self.successful_output("lib", "lock", "--project", self.project.name)
        lock = self.project / "y.lock.json"
        old_state = self.manifest.read_bytes(), lock.read_bytes()
        export_index(self.catalog, [current])
        self.assertEqual(
            json.loads(self.successful_output("lib", "outdated", "--json", "--project", self.project.name)),
            [{"name": "measure", "installed": "1.0.0", "available": ["1.1.0"]}],
        )

        published = self.catalog / f"{bundle_digest(current)}.ylib"
        published.write_bytes(current.read_bytes() + b"unexpected bytes")
        changed = self.cli("lib", "upgrade", "measure", "--project", self.project.name)
        self.assertEqual(changed.returncode, 1, changed.stderr)
        self.assertIn("SHA-256 does not match", changed.stderr)
        self.assertEqual((self.manifest.read_bytes(), lock.read_bytes()), old_state)
        self.assertEqual(self.successful_output("run", "--vm", "--locked", "--project", self.project.name), "10\n")

        published.write_bytes(current.read_bytes())
        self.assertEqual(self.successful_output("lib", "upgrade", "measure", "--project", self.project.name),
                         "measure 1.1.0\n")
        self.successful_output("lib", "lock", "--project", self.project.name)
        self.assertEqual(self.successful_output("run", "--vm", "--locked", "--project", self.project.name), "11\n")

    def test_local_catalog_reports_missing_folder_and_unsupported_url(self):
        missing = self.cli("lib", "search", "--index", "missing catalog")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("library catalog folder", missing.stderr)
        self.assertIn("missing catalog", missing.stderr)
        for index in ("ftp://localhost/library", "file:///catalog", "https://example.org/query?name=lib"):
            with self.subTest(index=index):
                rejected = self.cli("lib", "search", "--index", index)
                self.assertEqual(rejected.returncode, 1)
                self.assertIn("requires an HTTP(S) URL", rejected.stderr)

    def test_add_keeps_the_manifest_when_latest_release_needs_an_exact_transitive_build(self):
        old = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        current = self.bundle(
            "measure", "2.0.0", '#include <core.y>\nint measure(){return core();}',
            '\n[dependencies]\ncore={version="^2.0.0"}\n',
        )
        native = self.bundle("core", "2.0.0+native", "int core(){return 20;}")
        portable = self.bundle("core", "2.0.0+portable", "int core(){return 21;}")
        export_index(self.catalog, [old, current, native, portable])
        original_manifest = self.manifest.read_bytes()

        ambiguous = self.cli("lib", "add", "measure", "--project", self.project.name)
        self.assertEqual(ambiguous.returncode, 1, ambiguous.stderr)
        self.assertIn("multiple builds match core@2.0.0", ambiguous.stderr)
        self.assertEqual(self.manifest.read_bytes(), original_manifest)
        self.assertFalse((self.project / "y.lock.json").exists())
        self.assertFalse((self.project / ".y" / "libraries").exists())

        self.manifest.write_bytes(original_manifest + b'\n[dependencies]\ncore={version="2.0.0+portable"}\n')
        selected = self.successful_output("lib", "add", "measure", "--project", self.project.name)
        self.assertEqual(selected, "measure 2.0.0\n")
        self.assertEqual(self.successful_output("run", "--vm", "--locked", "--project", self.project.name), "21\n")

    def test_catalog_publication_requires_its_lock_before_modifying_existing_files(self):
        old = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        current = self.bundle("measure", "1.1.0", "int measure(){return 11;}")
        index = export_index(self.catalog, [old])
        original = index.read_bytes()
        lock = index.with_suffix(".lock")
        lock.unlink()
        lock.mkdir()

        with self.assertRaises(OSError):
            export_index(self.catalog, [current])
        self.assertEqual(index.read_bytes(), original)
        self.assertEqual([entry.stem for entry in self.catalog.glob("*.ylib")], [bundle_digest(old)])

        lock.rmdir()
        self.assertEqual(export_index(self.catalog, [current]), index)
        self.assertEqual(self.successful_output("lib", "search", "measure", "--index", self.catalog),
                         "measure@1.0.0\nmeasure@1.1.0\n")

    def test_concurrent_catalog_publication_retains_both_releases(self):
        first = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        second = self.bundle("measure", "1.1.0", "int measure(){return 11;}")

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(export_index, self.catalog, [archive]) for archive in (first, second)]
            self.assertEqual({job.result() for job in jobs}, {self.catalog / "index.json"})
        self.assertEqual(self.successful_output("lib", "search", "measure", "--index", self.catalog),
                         "measure@1.0.0\nmeasure@1.1.0\n")
        self.assertEqual({entry.stem for entry in self.catalog.glob("*.ylib")},
                         {bundle_digest(first), bundle_digest(second)})

    def test_catalog_publication_accepts_folders_and_explicit_bundles_together(self):
        first = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        second = self.bundle("measure", "1.2.0", "int measure(){return 12;}")
        third = self.bundle("measure", "2.0.0", "int measure(){return 20;}")
        published = self.workspace / "release packages"
        published.mkdir()
        empty = self.workspace / "no bundles"
        empty.mkdir()
        for archive in (first, third):
            (published / archive.with_suffix(".YLIB").name).write_bytes(archive.read_bytes())
        (published / "README.md").write_text("Release notes", encoding="utf-8")
        (published / "old.ylib").mkdir()

        missing = self.cli("lib", "index", self.catalog, "--bundle-dir", empty)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("no .ylib bundles", missing.stderr)
        self.assertFalse(self.catalog.exists())
        self.successful_output("lib", "index", self.catalog, "--bundle-dir", published, "--bundle", second)
        self.assertEqual(self.successful_output("lib", "search", "measure", "--index", self.catalog),
                         "measure@1.0.0\nmeasure@1.2.0\nmeasure@2.0.0\n")
        self.assertEqual({entry.stem for entry in self.catalog.glob("*.ylib")},
                         {bundle_digest(first), bundle_digest(second), bundle_digest(third)})

    def test_bundle_inspection_detects_collisions_in_intermediate_directories(self):
        manifest = b'[library]\nname="measure"\nversion="1.0.0"\n'
        cases = [
            (["lib/Public/a.y", "lib/public/b.y"], ["lib"], True),
            (["lib/Public/a.y"], ["lib/public"], True),
            (["lib/public", "lib/public/b.y"], ["lib"], True),
            (["lib/Public/a.y", "lib/Public/b.y"], ["lib/Public", "lib"], False),
        ]
        for files, directories, conflicts in cases:
            with self.subTest(files=files, directories=directories):
                package = self.workspace / "portable.ylib"
                contents = {"yproject.toml": manifest, **dict.fromkeys(files, b"int value(){return 42;}")}
                metadata = {
                    "format": 1, "manifest": "yproject.toml", "directories": directories,
                    "files": {name: sha256(content).hexdigest() for name, content in contents.items()},
                }
                with ZipFile(package, "w") as archive:
                    archive.writestr("bundle.json", json.dumps(metadata))
                    for name, content in contents.items():
                        archive.writestr(f"files/{name}", content)
                if conflicts:
                    with self.assertRaisesRegex(ValueError, "conflicting paths"):
                        bundle_identity(package)
                else:
                    self.assertEqual(bundle_identity(package), ("measure", "1.0.0"))

    def test_packing_a_case_sensitive_tree_rejects_nonportable_directories(self):
        package = self.bundle("measure", "1.0.0", "int measure(){return 42;}")
        original = package.read_bytes()
        library = self.workspace / "measure-1.0.0"
        first = library / "lib" / "Public"
        second = library / "lib" / "public"
        first.mkdir()
        second.mkdir(exist_ok=True)
        if first.samefile(second):
            self.skipTest("this filesystem treats the two directory names as equal")
        (first / "first.y").write_text("int first(){return 1;}", encoding="utf-8")
        (second / "second.y").write_text("int second(){return 2;}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "conflicting paths"):
            pack_library(library / "yproject.toml", package)
        self.assertEqual(package.read_bytes(), original)

    def test_repair_restores_a_deleted_empty_include_directory(self):
        package = self.bundle("measure", "1.0.0", "int measure(){return 42;}")
        library = self.workspace / "measure-1.0.0"
        (library / "empty").mkdir()
        with (library / "yproject.toml").open("a", encoding="utf-8") as manifest:
            manifest.write('\n[project]\ninclude_dirs=["lib", "empty"]\n')
        pack_library(library / "yproject.toml", package)
        self.successful_output("lib", "add", package, "--project", self.project.name)
        self.successful_output("lib", "lock", "--project", self.project.name)
        lock = self.project / "y.lock.json"
        expected_lock = lock.read_bytes()
        destination = self.project / ".y" / "libraries" / bundle_digest(package)
        (destination / "empty").rmdir()

        refused = self.cli("lib", "sync", "--bundle", package, "--project", self.project.name)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn("empty", refused.stderr)
        self.assertFalse((destination / "empty").exists())

        repaired = self.successful_output("lib", "sync", "--repair", "--bundle", package, "--project", self.project.name)
        self.assertIn("Saved modified library to", repaired)
        self.assertTrue((destination / "empty").is_dir())
        [backup] = (self.project / ".y" / "library-backups").glob("*/contents")
        self.assertFalse((backup / "empty").exists())
        self.assertEqual(lock.read_bytes(), expected_lock)

    def test_repair_preserves_an_ordinary_file_in_place_of_the_library_directory(self):
        package = self.bundle("measure", "1.0.0", "int measure(){return 42;}")
        self.successful_output("lib", "add", package, "--project", self.project.name)
        self.successful_output("lib", "lock", "--project", self.project.name)
        expected_lock = (self.project / "y.lock.json").read_bytes()
        destination = self.project / ".y" / "libraries" / bundle_digest(package)
        rmtree(destination)
        replacement = b"these are the local notes at the former library location"
        destination.write_bytes(replacement)

        refused = self.cli("lib", "sync", "--bundle", package, "--project", self.project.name)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertEqual(destination.read_bytes(), replacement)

        repaired = self.successful_output("sync", "--repair", "--bundle", package, "--project", self.project.name)
        self.assertIn("Saved modified library to", repaired)
        self.assertTrue((destination / "lib" / "measure.y").is_file())
        [backup] = (self.project / ".y" / "library-backups").glob("*/contents")
        self.assertEqual(backup.read_bytes(), replacement)
        self.assertEqual((self.project / "y.lock.json").read_bytes(), expected_lock)

    def test_upgrade_preview_resolves_the_same_compatible_versions_without_writing_the_project(self):
        first = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        second = self.bundle(
            "measure", "2.0.0", '#include <core.y>\nint measure(){return core();}',
            '\n[dependencies]\ncore={version="1.0.0"}\n',
        )
        third = self.bundle(
            "measure", "3.0.0", '#include <core.y>\nint measure(){return core();}',
            '\n[dependencies]\ncore={version="3.0.0"}\n',
        )
        shared = self.bundle("core", "1.0.0", "int core(){return 42;}")
        export_index(self.catalog, [first])
        project = ("--project", self.project.name)
        self.successful_output("lib", "add", "measure", *project)
        self.successful_output("lib", "lock", *project)
        export_index(self.catalog, [second, third, shared])

        def state():
            return {entry.relative_to(self.project).as_posix(): entry.read_bytes() if entry.is_file() else None
                    for entry in self.project.rglob("*")}

        previous = state()
        preview = self.successful_output("lib", "upgrade", "measure", "--dry-run", "--json", *project)
        self.assertEqual(json.loads(preview), [{"name": "measure", "version": "2.0.0"}])
        self.assertEqual(state(), previous)
        self.assertEqual(self.successful_output("lib", "upgrade", "measure", *project), "measure 2.0.0\n")
        self.assertEqual(self.successful_output("run", "--vm", "--locked", *project), "42\n")

    def test_upgrade_preview_checks_local_bundles_with_the_full_dependency_graph(self):
        first = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        allowed = self.bundle("measure", "1.1.0", "int measure(){return 11;}")
        bad = self.bundle(
            "measure", "2.0.0", '#include <core.y>\nint measure(){return core();}',
            '\n[dependencies]\ncore={version="2.0.0"}\n',
        )
        core = self.bundle("core", "1.0.0", "int core(){return 42;}")
        export_index(self.catalog, [core])
        project = ("--project", self.project.name)
        self.successful_output("lib", "add", first, *project)
        self.successful_output("lib", "lock", *project)
        lock = self.project / "y.lock.json"
        expected = self.manifest.read_bytes(), lock.read_bytes()
        store = self.project / ".y" / "libraries"
        previous_paths = sorted(path.name for path in store.iterdir())

        preview = self.successful_output("lib", "upgrade", allowed, "--dry-run", *project)
        self.assertEqual(preview, "Would select measure@1.1.0\n")
        refused = self.cli("lib", "upgrade", bad, "--dry-run", *project)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn("no compatible version for 'core'", refused.stderr)
        self.assertEqual((self.manifest.read_bytes(), lock.read_bytes()), expected)
        self.assertEqual(sorted(path.name for path in store.iterdir()), previous_paths)

    def test_upgrade_preview_can_combine_a_local_bundle_and_a_catalog_selector(self):
        measure = self.bundle("measure", "1.0.0", "int measure(){return 10;}")
        old_core = self.bundle("core", "1.0.0", "int core(){return 10;}")
        selected = self.bundle("core", "2.1.0", "int core(){return 42;}")
        next_measure = self.bundle(
            "measure", "2.0.0", '#include <core.y>\nint measure(){return core();}',
            '\n[dependencies]\ncore={version="^2.0.0"}\n',
        )
        export_index(self.catalog, [selected])
        project = ("--project", self.project.name)
        self.successful_output("lib", "add", measure, *project)
        self.successful_output("lib", "add", old_core, *project)
        self.successful_output("lib", "lock", *project)
        previous = self.manifest.read_bytes()
        lock = self.project / "y.lock.json"
        planned = self.successful_output("lib", "upgrade", next_measure, "core@^2.0.0", "--dry-run", *project)
        self.assertEqual(planned, "Would select measure@2.0.0\nWould select core@2.1.0\n")
        self.assertEqual(self.manifest.read_bytes(), previous)
        self.assertFalse((self.project / ".y" / "libraries" / bundle_digest(selected)).exists())

        self.assertEqual(
            self.successful_output("lib", "upgrade", next_measure, "core@^2.0.0", *project),
            "measure 2.0.0\ncore 2.1.0\n",
        )
        self.successful_output("lib", "lock", *project)
        self.assertEqual({row["name"]: row["version"] for row in json.loads(lock.read_bytes())["libraries"]},
                         {"measure": "2.0.0", "core": "2.1.0"})
        self.assertEqual(self.successful_output("run", "--vm", "--locked", *project), "42\n")
