"""Tests of the keys that Python takes, gate:make-test's (`engine.tools.make_test_key`) and the engine suite's (`contracts_closure.contracts_closure`), and, beside the stamps of a build, of which of them an edit to each kind of file moves."""

import ast
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.tools import (
    ams_program,
    closure_record,
    contracts_closure,
    cycle_paths,
    green_record,
    make_test_key,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_make_test_exempt_classification():
    for path in (
        "engine/pipeline/labels.py",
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
    """`make_test_font_lines` keys the fonts the session publishes: the Senior's two styles under engine/out/build by content, its glyph-facts sidecar, whether it is current, the program, which loads the rune files, compiles Mono and Junior and checks the pins, and the spec's data. An edit to Python moves no line, and a change to the program's code its own line. Each of `MAKE_TEST_PARSED_FILES` is among the data lines, which a comment-only edit to the registry leaves alone and a swap of two of its `features:` keys moves, since test/test_shared.py reads their order."""
    from engine.pipeline import glyph_facts

    root = tmp_path / "root"
    files = {
        "engine/pipeline/surface.py": "SURFACE = 1\n",
        "glyph_data/script.yaml": "heights: {baseline: 0}\nfeatures:\n  ss01: {}\n  ss02: {}\n",
        "glyph_data/runes/qsMay.yaml": "rune: qsMay\n",
        "engine/out/build/Senior-Regular.otf": "not a font\n",
        "engine/out/build/Senior-Bold.otf": "not a bold font\n",
        f"engine/out/build/{glyph_facts.FILE_NAME}": "{}\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    font = {"told": ""}
    monkeypatch.setattr(ams_program, "status", lambda at: {"font": font})

    def lines() -> dict[str, str]:
        return dict(line.split("\t", 1) for line in make_test_key.make_test_font_lines(root))

    base = lines()
    assert base["senior_current"] == "current"
    assert not {key for key in base if key.endswith(".py")}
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
    assert lines() == base
    record = ams_program.record()
    with monkeypatch.context() as compiled:
        compiled.setattr(ams_program, "record", lambda: {**record, "code": "other code"})
        assert {key for key, value in lines().items() if value != base[key]} == {"program"}
    (root / "engine/out/build/Senior-Regular.otf").write_text("another font\n")
    font["told"] = "its inputs moved"
    again = lines()
    assert {key for key in base if again[key] != base[key]} == {"senior Regular", "senior_current"}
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


def _fake_root(tmp_path):
    """A checkout's skeleton with one file of each kind a key reads: a rune, the reviewed ledgers, a module of the pipeline, sources of two packages, the locks and Senior-Regular.otf."""
    for rel in (
        "glyph_data/runes",
        "engine/pipeline",
        "engine/tools",
        "engine/sweep-blood",
        "engine/kernel-blood",
        "engine/out/build",
        "tools",
    ):
        (tmp_path / rel).mkdir(parents=True, exist_ok=True)
    for rel, text in (
        ("glyph_data/runes/qsX.yaml", "rune: qsX\n"),
        ("engine/contact-allow.yaml", "- signature: junction-1\n  why: blessed once\n"),
        ("engine/ligature-omissions.yaml", "- {rune: qsX}\n"),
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


# Of a checkout, what its keys and `ams build --stamps` read. The packages' tests and fixtures and the HarfBuzz source are in no key.
STAMPED = (
    "engine/pipeline",
    "engine/tools",
    "engine/schema",
    *(f"engine/{package}" for package in closure_record.PACKAGES),
    *closure_record.WORKSPACE_FILES,
    "engine/contact-allow.yaml",
    "engine/ligature-omissions.yaml",
    "glyph_data",
    "postscript_glyph_names.yaml",
    "site/the-manual.html",
    "uv.lock",
)


@pytest.fixture(scope="module")
def stamped_copy(tmp_path_factory) -> Path:
    """A copy of the checkout whose program is this one's."""
    root = tmp_path_factory.mktemp("stamped")
    left_out = shutil.ignore_patterns("__pycache__", "*_tests.blood", "fixtures", "harfbuzz")
    for name in STAMPED:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        if (REPO_ROOT / name).is_dir():
            shutil.copytree(REPO_ROOT / name, root / name, ignore=left_out)
        else:
            shutil.copyfile(REPO_ROOT / name, root / name)
    return root


def _stage_keys(root: Path) -> dict[str, object]:
    """The key of each stage over the checkout at `root`: the stamps of a build by the program itself, and gate:make-test's."""
    from engine.pipeline import build_exec

    ran = build_exec.invoke(["build", f"--root={root}", "--stamps"])
    assert ran.returncode == 0, ran.stderr.decode()
    stamps = json.loads(ran.stdout)
    return {
        "tables": stamps["tables"],
        "table reuse": stamps["reuse"],
        "replay": (stamps["replay"], stamps["runes"]),
        "font suite": make_test_key.make_test_font_lines(root),
    }


# The keys that move with whatever the data digests of `fingerprint.data_lines` tell apart: a build of it stamps other tables, though the kernel need not run for it.
STAMPING = {"tables", "replay"}


@pytest.mark.parametrize(
    ("label", "at", "becomes", "moved"),
    [
        pytest.param(
            "glyph_data/runes/qsPea.yaml",
            r'(\nstances:\n(?:.*\n)*?    bitmap:\n    - ")([ #])',
            lambda found: found[1] + {" ": "#", "#": " "}[found[2]],
            {*STAMPING, "table reuse", "font suite"},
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
            {"font suite"},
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
            {"font suite"},
            id="a mark's kern",
        ),
        pytest.param("glyph_data/metadata.yaml", r"\bversion: ", r"\g<0>9", set(), id="the fonts' version"),
        pytest.param(
            "postscript_glyph_names.yaml",
            r"\nperiodcentered: \w+",
            "\nperiodcentered: 0x2027",
            set(),
            id="a glyph's code point",
        ),
        pytest.param(
            "engine/contact-allow.yaml",
            r"(\n- signature: \S+):y\d+",
            r"\1:y99",
            set(),
            id="a reviewed contact",
        ),
        pytest.param(
            "engine/ligature-omissions.yaml",
            r"\A",
            "# A comment.\n",
            set(),
            id="the reviewed omissions",
        ),
        pytest.param("site/the-manual.html", r"\Z", "<p>A passage.</p>\n", set(), id="a Manual page"),
        pytest.param(
            "engine/pipeline/kern.py", r"\Z", "\nEDITED = 1\n", set(), id="a module of the pipeline"
        ),
    ],
)
def test_an_edit_moves_the_key_of_each_stage_that_reads_it_and_no_other(
    stamped_copy, monkeypatch, label, at, becomes, moved
):
    """Over a copy of the checkout, with the stamps from the program: an edit moves the key of every stage whose result it can change, so none takes an old result for the new sources', and of no other, so none is made again for nothing. An edit to what the tables read stamps them anew, and runs the kernel again only where it changes the spec dump, which a set's name, a variation sequence and a mark's drawing do not. Prose is in the dump and in no other key, so an edit to it makes no build due, and the next one that is runs the kernel. Whether a build is due, and which kind, is the program's to say (`engine/build-blood/build_state_tests.blood`). engine/test_blood_sources.py holds the keys to the program's sources."""
    monkeypatch.setattr(ams_program, "status", lambda _root: {"font": {"told": ""}})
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


_SKIP_LOCK = (
    "version = 1\n\n"
    '[[package]]\nname = "abbots-morton-spaceport"\nversion = "16.0.0"\nsource = { virtual = "." }\n\n'
    '[[package]]\nname = "fonttools"\nversion = "4.61.1"\nsource = { registry = "https://pypi.org/simple" }\n\n'
    '[[package]]\nname = "uharfbuzz"\nversion = "0.50.2"\nsdist = { url = "https://example.invalid/u.tar.gz", hash = "sha256:aa" }\n'
)
