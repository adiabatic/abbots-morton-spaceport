"""Tests of the keys that say whether a stage is current and the green records they are compared with: run_build's, gate:conform's, the deep sweep's (`engine.tools.skip_keys`), gate:make-test's (`engine.tools.make_test_key`) and the engine suite's (`contracts_closure.contracts_closure`)."""

import ast
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.tools import (
    blood_build,
    blood_harfbuzz,
    contracts_closure,
    cycle_paths,
    green_record,
    make_test_key,
    skip_keys,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_make_test_exempt_classification():
    for path in (
        "engine/pipeline/conform.py",
        "engine/tools/artifact_cycle.py",
        "glyph_data/runes/qsDay.yaml",
        "glyph_data/script.yaml",
        "doc/glyph-names.md",
        "AGENTS.md",
        "FONTLOG.md",
        "tmp/scratch.txt",
        "var/build-logs/latest/plan.txt",
        ".claude/settings.json",
        "var/keep/notes.txt",
        "Makefile",
        ".vscode/settings.json",
        ".vscode/permissive.schema.json",
        ".github/workflows/deploy.yml",
        "reference/csur/kingsley.ttf",
        "reference/Quikscript Manual.pdf",
        "reference/Shaw Alphabet Reading Key.png",
        "site/quikscript-title.svg",
        "site/print.typ",
        ".gitignore",
        ".markdownlint-cli2.yaml",
        ".pre-commit-config.yaml",
        ".prettierrc",
        ".git-blame-ignore-revs",
        "LICENSE-OFL-1.1.txt",
    ):
        assert make_test_key.make_test_exempt(path), path
    for path in (
        "glyph_data/latin_letters.yaml",
        "glyph_data/punctuation.yaml",
        "tools/reflow_yaml.py",
        "test/test_outlines.py",
        "test/test_shared.py",
        "site/the-manual.html",
        "site/gear-menu.js",
        "site/shared.css",
        "site/shared.js",
        "conftest.py",
        "pyproject.toml",
        "postscript_glyph_names.yaml",
        "typings/uharfbuzz/__init__.pyi",
        "reference/DepartureMono-Regular.otf",
        "reference/LICENSE.DepartureMono.txt",
        "reference/nested/a.pdf",
        "site/nested/a.svg",
        "uv.lock",
        "engine/tools/ams_program.py",
        "engine/tools/suite_fonts.py",
        "engine/tools/pins_exec.py",
        "engine/tools/sweep_binary.py",
    ):
        assert not make_test_key.make_test_exempt(path), path
    for path in (
        "engine/review/review_corpus.py",
        "engine/sweep-blood/pin_check_tests.blood",
        # The program's sources reach the key through `make_test_font_lines`.
        "engine/sweep-blood/pin_check.blood",
        "engine/package.lock",
    ):
        assert make_test_key.make_test_exempt(path), path


# The root conftest's leaf modules that cannot change what the font suite asserts, which `make_test_exempt`'s docstring argues: the RAM disk's, the pool width's, the type check's skip, and the session's refusals.
CONFTEST_LEAVES = (
    "engine/tools/blood_scratch.py",
    "engine/tools/cores.py",
    "engine/tools/pyright_gate.py",
    "engine/tools/pytest_guards.py",
)


def test_make_tests_engine_files_are_the_pin_checker_the_root_conftest_imports():
    """`MAKE_TEST_ENGINE_FILES` is the font suite's pin checker: the modules of the root conftest's import closure under engine/ that the closures of its leaves (`CONFTEST_LEAVES`) leave out, which are the module that names the fonts and the pin checker's runner, binary leaf, its build and source fetch. The binary's own sources are in the key through `make_test_font_lines`. A module the conftest reaches that the list misses could change what the suite asserts while its key holds; a rebuild module it does not reach stays exempt."""
    graph = contracts_closure.ImportGraph(REPO_ROOT)
    closure = set(graph.closure("conftest.py"))
    leaves = set().union(*(graph.closure(leaf) for leaf in CONFTEST_LEAVES))
    checker = {rel for rel in closure if rel.startswith("engine/")} - leaves
    assert set(make_test_key.MAKE_TEST_ENGINE_FILES) == checker
    assert set(CONFTEST_LEAVES) <= closure
    assert all((REPO_ROOT / rel).is_file() for rel in make_test_key.MAKE_TEST_ENGINE_FILES)
    assert make_test_key.make_test_exempt("engine/pipeline/settle.py")


def _files_named_from_root(module: Path) -> set[str]:
    """The repo-relative paths `module` spells as `ROOT / "a" / "b"`, or from a module-level name that is one."""
    tree = ast.parse(module.read_text())
    names = {"ROOT": ""}

    def spelled(node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return names.get(node.id)
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Div)
            and isinstance(node.right, ast.Constant)
        ):
            base = spelled(node.left)
            return None if base is None else f"{base}/{node.right.value}".lstrip("/")
        return None

    for statement in tree.body:
        if isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name):
            path = spelled(statement.value)
            if path is not None:
                names[statement.targets[0].id] = path
    paths = {spelled(node) for node in ast.walk(tree) if isinstance(node, ast.BinOp)}
    return {path for path in paths if path and (REPO_ROOT / path).is_file()}


def test_make_test_runs_for_an_edit_to_any_file_its_tests_read():
    """A test under test/ that compares a page with a file of an exempt tree, as test/test_shared.py does with the review app's preview module and README.md, needs that file in gate:make-test's key, or an edit to it alone leaves the gate skipping over a test that fails. An exempt file it reads is in the key either as a file or, for `MAKE_TEST_PARSED_FILES`, by its parsed document among `make_test_font_lines`' data inputs."""
    from engine.pipeline import fingerprint

    modules = [*(REPO_ROOT / "test").glob("test_*.py"), REPO_ROOT / "conftest.py"]
    read = set().union(*(_files_named_from_root(module) for module in modules))
    assert set(make_test_key.MAKE_TEST_COMPARED_FILES) <= read
    assert all(make_test_key.make_test_exempt(path) for path in make_test_key.MAKE_TEST_PARSED_FILES)
    assert set(make_test_key.MAKE_TEST_PARSED_FILES) == {
        fingerprint.registry_path(REPO_ROOT).relative_to(REPO_ROOT).as_posix()
    }
    assert (
        sorted(
            path
            for path in read
            if make_test_key.make_test_exempt(path) and path not in make_test_key.MAKE_TEST_PARSED_FILES
        )
        == []
    )


def test_make_tests_font_lines_key_the_senior_and_what_mono_and_junior_are_built_from(tmp_path, monkeypatch):
    """`make_test_font_lines` keys the fonts the session publishes: the Senior's two styles under engine/out/build by content, its glyph-facts sidecar, whether it is current, the program, which loads the rune files, compiles Mono and Junior and checks the pins, the spec's data, and the module that publishes the fonts. An edit to a module it imports or to a package's tests moves no line, and one to it or to a program's source its own line. Each of `MAKE_TEST_PARSED_FILES` is among the data lines, which a comment-only edit to the registry leaves alone and a swap of two of its `features:` keys moves, since test/test_shared.py reads their order."""
    from engine.pipeline import glyph_facts
    from engine.tools import build_fonts

    root = tmp_path / "root"
    files = {
        "engine/pipeline/surface.py": "SURFACE = 1\n",
        "engine/tools/build_fonts.py": "from engine.pipeline import surface\n",
        "engine/spec-blood/load.blood": "fn load() {}\n",
        "engine/spec-blood/load_tests.blood": 'test "a test" {}\n',
        "engine/build-blood/compile.blood": "fn compile() {}\n",
        "engine/sweep-blood/pin_check.blood": "fn check() {}\n",
        "glyph_data/script.yaml": "heights: {baseline: 0}\nfeatures:\n  ss01: {}\n  ss02: {}\n",
        "glyph_data/runes/qsMay.yaml": "rune: qsMay\n",
        "engine/out/build/Senior-Regular.otf": "not a font\n",
        "engine/out/build/Senior-Bold.otf": "not a bold font\n",
        f"engine/out/build/{glyph_facts.FILE_NAME}": "{}\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    staleness: list[str | None] = [None]
    monkeypatch.setattr(build_fonts, "senior_staleness", lambda at: staleness[0])

    def lines() -> dict[str, str]:
        return dict(line.split("\t", 1) for line in make_test_key.make_test_font_lines(root))

    base = lines()
    assert base["senior_current"] == "current"
    assert {key for key in base if key.endswith(".py")} == {"publish_code engine/tools/build_fonts.py"}
    assert "family_data glyph_data/runes/qsMay.yaml" in base
    may = root / "glyph_data/runes/qsMay.yaml"
    may.write_text("rune: qsMay\nkern:\n- {right: {family: qsMay}, by: -1}\n")
    assert {key for key, value in lines().items() if value != base[key]} == {
        "family_kern glyph_data/runes/qsMay.yaml#kern"
    }
    may.write_text(files["glyph_data/runes/qsMay.yaml"])
    assert {f"family_data {rel}" for rel in make_test_key.MAKE_TEST_PARSED_FILES} <= set(base)
    registry = root / "glyph_data/script.yaml"
    registry.write_text("# a comment\nheights: {baseline: 0}\nfeatures:\n  ss01: {}\n  ss02: {}\n")
    assert lines() == base
    registry.write_text("heights: {baseline: 0}\nfeatures:\n  ss02: {}\n  ss01: {}\n")
    assert {key for key, value in lines().items() if value != base[key]} == {
        "family_data glyph_data/script.yaml"
    }
    registry.write_text(files["glyph_data/script.yaml"])
    (root / "engine/pipeline/surface.py").write_text("SURFACE = 2\n")
    (root / "engine/spec-blood/load_tests.blood").write_text('test "another test" {}\n')
    assert lines() == base
    for source in (
        "engine/build-blood/compile.blood",
        "engine/spec-blood/load.blood",
        "engine/sweep-blood/pin_check.blood",
    ):
        (root / source).write_text("fn edited() {}\n")
        assert {key for key, value in lines().items() if value != base[key]} == {source}
        (root / source).write_text(files[source])
    (root / "engine/tools/build_fonts.py").write_text("SITE = 1\n")
    moved = lines()
    assert {key for key in base if moved[key] != base[key]} == {"publish_code engine/tools/build_fonts.py"}
    (root / "engine/out/build/Senior-Regular.otf").write_text("another font\n")
    staleness[0] = "its inputs moved"
    again = lines()
    assert {key for key in moved if again[key] != moved[key]} == {"senior Regular", "senior_current"}
    (root / "engine/out/build/Senior-Bold.otf").write_text("another bold font\n")
    bold = lines()
    assert {key for key in again if bold[key] != again[key]} == {"senior Bold"}


FAKE_MAKEFILE = """.PHONY: all test kernel-check

all:
\techo build

test:
\techo test $(if $(FORCE),--force)

# comment

kernel-check:
\techo kernel
"""


def _git_repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "core.excludesFile", os.devnull], cwd=tmp_path, check=True)
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "reflow_yaml.py").write_text("print()\n")
    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / "notes.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("hello\n")
    (tmp_path / "Makefile").write_text(FAKE_MAKEFILE)
    (tmp_path / ".gitignore").write_text("tmp/\nvar/\n")
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "settings.json").write_text("{}\n")
    (tmp_path / "reference").mkdir()
    (tmp_path / "reference" / "Manual.pdf").write_text("pdf\n")
    (tmp_path / "reference" / "DepartureMono-Regular.otf").write_text("otf\n")
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "title.svg").write_text("<svg/>\n")
    (tmp_path / "site" / "shared.css").write_text("body {}\n")
    (tmp_path / "site" / "shared.js").write_text("export {};\n")
    return tmp_path


def test_closure_files_apply_the_exemptions(tmp_path):
    root = _git_repo(tmp_path)
    assert make_test_key.make_test_closure_files(root) == [
        "README.md",
        "reference/DepartureMono-Regular.otf",
        "site/shared.css",
        "site/shared.js",
        "tools/reflow_yaml.py",
    ]


def test_closure_files_leave_the_makefile_to_the_recipe_probe(tmp_path):
    """The Makefile is not hashed as a file. It enters the fingerprint as one `make -n` probe line per rule the suite runs (`test`), so a comment or an unrelated target does not make the gate due."""
    root = _git_repo(tmp_path)
    files = make_test_key.make_test_closure_files(root)
    assert files is not None
    assert "Makefile" not in files
    lines = make_test_key.make_test_recipe_lines(root)
    assert lines is not None
    assert [line.split("\t")[0] for line in lines] == ["make -n test"]


def test_closure_files_none_outside_a_git_repo(tmp_path):
    assert make_test_key.make_test_closure_files(tmp_path) is None
    assert make_test_key.make_test_closure_fingerprint(tmp_path) is None


def test_closure_fingerprint_moves_only_with_closure_content(tmp_path):
    root = _git_repo(tmp_path)
    first = make_test_key.make_test_closure_fingerprint(root)
    assert first is not None

    (root / "engine" / "notes.py").write_text("x = 2\n")
    (root / "NOTES.md").write_text("changed\n")
    assert make_test_key.make_test_closure_fingerprint(root) == first

    (root / "tools" / "reflow_yaml.py").write_text("print(2)\n")
    second = make_test_key.make_test_closure_fingerprint(root)
    assert second != first

    (root / "test").mkdir()
    (root / "test" / "test_new.py").write_text("def test(): pass\n")
    assert make_test_key.make_test_closure_fingerprint(root) not in (first, second)


def test_closure_fingerprint_moves_with_an_executed_recipe(tmp_path):
    """Editing the rule the suite runs, `test`, changes the key."""
    root = _git_repo(tmp_path)
    first = make_test_key.make_test_closure_fingerprint(root)
    (root / "Makefile").write_text(FAKE_MAKEFILE.replace("\techo test ", "\techo test --verbose "))
    assert make_test_key.make_test_closure_fingerprint(root) not in (None, first)


def test_closure_fingerprint_ignores_makefile_edits_the_suite_never_executes(tmp_path):
    """A comment, a target that `make test` does not run, `all` among them, and a new rule all leave the key unchanged, so edits to the build, cycle and kernel targets do not re-run the font suite."""
    root = _git_repo(tmp_path)
    first = make_test_key.make_test_closure_fingerprint(root)
    assert first is not None
    (root / "Makefile").write_text(FAKE_MAKEFILE.replace("# comment", "# a different comment"))
    assert make_test_key.make_test_closure_fingerprint(root) == first
    (root / "Makefile").write_text(FAKE_MAKEFILE.replace("\techo kernel", "\techo kernel --check"))
    assert make_test_key.make_test_closure_fingerprint(root) == first
    (root / "Makefile").write_text(FAKE_MAKEFILE.replace("\techo build", "\techo build --twice"))
    assert make_test_key.make_test_closure_fingerprint(root) == first
    (root / "Makefile").write_text(FAKE_MAKEFILE + "\nconform-deep:\n\techo deep\n")
    assert make_test_key.make_test_closure_fingerprint(root) == first


def test_closure_fingerprint_moves_when_the_makefile_stops_parsing(tmp_path):
    """stderr and the return code are hashed into the probe's digest, so a Makefile that no longer parses changes the key instead of hashing as an empty recipe, and nothing raises."""
    root = _git_repo(tmp_path)
    first = make_test_key.make_test_closure_fingerprint(root)
    (root / "Makefile").write_text("all:\n\techo build\nfoo bar baz\n")
    broken = make_test_key.make_test_closure_fingerprint(root)
    assert broken is not None
    assert broken != first


def test_recipe_probe_is_blind_to_the_callers_overrides(tmp_path, monkeypatch):
    """`make test FORCE=1` reaches the probe two ways: through MAKEFLAGS, which a sub-make reads as its own command line, and as an exported FORCE variable. Both the cycle's gate and `make test`'s wrapper run the probe as sub-makes. The probe must print the same recipe for a forced caller as for a plain one. Otherwise a forced green run would record a key no plain run matches, so the next plain run would rerun the whole suite, and a forced red run would leave in place the green record it had just contradicted."""
    root = _git_repo(tmp_path)
    for name in ("MAKEFLAGS", "MFLAGS", "FORCE"):
        monkeypatch.delenv(name, raising=False)
    plain = make_test_key.make_test_closure_fingerprint(root)
    assert plain is not None
    monkeypatch.setenv("MAKEFLAGS", " -- FORCE=1")
    monkeypatch.setenv("MFLAGS", "-j2")
    monkeypatch.setenv("FORCE", "1")
    assert make_test_key.make_test_closure_fingerprint(root) == plain


@pytest.mark.parametrize("level", ["1", "2"])
def test_recipe_probe_is_blind_to_how_deep_its_caller_runs(tmp_path, monkeypatch, level):
    """`make draft-release` and `make test` take the key one make deep, and the cycle's gate:make-test two. A sub-make names its level and its directory in lines around the recipe, so a key that held them would match no key taken at another depth, and the release would refuse a tree whose suite the cycle has just passed."""
    root = _git_repo(tmp_path)
    monkeypatch.delenv("MAKELEVEL", raising=False)
    plain = make_test_key.make_test_closure_fingerprint(root)
    assert plain is not None
    monkeypatch.setenv("MAKELEVEL", level)
    assert make_test_key.make_test_closure_fingerprint(root) == plain


def test_recipe_pins_cover_the_repos_own_executed_rules(monkeypatch):
    """`MAKE_TEST_RECIPE_PINS` must pin every variable the repository's real `test` rule reads, not only the one the fake Makefile uses. The test runs the probe on the live Makefile with FORCE=1 in the environment and expects the same probe line as without it."""
    monkeypatch.delenv("FORCE", raising=False)
    plain = make_test_key.make_test_recipe_lines(make_test_key.ROOT)
    assert plain is not None
    monkeypatch.setenv("FORCE", "1")
    assert make_test_key.make_test_recipe_lines(make_test_key.ROOT) == plain


def test_closure_fingerprint_is_none_when_make_is_unavailable(tmp_path, monkeypatch):
    """Without make, as without git, there is no fingerprint, so the caller runs the gate unconditionally."""
    root = _git_repo(tmp_path)
    real_run = make_test_key.subprocess.run

    def fake_run(argv, *args, **kwargs):
        if argv[0] == "make":
            raise FileNotFoundError(argv[0])
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(make_test_key.subprocess, "run", fake_run)
    assert make_test_key.make_test_recipe_lines(root) is None
    assert make_test_key.make_test_closure_fingerprint(root) is None


def test_closure_fingerprint_moves_when_a_tracked_file_is_deleted(tmp_path):
    root = _git_repo(tmp_path)
    subprocess.run(["git", "add", "tools/reflow_yaml.py"], cwd=root, check=True)
    first = make_test_key.make_test_closure_fingerprint(root)
    (root / "tools" / "reflow_yaml.py").unlink()
    assert make_test_key.make_test_closure_fingerprint(root) != first


def test_prior_make_test_fingerprint_reads_only_the_green_record(tmp_path):
    """The cycle summary keeps a copy of the fingerprint for display, but the skip decision reads only the green record. After `clear_contradicted_green` deletes the record, reading the summary's copy would restore a green whose last run was red."""
    green = tmp_path / "make-test-green.json"
    assert make_test_key.prior_make_test_fingerprint(green) is None
    make_test_key.record_make_test_green("from-green", green)
    assert make_test_key.prior_make_test_fingerprint(green) == "from-green"
    record = make_test_key.read_make_test_green(green)
    assert record is not None
    assert record["fingerprint"] == "from-green"
    assert isinstance(record.get("finished_at"), str)
    green.write_text("not json")
    assert make_test_key.prior_make_test_fingerprint(green) is None
    green.write_text(json.dumps({"fingerprint": None}))
    assert make_test_key.prior_make_test_fingerprint(green) is None


def test_run_build_skip_fingerprint_moves_with_runes_the_harfbuzz_pin_and_the_kernel(tmp_path):
    (tmp_path / "glyph_data" / "runes").mkdir(parents=True)
    (tmp_path / "engine" / "out" / "build").mkdir(parents=True)
    (tmp_path / "engine" / "kernel-blood").mkdir(parents=True)
    (tmp_path / "uv.lock").write_text(_SKIP_LOCK)
    (tmp_path / "glyph_data" / "runes" / "qsX.yaml").write_text("a: 1\n")
    (tmp_path / "engine" / "kernel-blood" / "guard.blood").write_text("guard-1\n")
    first = skip_keys.run_build_skip_fingerprint(tmp_path)
    assert first == skip_keys.run_build_skip_fingerprint(tmp_path)
    (tmp_path / "glyph_data" / "runes" / "qsX.yaml").write_text("a: 2\n")
    second = skip_keys.run_build_skip_fingerprint(tmp_path)
    assert second != first
    (tmp_path / "uv.lock").write_text(_SKIP_LOCK.replace("sha256:aa", "sha256:bb"))
    fourth = skip_keys.run_build_skip_fingerprint(tmp_path)
    assert fourth != second
    (tmp_path / "engine" / "kernel-blood" / "guard.blood").write_text("guard-2\n")
    assert skip_keys.run_build_skip_fingerprint(tmp_path) != fourth


def test_conform_skip_fingerprint_includes_max_length_and_the_behavior_classes(tmp_path):
    """The per-edit sweep's key is the deep sweep's, but for the Python that only the deep sweep runs, plus the maximum length. A new behavior class and the maximum length each change it; the font's bytes do not."""
    (tmp_path / "engine" / "out" / "build").mkdir(parents=True)
    _write_behavior_classes(tmp_path, ["backtrack:1"])
    base = skip_keys.conform_skip_fingerprint(tmp_path, 5)
    assert base is not None and skip_keys.conform_skip_fingerprint(tmp_path, 5) == base
    assert skip_keys.conform_skip_fingerprint(tmp_path, 4) != base
    (tmp_path / "engine" / "out" / "build" / "Senior-Regular.otf").write_bytes(b"OTTO")
    assert skip_keys.conform_skip_fingerprint(tmp_path, 5) == base
    files = skip_keys.conform_skip_files(tmp_path, 5)
    deep = skip_keys.deep_sweep_skip_files(tmp_path)
    assert files is not None and deep is not None
    assert "class:backtrack:1" in files and files["max_length"] == "5"
    assert deep.keys() - files.keys() == set(skip_keys.SWEEP_CODE_FILES)
    assert files.keys() - deep.keys() == {"max_length"}
    _write_behavior_classes(tmp_path, ["backtrack:1", "lookahead:4"])
    assert skip_keys.conform_skip_fingerprint(tmp_path, 5) != base


@pytest.mark.parametrize("left", [None, "{", '{"format": "other", "classes": []}'])
def test_a_build_whose_behavior_classes_do_not_read_has_no_conform_key(tmp_path, left):
    """Without a behavior-class sidecar that reads, the per-edit sweep has no key: not one that leaves the code roster out, under which a green recorded over such a build would skip the sweep after an edit to its own code (`engine/sweep-blood/sweep.blood`). `settle_green` records no green under a missing key, even one that is missing again when it is recomputed, and a red clears the record there, since what it swept may be what the record names."""
    root = _fake_run_build_root(tmp_path)
    sidecar = root / "engine" / "out" / "build" / "behavior_classes.json"
    green = root / "conform-green.json"
    held = skip_keys.conform_skip_fingerprint(root, 4)
    assert held is not None
    if left is None:
        sidecar.unlink()
    else:
        sidecar.write_text(left)
    assert skip_keys.conform_skip_lines(root, 4) is None
    assert skip_keys.conform_skip_files(root, 4) is None
    assert skip_keys.conform_skip_fingerprint(root, 4) is None
    green_record.record_green(green, held)

    def settled(ok: bool) -> bool:
        return green_record.settle_green(green, None, ok, lambda: skip_keys.conform_skip_fingerprint(root, 4))

    assert not settled(True)
    record = green_record.read_green_record(green)
    assert record is not None and record["fingerprint"] == held
    assert not settled(False)
    assert not green.exists()


def _fake_run_build_root(tmp_path):
    """Build a repo skeleton with one file of each kind the run_build skip key reads: each data input, the two reviewed ledgers, the kernel and the pin checker, and uv.lock, which pins the HarfBuzz the program links. Beside them are a module of the pipeline, which no build key reads, and a behavior-class sidecar, the deep sweep's Python and Senior-Regular.otf for the sweeps' keys. The files are real so the tests see the labels the real readers produce."""
    for rel in (
        "glyph_data/runes",
        "engine/schema",
        "engine/pipeline",
        "engine/tools",
        "engine/sweep-blood",
        "engine/kernel-blood",
        "engine/out/build",
        "tools",
    ):
        (tmp_path / rel).mkdir(parents=True, exist_ok=True)
    _write_behavior_classes(tmp_path, ["backtrack:1"])
    for rel, text in (
        ("glyph_data/runes/qsX.yaml", "rune: qsX\n"),
        ("engine/schema/rune.json", "{}\n"),
        ("glyph_data/script.yaml", "script: 1\n"),
        ("glyph_data/punctuation.yaml", "punctuation: 1\n"),
        ("glyph_data/latin_letters.yaml", "glyphs: {a: {bitmap: ['#']}}\n"),
        ("engine/contact-allow.yaml", "- signature: junction-1\n  why: blessed once\n"),
        (skip_keys.LIGATURE_OMISSIONS_LABEL, "- {rune: qsX}\n"),
        ("engine/pipeline/settle.py", "settle = 1\n"),
        ("engine/package.lock", "packages\n"),
        ("engine/sweep-blood/pin_check.blood", "fn check() {}\n"),
        ("engine/kernel-blood/package.blood", "manifest\n"),
        ("engine/kernel-blood/engine.blood", "fn settle() {}\n"),
        ("uv.lock", _SKIP_LOCK),
    ):
        (tmp_path / rel).write_text(text)
    (tmp_path / "engine" / "out" / "build" / "Senior-Regular.otf").write_bytes(b"OTTO")
    return tmp_path


def test_gate_side_label_names_the_reviewed_ledgers_and_nothing_else(tmp_path):
    """`gate_side_label` decides which inputs may change while the font on disk stays current (`build_fonts.senior_staleness`), so a label wrongly on it would let `make test` publish a font that no longer matches its sources. A build makes nothing from the two ledgers it is held to."""
    from engine.pipeline import fingerprint

    labels = skip_keys.run_build_skip_files(_fake_run_build_root(tmp_path))
    assert {label for label in labels if skip_keys.gate_side_label(label)} == {
        fingerprint.CONTACT_ALLOW_LABEL,
        skip_keys.LIGATURE_OMISSIONS_LABEL,
    }


def test_an_edit_to_the_ligature_omission_ledger_builds_and_is_gate_side(tmp_path):
    """The loader refuses the runes over an omission the ledger lacks or an entry that matches none, so an edit there must not skip run_build on the last green. It changes no table and no font, so it counts as gate-side."""
    from engine.pipeline import spec_load

    root = _fake_run_build_root(tmp_path)
    ledger = root / skip_keys.LIGATURE_OMISSIONS_LABEL
    assert REPO_ROOT / skip_keys.LIGATURE_OMISSIONS_LABEL == spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH
    ledger.write_text("- {rune: qsPea}\n")
    record = {"fingerprint": "f", "files": skip_keys.run_build_skip_files(root)}
    ledger.write_text("- {rune: qsBay}\n")
    current = skip_keys.run_build_skip_files(root)
    assert skip_keys.moved_input_labels(record, current) == [skip_keys.LIGATURE_OMISSIONS_LABEL]
    assert skip_keys.only_gate_side_moved(record, current)


def test_every_run_build_label_is_stamped_font_only_or_gate_side(tmp_path):
    """Every label in the run_build key must be covered by the tables' stamp, named by `gate_side_label`, or reach the font alone (`font_only_label`: a rune's kern line or a font-data line); otherwise a kern-only rebuild, or a font a gate-side edit leaves current (`build_fonts.senior_staleness`), would rest on artifacts that no longer match that input. A new key line that fits no group fails this test."""
    from engine.pipeline import fingerprint

    root = _fake_run_build_root(tmp_path)
    stamped = {line.split("\t", 1)[0] for line in fingerprint.data_lines(root)}
    stamped |= {line.split("\t", 1)[0] for line in blood_build.key_lines(root)}
    labels = [line.split("\t", 1)[0] for line in skip_keys.run_build_skip_lines(root)]
    assert [
        label
        for label in labels
        if label not in stamped
        and not skip_keys.gate_side_label(label)
        and not skip_keys.font_only_label(label)
    ] == []
    assert stamped <= set(labels)
    assert [label for label in labels if skip_keys.kern_side_label(label)]
    assert [label for label in labels if skip_keys.font_data_label(label)] == [
        "glyph_data/latin_letters.yaml#font",
        "glyph_data/punctuation.yaml#font",
    ]
    assert not stamped & {label for label in labels if skip_keys.font_only_label(label)}


def test_a_missing_allow_list_contributes_no_line(tmp_path):
    """A missing contact allow-list contributes no line, the way `path_lines` drops any missing file, so a read error is never hashed into the key."""
    from engine.pipeline import fingerprint

    root = _fake_run_build_root(tmp_path)
    assert fingerprint.CONTACT_ALLOW_LABEL in skip_keys.run_build_skip_files(root)
    (root / fingerprint.CONTACT_ALLOW_LABEL).unlink()
    assert fingerprint.CONTACT_ALLOW_LABEL not in skip_keys.run_build_skip_files(root)


def test_the_allow_list_line_ignores_prose(tmp_path):
    """Adding a contact signature must change this key, because the defect gate is the only stage that reads the file. Rewording a `why` or adding a comment must not, because re-running the gates for it would prove nothing new."""
    from engine.pipeline import fingerprint

    root = _fake_run_build_root(tmp_path)
    allow = root / fingerprint.CONTACT_ALLOW_LABEL
    before = skip_keys.run_build_skip_fingerprint(root)
    allow.write_text("# a comment nobody reads\n- signature: junction-1\n  why: blessed twice over\n")
    assert skip_keys.run_build_skip_fingerprint(root) == before
    allow.write_text("- signature: junction-1\n- signature: junction-2\n")
    assert skip_keys.run_build_skip_fingerprint(root) != before


def test_the_sweeps_keys_hold_what_the_sweeps_test_for_and_not_what_a_build_reads(tmp_path):
    """The run_build key and the sweeps' keys cover different inputs. A sweep shapes the compiled font and re-settles the windows beside it, and what it tests is how HarfBuzz applies the shapes of the emitted rules. So an edit to a reviewed ledger or to a rune, which the kernel's string replay inside run_build covers, moves the run_build key and leaves both sweeps' keys alone, as another font does. A behavior class the lookup has not emitted before, a package's source and the HarfBuzz pin move both, the maximum length the per-edit sweep's, and the deep sweep's own Python the deep sweep's alone. No Python of the pipeline that neither runs moves any of the three."""
    root = _fake_run_build_root(tmp_path)

    def keys() -> dict[str, str | None]:
        return {
            "build": skip_keys.run_build_skip_fingerprint(root),
            "conform": skip_keys.conform_skip_fingerprint(root, 4),
            "deep": skip_keys.deep_sweep_skip_fingerprint(root),
        }

    def moved(rel: str, text: str) -> set[str]:
        before = keys()
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
        after = keys()
        assert None not in after.values()
        return {name for name in before if before[name] != after[name]}

    for rel, text, expected in (
        ("engine/contact-allow.yaml", "- signature: junction-2\n", {"build"}),
        (skip_keys.LIGATURE_OMISSIONS_LABEL, "- {rune: qsY}\n", {"build"}),
        ("glyph_data/runes/qsX.yaml", "rune: qsX\nstances: {}\n", {"build"}),
        ("engine/pipeline/settle.py", "settle = 2\n", set()),
        ("engine/out/build/Senior-Regular.otf", "OTTO and then some\n", set()),
        ("engine/kernel-blood/engine.blood", "fn settle() { loop {} }\n", {"build", "conform", "deep"}),
        ("engine/build-blood/emit_gsub.blood", "fn emit() {}\n", {"build", "conform", "deep"}),
        ("uv.lock", _SKIP_LOCK.replace("sha256:aa", "sha256:bb"), {"build", "conform", "deep"}),
        *((module, "EDITED = 1\n", {"deep"}) for module in skip_keys.SWEEP_CODE_FILES),
    ):
        assert moved(rel, text) == expected, rel
    before = keys()
    _write_behavior_classes(root, ["backtrack:1", "lookahead:4"])
    after = keys()
    assert after["build"] == before["build"]
    assert after["conform"] != before["conform"] and after["deep"] != before["deep"]
    assert skip_keys.conform_skip_fingerprint(root, 5) != after["conform"]
    files = skip_keys.conform_skip_files(root, 4)
    assert files is not None and "class:lookahead:4" in files


def test_only_gate_side_moved_takes_no_input_the_build_reads():
    """`only_gate_side_moved` is false with no usable green record, with nothing moved, over a record whose files a later run replaced, and as soon as one input the build reads moved. The test also checks `moved_input_labels`, because the annotated labels the note prints, such as `name (changed)`, would match no `gate_side_label` entry."""
    allow, ledger = "engine/contact-allow.yaml", skip_keys.LIGATURE_OMISSIONS_LABEL
    stored = {
        "glyph_data/runes/qsX.yaml": "r1",
        allow: "c1",
        ledger: "o1",
        "engine/sweep-blood/pin_check.blood": "b1",
    }
    record = {"files": dict(stored)}
    assert not skip_keys.only_gate_side_moved(record, dict(stored))
    assert not skip_keys.only_gate_side_moved(None, dict(stored))
    assert not skip_keys.only_gate_side_moved({"fingerprint": "fp"}, dict(stored))

    reviewed = {**stored, allow: "c2", ledger: "o2"}
    assert skip_keys.only_gate_side_moved(record, reviewed)
    assert not skip_keys.only_gate_side_moved({**record, "fingerprint": "", "replaced": "fp"}, reviewed)
    assert skip_keys.moved_input_labels(record, reviewed) == [allow, ledger]
    assert skip_keys.moved_inputs_note(record, reviewed) == f"{allow} (changed), {ledger} (changed)"
    dropped = {name: value for name, value in stored.items() if name != allow}
    assert skip_keys.only_gate_side_moved(record, dropped)

    for build_side in (
        {**reviewed, "engine/sweep-blood/pin_check.blood": "b2"},
        {**reviewed, "glyph_data/runes/qsX.yaml": "r2"},
        {**reviewed, "engine/kernel-blood/settle.blood": "s1"},
        {name: value for name, value in reviewed.items() if name != "glyph_data/runes/qsX.yaml"},
    ):
        assert not skip_keys.only_gate_side_moved(record, build_side)


def _write_behavior_classes(root, classes, fmt=None):
    build_out = root / "engine" / "out" / "build"
    build_out.mkdir(parents=True, exist_ok=True)
    (build_out / "behavior_classes.json").write_text(
        json.dumps({"format": fmt or skip_keys.BEHAVIOR_CLASSES_FORMAT, "classes": list(classes)})
    )
    for rel in skip_keys.SWEEP_CODE_FILES:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {rel}\n")
    return build_out / "behavior_classes.json"


def test_deep_sweep_skip_lines_need_a_sidecar_in_the_expected_format(tmp_path):
    assert skip_keys.deep_sweep_skip_lines(tmp_path) is None
    assert skip_keys.deep_sweep_skip_fingerprint(tmp_path) is None
    assert skip_keys.deep_sweep_skip_files(tmp_path) is None
    sidecar = _write_behavior_classes(tmp_path, ["settle:bk0-la1"], fmt="ams-behavior-classes/999")
    assert skip_keys.deep_sweep_skip_lines(tmp_path) is None
    sidecar.write_text("not json")
    assert skip_keys.deep_sweep_skip_lines(tmp_path) is None


def test_deep_sweep_skip_lines_name_the_classes_the_code_and_the_harfbuzz(tmp_path):
    _write_behavior_classes(tmp_path, ["namer-dot", "settle:bk1-la2"])
    lines = skip_keys.deep_sweep_skip_lines(tmp_path)
    assert lines is not None
    assert lines[:2] == ["class:namer-dot\tpresent", "class:settle:bk1-la2\tpresent"]
    files = skip_keys.deep_sweep_skip_files(tmp_path)
    assert files is not None
    assert set(skip_keys.SWEEP_CODE_FILES) <= set(files)
    assert blood_harfbuzz.PACKAGE_HOME.as_posix() in files
    assert not any(name.startswith("max_length") for name in files)
    assert green_record._digest_lines(lines) == skip_keys.deep_sweep_skip_fingerprint(tmp_path)


def test_deep_sweep_fingerprint_moves_with_a_class_or_the_code(tmp_path):
    """A new behavior class, a statement edit to the deep sweep's Python, and a statement edit to the font builder's assembly each move the key. Rewording a module's docstring or comment does not, because the Python is hashed through `fingerprint.path_lines`."""
    _write_behavior_classes(tmp_path, ["namer-dot"])
    base = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    _write_behavior_classes(tmp_path, ["namer-dot", "guard-form:zwnj"])
    grown = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    assert grown != base
    code = tmp_path / skip_keys.SWEEP_CODE_FILES[0]
    code.write_text('"""Sweep."""\nSWEEP = 1\n')
    written = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    code.write_text('"""Sweep, reworded."""\n\nSWEEP = 1  # noted\n')
    assert skip_keys.deep_sweep_skip_fingerprint(tmp_path) == written
    code.write_text('"""Sweep, reworded."""\nSWEEP = 2\n')
    rewritten = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    assert rewritten != written
    assembly = tmp_path / "engine" / "build-blood" / "assembly.blood"
    assembly.parent.mkdir(parents=True, exist_ok=True)
    assembly.write_text("let assembly = 1\n")
    with_assembly = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    assert with_assembly != rewritten
    files = skip_keys.deep_sweep_skip_files(tmp_path)
    assert files is not None
    assert "engine/build-blood/assembly.blood" in files
    conform = skip_keys.conform_skip_files(tmp_path, 4)
    assert conform is not None
    assert conform["engine/build-blood/assembly.blood"] == files["engine/build-blood/assembly.blood"]


def test_the_sweeps_keys_move_with_the_blood_code_that_makes_and_sweeps_the_font_and_no_other(
    tmp_path, monkeypatch
):
    """Over a copy of the packages' sources, an edit to Blood code that builds the tables, makes the font, reads it back, writes the sweep's facts or runs its driver or unit, to the kernel's packages, to the spec's loader, to the program's entry, to a manifest or to the glyph-name map, which the font's `cmap` is compiled from, moves both sweeps' keys, and an edit to the review's code, the kern recompile of the review's kerning view, `explain`, `probe` or `check-sets` moves neither (`SWEEP_BLOOD_ENTRIES`), nor does one to the stamps, the digests or the build's own gates and kern-only pass, which decide nothing a sweep finds. The compiler is asked about this checkout alone, so the copy is answered with what it says the sweeps reach here, which a definition nothing calls leaves as it is."""
    from engine.test_blood_build import checkout_answers

    monkeypatch.setattr(blood_build, "_ask_reach", checkout_answers())
    for path in {*blood_build.source_paths(REPO_ROOT)} | {
        REPO_ROOT / "uv.lock",
        REPO_ROOT / "postscript_glyph_names.yaml",
    }:
        target = tmp_path / path.relative_to(REPO_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    _write_behavior_classes(tmp_path, ["namer-dot"])

    def keys() -> dict[str, str | None]:
        return {
            "conform": skip_keys.conform_skip_fingerprint(tmp_path, 4),
            "deep": skip_keys.deep_sweep_skip_fingerprint(tmp_path),
        }

    def moved(relative: str) -> set[str]:
        before = keys()
        name = "added_" + re.sub(r"\W", "_", relative)
        with (tmp_path / "engine" / relative).open("a", encoding="utf-8") as source:
            source.write(f"\nfn {name}() {{}}\n")
        after = keys()
        assert None not in (*before.values(), *after.values())
        return {key for key in before if before[key] != after[key]}

    before = keys()
    names = tmp_path / "postscript_glyph_names.yaml"
    text = names.read_text(encoding="utf-8")
    assert text.count("periodcentered: 0x00B7") == 1
    names.write_text(text.replace("periodcentered: 0x00B7", "periodcentered: 0x2027"), encoding="utf-8")
    after = keys()
    assert None not in before.values() and all(before[key] != after[key] for key in before)

    for relative in (
        "sweep-blood/sweep.blood",
        "sweep-blood/sweep_run.blood",
        "kernel-blood/walk.blood",
        "build-blood/sweep_facts.blood",
        "build-blood/emit_gsub.blood",
        "build-blood/compile.blood",
        "build-blood/font_names.blood",
        "build-blood/after_tables.blood",
        "build-blood/after_read_back.blood",
        "build-blood/table_build.blood",
        "build-blood/build_inputs.blood",
        "build-blood/run_build.blood",
        "build-blood/conform_gate.blood",
        "build-blood/conform_command.blood",
        "kernel-blood/fold.blood",
        "spec-blood/load.blood",
        "ams-blood/main.blood",
        "sweep-blood/package.blood",
        "spec-blood/package.blood",
        "ams-blood/package.blood",
    ):
        assert moved(relative) == {"conform", "deep"}, relative
    for relative in (
        "sweep-blood/snapshot.blood",
        "sweep-blood/review_corpus.blood",
        "sweep-blood/land.blood",
        "sweep-blood/verdict_store.blood",
        "build-blood/kern_compile.blood",
        "build-blood/explain.blood",
        "build-blood/probe.blood",
        "build-blood/check_sets.blood",
        "build-blood/build_command.blood",
        "build-blood/build_stamps.blood",
        "build-blood/pin_gate.blood",
        "build-blood/inventory_gate.blood",
        "spec-blood/digests.blood",
    ):
        assert moved(relative) == set(), relative


# Of a checkout, what its keys and `ams build --stamps` read. The packages' tests and fixtures and the HarfBuzz source are in no key.
STAMPED = (
    "engine/pipeline",
    "engine/tools",
    "engine/schema",
    *(f"engine/{package}" for package in blood_build.PACKAGES),
    *(path.as_posix() for path in blood_build.WORKSPACE_FILES),
    "engine/contact-allow.yaml",
    skip_keys.LIGATURE_OMISSIONS_LABEL,
    "glyph_data",
    "postscript_glyph_names.yaml",
    "site/the-manual.html",
    "uv.lock",
)


@pytest.fixture(scope="module")
def stamped_copy(tmp_path_factory) -> Path:
    """A copy of the checkout whose program is this one's, with a behavior-class sidecar, without which the sweeps have no key."""
    root = tmp_path_factory.mktemp("stamped")
    left_out = shutil.ignore_patterns("__pycache__", "*_tests.blood", "fixtures", "harfbuzz")
    for name in STAMPED:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        if (REPO_ROOT / name).is_dir():
            shutil.copytree(REPO_ROOT / name, root / name, ignore=left_out)
        else:
            shutil.copyfile(REPO_ROOT / name, root / name)
    built = root / "engine" / "out" / "build"
    built.mkdir(parents=True)
    (built / "behavior_classes.json").write_text(
        json.dumps({"format": skip_keys.BEHAVIOR_CLASSES_FORMAT, "classes": ["namer-dot"]})
    )
    return root


def _stage_keys(root: Path) -> dict[str, object]:
    """The key of each stage over the checkout at `root`: the stamps by the program itself, which Python's readers must work out alike, and the skip keys."""
    from engine.pipeline import build_exec, fingerprint

    ran = build_exec.invoke(["build", f"--root={root}", "--stamps"])
    assert ran.returncode == 0, ran.stderr.decode()
    stamps = json.loads(ran.stdout)
    assert stamps["tables"] == fingerprint.tables_value(root)
    assert stamps["stage_a"] == fingerprint.stage_a(root)
    assert stamps["runes"] == fingerprint.rune_digests(root)
    return {
        "tables": stamps["tables"],
        "stage A": stamps["stage_a"],
        "table reuse": stamps["reuse"],
        "replay": (stamps["replay"], stamps["runes"]),
        "build": skip_keys.run_build_skip_fingerprint(root),
        "conform": skip_keys.conform_skip_fingerprint(root),
        "deep sweep": skip_keys.deep_sweep_skip_fingerprint(root),
        "deep replay": (skip_keys.deep_replay_structure_stamp(root), fingerprint.rune_digests(root)),
        "font suite": make_test_key.make_test_font_lines(root),
    }


# The keys that move with whatever the data digests of `fingerprint.data_lines` tell apart: a build of it stamps other tables, though the kernel need not run for it.
STAMPING = {"tables", "stage A", "replay", "build"}


@pytest.mark.parametrize(
    ("label", "at", "becomes", "moved"),
    [
        pytest.param(
            "glyph_data/runes/qsPea.yaml",
            r'(\nstances:\n(?:.*\n)*?    bitmap:\n    - ")([ #])',
            lambda found: found[1] + {" ": "#", "#": " "}[found[2]],
            {*STAMPING, "table reuse", "deep replay", "font suite"},
            id="a letter's drawing",
        ),
        pytest.param(
            "glyph_data/runes/qsPea.yaml",
            r"(\nductus:\n  \w+: \|\n    )",
            r"\1Reworded. ",
            {"table reuse"},
            id="a letter's ductus",
        ),
        pytest.param(
            "glyph_data/runes/qsAh.yaml",
            r"(\nkern:\n(?:.*\n)*?.*\bby: )-?\d+",
            r"\g<1>-9",
            {"build", "font suite"},
            id="a letter's kern",
        ),
        pytest.param(
            "glyph_data/script.yaml",
            r'(\blabel: ")',
            r"\1Renamed: ",
            {*STAMPING, "font suite"},
            id="a set's name in the menus",
        ),
        pytest.param(
            "glyph_data/script.yaml",
            r"\bselector: 0xFE00",
            "selector: 0xFE0E",
            {*STAMPING, "font suite"},
            id="a variation sequence",
        ),
        pytest.param(
            "glyph_data/script.yaml",
            r"\bkind: taste",
            "kind: capability",
            {*STAMPING, "table reuse", "font suite"},
            id="a set's kind",
        ),
        pytest.param(
            "glyph_data/punctuation.yaml",
            r"(\n  periodcentered\.prop:.*\n    y_offset: )\d+",
            r"\g<1>9",
            STAMPING,
            id="the namer dot's place",
        ),
        pytest.param(
            "glyph_data/punctuation.yaml",
            r"(\n    kern:\n    - .*\bby: )-?\d+",
            r"\g<1>-9",
            {"build", "font suite"},
            id="a mark's kern",
        ),
        pytest.param(
            "glyph_data/metadata.yaml", r"\bversion: ", r"\g<0>9", {"build"}, id="the fonts' version"
        ),
        pytest.param(
            "postscript_glyph_names.yaml",
            r"\nperiodcentered: \w+",
            "\nperiodcentered: 0x2027",
            {"build", "conform", "deep sweep"},
            id="a glyph's code point",
        ),
        pytest.param(
            "engine/contact-allow.yaml",
            r"(\n- signature: \S+):y\d+",
            r"\1:y99",
            {"build"},
            id="a reviewed contact",
        ),
        pytest.param(
            skip_keys.LIGATURE_OMISSIONS_LABEL,
            r"\A",
            "# A comment.\n",
            {"build"},
            id="the reviewed omissions",
        ),
        pytest.param("site/the-manual.html", r"\Z", "<p>A passage.</p>\n", set(), id="a Manual page"),
        pytest.param(
            "engine/pipeline/run_build.py", r"\Z", "\nEDITED = 1\n", set(), id="the build's wrapper"
        ),
        pytest.param(
            "engine/tools/deep_sweep.py", r"\Z", "\nEDITED = 1\n", {"deep sweep"}, id="the deep sweep's tool"
        ),
        pytest.param(
            make_test_key.MAKE_TEST_PUBLISH_CODE,
            r"\Z",
            "\nEDITED = 1\n",
            {"font suite"},
            id="the fonts' publish",
        ),
    ],
)
def test_an_edit_moves_the_key_of_each_stage_that_reads_it_and_no_other(
    stamped_copy, monkeypatch, label, at, becomes, moved
):
    """Over a copy of the checkout, with the stamps from the program: an edit moves the key of every stage whose result it can change, so none takes an old result for the new sources', and of no other, so none is made again for nothing. An edit to what the tables read stamps them anew, and runs the kernel again only where it changes the spec dump, which a set's name, a variation sequence and a mark's drawing do not. Prose is in the dump and in no other key, so an edit to it makes no build due, and the next one that is runs the kernel. engine/test_blood_sources.py holds the keys to the program's sources."""
    from engine.tools import build_fonts

    monkeypatch.setattr(build_fonts, "senior_staleness", lambda _root: None)
    monkeypatch.delenv("AMS_RUNES", raising=False)
    path = stamped_copy / label
    text = path.read_text(encoding="utf-8")
    edited, edits = re.subn(at, becomes, text, count=1)
    assert edits == 1 and edited != text
    before = _stage_keys(stamped_copy)
    path.write_text(edited, encoding="utf-8")
    try:
        after = _stage_keys(stamped_copy)
    finally:
        path.write_text(text, encoding="utf-8")
    assert {name for name in before if before[name] != after[name]} == moved


def test_deep_sweep_status_walks_unknown_never_run_due_and_current(tmp_path, monkeypatch):
    store = tmp_path / "deep-sweep-green.json"
    monkeypatch.setattr(cycle_paths, "DEEP_SWEEP_GREEN", store)
    status, note = skip_keys.deep_sweep_status(tmp_path)
    assert status == "unknown"
    assert "behavior-class sidecar" in note

    _write_behavior_classes(tmp_path, ["namer-dot"])
    status, note = skip_keys.deep_sweep_status(tmp_path)
    assert status == "never-run"
    assert "make conform-deep" in note

    fingerprint = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    assert fingerprint is not None
    skip_keys.record_deep_sweep_green(
        fingerprint, 5, files=skip_keys.deep_sweep_skip_files(tmp_path), path=store
    )
    record = green_record.read_green_record(store)
    assert record is not None
    assert record["max_length"] == 5
    assert skip_keys.deep_sweep_status(tmp_path) == ("current", "maximum length 5")
    assert skip_keys.deep_sweep_status(tmp_path, max_length=4)[0] == "current"

    assert skip_keys.deep_sweep_status(tmp_path, max_length=6)[0] == "due"
    assert "shorter" in skip_keys.deep_sweep_status(tmp_path, max_length=6)[1]

    _write_behavior_classes(tmp_path, ["namer-dot", "guard-form:zwnj"])
    status, note = skip_keys.deep_sweep_status(tmp_path)
    assert status == "due"
    assert "make conform-deep" in note
    assert "class:guard-form:zwnj (new)" in note


def test_a_shallower_deep_sweep_green_keeps_a_deeper_green_under_the_same_key(tmp_path, monkeypatch):
    """A green run shallower than the recorded green under the same key keeps the recorded depth, so the sweep stays current at it; a deeper run raises the depth, and a run under a different key writes its own depth."""
    store = tmp_path / "deep-sweep-green.json"
    monkeypatch.setattr(cycle_paths, "DEEP_SWEEP_GREEN", store)
    _write_behavior_classes(tmp_path, ["namer-dot"])
    fingerprint = skip_keys.deep_sweep_skip_fingerprint(tmp_path)
    assert fingerprint is not None
    files = skip_keys.deep_sweep_skip_files(tmp_path)
    skip_keys.record_deep_sweep_green(fingerprint, 5, files=files, path=store)
    skip_keys.record_deep_sweep_green(fingerprint, 4, files=files, path=store)
    assert skip_keys.deep_sweep_status(tmp_path) == ("current", "maximum length 5")
    skip_keys.record_deep_sweep_green(fingerprint, 6, files=files, path=store)
    assert skip_keys.deep_sweep_status(tmp_path, max_length=6) == ("current", "maximum length 6")
    skip_keys.record_deep_sweep_green("another-key", 4, files=files, path=store)
    record = green_record.read_green_record(store)
    assert record is not None
    assert record["fingerprint"] == "another-key" and record["max_length"] == 4


def test_run_build_skip_files_carry_the_lines_behind_the_fingerprint(tmp_path):
    (tmp_path / "glyph_data" / "runes").mkdir(parents=True)
    (tmp_path / "engine" / "out" / "build").mkdir(parents=True)
    (tmp_path / "glyph_data" / "runes" / "qsX.yaml").write_text("a: 1\n")
    files = skip_keys.run_build_skip_files(tmp_path)
    assert {"glyph_data/runes/qsX.yaml", "glyph_data/runes/qsX.yaml#kern"} <= files.keys()
    assert green_record._digest_lines(
        skip_keys.run_build_skip_lines(tmp_path)
    ) == skip_keys.run_build_skip_fingerprint(tmp_path)


def test_moved_inputs_note_names_changed_new_and_gone():
    record = {"files": {"a.yaml": "1", "b.yaml": "2", "gone.yaml": "3"}}
    note = skip_keys.moved_inputs_note(record, {"a.yaml": "1", "b.yaml": "9", "new.yaml": "4"})
    assert note == "b.yaml (changed), new.yaml (new), gone.yaml (gone)"
    assert skip_keys.moved_inputs_note(None, {"a.yaml": "1"}) is None
    assert skip_keys.moved_inputs_note({"fingerprint": "fp"}, {"a.yaml": "1"}) is None
    assert skip_keys.moved_inputs_note(record, dict(record["files"])) is None
    crowded = {"files": {f"file-{index:02}.yaml": "old" for index in range(12)}}
    note = skip_keys.moved_inputs_note(crowded, {name: "new" for name in crowded["files"]})
    assert note is not None
    assert note.endswith("and 4 more")


def test_engine_gate_closure_scope_and_exemptions(tmp_path):
    """The test checks both edges of the closure. The paths in `cycle_paths.ENGINE_GATE_EXEMPT_PREFIXES` are files no test reads: the JS-only jstests and the contact allow-list, which only the defect gate reads, so adding a contact signature does not re-run the suite. The other edge is `ENGINE_GATE_HARNESS_PATHS`, the files the suite reads outside engine/ and glyph_data/. Only listed paths are included, so `tools/outside.py` stays out, and `doc/glyph-names.md` is included although other Markdown is filtered out. A tracked file deleted in the working tree has nothing to read, so it stays out too."""
    assert "engine/contact-allow.yaml" in cycle_paths.ENGINE_GATE_EXEMPT_PREFIXES
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "engine" / "review" / "jstests").mkdir(parents=True)
    (tmp_path / "glyph_data" / "runes").mkdir(parents=True)
    (tmp_path / "tools").mkdir()
    (tmp_path / "engine" / "test_x.py").write_text("")
    (tmp_path / "engine" / "NOTES.md").write_text("")
    (tmp_path / "engine" / "review" / "jstests" / "x.test.js").write_text("")
    (tmp_path / "engine" / "contact-allow.yaml").write_text("- signature: junction-1\n")
    (tmp_path / "glyph_data" / "runes" / "qsX.yaml").write_text("")
    (tmp_path / "tools" / "outside.py").write_text("")
    (tmp_path / "conftest.py").write_text("")
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "uv.lock").write_text("")
    for rel in contracts_closure.ENGINE_GATE_HARNESS_PATHS:
        harness_file = tmp_path / rel
        harness_file.parent.mkdir(parents=True, exist_ok=True)
        harness_file.write_text("")
    files = contracts_closure.engine_gate_closure_files(tmp_path)
    assert files is not None
    assert files == sorted(
        [
            "conftest.py",
            "glyph_data/runes/qsX.yaml",
            "pyproject.toml",
            "engine/test_x.py",
            "uv.lock",
            *contracts_closure.ENGINE_GATE_HARNESS_PATHS,
        ]
    )
    assert "doc/glyph-names.md" in files
    assert "tools/outside.py" not in files
    assert "engine/NOTES.md" not in files
    subprocess.run(["git", "add", "engine/test_x.py"], cwd=tmp_path, check=True)
    (tmp_path / "engine" / "test_x.py").unlink()
    assert "engine/test_x.py" not in (contracts_closure.engine_gate_closure_files(tmp_path) or [])


def test_engine_gate_closure_none_outside_git(tmp_path):
    assert contracts_closure.engine_gate_closure_files(tmp_path) is None


def test_an_absent_artifact_hashes_to_a_sentinel_rather_than_raising(tmp_path):
    """Gate keys hash files through `_sha256_path`, and some of those files may be missing, such as a tracked file deleted from the worktree, so an unreadable path hashes as `absent` instead of raising. This test exercises that fallback over tmp paths."""
    assert green_record._sha256_path(tmp_path / "never-built.otf") == "absent"
    assert green_record._sha256_path(tmp_path) == "absent"
    built = tmp_path / "built.otf"
    built.write_bytes(b"OTTO")
    assert green_record._sha256_path(built) != "absent"


def test_the_contracts_key_ignores_prose_in_runes(tmp_path):
    """The lane key includes the rune files, because contracts tests load the live spec. A structural edit to a rune changes the key, and a ductus prose edit does not."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "glyph_data" / "runes").mkdir(parents=True)
    rune = tmp_path / "glyph_data" / "runes" / "qsX.yaml"
    rune.write_text("rune: qsX\nductus:\n  sole: |\n    A stroke.\n")
    before = contracts_closure.contracts_closure(tmp_path)[0]
    rune.write_text("rune: qsX\nductus:\n  sole: |\n    A different stroke.\n")
    assert contracts_closure.contracts_closure(tmp_path)[0] == before
    rune.write_text("rune: qsY\nductus:\n  sole: |\n    A different stroke.\n")
    assert contracts_closure.contracts_closure(tmp_path)[0] != before


def test_every_harness_file_moves_the_contracts_key(tmp_path):
    """Every file in `ENGINE_GATE_HARNESS_PATHS` is read under `pytest engine/`, and `engine_gate_closure_files` names the reader of each entry. So editing any of them must change the lane key instead of skipping on a green record that did not see the edit."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for rel in contracts_closure.ENGINE_GATE_HARNESS_PATHS:
        harness_file = tmp_path / rel
        harness_file.parent.mkdir(parents=True, exist_ok=True)
        harness_file.write_text("")
    previous = contracts_closure.contracts_closure(tmp_path)[0]
    for rel in contracts_closure.ENGINE_GATE_HARNESS_PATHS:
        (tmp_path / rel).write_text(f"{rel} moved\n")
        current = contracts_closure.contracts_closure(tmp_path)[0]
        assert current != previous, rel
        previous = current


def test_the_harness_roster_names_the_tools_modules_the_suite_imports():
    """The harness roster's tools/ entries are exactly the tools/ modules a test under engine/ imports (`from tools.<name> import …`), the only tools/ files the suite opens. This test fails when a test starts or stops importing one and the roster does not follow."""
    import ast

    imported = set()
    for path in (REPO_ROOT / "engine").glob("test_*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("tools."):
                imported.add(f"tools/{node.module.removeprefix('tools.')}.py")
            elif isinstance(node, ast.Import):
                imported.update(
                    f"tools/{alias.name.removeprefix('tools.')}.py"
                    for alias in node.names
                    if alias.name.startswith("tools.")
                )
    assert imported
    assert {
        rel for rel in contracts_closure.ENGINE_GATE_HARNESS_PATHS if rel.startswith("tools/")
    } == imported


def test_the_contracts_key_is_none_outside_git(tmp_path):
    assert contracts_closure.contracts_closure(tmp_path) == (None, None)


def test_stage_a_current_compares_the_record_against_the_live_sources(tmp_path, monkeypatch):
    from engine.pipeline import fingerprint

    out = tmp_path / "engine" / "out" / "build"
    out.mkdir(parents=True)
    monkeypatch.setattr(fingerprint, "stage_a", lambda root: {"data": "d", "code": "c"})
    assert skip_keys.stage_a_current(tmp_path) is False
    (out / fingerprint.STAGE_A_FILENAME).write_text(
        json.dumps({"format": fingerprint.STAGE_A_FORMAT, "data": "d", "code": "c"})
    )
    assert skip_keys.stage_a_current(tmp_path) is True
    monkeypatch.setattr(fingerprint, "stage_a", lambda root: {"data": "moved", "code": "c"})
    assert skip_keys.stage_a_current(tmp_path) is False


def test_a_kern_only_rebuild_is_planned_only_when_every_moved_label_is_a_kern_line():
    """`kern_only_rebuild` names the moved labels when every one is a rune's kern line, and None when there is no prior record, nothing moved, or anything else moved. A kern line is not gate-side, since the font must be compiled again."""
    prior = {"files": {"glyph_data/runes/qsNo.yaml#kern": "k1", "glyph_data/runes/qsNo.yaml": "r1"}}
    kern_moved = {"glyph_data/runes/qsNo.yaml#kern": "k2", "glyph_data/runes/qsNo.yaml": "r1"}
    both_moved = {"glyph_data/runes/qsNo.yaml#kern": "k2", "glyph_data/runes/qsNo.yaml": "r2"}
    assert skip_keys.kern_only_rebuild(prior, kern_moved) == ["glyph_data/runes/qsNo.yaml#kern"]
    assert skip_keys.kern_only_rebuild(prior, both_moved) is None
    assert skip_keys.kern_only_rebuild(prior, prior["files"]) is None
    assert skip_keys.kern_only_rebuild(None, kern_moved) is None
    assert not skip_keys.gate_side_label("glyph_data/runes/qsNo.yaml#kern")
    assert not skip_keys.only_gate_side_moved(prior, kern_moved)


def test_a_marked_green_plans_only_a_pass_that_replaces_the_files_it_no_longer_describes():
    """A run since the green replaced its files (`green_record.mark_artifacts_replaced`). With nothing moved the font alone is recompiled, which puts the green build's back, and no gate-side red gives a record its files back."""
    kern, allow = "glyph_data/runes/qsNo.yaml#kern", "engine/contact-allow.yaml"
    stored = {kern: "k1", allow: "a1"}
    marked = {"fingerprint": "", "replaced": "fp", "files": stored}
    assert skip_keys.kern_only_rebuild(marked, dict(stored)) == []
    assert skip_keys.kern_only_rebuild(marked, {**stored, kern: "k2"}) == [kern]
    assert skip_keys.kern_only_rebuild(marked, {**stored, allow: "a2"}) is None
    assert not skip_keys.only_gate_side_moved(marked, {**stored, allow: "a2"})
    assert skip_keys.kern_only_rebuild({"fingerprint": "", "replaced": "fp"}, dict(stored)) is None


def test_a_kern_only_rebuild_also_recompiles_the_font_over_moved_font_data():
    """A font-data line (`fingerprint.font_data_lines`) reaches the font alone, as a kern line does, so a pass whose moved labels are kern lines and font-data lines plans a kern-only rebuild, and one where a table-side input moved beside them does not."""
    prior = {
        "files": {
            "glyph_data/runes/qsNo.yaml#kern": "k1",
            "glyph_data/latin_letters.yaml#font": "l1",
            "glyph_data/runes/qsNo.yaml": "r1",
        }
    }
    latin_moved = {**prior["files"], "glyph_data/latin_letters.yaml#font": "l2"}
    both_moved = {**latin_moved, "glyph_data/runes/qsNo.yaml#kern": "k2"}
    rune_moved = {**latin_moved, "glyph_data/runes/qsNo.yaml": "r2"}
    assert skip_keys.kern_only_rebuild(prior, latin_moved) == ["glyph_data/latin_letters.yaml#font"]
    assert skip_keys.kern_only_rebuild(prior, both_moved) == [
        "glyph_data/latin_letters.yaml#font",
        "glyph_data/runes/qsNo.yaml#kern",
    ]
    assert skip_keys.kern_only_rebuild(prior, rune_moved) is None
    assert skip_keys.font_data_label("glyph_data/latin_letters.yaml#font")
    assert not skip_keys.gate_side_label("glyph_data/latin_letters.yaml#font")


_SKIP_LOCK = (
    "version = 1\n\n"
    '[[package]]\nname = "abbots-morton-spaceport"\nversion = "16.0.0"\nsource = { virtual = "." }\n\n'
    '[[package]]\nname = "fonttools"\nversion = "4.61.1"\nsource = { registry = "https://pypi.org/simple" }\n\n'
    '[[package]]\nname = "uharfbuzz"\nversion = "0.50.2"\nsdist = { url = "https://example.invalid/u.tar.gz", hash = "sha256:aa" }\n'
)


def test_the_run_build_key_reads_the_lock_for_its_harfbuzz_pin_alone(tmp_path):
    """No Python of a build decides what it makes, so of `uv.lock` the key holds the HarfBuzz the program links and nothing else: the project's own version, which `make bump-minor` writes there, and a pin of a package that only the tools and the tests run move nothing, and another HarfBuzz moves its line, which rebuilds everything."""
    root = _fake_run_build_root(tmp_path)
    stored = skip_keys.run_build_skip_files(root)
    record = {"fingerprint": skip_keys.run_build_skip_fingerprint(root), "files": stored}
    for old, new in (("16.0.0", "16.1.0"), ("4.61.1", "4.62.0")):
        assert _SKIP_LOCK.count(old) == 1
        (root / "uv.lock").write_text(_SKIP_LOCK.replace(old, new))
        assert skip_keys.run_build_skip_files(root) == stored
    (root / "uv.lock").write_text(_SKIP_LOCK.replace("sha256:aa", "sha256:bb"))
    current = skip_keys.run_build_skip_files(root)
    assert skip_keys.moved_input_labels(record, current) == [blood_harfbuzz.PACKAGE_HOME.as_posix()]
    assert not skip_keys.only_gate_side_moved(record, current)
    assert skip_keys.kern_only_rebuild(record, current) is None
