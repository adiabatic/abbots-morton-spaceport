"""Tests for the contracts lane's per-test closures: the static import walk over a synthetic tree, the selection rule over a hand-written record, the table of distinct test entries the record and the sidecar store, the merge of a run's sidecar into the previous record, the gate's narrowing and recording, the leaf-only imports of both conftests, and, end to end in a child pytest under `-p engine.conftest`, that the audit guard records reads, imports, fixture setups, spawns, and a fixture's announced import, and applies a selection file, and that a fixture built once a run is built by one of two workers and credited to both; and, in a child pytest from the repository root, where pytest loads `engine/conftest.py` as a conftest and not as a plugin, that a session fixture's setup is credited to every test that requests it. Each child runs as a subprocess because the guard is a `sys.addaudithook`, which cannot be uninstalled."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from concurrent.futures import Future
from pathlib import Path

import pytest

from engine.pipeline import spec_load
from engine.tools import artifact_cycle as ac
from engine.tools import ams_program, closure_record, console, green_record
from engine.tools import contracts_closure as cc
from engine.tools import cycle_paths
from engine.tools import engine_gate as rg

pytest_plugins = ("pytester",)

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "engine/review/fixtures/manifest.json"


def _write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


READ_CALLS = frozenset({"open", "read_text", "read_bytes", "glob", "rglob", "iterdir", "walk", "listdir"})


def test_no_cached_function_reads_a_file():
    """No function under engine/ that keeps its answers for the process opens a file, itself or through another function of its module. The recorder credits a read to the test that makes it. Such a function opens it under the first test that calls it alone, so every other test in that worker records no such input and is skipped after an edit to it. Read on every call and cache the parse by content instead, as `fingerprint.code_file_digest` does."""
    found = set()
    engine = REPO_ROOT / "engine"
    code = [path for path in engine.iterdir() if path.is_dir() and path.name != "out"]
    assert {engine / "pipeline", engine / "review", engine / "tools"} <= set(code)
    for path in sorted([*engine.glob("*.py"), *(path for tree in code for path in tree.rglob("*.py"))]):
        rel = path.relative_to(REPO_ROOT).as_posix()
        cached: set[str] = set()
        calls: dict[str, set[str]] = {}
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef):
                continue
            calls[node.name] = {
                call.func.id if isinstance(call.func, ast.Name) else call.func.attr
                for call in ast.walk(node)
                if isinstance(call, ast.Call) and isinstance(call.func, (ast.Name, ast.Attribute))
            }
            decorators = {
                part.id if isinstance(part, ast.Name) else part.attr
                for decorator in node.decorator_list
                for part in ast.walk(decorator)
                if isinstance(part, (ast.Name, ast.Attribute))
            }
            if decorators & {"cache", "lru_cache"}:
                cached.add(node.name)
        for name in cached:
            reached, queue = set(), [name]
            while queue:
                current = queue.pop()
                if current not in reached:
                    reached.add(current)
                    queue.extend(calls.get(current, ()))
            if reached & READ_CALLS:
                found.add(f"{rel}:{name}")
    assert found == set()


class TestHermeticChildren:
    @pytest.mark.parametrize(
        "argv",
        [
            ["git", "rev-parse", "HEAD"],
            ["git", "cat-file", "-e", "abc123"],
            ("git", "archive", "--format=tar", "abc123"),
            ["/usr/bin/git", "rev-parse", "--short", "HEAD"],
        ],
    )
    def test_git_object_store_reads_are_hermetic(self, argv):
        assert cc.hermetic_child(argv)

    @pytest.mark.parametrize(
        "argv",
        [
            ["git", "status", "--porcelain"],
            ["git", "ls-files"],
            ["git", "diff"],
            ["uv", "run", "pytest"],
            ["true"],
            "git rev-parse HEAD",
            None,
        ],
    )
    def test_everything_else_leaves_inputs_untraced(self, argv):
        assert not cc.hermetic_child(argv)
        assert cc.program_child(argv) is None

    @pytest.mark.parametrize(
        ("argv", "group"),
        [
            (
                [*ams_program.command("kernel"), "settle-cases", "/scratch/spec.json", "/scratch/cases.tsv"],
                "kernel",
            ),
            ([*ams_program.command("sweep"), "snapshot-load", "/scratch/snapshot"], "sweep"),
            ([*ams_program.command("sweep"), "review-corpus", "/scratch/request.json"], "store"),
            ([*ams_program.command("build"), "build-tables", "/scratch/request.json"], "build"),
            ([str(ams_program.BINARY)], "build"),
            ([*ams_program.command("build"), "build", "--root=/repo", "--stamps"], "checkout"),
            ([*ams_program.command("build"), "conform", "--root=/repo"], "checkout"),
            ([*ams_program.command("build"), "explain", "E650"], "checkout"),
            ([*ams_program.command("build"), "probe", "--root=/repo", "E650"], "checkout"),
            ([*ams_program.command("build"), "fonts", "--root=/repo", "--out=/scratch"], "checkout"),
            (
                [
                    *ams_program.command("spec"),
                    "load",
                    *spec_load.load_arguments(
                        Path("/scratch/runes"), Path("/scratch/script.yaml"), Path("/scratch/schema")
                    ),
                ],
                "spec",
            ),
            (["/checkout/engine/bootstrap.sh"], "build"),
            ([*ams_program.command("build"), "record", "--root=/checkout", "--check"], "build"),
        ],
    )
    def test_a_command_is_a_child_of_its_group(self, argv, group):
        program = cc.program_child(argv)
        assert program is not None and program.group == group
        assert not cc.hermetic_child(argv)

    @pytest.mark.parametrize(
        "argv",
        [
            ["blood", "build", "ams.main", "-o", "ams"],
            ["/opt/bin/other", "kernel", "settle-cases"],
            ["/checkout/engine/bootstrap.sh", "blood", "test"],
        ],
    )
    def test_the_compiler_and_other_binaries_are_not(self, argv):
        assert cc.program_child(argv) is None

    def test_every_group_is_listed(self):
        """The packages of each group are held to the packages' manifests in engine/test_blood_sources.py."""
        assert [program.group for program in cc.PROGRAMS] == [
            "kernel",
            "sweep",
            "store",
            "build",
            "checkout",
            "spec",
        ]
        assert closure_record.PROGRAM_NAME == ams_program.BINARY.name
        assert closure_record.SCRIPT_NAME == ams_program.BOOTSTRAP.name
        assert closure_record.WORKSPACE_FILES[1:] == (
            ams_program.PACKAGE_LOCK.as_posix(),
            ams_program.BOOTSTRAP.as_posix(),
        )

    def test_the_commands_that_read_a_checkout_are_the_builder_s_that_take_its_root(self):
        """A command of the builder that works on a checkout (`checkout_of`) reads its files by paths of its own, which its parent names by the root alone or not at all, so a test that starts one depends on all of them (`closure_record.CHECKOUT_COMMANDS`)."""
        package = ams_program.REPO_ROOT / "engine" / "build-blood"
        sources = {
            path: path.read_text(encoding="utf-8")
            for path in package.glob("*.blood")
            if not path.name.endswith(closure_record.TEST_SUFFIX)
        }
        dispatched = re.findall(
            r'^        "([\w-]+)" => (\w+)\(rest[^)]*\)\?', sources[package / "main.blood"], re.M
        )
        assert dispatched
        homes = {
            command: next(text for text in sources.values() if f"pub fn {function}(" in text)
            for command, function in dispatched
        }
        rooted = {
            command for command, text in homes.items() if "checkout_of(" in text or "settling_spec(" in text
        }
        assert rooted == closure_record.CHECKOUT_COMMANDS

    def test_a_programs_inputs_are_its_own_packages_and_what_it_reads(self):
        """Every group's inputs hold the workspace's own files, the script that compiles the program and every file of the group's packages, a fixture among them, and no `*_tests.blood` file and no file of another package: beside `ams-blood`, which all of them hold, the kernel's hold its own package, the spec loader's its own and the kernel's, the sweeps' theirs, the kernel's and the spec loader's, and the font builder's every package. The sweeps' hold `uv.lock` too, which pins the source of the HarfBuzz library they shape with, the glyph-name map its pin checks read and the review app's files, which its corpus build copies from the directory its request names, and those of its commands that load the checkout's rune store hold the files under glyph_data/ and engine/schema/ as well; the font builder's those two and the glyph files its font compile reads (glyph_data/latin_letters.yaml and glyph_data/punctuation.yaml among them, and no rune file or registry), but for its commands that read a checkout by its root, whose inputs hold everything a build reads there; the spec loader's the checkout's rune store, registry, kern glyph file, schemas and ledger, which `spec_load.load_arguments` names, and every other file its digests are of."""
        workspace = set(closure_record.WORKSPACE_FILES)
        kernel = {"engine/kernel-blood/engine.blood", "engine/kernel-blood/fixtures/walk.json"}
        sweep = {"engine/sweep-blood/review_scan.blood", "engine/sweep-blood/fixtures/current-cases.json"}
        build = {"engine/build-blood/explain.blood", "engine/build-blood/fixtures/mini-spec.json"}
        spec = {"engine/spec-blood/load.blood", "engine/spec-blood/fixtures/cases/one/expected.json"}
        stored = {
            "glyph_data/runes/qsPea.yaml",
            "glyph_data/script.yaml",
            "glyph_data/punctuation.yaml",
            "glyph_data/latin_letters.yaml",
            "engine/schema/rune.schema.json",
            "engine/ligature-omissions.yaml",
            "postscript_glyph_names.yaml",
        }
        read = {"engine/review/static/app.js", "uv.lock", "a.yaml", *stored}
        tests = {
            "engine/kernel-blood/engine_tests.blood",
            "engine/sweep-blood/review_scan_tests.blood",
            "engine/build-blood/explain_tests.blood",
            "engine/spec-blood/load_tests.blood",
        }
        files = workspace | kernel | sweep | build | spec | read | tests
        assert cc.program_inputs(dict.fromkeys(files, "1")) == {
            "kernel": workspace | kernel,
            "sweep": {
                *workspace,
                *kernel,
                *sweep,
                *spec,
                "uv.lock",
                "postscript_glyph_names.yaml",
                "engine/review/static/app.js",
            },
            "store": {
                *workspace,
                *kernel,
                *sweep,
                *spec,
                *stored - {"engine/ligature-omissions.yaml"},
                "uv.lock",
                "engine/review/static/app.js",
            },
            "build": {
                *workspace,
                *kernel,
                *sweep,
                *build,
                *spec,
                "uv.lock",
                "postscript_glyph_names.yaml",
                "glyph_data/punctuation.yaml",
                "glyph_data/latin_letters.yaml",
            },
            "checkout": {*workspace, *kernel, *sweep, *build, *spec, *stored, "uv.lock"},
            "spec": {*workspace, *kernel, *spec, *stored},
        }


class TestReadNormalization:
    def test_bytecode_maps_to_its_source(self):
        assert cc.source_of("engine/tools/__pycache__/peak_rss.cpython-314.pyc") == "engine/tools/peak_rss.py"
        assert cc.source_of("engine/tools/peak_rss.py") == "engine/tools/peak_rss.py"

    @pytest.mark.parametrize("rel", [".venv/lib/x.py", ".uv-cache/a", ".git/HEAD", "engine/blood-target/x"])
    def test_the_interpreters_own_trees_are_not_recorded(self, rel):
        assert not cc.recordable(rel)

    def test_repo_sources_are_recorded(self):
        assert cc.recordable("glyph_data/runes/qsPea.yaml")
        assert cc.recordable("engine/tools/peak_rss.py")


@pytest.fixture
def synthetic_tree(tmp_path: Path) -> Path:
    """A small repo with every import form the walk must follow: a package, an absolute `from` import, a relative one, an import inside a function, a `TYPE_CHECKING` import, a bare sibling import, a bare import between two `tools/` scripts, and a bare name nothing beside its importer holds."""
    _write(tmp_path, "pkg/__init__.py")
    _write(tmp_path, "pkg/a.py", "from pkg import b\nfrom . import c\n\n\ndef f():\n    import pkg.lazy\n")
    _write(tmp_path, "pkg/b.py", "import json\n")
    _write(
        tmp_path,
        "pkg/c.py",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg.typed import T\n",
    )
    _write(tmp_path, "pkg/typed.py")
    _write(tmp_path, "pkg/lazy.py", "import sib\n")
    _write(tmp_path, "pkg/sib.py")
    _write(tmp_path, "tools/helper.py")
    _write(tmp_path, "tools/run.py", "import helper\n")
    _write(tmp_path, "x.py", "import helper\n")
    _write(tmp_path, "broken.py", "def (\n")
    return tmp_path


class TestStaticImportClosure:
    def test_every_import_shape_is_followed(self, synthetic_tree: Path):
        closure = cc.ImportGraph(synthetic_tree).closure("pkg/a.py")
        assert closure == {
            "pkg/a.py",
            "pkg/__init__.py",
            "pkg/b.py",
            "pkg/c.py",
            "pkg/typed.py",
            "pkg/lazy.py",
            "pkg/sib.py",
        }

    def test_a_bare_name_resolves_against_the_importers_directory_and_no_other(self, synthetic_tree: Path):
        assert cc.ImportGraph(synthetic_tree).closure("tools/run.py") == {"tools/run.py", "tools/helper.py"}
        assert cc.ImportGraph(synthetic_tree).closure("x.py") == {"x.py"}

    def test_a_file_that_does_not_parse_is_its_own_closure(self, synthetic_tree: Path):
        assert cc.ImportGraph(synthetic_tree).closure("broken.py") == {"broken.py"}

    def test_modules_outside_the_repo_are_not_followed(self, synthetic_tree: Path):
        assert cc.ImportGraph(synthetic_tree).closure("pkg/b.py") == {"pkg/b.py"}


def _record(
    files: dict[str, str], tests: dict[str, dict], static: dict[str, list[str]] | None = None, **extra
):
    static = static if static is not None else {}
    for nodeid in tests:
        static.setdefault(cc.test_file_of(nodeid), [cc.test_file_of(nodeid)])
    for conftest in cc.CONFTEST_PATHS:
        static.setdefault(conftest, [conftest])
    return {
        "fingerprint": "fp",
        "files": files,
        "closures": _closures(static, extra.get("module_reads", {}), tests),
    }


def _closures(
    static: dict[str, list[str]], module_reads: dict[str, list[str]], tests: dict[str, dict]
) -> dict:
    """A record's `closures` of `CLOSURES_FORMAT` holding these test entries."""
    entries, index = cc.pack_tests(tests)
    return {
        "format": cc.CLOSURES_FORMAT,
        "static": static,
        "module_reads": module_reads,
        "entries": entries,
        "index": index,
    }


def _spawned(*names: str) -> dict[str, dict]:
    """One test for each group's name that read `a.yaml` and spawned a command of that group alone, its inputs otherwise traced."""
    return {
        f"engine/test_t.py::{name}": {
            "reads": ["a.yaml"],
            "modules": [],
            "programs": [name],
            "untraced_inputs": False,
        }
        for name in names
    }


BASE_FILES = {
    "conftest.py": "c",
    "engine/conftest.py": "c",
    "pyproject.toml": "p",
    "uv.lock": "u",
    ".python-version": "v",
    "engine/test_t.py": "t",
    "engine/test_u.py": "t",
    "a.yaml": "1",
    "b.yaml": "2",
    "m.py": "m",
    "n.py": "n",
    "engine/kernel-blood/engine.blood": "e",
    "engine/package.lock": "0.0.1",
}
TESTS = {
    "engine/test_t.py::reads_a": {"reads": ["a.yaml"], "modules": [], "untraced_inputs": False},
    "engine/test_t.py::reads_b": {"reads": ["b.yaml"], "modules": [], "untraced_inputs": False},
    "engine/test_t.py::spawns": {"reads": [], "modules": [], "untraced_inputs": True},
    "engine/test_u.py::imports_m": {"reads": [], "modules": ["m.py"], "untraced_inputs": False},
}
STATIC = {"m.py": ["m.py", "n.py"]}


class TestSelection:
    def test_only_tests_whose_closure_misses_the_diff_are_kept_off(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        selection = cc.select(record, {**BASE_FILES, "a.yaml": "9"})
        assert selection.skip == {"engine/test_t.py::reads_b", "engine/test_u.py::imports_m"}
        assert selection.changed == ("a.yaml",)
        assert selection.known == 4
        assert not selection.reason

    def test_a_test_with_untraced_inputs_always_runs(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        assert "engine/test_t.py::spawns" not in cc.select(record, {**BASE_FILES, "a.yaml": "9"}).skip

    def test_an_entry_without_the_untraced_flag_runs_the_test(self):
        unflagged = {"reads": [], "modules": []}
        record = _record(BASE_FILES, {**TESTS, "engine/test_t.py::unflagged": unflagged}, dict(STATIC))
        assert "engine/test_t.py::unflagged" not in cc.select(record, {**BASE_FILES, "a.yaml": "9"}).skip

    @pytest.mark.parametrize("moved", ["engine/kernel-blood/engine.blood", "engine/package.lock"])
    def test_a_test_that_spawned_a_program_runs_on_a_change_to_the_kernel_or_the_compiler(self, moved):
        """Whichever group's command it spawned, since every group runs the kernel's package, compiled by the pinned compiler; an edit to nothing it read skips it; and an entry naming a group the tree does not list runs."""
        spawned = _spawned("kernel", "spec", "gone")
        record = _record(BASE_FILES, {**TESTS, **spawned}, dict(STATIC))
        edit = cc.select(record, {**BASE_FILES, moved: "9"})
        assert not set(spawned) & edit.skip
        assert "engine/test_t.py::reads_b" in edit.skip
        other = cc.select(record, {**BASE_FILES, "b.yaml": "9"})
        assert set(spawned) & other.skip == {"engine/test_t.py::kernel", "engine/test_t.py::spec"}

    def test_an_edit_to_a_package_skips_a_test_whose_commands_do_not_run_it(self):
        """An edit to the sweep package runs a test that spawned a command of the sweeps or of the builder, whose groups hold it, and skips one that spawned only the kernel or only the spec loader, which are not."""
        files = {**BASE_FILES, "engine/sweep-blood/snapshot.blood": "s"}
        spawned = _spawned("kernel", "spec", "sweep", "build")
        record = _record(files, {**TESTS, **spawned}, dict(STATIC))
        edit = cc.select(record, {**files, "engine/sweep-blood/snapshot.blood": "9"})
        assert set(spawned) & edit.skip == {"engine/test_t.py::kernel", "engine/test_t.py::spec"}

    def test_a_dynamically_imported_modules_closure_counts(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        selection = cc.select(record, {**BASE_FILES, "n.py": "9"})
        assert "engine/test_u.py::imports_m" not in selection.skip
        assert "engine/test_t.py::reads_a" in selection.skip

    def test_a_modules_import_time_reads_count(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC), module_reads={"n.py": ["b.yaml"]})
        selection = cc.select(record, {**BASE_FILES, "b.yaml": "9"})
        assert "engine/test_u.py::imports_m" not in selection.skip
        assert "engine/test_t.py::reads_a" in selection.skip

    def test_a_changed_test_module_runs_its_own_tests(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        selection = cc.select(record, {**BASE_FILES, "engine/test_t.py": "9"})
        assert selection.skip == {"engine/test_u.py::imports_m"}

    def test_a_test_whose_static_closure_is_missing_runs(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        del record["closures"]["static"]["m.py"]
        assert "engine/test_u.py::imports_m" not in cc.select(record, {**BASE_FILES, "a.yaml": "9"}).skip

    def test_the_lane_keys_every_global_label(self):
        """A label the roster leaves out never shows as moved, so a new Python in .python-version, say, would run no test."""
        roster = cc.engine_gate_closure_files(REPO_ROOT)
        assert roster is not None
        assert cc.GLOBAL_LABELS <= set(roster)
        assert ".python-version" in cc.GLOBAL_LABELS

    @pytest.mark.parametrize("label", sorted(cc.GLOBAL_LABELS))
    def test_a_global_label_runs_the_whole_lane(self, label):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        selection = cc.select(record, {**BASE_FILES, label: "9"})
        assert selection.skip == frozenset()
        assert "global" in selection.reason

    def test_an_added_input_runs_the_whole_lane(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        selection = cc.select(record, {**BASE_FILES, "new.yaml": "1"})
        assert selection.skip == frozenset()
        assert "added or removed" in selection.reason

    def test_a_removed_input_runs_the_whole_lane(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        current = dict(BASE_FILES)
        del current["b.yaml"]
        assert cc.select(record, current).skip == frozenset()

    def test_a_record_without_closures_runs_the_whole_lane(self):
        assert cc.select({"fingerprint": "fp", "files": BASE_FILES}, BASE_FILES).skip == frozenset()
        assert cc.select(None, BASE_FILES).skip == frozenset()

    def test_closures_without_the_format_marker_count_as_none(self):
        """A record whose `closures` predates `CLOSURES_FORMAT` gives no selection, names no extra path, and merges as no previous closures, so the whole lane runs once."""
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        del record["closures"]["format"]
        selection = cc.select(record, {**BASE_FILES, "a.yaml": "9"})
        assert selection.skip == frozenset()
        assert selection.reason == "no per-test closures recorded yet"
        assert cc.closure_of(record["closures"], "engine/test_t.py::reads_a") is None
        assert cc.extra_paths(record["closures"], {}) == []
        assert cc.entries_by_test(record["closures"]) == {}

    def test_an_index_that_names_no_entry_runs_its_test(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        record["closures"]["index"]["engine/test_t.py::reads_b"] = len(record["closures"]["entries"])
        record["closures"]["index"]["engine/test_u.py::imports_m"] = True
        selection = cc.select(record, {**BASE_FILES, "a.yaml": "9"})
        assert selection.skip == frozenset()
        assert selection.known == 2

    def test_nothing_moved_keeps_every_test_with_traced_inputs_off(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        selection = cc.select(record, dict(BASE_FILES))
        assert selection.skip == {nodeid for nodeid, entry in TESTS.items() if not entry["untraced_inputs"]}

    def test_describe_says_what_runs(self):
        record = _record(BASE_FILES, TESTS, dict(STATIC))
        text = cc.select(record, {**BASE_FILES, "a.yaml": "9"}).describe()
        assert text.startswith("2 of 4 recorded tests run")
        assert "a.yaml" in text
        assert cc.Selection(reason="why").describe() == "every test runs (why)"


class TestThePackedTests:
    def test_a_shared_entry_is_stored_once(self):
        shared = {"reads": ["a.yaml"], "modules": [], "untraced_inputs": False}
        entries, index = cc.pack_tests({"t::b": dict(shared), "t::a": dict(shared), "t::c": {"reads": []}})
        assert entries == [shared, {"reads": []}]
        assert index == {"t::a": 0, "t::b": 0, "t::c": 1}
        assert cc.unpack_tests(entries, index) == {"t::a": shared, "t::b": shared, "t::c": {"reads": []}}

    def test_a_malformed_table_or_index_unpacks_to_none_or_drops_the_test(self):
        assert cc.unpack_tests({}, {}) is None
        assert cc.unpack_tests([], []) is None
        assert cc.unpack_tests(
            [{"reads": []}, "x"], {"t::a": 0, "t::b": 1, "t::c": 2, "t::d": -1, "t::e": "0"}
        ) == {"t::a": {"reads": []}}

    def test_the_sidecar_round_trips_and_stores_each_entry_once(self, tmp_path: Path):
        path = tmp_path / "sidecar.json"
        cc.write_sidecar(
            path,
            ["t::b", "t::a", "t::a", "t::c"],
            {"t::a": {"reads": ["x"]}, "t::b": {"reads": ["x"]}},
            {"m.py": {"y"}},
        )
        stored = json.loads(path.read_text())
        assert stored["format"] == cc.SIDECAR_FORMAT
        assert stored["entries"] == [{"reads": ["x"]}]
        assert stored["tests"] == {"t::a": 0, "t::b": 0}
        payload = cc.read_sidecar(path)
        assert payload is not None
        assert payload["collected"] == ["t::a", "t::b", "t::c"]
        assert payload["tests"] == {"t::a": {"reads": ["x"]}, "t::b": {"reads": ["x"]}}
        assert payload["module_reads"] == {"m.py": ["y"]}

    def test_a_sidecar_of_another_format_or_without_its_table_reads_as_none(self, tmp_path: Path):
        path = tmp_path / "sidecar.json"
        path.write_text(json.dumps({"format": "ams-contracts-closures/4", "collected": [], "tests": {}}))
        assert cc.read_sidecar(path) is None
        path.write_text(json.dumps({"format": cc.SIDECAR_FORMAT, "collected": [], "tests": {}}))
        assert cc.read_sidecar(path) is None


class TestSelectionFiles:
    def test_round_trip(self, tmp_path: Path):
        path = tmp_path / "selection.json"
        cc.write_selection(path, ["b", "a", "a"])
        assert cc.read_selection(path) == {"a", "b"}
        assert json.loads(path.read_text())["skip"] == ["a", "b"]

    def test_an_absent_or_malformed_file_keeps_nothing_off(self, tmp_path: Path):
        assert cc.read_selection(tmp_path / "missing.json") == frozenset()
        (tmp_path / "bad.json").write_text("[]")
        assert cc.read_selection(tmp_path / "bad.json") == frozenset()
        (tmp_path / "other.json").write_text(json.dumps({"format": "other", "skip": ["a"]}))
        assert cc.read_selection(tmp_path / "other.json") == frozenset()


@pytest.fixture
def contracts_tree(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for rel in (*cc.CONFTEST_PATHS, "engine/test_t.py", "engine/test_u.py"):
        _write(root, rel)
    _write(root, "extra.txt", "one")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    monkeypatch.setattr(cycle_paths, "ENGINE_CONTRACTS_GREEN", root / "out" / "engine-contracts-green.json")
    return root


def _save_contracts_record(root: Path) -> dict:
    key, roster = cc.contracts_closure(root)
    assert key is not None and roster is not None
    tests = {
        "engine/test_t.py::reads_extra": {"reads": ["extra.txt"], "modules": [], "untraced_inputs": False},
        "engine/test_u.py::plain": {"reads": [], "modules": [], "untraced_inputs": False},
    }
    previous = _record(roster, tests)
    files = cc.current_files(root, roster, previous)
    green_record.record_green(cc.contracts_green(), key, files=files, closures=previous["closures"])
    previous["files"] = files
    return previous


class TestContractsLifecycle:
    def test_preparation_leaves_recorder_files_untouched(self, contracts_tree):
        _save_contracts_record(contracts_tree)
        sidecar = cc.sidecar_path(cc.contracts_green())
        sidecar.write_text("stale sidecar")
        run = cc.prepare_run(contracts_tree)
        assert run.skippable
        assert sidecar.read_text() == "stale sidecar"
        assert not cc.selection_path(run.record_path).exists()

    def test_an_extra_edit_prevents_a_roster_match_from_skipping(self, contracts_tree):
        _save_contracts_record(contracts_tree)
        original_key = cc.contracts_closure(contracts_tree)[0]
        _write(contracts_tree, "extra.txt", "two")
        run = cc.prepare_run(contracts_tree)
        assert run.key == original_key
        assert not run.skippable
        assert run.selection.skip == {"engine/test_u.py::plain"}
        assert run.selection.changed == ("extra.txt",)

    @pytest.mark.parametrize("force", [False, True])
    def test_an_extra_edit_during_a_run_withholds_publication(self, contracts_tree, force):
        previous = _save_contracts_record(contracts_tree)
        run = cc.prepare_run(contracts_tree, force)
        assert run.files is not None and run.files["extra.txt"] == previous["files"]["extra.txt"]
        cc.start_run(run)
        _write(contracts_tree, "extra.txt", "two")
        finished = cc.finish_run(contracts_tree, run, True)
        assert finished.status == "drifted"
        assert finished.payload is not None and finished.payload.moved == ("extra.txt",)
        record = green_record.read_green_record(run.record_path)
        assert record is not None and record["files"] == previous["files"]

    def test_a_missing_sidecar_drops_closures_and_keeps_known_extra_inputs(self, contracts_tree):
        _save_contracts_record(contracts_tree)
        run = cc.prepare_run(contracts_tree, True)
        cc.write_sidecar(cc.sidecar_path(run.record_path), ["stale"], {"stale": {}})
        cc.start_run(run)
        assert not cc.sidecar_path(run.record_path).exists()
        assert cc.read_selection(cc.selection_path(run.record_path)) == frozenset()
        assert cc.finish_run(contracts_tree, run, True).status == "recorded"
        record = green_record.read_green_record(run.record_path)
        assert record is not None and "closures" not in record
        assert "extra.txt" in record["files"]
        assert cc.prepare_run(contracts_tree).skippable
        _write(contracts_tree, "extra.txt", "two")
        assert not cc.prepare_run(contracts_tree).skippable

    def test_an_edit_to_a_recorded_file_no_test_reads_skips_the_suite_after_the_next_green(
        self, contracts_tree
    ):
        _save_contracts_record(contracts_tree)
        _write(contracts_tree, "unread.txt", "one")
        stored = green_record.read_green_record(cc.contracts_green())
        assert stored is not None
        files = {
            **stored["files"],
            "unread.txt": cc._closure_digest(contracts_tree, "unread.txt"),
        }
        green_record.record_green(
            cc.contracts_green(),
            stored["fingerprint"],
            files=files,
            closures=stored["closures"],
        )
        run = cc.prepare_run(contracts_tree, True)
        cc.start_run(run)
        tests = cc.entries_by_test(stored["closures"])
        cc.write_sidecar(cc.sidecar_path(run.record_path), list(tests), tests)
        assert cc.finish_run(contracts_tree, run, True).status == "recorded"
        record = green_record.read_green_record(run.record_path)
        assert record is not None
        assert "extra.txt" in record["files"] and "unread.txt" not in record["files"]
        _write(contracts_tree, "unread.txt", "two")
        assert cc.prepare_run(contracts_tree).skippable

    def test_a_key_only_record_can_skip_on_its_roster(self, contracts_tree):
        key = cc.contracts_closure(contracts_tree)[0]
        assert key is not None
        green_record.record_green(cc.contracts_green(), key)
        assert cc.prepare_run(contracts_tree).skippable

    def test_completion_merges_the_record_captured_by_preparation(self, contracts_tree):
        previous = _save_contracts_record(contracts_tree)
        _write(contracts_tree, "extra.txt", "two")
        run = cc.prepare_run(contracts_tree)
        cc.start_run(run)
        collected = list(cc.entries_by_test(previous["closures"]))
        cc.write_sidecar(
            cc.sidecar_path(run.record_path),
            collected,
            {collected[0]: cc.entries_by_test(previous["closures"])[collected[0]]},
        )
        green_record.record_green(run.record_path, "unrelated", files={}, closures={"tests": {}})
        assert cc.finish_run(contracts_tree, run, True).status == "recorded"
        recorded = green_record.read_green_record(run.record_path)
        assert recorded is not None
        assert cc.entries_by_test(recorded["closures"])[collected[1]] == cc.entries_by_test(
            previous["closures"]
        )[collected[1]] | {"programs": []}

    def test_a_tracked_unlink_and_reappearance_run_every_test(self, contracts_tree):
        _save_contracts_record(contracts_tree)
        source = contracts_tree / "engine" / "test_t.py"
        source.unlink()
        absent = cc.prepare_run(contracts_tree)
        assert absent.selection.skip == frozenset()
        assert "added or removed" in absent.selection.reason
        assert absent.files is not None and absent.files["engine/test_t.py"] == "absent"
        _save_contracts_record(contracts_tree)
        _write(contracts_tree, "engine/test_t.py")
        returned = cc.prepare_run(contracts_tree)
        assert returned.selection.skip == frozenset()
        assert "added or removed" in returned.selection.reason

    @pytest.mark.parametrize("matching", [False, True])
    def test_failure_clears_only_a_record_with_the_invocation_key(self, contracts_tree, matching):
        _save_contracts_record(contracts_tree)
        run = cc.prepare_run(contracts_tree, True)
        if not matching:
            green_record.record_green(run.record_path, "unrelated")
        assert cc.finish_run(contracts_tree, run, False).status == "failed"
        record = green_record.read_green_record(run.record_path)
        if matching:
            assert record is None
        else:
            assert record is not None and record["fingerprint"] == "unrelated"

    def test_no_git_runs_every_test_without_publication(self, contracts_tree, monkeypatch):
        monkeypatch.setattr(cc, "contracts_closure", lambda root: (None, None))
        run = cc.prepare_run(contracts_tree)
        assert not run.skippable and not run.selection.skip
        cc.start_run(run)
        assert cc.finish_run(contracts_tree, run, True).status == "unavailable"
        assert green_record.read_green_record(run.record_path) is None


@pytest.mark.parametrize("caller", ["wrapper", "cycle"])
@pytest.mark.parametrize(
    "case",
    [
        "unchanged",
        "extra",
        "forced-extra-drift",
        "roster-drift",
        "global",
        "failure",
        "no-git",
        "missing-sidecar",
    ],
)
def test_both_contracts_callers_make_the_same_lifecycle_decisions(contracts_tree, monkeypatch, caller, case):
    previous = _save_contracts_record(contracts_tree)
    monkeypatch.setattr(ac, "ROOT", contracts_tree)
    monkeypatch.setattr(rg, "ROOT", contracts_tree)
    record_path = cc.contracts_green()
    original = record_path.read_bytes()
    cc.write_sidecar(cc.sidecar_path(record_path), ["stale"], {"stale": {}})
    force = case in {"forced-extra-drift", "failure", "missing-sidecar"}
    if case in {"extra", "roster-drift"}:
        _write(contracts_tree, "extra.txt", "two")
    elif case == "global":
        _write(contracts_tree, "conftest.py", "VALUE = 1\n")
    elif case == "no-git":
        record_path.unlink()
        monkeypatch.setattr(cc, "contracts_closure", lambda root: (None, None))
    spawned = []

    def execute(argv):
        skip = cc.read_selection(Path(argv[argv.index("--closure-skip") + 1]))
        spawned.append(skip)
        assert not cc.sidecar_path(record_path).exists()
        if case != "missing-sidecar":
            tests = cc.entries_by_test(previous["closures"])
            cc.write_sidecar(
                cc.sidecar_path(record_path),
                list(tests),
                {nodeid: entry for nodeid, entry in tests.items() if nodeid not in skip},
            )
        if case == "forced-extra-drift":
            _write(contracts_tree, "extra.txt", "three")
        elif case == "roster-drift":
            _write(contracts_tree, "engine/test_u.py", "VALUE = 1\n")
        return (1, "FAILED engine/test_t.py::reads_extra") if case == "failure" else (0, "")

    if caller == "wrapper":
        monkeypatch.setattr(rg, "_run_suite", lambda argv, env: execute(argv))
        result_ok = rg.main(["--force"] if force else []) == 0
    else:

        def spawn(name, argv, **kwargs):
            returncode, stdout = execute(argv)
            return ac._StepResult(name, returncode, stdout, "", 0.1)

        gate = ac._gate_contracts_task(
            False,
            None,
            None,
            spawn,
            console.CycleConsole(),
            ac._ChildRegistry(),
            ac.contracts_argv(),
            force,
            True,
        )
        result_ok = gate.outcome in {"green", "skipped"}
    assert result_ok == (case != "failure")
    record = green_record.read_green_record(record_path)
    if case == "unchanged":
        assert not spawned
        assert record_path.read_bytes() == original
        sidecar = cc.read_sidecar(cc.sidecar_path(record_path))
        assert sidecar is not None and sidecar["collected"] == ["stale"]
    elif case in {"failure", "no-git"}:
        assert len(spawned) == 1 and not spawned[0]
        assert record is None
    elif case in {"forced-extra-drift", "roster-drift"}:
        assert len(spawned) == 1
        assert record_path.read_bytes() == original
    else:
        assert len(spawned) == 1 and record is not None
        assert spawned[0] == ({"engine/test_u.py::plain"} if case == "extra" else frozenset())
        assert not cc.sidecar_path(record_path).exists()
        if case == "missing-sidecar":
            assert "closures" not in record
        else:
            assert set(cc.entries_by_test(record["closures"])) == set(
                cc.entries_by_test(previous["closures"])
            )


def test_queued_contracts_refreshes_selection_after_waiting(contracts_tree, monkeypatch):
    _save_contracts_record(contracts_tree)
    monkeypatch.setattr(ac, "ROOT", contracts_tree)
    planned = cc.prepare_run(contracts_tree)
    assert planned.skippable
    finished = Future()

    def awaited(conform_fut, make_fut):
        assert make_fut is finished
        _write(contracts_tree, "conftest.py", "VALUE = 1\n")
        finished.set_result(None)

    monkeypatch.setattr(ac, "_await_gate_futures", awaited)
    selected = []

    def spawn(name, argv, **kwargs):
        selected.append(cc.read_selection(cc.selection_path(cc.contracts_green())))
        return ac._StepResult(name, 0, "", "", 0.1)

    gate = ac._gate_contracts_task(
        True,
        None,
        finished,
        spawn,
        console.CycleConsole(),
        ac._ChildRegistry(),
        ac.contracts_argv(),
        False,
        True,
    )
    assert gate.ok and selected == [frozenset()]
    record = green_record.read_green_record(cc.contracts_green())
    assert record is not None and record["fingerprint"] == cc.contracts_closure(contracts_tree)[0]


@pytest.mark.parametrize("caller", ["wrapper", "cycle"])
def test_spawn_exception_clears_the_matching_record_and_propagates(contracts_tree, monkeypatch, caller):
    _save_contracts_record(contracts_tree)
    monkeypatch.setattr(ac, "ROOT", contracts_tree)
    monkeypatch.setattr(rg, "ROOT", contracts_tree)

    def failed(*args, **kwargs):
        raise FileNotFoundError("suite unavailable")

    with pytest.raises(FileNotFoundError, match="suite unavailable"):
        if caller == "wrapper":
            monkeypatch.setattr(rg, "_run_suite", failed)
            rg.main(["--force"])
        else:
            ac._gate_contracts_task(
                False,
                None,
                None,
                failed,
                console.CycleConsole(),
                ac._ChildRegistry(),
                ac.contracts_argv(),
                True,
                True,
            )
    assert green_record.read_green_record(cc.contracts_green()) is None


def test_an_unpublished_cycle_run_leaves_the_green_record_alone(contracts_tree, monkeypatch):
    _save_contracts_record(contracts_tree)
    monkeypatch.setattr(ac, "ROOT", contracts_tree)
    original = cc.contracts_green().read_bytes()
    gate = ac._gate_contracts_task(
        False,
        None,
        None,
        lambda name, argv, **kwargs: ac._StepResult(name, 1, "", "", 0.1),
        console.CycleConsole(),
        ac._ChildRegistry(),
        ac.contracts_argv(),
        True,
        False,
    )
    assert not gate.ok
    assert cc.contracts_green().read_bytes() == original


class TestMerge:
    def test_a_narrowed_run_keeps_the_previous_closures_of_the_tests_it_kept_off(self, synthetic_tree: Path):
        _write(synthetic_tree, "engine/test_t.py", "from pkg import a\n")
        previous = _closures(
            {},
            {"pkg/b.py": ["old.yaml"]},
            {
                "engine/test_t.py::kept_off": {"reads": ["k.yaml"], "modules": [], "untraced_inputs": False},
                "engine/test_t.py::ran": {"reads": ["stale.yaml"], "modules": [], "untraced_inputs": False},
                "engine/test_t.py::gone": {"reads": [], "modules": [], "untraced_inputs": False},
            },
        )
        sidecar = {
            "format": cc.SIDECAR_FORMAT,
            "collected": ["engine/test_t.py::kept_off", "engine/test_t.py::ran", "engine/test_t.py::new"],
            "tests": {
                "engine/test_t.py::ran": {
                    "reads": ["fresh.yaml", "pkg/c.py"],
                    "modules": ["pkg/lazy.py"],
                    "programs": ["sweep", "kernel", "sweep"],
                    "untraced_inputs": False,
                },
                "engine/test_t.py::new": {"reads": [], "modules": [], "untraced_inputs": True},
            },
            "module_reads": {"pkg/b.py": ["new.yaml"], "elsewhere.py": ["x"]},
        }
        merged = cc.merge_closures(synthetic_tree, previous, sidecar)
        assert merged is not None
        assert set(cc.entries_by_test(merged)) == {
            "engine/test_t.py::kept_off",
            "engine/test_t.py::ran",
            "engine/test_t.py::new",
        }
        assert cc.entries_by_test(merged)["engine/test_t.py::kept_off"]["reads"] == ["k.yaml"]
        assert cc.entries_by_test(merged)["engine/test_t.py::ran"]["reads"] == ["fresh.yaml", "pkg/c.py"]
        assert cc.entries_by_test(merged)["engine/test_t.py::new"]["untraced_inputs"] is True
        assert cc.entries_by_test(merged)["engine/test_t.py::ran"]["programs"] == ["kernel", "sweep"]
        assert cc.entries_by_test(merged)["engine/test_t.py::kept_off"]["programs"] == []
        assert set(merged["static"]) == {"engine/test_t.py", "pkg/lazy.py", "pkg/c.py", *cc.CONFTEST_PATHS}
        assert cc.entries_by_test(merged)["engine/test_t.py::ran"]["modules"] == ["pkg/c.py", "pkg/lazy.py"]
        assert "pkg/sib.py" in merged["static"]["engine/test_t.py"]
        assert merged["module_reads"] == {"pkg/b.py": ["new.yaml", "old.yaml"]}

    def test_no_sidecar_means_no_closures(self, synthetic_tree: Path):
        assert cc.merge_closures(synthetic_tree, None, None) is None

    def test_the_merge_stores_each_distinct_entry_once_and_ignores_unmarked_previous_closures(
        self, synthetic_tree: Path
    ):
        _write(synthetic_tree, "engine/test_t.py", "")
        entry = {"reads": ["a.yaml"], "modules": [], "programs": [], "untraced_inputs": False}
        unmarked = {"static": {}, "module_reads": {}, "tests": {"engine/test_t.py::kept_off": dict(entry)}}
        sidecar = {
            "format": cc.SIDECAR_FORMAT,
            "collected": ["engine/test_t.py::kept_off", "engine/test_t.py::one", "engine/test_t.py::two"],
            "tests": {"engine/test_t.py::one": dict(entry), "engine/test_t.py::two": dict(entry)},
            "module_reads": {},
        }
        merged = cc.merge_closures(synthetic_tree, unmarked, sidecar)
        assert merged is not None
        assert merged["format"] == cc.CLOSURES_FORMAT
        assert merged["entries"] == [entry]
        assert merged["index"] == {"engine/test_t.py::one": 0, "engine/test_t.py::two": 0}
        assert "tests" not in merged


class TestRecordPayload:
    def test_extras_outside_the_roster_are_digested_and_a_moved_label_is_named(self, synthetic_tree: Path):
        _write(synthetic_tree, "extra.txt", "one")
        _write(synthetic_tree, "engine/test_t.py", "")
        sidecar = synthetic_tree / "sidecar.json"
        cc.write_sidecar(
            sidecar,
            ["engine/test_t.py::t"],
            {"engine/test_t.py::t": {"reads": ["extra.txt"], "modules": [], "untraced_inputs": False}},
        )
        roster = {"engine/test_t.py": "t"}
        payload = cc.record_payload(synthetic_tree, dict(roster), roster, None, sidecar)
        assert payload.moved == ()
        assert payload.closures is not None
        assert set(payload.files) == {"engine/test_t.py", "extra.txt", *cc.CONFTEST_PATHS}
        assert payload.files["extra.txt"] == green_record._sha256_path(synthetic_tree / "extra.txt")

        widened = cc.current_files(synthetic_tree, roster, {"closures": payload.closures})
        assert widened == payload.files
        _write(synthetic_tree, "extra.txt", "two")
        later = cc.record_payload(synthetic_tree, widened, roster, {"closures": payload.closures}, sidecar)
        assert later.moved == ("extra.txt",)

    def test_a_label_no_closure_names_is_checked_for_drift_but_not_stored(self, synthetic_tree: Path):
        _write(synthetic_tree, "extra.txt", "one")
        _write(synthetic_tree, "unread.txt", "one")
        _write(synthetic_tree, "engine/test_t.py", "")
        sidecar = synthetic_tree / "sidecar.json"
        cc.write_sidecar(
            sidecar,
            ["engine/test_t.py::t"],
            {"engine/test_t.py::t": {"reads": ["extra.txt"], "modules": [], "untraced_inputs": False}},
        )
        roster = {"engine/test_t.py": "t"}
        named = cc.record_payload(synthetic_tree, dict(roster), roster, None, sidecar).files
        before = {**named, "unread.txt": cc._closure_digest(synthetic_tree, "unread.txt")}
        payload = cc.record_payload(synthetic_tree, before, roster, None, sidecar)
        assert payload.moved == ()
        assert payload.files == named
        _write(synthetic_tree, "unread.txt", "two")
        assert cc.record_payload(synthetic_tree, before, roster, None, sidecar).moved == ("unread.txt",)


class TestTheGateNarrows:
    """The gate writes the selection the record supports, runs the lane with it, and merges what the lane recorded. The suite is stubbed to write a sidecar as the real one does."""

    @pytest.fixture
    def contracts_store(self, tmp_path, monkeypatch):
        store = tmp_path / "out" / "engine-contracts-green.json"
        monkeypatch.setattr(cycle_paths, "ENGINE_CONTRACTS_GREEN", store)
        return store

    def _closures(self, monkeypatch, files_before, files_after):
        calls = iter([files_before, files_after])

        def closure(root):
            files = next(calls)
            return green_record._digest_lines([f"{k}\t{v}" for k, v in files.items()]), files

        monkeypatch.setattr(cc, "contracts_closure", closure)

    def test_a_narrowed_run_keeps_off_what_the_record_checked_and_records_the_merge(
        self, contracts_store, monkeypatch, capsys
    ):
        before = {**BASE_FILES, "a.yaml": "9"}
        stale = _record(BASE_FILES, TESTS, dict(STATIC))
        green_record.record_green(contracts_store, "old", files=stale["files"], closures=stale["closures"])
        self._closures(monkeypatch, before, dict(before))
        spawned = []

        def fake_run(argv, env):
            spawned.append(list(argv))
            skip = cc.read_selection(Path(argv[argv.index("--closure-skip") + 1]))
            assert skip == {"engine/test_t.py::reads_b", "engine/test_u.py::imports_m"}
            cc.write_sidecar(
                Path(argv[argv.index("--closure-record") + 1]),
                list(TESTS),
                {
                    nodeid: {"reads": ["a.yaml", "c.yaml"], "modules": [], "untraced_inputs": False}
                    for nodeid in TESTS
                    if nodeid not in skip
                },
            )
            return 0, ""

        monkeypatch.setattr(rg, "_run_suite", fake_run)
        assert rg.main([]) == 0
        assert spawned[0] == ac.contracts_argv()
        out = capsys.readouterr().out
        assert "2 of 4 recorded tests run" in out
        assert "per-test closures recorded" in out
        record = green_record.read_green_record(contracts_store)
        assert record is not None
        assert record["files"]["a.yaml"] == "9"
        assert record["files"]["c.yaml"] == "absent"
        tests = cc.entries_by_test(record["closures"])
        assert tests["engine/test_t.py::reads_a"]["reads"] == ["a.yaml", "c.yaml"]
        assert tests["engine/test_t.py::reads_b"]["reads"] == ["b.yaml"]
        assert tests["engine/test_t.py::spawns"]["reads"] == ["a.yaml", "c.yaml"]

    def test_force_runs_the_whole_lane(self, contracts_store, monkeypatch, capsys):
        stale = _record(BASE_FILES, TESTS, dict(STATIC))
        green_record.record_green(contracts_store, "old", files=stale["files"], closures=stale["closures"])
        self._closures(monkeypatch, dict(BASE_FILES), dict(BASE_FILES))

        def fake_run(argv, env):
            if "--closure-skip" in argv:
                assert cc.read_selection(Path(argv[argv.index("--closure-skip") + 1])) == frozenset()
            return 0, ""

        monkeypatch.setattr(rg, "_run_suite", fake_run)
        assert rg.main(["--force"]) == 0
        assert "forced run of the whole suite" in capsys.readouterr().out

    def test_a_green_without_a_sidecar_records_no_closures(self, contracts_store, monkeypatch, capsys):
        self._closures(monkeypatch, dict(BASE_FILES), dict(BASE_FILES))
        monkeypatch.setattr(rg, "_run_suite", lambda argv, env: (0, ""))
        assert rg.main([]) == 0
        record = green_record.read_green_record(contracts_store)
        assert record is not None
        assert "closures" not in record
        assert record["files"] == BASE_FILES
        assert "no per-test closures recorded yet" in capsys.readouterr().out

    def test_an_extra_that_moved_during_the_run_withholds_the_green(
        self, contracts_store, monkeypatch, capsys
    ):
        stale = _record(BASE_FILES, TESTS, dict(STATIC))
        green_record.record_green(contracts_store, "old", files=stale["files"], closures=stale["closures"])
        self._closures(monkeypatch, {**BASE_FILES, "a.yaml": "9"}, {**BASE_FILES, "a.yaml": "9"})
        monkeypatch.setattr(
            cc, "record_payload", lambda *args: cc.RecordPayload(files={}, closures=None, moved=("a.yaml",))
        )
        monkeypatch.setattr(rg, "_run_suite", lambda argv, env: (0, ""))
        assert rg.main([]) == 0
        assert "changed while the suite ran" in capsys.readouterr().out
        record = green_record.read_green_record(contracts_store)
        assert record is not None
        assert record["fingerprint"] == "old"


def test_the_lane_argv_names_the_closure_files_beside_the_record(tmp_path, monkeypatch):
    store = tmp_path / "engine-contracts-green.json"
    monkeypatch.setattr(cycle_paths, "ENGINE_CONTRACTS_GREEN", store)
    argv = ac.contracts_argv()
    assert argv[argv.index("--closure-skip") + 1] == str(tmp_path / "engine-contracts-selection.json")
    assert argv[argv.index("--closure-record") + 1] == str(tmp_path / "engine-contracts-closures.json")


def test_the_lane_key_is_the_digest_of_its_labels(tmp_path):
    """The selection compares label maps and the skip compares keys, so the key must be the digest of the label map and nothing else."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    _write(tmp_path, "engine/test_x.py", "")
    _write(tmp_path, "glyph_data/runes/qsX.yaml", "rune: qsX\n")
    key, labels = cc.contracts_closure(tmp_path)
    assert key is not None and labels is not None
    assert key == green_record._digest_lines([f"{label}\t{digest}" for label, digest in labels.items()])
    assert {"engine/test_x.py", "glyph_data/runes/qsX.yaml"} <= labels.keys()


def test_the_cycle_plan_names_the_narrowing(tmp_path, monkeypatch):
    store = tmp_path / "engine-contracts-green.json"
    monkeypatch.setattr(cycle_paths, "ENGINE_CONTRACTS_GREEN", store)
    stale = _record(BASE_FILES, TESTS, dict(STATIC))
    green_record.record_green(store, "old", files=stale["files"], closures=stale["closures"])
    before = {**BASE_FILES, "a.yaml": "9"}
    monkeypatch.setattr(cc, "contracts_closure", lambda root: ("new", dict(before)))
    monkeypatch.setattr(cc, "current_files", lambda root, roster, record: dict(roster))
    plan = ac.build_plan(
        skip_gates=False,
        first_run=False,
        short_id="abc",
        contracts_run=cc.prepare_run(ac.ROOT),
        contracts_note=cc.select(green_record.read_green_record(store), before).describe(),
    )
    assert plan.contracts_run is not None
    assert sorted(plan.contracts_run.selection.skip) == [
        "engine/test_t.py::reads_b",
        "engine/test_u.py::imports_m",
    ]
    assert "2 of 4 recorded tests run" in plan.note_for("gate:engine-contracts")
    cc.start_run(plan.contracts_run)
    assert cc.read_selection(cc.selection_path(store)) == plan.contracts_run.selection.skip


CHILD_CONFTEST = """
import pytest
from pathlib import Path

REPO_ROOT = Path({root!r})


@pytest.fixture(scope="session")
def shared():
    return (REPO_ROOT / "engine" / "review" / "fixtures" / "manifest.json").read_bytes()
"""

CHILD_TESTS = '''
"""One test per recorded fact: a plain read, a font mapped through HarfBuzz, a fixture's read credited to two requesters, a hermetic git child, a child named as the kernel is, an ordinary child, a multiprocessing child, a dynamic import, which `importlib.import_module` performs without the import audit event a statement raises, so the module's source shows up as a read, and a spec reading an earlier read left in the process, which starts no child and still names the spec loader."""

import multiprocessing
import subprocess
from pathlib import Path

REPO_ROOT = Path({root!r})


def test_plain_read():
    assert (REPO_ROOT / "glyph_data" / "runes" / "qsPea.yaml").read_bytes()


def test_font_blob():
    import uharfbuzz as hb

    assert len(hb.Blob.from_file_path(str(REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf")))


def test_first_fixture_user(shared):
    assert shared


def test_second_fixture_user(shared):
    assert shared


def test_hermetic_git_child():
    subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, check=True, capture_output=True)


def test_kernel_child():
    program = Path(__file__).parent / "ams"
    program.write_text("#!/bin/sh\\nexit 0\\n")
    program.chmod(0o755)
    subprocess.run([str(program), "kernel"], check=True)


def test_ordinary_child():
    subprocess.run(["true"], check=True)


def test_multiprocessing_child():
    process = multiprocessing.get_context("spawn").Process(target=print, args=("child",))
    process.start()
    process.join()


def test_dynamic_import():
    import importlib

    assert importlib.import_module("engine.tools.green_record")


def test_reused_spec_reading():
    from engine.pipeline import spec_load

    spec_load._TEXTS_READ["a: 1\\n"] = [{{"a": 1}}]
    assert spec_load.read_yaml(["a: 1\\n"]) == [[{{"a": 1}}]]
'''


def _child(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, *args: str):
    """The child's kernel is a script named as the program is under the pytester root, because `program_child` decides by argv, so the child builds nothing."""
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
    pytester.makeconftest(CHILD_CONFTEST.format(root=str(REPO_ROOT)))
    pytester.makepyfile(test_child=CHILD_TESTS.format(root=str(REPO_ROOT)))
    return pytester.runpytest_subprocess(
        "-p", "engine.conftest", "-p", "no:cacheprovider", "--rootdir", str(pytester.path), *args
    )


class TestTheRecorderEndToEnd:
    @pytest.mark.parametrize("workers", ["0", "2"])
    def test_every_recorded_fact_is_written_to_the_sidecar(self, pytester, monkeypatch, tmp_path, workers):
        sidecar = tmp_path / "closures.json"
        result = _child(pytester, monkeypatch, "-n", workers, "--closure-record", str(sidecar))
        result.assert_outcomes(passed=10)
        payload = cc.read_sidecar(sidecar)
        assert payload is not None
        tests = payload["tests"]
        assert sorted(payload["collected"]) == sorted(tests)
        assert "glyph_data/runes/qsPea.yaml" in tests["test_child.py::test_plain_read"]["reads"]
        assert not tests["test_child.py::test_plain_read"]["untraced_inputs"]
        assert (
            "engine/review/fixtures/mini/Senior-Regular.otf"
            in tests["test_child.py::test_font_blob"]["reads"]
        )
        assert not tests["test_child.py::test_font_blob"]["untraced_inputs"]
        for nodeid in ("test_child.py::test_first_fixture_user", "test_child.py::test_second_fixture_user"):
            assert MANIFEST in tests[nodeid]["reads"], nodeid
            assert not tests[nodeid]["untraced_inputs"]
        assert not tests["test_child.py::test_hermetic_git_child"]["untraced_inputs"]
        assert tests["test_child.py::test_hermetic_git_child"]["programs"] == []
        assert tests["test_child.py::test_kernel_child"]["programs"] == ["kernel"]
        assert not tests["test_child.py::test_kernel_child"]["untraced_inputs"]
        assert tests["test_child.py::test_ordinary_child"]["untraced_inputs"]
        assert tests["test_child.py::test_multiprocessing_child"]["untraced_inputs"]
        assert "engine/tools/green_record.py" in tests["test_child.py::test_dynamic_import"]["reads"]
        assert tests["test_child.py::test_reused_spec_reading"]["programs"] == ["spec"]
        assert not tests["test_child.py::test_reused_spec_reading"]["untraced_inputs"]

    def test_the_spec_loader_and_the_recorder_name_one_event(self):
        assert spec_load.PROGRAM_EVENT == closure_record.PROGRAM_EVENT

    def test_a_selection_file_keeps_its_tests_off_and_they_stay_collected(
        self, pytester, monkeypatch, tmp_path
    ):
        sidecar = tmp_path / "closures.json"
        selection = tmp_path / "selection.json"
        cc.write_selection(
            selection, ["test_child.py::test_plain_read", "test_child.py::test_ordinary_child"]
        )
        result = _child(
            pytester,
            monkeypatch,
            "-n",
            "0",
            "--closure-record",
            str(sidecar),
            "--closure-skip",
            str(selection),
        )
        result.assert_outcomes(passed=8, deselected=2)
        payload = cc.read_sidecar(sidecar)
        assert payload is not None
        assert "test_child.py::test_plain_read" in payload["collected"]
        assert "test_child.py::test_plain_read" not in payload["tests"]

    def test_without_the_option_no_sidecar_is_written(self, pytester, monkeypatch, tmp_path):
        result = _child(pytester, monkeypatch, "-n", "0")
        result.assert_outcomes(passed=10)
        assert not list(tmp_path.glob("*.json"))


SESSION_FIXTURE_PROBE = "engine/fixtures/session_fixture_probe.py"


def test_the_real_suite_credits_a_session_fixtures_setup_to_every_requester(tmp_path):
    """The other child runs load `engine/conftest.py` with `-p`, as a plugin, which every hook proxy calls. The real suite loads it as the conftest of engine/, below the rootdir, and pytest sets up a session fixture through the session's hook proxy, which leaves such a conftest out (`_FixtureRecorder` in engine/conftest.py). So this child runs from the repository root against `SESSION_FIXTURE_PROBE`, whose two tests share one session fixture, and the second requester's closure must show the fixture's read, its kernel child, and its ordinary child, as the first requester's does."""
    sidecar = tmp_path / "closures.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            SESSION_FIXTURE_PROBE,
            "-p",
            "no:cacheprovider",
            "-n",
            "0",
            "--basetemp",
            str(tmp_path / "child"),
            "--closure-record",
            str(sidecar),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = cc.read_sidecar(sidecar)
    assert payload is not None
    for name in ("test_first_requester", "test_second_requester"):
        closure = payload["tests"][f"{SESSION_FIXTURE_PROBE}::{name}"]
        assert MANIFEST in closure["reads"], name
        assert closure["programs"] == ["kernel"], name
        assert closure["untraced_inputs"], name


# Every repo file each conftest imports directly. Both conftests are in every test's closure, so a new conftest import adds an input to every test. The sets are literals so that adding one shows up as a diff to review.
CONFTEST_EDGES = {
    "conftest.py": {
        "engine/tools/ams_program.py",
        "engine/tools/blood_scratch.py",
        "engine/tools/cores.py",
        "engine/tools/pins_exec.py",
        "engine/tools/pyright_gate.py",
        "engine/tools/pytest_guards.py",
        "engine/tools/suite_fonts.py",
    },
    "engine/conftest.py": {
        "engine/tools/closure_record.py",
        "engine/tools/cycle_paths.py",
        "engine/tools/cycle_timings.py",
    },
}


class TestTheConftestsStayLeaves:
    """`closure_of` adds both conftests' static import closures to every test's closure. If a conftest reached engine/pipeline/ or engine/review/ through any chain of imports, that tree would be in every closure and no pipeline edit could let a test be skipped. The conftests import only the leaf modules in `CONFTEST_EDGES`; fixtures that need review-tree modules load them through `announced_import`."""

    @pytest.mark.parametrize("conftest", cc.CONFTEST_PATHS)
    def test_neither_conftest_reaches_the_pipeline(self, conftest):
        closure = cc.ImportGraph(REPO_ROOT).closure(conftest)
        assert sorted(rel for rel in closure if rel.startswith("engine/pipeline/")) == []

    @pytest.mark.parametrize("conftest", cc.CONFTEST_PATHS)
    def test_neither_conftest_reaches_the_review_tree(self, conftest):
        closure = cc.ImportGraph(REPO_ROOT).closure(conftest)
        assert sorted(rel for rel in closure if rel.startswith("engine/review/")) == []

    @pytest.mark.parametrize("conftest", cc.CONFTEST_PATHS)
    def test_each_conftests_edge_set_is_the_checked_in_one(self, conftest):
        assert set(cc.ImportGraph(REPO_ROOT).edges(conftest)) == CONFTEST_EDGES[conftest]


ANNOUNCE_CONFTEST = """
import importlib

import pytest

from engine import conftest as lane


@pytest.fixture(scope="session")
def announced():
    return lane.announced_import("engine.tools.suite_fonts")


@pytest.fixture(scope="session")
def silent():
    return importlib.import_module("engine.tools.suite_fonts")
"""

ANNOUNCE_TESTS = """
def test_uses_announced(announced):
    assert announced.font_paths


def test_uses_silent(silent):
    assert silent.font_paths
"""

IMPORTER_TESTS = """
import engine.tools.suite_fonts


def test_imports_it_at_collection():
    assert engine.tools.suite_fonts.font_paths
"""


class TestTheAnnouncedImport:
    """A session fixture that imports a module at setup adds that module to a requesting test's closure only through `announced_import`. Both load orders are tested. In the first, the fixture itself loads the module first, so its source read would be recorded anyway. In the second, another test module imports it at collection, so no import event or read happens during the fixture's setup. The real suite runs in this order, because collection imports every test module before any fixture runs. The silent fixture is the control: in both orders its requesting test records neither the module nor a read, which is the unsafe skip `announced_import` prevents."""

    @pytest.mark.parametrize("loaded_at_collection", [False, True])
    def test_the_announced_module_is_included_in_every_requesters_closure(
        self, pytester, monkeypatch, tmp_path, loaded_at_collection
    ):
        monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
        pytester.makeconftest(ANNOUNCE_CONFTEST)
        files = {"test_announced": ANNOUNCE_TESTS}
        if loaded_at_collection:
            files["test_importer"] = IMPORTER_TESTS
        pytester.makepyfile(**files)
        sidecar = tmp_path / "closures.json"
        result = pytester.runpytest_subprocess(
            "-p",
            "engine.conftest",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(pytester.path),
            "-n",
            "0",
            "--closure-record",
            str(sidecar),
        )
        result.assert_outcomes(passed=3 if loaded_at_collection else 2)
        payload = cc.read_sidecar(sidecar)
        assert payload is not None
        tests = payload["tests"]
        assert "engine/tools/suite_fonts.py" in tests["test_announced.py::test_uses_announced"]["modules"]
        silent = tests["test_announced.py::test_uses_silent"]
        assert "engine/tools/suite_fonts.py" not in silent["modules"]
        assert "engine/tools/suite_fonts.py" not in silent["reads"]


SHARED_BUILD_CONFTEST = """
import os
from pathlib import Path

import pytest

BUILDS = Path({builds!r})
SOURCE = Path({source!r})


@pytest.fixture(scope="session")
def shared(build_once):
    def build(directory):
        with BUILDS.open("a", encoding="utf-8") as log:
            log.write(os.environ["PYTEST_XDIST_WORKER"] + "\\n")
        (directory / "manifest.json").write_bytes(SOURCE.read_bytes())

    return build_once("shared", build)
"""

SHARED_BUILD_TESTS = """
import os
from pathlib import Path


def test_reads_the_build(shared):
    with Path({seen!r}).open("a", encoding="utf-8") as log:
        log.write(os.environ["PYTEST_XDIST_WORKER"] + "\\t" + str(shared) + "\\n")
    assert (shared / "manifest.json").read_bytes()
"""


def test_two_workers_see_one_fixture_build(pytester, monkeypatch, tmp_path):
    """A fixture built through `build_once` is built by one xdist worker and read by the other. With one test module per worker (`--dist loadfile`), the build runs once, both workers get the same directory, and the worker that found it built still records the repo file the build read in its test's closure."""
    builds, seen, sidecar = tmp_path / "builds.log", tmp_path / "seen.log", tmp_path / "closures.json"
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
    pytester.makeconftest(SHARED_BUILD_CONFTEST.format(builds=str(builds), source=str(REPO_ROOT / MANIFEST)))
    tests = SHARED_BUILD_TESTS.format(seen=str(seen))
    pytester.makepyfile(test_first=tests, test_second=tests)
    result = pytester.runpytest_subprocess(
        "-p",
        "engine.conftest",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(pytester.path),
        "-n",
        "2",
        "--dist",
        "loadfile",
        "--closure-record",
        str(sidecar),
    )
    result.assert_outcomes(passed=2)
    assert len(builds.read_text(encoding="utf-8").splitlines()) == 1
    workers, directories = zip(*(line.split("\t") for line in seen.read_text(encoding="utf-8").splitlines()))
    assert sorted(workers) == ["gw0", "gw1"]
    assert len(set(directories)) == 1
    payload = cc.read_sidecar(sidecar)
    assert payload is not None
    for nodeid in ("test_first.py::test_reads_the_build", "test_second.py::test_reads_the_build"):
        assert MANIFEST in payload["tests"][nodeid]["reads"], nodeid
