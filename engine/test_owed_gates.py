import ast
import subprocess
from pathlib import Path

import pytest
import yaml

from engine.tools import owed_gates

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {"make blood-check": ".github/workflows/blood.yml"}


@pytest.mark.parametrize(("gate", "workflow"), WORKFLOWS.items())
def test_ci_runs_each_owed_gate_on_the_paths_the_cycle_names_it_for(gate, workflow):
    """Each workflow's push and pull-request filters list the map's globs and the workflow's own file, so the cycle names a gate for exactly the changes CI would run it on. Change both together."""
    globs = dict(owed_gates.OWED_GATES)[gate]
    document = yaml.safe_load((REPO_ROOT / workflow).read_text())
    triggers = document.get("on", document.get(True))
    for event in ("push", "pull_request"):
        paths = set(triggers[event]["paths"]) - {workflow}
        assert paths == set(
            globs
        ), f"{workflow} `on.{event}.paths` and `owed_gates.OWED_GATES[{gate!r}]` differ"


@pytest.mark.parametrize(
    ("gate", "globs"), [(gate, globs) for gate, globs in owed_gates.OWED_GATES if gate not in WORKFLOWS]
)
def test_a_gate_ci_never_runs_is_owed_for_files_the_tree_holds(gate, globs):
    """No workflow's filter holds these paths to anything. Each names one file of the tree whole, so a rename or a deletion fails here instead of leaving the gate owed for a path nothing changes."""
    for glob in globs:
        assert not any(wildcard in glob for wildcard in "*?"), f"{gate}: {glob} is a glob"
        assert (REPO_ROOT / glob).is_file(), f"{gate}: {glob} names no file"


def test_a_glob_matches_as_a_workflow_paths_filter_does():
    assert owed_gates.glob_pattern("engine/kernel-blood/**").match("engine/kernel-blood/fixtures/walk.json")
    assert not owed_gates.glob_pattern("engine/kernel-blood/**").match("engine/kernel-blood-other/x")
    assert owed_gates.glob_pattern("engine/*.py").match("engine/a.py")
    assert not owed_gates.glob_pattern("engine/*.py").match("engine/tools/a.py")
    assert not owed_gates.glob_pattern("uv.lock").match("uv.lock.bak")


def test_the_owed_gates_follow_the_changed_paths():
    assert owed_gates.owed(["engine/tools/engine_gate.py", "README.md"]) == []
    assert owed_gates.owed(["engine/kernel-blood/walk.blood", "uv.lock", "engine/review/status.py"]) == [
        ("make blood-check", ["engine/kernel-blood/walk.blood", "uv.lock"])
    ]
    assert owed_gates.owed(["engine/package.lock"]) == [
        ("make blood-check", ["engine/package.lock"]),
        ("make blood-compare, against the version the lock moved from", ["engine/package.lock"]),
    ]
    for path in (
        "engine/schema/rune.schema.json",
        "reference/DepartureMono-Regular.otf",
    ):
        assert owed_gates.owed([path]) == [("make blood-check", [path])]
    # The gate's pytest step: its modules, the fixtures they read, the conftest files and the guards and the pyright starter the root one runs, the modules that build and start the programs, the four that the sweep runs take expectations from and write their session builds through, and the modules that owed modules import at module level (deep_sweep.py's artifact_cycle.py among them), but not the rest of engine/pipeline/ or another test module.
    started = [
        "engine/fixtures/compile/full.json",
        "engine/test_program_runs_compile.py",
        "engine/test_compile_readings.py",
        "conftest.py",
        "engine/tools/pytest_guards.py",
        "engine/tools/pyright_gate.py",
        "engine/pipeline/build_exec.py",
        "engine/pipeline/readback_exec.py",
        "engine/tools/sweep_binary.py",
        "engine/pipeline/conform.py",
        "engine/pipeline/kernel_io.py",
        "engine/pipeline/labels.py",
        "engine/pipeline/table.py",
        "engine/pipeline/readback.py",
        "engine/tools/write_meter.py",
        "engine/tools/cycle_paths.py",
        "engine/tools/artifact_cycle.py",
        "engine/pipeline/witness.py",
    ]
    assert owed_gates.owed(
        [*started, "engine/pipeline/run_build_gates.py", "engine/test_compile_cli.py"]
    ) == [("make blood-check", started)]
    for source in ("accept_apply", "accept_sweep", "changed_windows", "window_diff"):
        path = f"engine/sweep-blood/{source}.blood"
        assert owed_gates.owed([path, "engine/sweep-blood/land.blood"]) == [
            ("make blood-check", [path, "engine/sweep-blood/land.blood"]),
            ("make review-accept", [path]),
        ]
    assert owed_gates.owed(["engine/review/accept_sweep.py", "engine/review/snapshot_exec.py"]) == [
        ("make blood-check", ["engine/review/snapshot_exec.py"]),
        ("make review-accept", ["engine/review/accept_sweep.py", "engine/review/snapshot_exec.py"]),
    ]
    assert owed_gates.owed(
        ["engine/review/accept.py", "engine/tools/build_fonts.py", "engine/tools/nested_lookup_kit.ps1"]
    ) == [
        ("make review-accept", ["engine/review/accept.py"]),
        ("make all", ["engine/tools/build_fonts.py"]),
        (
            "uv run python -m engine.tools.nested_lookup_kit, then its script on Windows",
            ["engine/tools/nested_lookup_kit.ps1"],
        ),
    ]
    assert owed_gates.owed([".github/workflows/deploy.yml"]) == [
        ("make draft-release, and with ARGS=--rehearse", [".github/workflows/deploy.yml"])
    ]


def _imported_at_module_level(path: Path) -> set[Path]:
    """The files of the tree that importing the module at `path` imports by a statement at its top level, outside an `if TYPE_CHECKING:` block, each package's `__init__.py` on the way included."""
    names: list[str] = []

    def walk(body: list[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.append(node.module)
                names.extend(f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.If):
                if not (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"):
                    walk(node.body)
                    walk(node.orelse)
            elif isinstance(node, ast.Try):
                for block in (
                    node.body,
                    *(handler.body for handler in node.handlers),
                    node.orelse,
                    node.finalbody,
                ):
                    walk(block)

    walk(ast.parse(path.read_text()).body)
    found: set[Path] = set()
    for name in names:
        parts = name.split(".")
        for end in range(1, len(parts) + 1):
            stem = REPO_ROOT.joinpath(*parts[:end])
            found.update(file for file in (stem.with_suffix(".py"), stem / "__init__.py") if file.is_file())
    return found


def test_the_gate_of_the_pytest_step_is_owed_for_what_its_modules_import_when_imported():
    """`make blood-check` is owed for every module of the tree that a Python file it is owed for imports at module level, and for what that one imports so in turn, since an edit that breaks one breaks the import of a pytest module of the gate's step."""
    tracked = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.split()
    owed = {path for path in tracked if ("make blood-check", [path]) in owed_gates.owed([path])}
    waiting = [REPO_ROOT / path for path in owed]
    seen = {path.resolve() for path in waiting}
    outside: set[str] = set()
    while waiting:
        for file in _imported_at_module_level(waiting.pop()):
            if file.resolve() in seen:
                continue
            seen.add(file.resolve())
            waiting.append(file)
            name = file.relative_to(REPO_ROOT).as_posix()
            if name not in owed:
                outside.add(name)
    assert sorted(outside) == []


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_the_summary_names_what_a_commit_made_now_would_change(tmp_path):
    """Staged, unstaged and untracked changes count; an ignored file and a committed one do not."""
    assert owed_gates.summary_lines(tmp_path) == []
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "core.excludesFile", "/dev/null")
    package = tmp_path / "engine" / "kernel-blood"
    package.mkdir(parents=True)
    (package / "walk.blood").write_text("// one\n")
    (tmp_path / ".gitignore").write_text("blood-target/\n")
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "-m",
        "c",
    )
    assert owed_gates.summary_lines(tmp_path) == []
    (package / "walk.blood").write_text("// two\n")
    (tmp_path / "engine" / "blood-target").mkdir()
    (tmp_path / "engine" / "blood-target" / "x").write_text("built\n")
    (tmp_path / "engine" / "review").mkdir()
    (tmp_path / "engine" / "review" / "accept.py").write_text("\n")
    assert owed_gates.changed_paths(tmp_path) == ["engine/kernel-blood/walk.blood", "engine/review/accept.py"]
    lines = owed_gates.summary_lines(tmp_path)
    assert lines[1].startswith("Owed outside the cycle")
    assert lines[2].split() == ["make", "blood-check", "(engine/kernel-blood/walk.blood)"]
    assert lines[3].split() == ["make", "review-accept", "(engine/review/accept.py)"]
