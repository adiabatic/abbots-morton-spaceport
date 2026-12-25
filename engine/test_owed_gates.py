import subprocess
from pathlib import Path

import pytest
import yaml

from engine.pipeline import build_exec, kernel_exec, spec_exec
from engine.tools import blood_build, crate_build, owed_gates, sweep_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = {
    "make kernel-gate": ".github/workflows/kernel.yml",
    "make sweep-check": ".github/workflows/sweep.yml",
    "make build-check": ".github/workflows/build.yml",
    "make spec-check": ".github/workflows/spec.yml",
    "make blood-check": ".github/workflows/blood.yml",
}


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
    """No workflow's filter holds these paths to anything. Each names one file of the tree whole, so a rename or a deletion fails here instead of leaving the gate owed for a path nothing changes, but for the comparison's globs, which each match a file, and which the test below holds to what the programs are compiled from."""
    for glob in globs:
        if gate == "make blood-compare" and "*" in glob:
            assert any(REPO_ROOT.glob(glob.replace("**.", "**/*."))), f"{gate}: {glob} matches no file"
            continue
        assert not any(wildcard in glob for wildcard in "*?"), f"{gate}: {glob} is a glob"
        assert (REPO_ROOT / glob).is_file(), f"{gate}: {glob} names no file"


def test_the_comparison_is_owed_for_every_source_of_either_languages_programs():
    """The glyph-name map aside, whose text the sweep package holds in a source of its own that changes with it."""
    sources = {path for name in blood_build.PROGRAMS for path in blood_build.source_paths(REPO_ROOT, name)}
    for module in (spec_exec, kernel_exec, sweep_binary, build_exec):
        sources.update(crate_build.source_paths(REPO_ROOT, module.SOURCE_FILES, module.SOURCE_TREES))
    paths = sorted(path.relative_to(REPO_ROOT).as_posix() for path in sources)
    paths.remove(blood_build.GLYPH_NAMES.as_posix())
    assert dict(owed_gates.owed(paths))["make blood-compare"] == paths


def test_a_glob_matches_as_a_workflow_paths_filter_does():
    assert owed_gates.glob_pattern("engine/kernel-rs/**").match("engine/kernel-rs/src/walk.rs")
    assert not owed_gates.glob_pattern("engine/kernel-rs/**").match("engine/kernel-rs-other/x")
    assert owed_gates.glob_pattern("engine/*.py").match("engine/a.py")
    assert not owed_gates.glob_pattern("engine/*.py").match("engine/tools/a.py")
    assert not owed_gates.glob_pattern("uv.lock").match("uv.lock.bak")


def test_the_owed_gates_follow_the_changed_paths():
    assert owed_gates.owed(["engine/tools/artifact_cycle.py", "README.md"]) == []
    assert owed_gates.owed(["engine/sweep-rs/src/sweep.rs"]) == [
        ("make sweep-check", ["engine/sweep-rs/src/sweep.rs"]),
        ("make blood-compare", ["engine/sweep-rs/src/sweep.rs"]),
    ]
    assert owed_gates.owed(["engine/kernel-rs/src/walk.rs", "uv.lock"]) == [
        ("make kernel-gate", ["engine/kernel-rs/src/walk.rs"]),
        ("make sweep-check", ["engine/kernel-rs/src/walk.rs", "uv.lock"]),
        ("make build-check", ["engine/kernel-rs/src/walk.rs"]),
        ("make blood-check", ["uv.lock"]),
        ("make blood-compare", ["engine/kernel-rs/src/walk.rs"]),
    ]
    assert owed_gates.owed(["engine/kernel-blood/walk.blood"]) == [
        ("make blood-check", ["engine/kernel-blood/walk.blood"]),
        ("make blood-compare", ["engine/kernel-blood/walk.blood"]),
    ]
    assert owed_gates.owed(["engine/package.lock"]) == [
        ("make blood-check", ["engine/package.lock"]),
        ("make blood-compare", ["engine/package.lock"]),
    ]
    for source in ("accept_apply", "accept_sweep", "changed_windows", "window_diff"):
        path = f"engine/sweep-blood/{source}.blood"
        assert owed_gates.owed([path]) == [
            ("make blood-check", [path]),
            ("make blood-compare", [path]),
            ("make review-accept", [path]),
        ]
    assert owed_gates.owed(["engine/build-rs/src/main.rs"]) == [
        ("make build-check", ["engine/build-rs/src/main.rs"]),
        ("make blood-compare", ["engine/build-rs/src/main.rs"]),
    ]
    assert owed_gates.owed(["reference/DepartureMono-Regular.otf"]) == [
        ("make sweep-check", ["reference/DepartureMono-Regular.otf"]),
        ("make build-check", ["reference/DepartureMono-Regular.otf"]),
        ("make blood-check", ["reference/DepartureMono-Regular.otf"]),
    ]
    assert owed_gates.owed(["engine/review/accept_sweep.py", "engine/review/snapshot_exec.py"]) == [
        ("make review-accept", ["engine/review/accept_sweep.py", "engine/review/snapshot_exec.py"])
    ]
    assert owed_gates.owed(["engine/sweep-rs/src/window_diff.rs"]) == [
        ("make sweep-check", ["engine/sweep-rs/src/window_diff.rs"]),
        ("make blood-compare", ["engine/sweep-rs/src/window_diff.rs"]),
        ("make review-accept", ["engine/sweep-rs/src/window_diff.rs"]),
    ]
    assert owed_gates.owed(["engine/sweep-rs/src/accept_apply.rs", "engine/sweep-rs/src/land.rs"]) == [
        ("make sweep-check", ["engine/sweep-rs/src/accept_apply.rs", "engine/sweep-rs/src/land.rs"]),
        ("make blood-compare", ["engine/sweep-rs/src/accept_apply.rs", "engine/sweep-rs/src/land.rs"]),
        ("make review-accept", ["engine/sweep-rs/src/accept_apply.rs"]),
    ]
    assert owed_gates.owed(["engine/spec-rs/src/load.rs", "engine/schema/rune.schema.json"]) == [
        ("make build-check", ["engine/spec-rs/src/load.rs"]),
        ("make spec-check", ["engine/spec-rs/src/load.rs", "engine/schema/rune.schema.json"]),
        ("make blood-check", ["engine/schema/rune.schema.json"]),
        ("make blood-compare", ["engine/spec-rs/src/load.rs"]),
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


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_the_summary_names_what_a_commit_made_now_would_change(tmp_path):
    """Staged, unstaged and untracked changes count; an ignored file and a committed one do not."""
    assert owed_gates.summary_lines(tmp_path) == []
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "core.excludesFile", "/dev/null")
    crate = tmp_path / "engine" / "kernel-rs" / "src"
    crate.mkdir(parents=True)
    (crate / "lib.rs").write_text("// one\n")
    (tmp_path / ".gitignore").write_text("target/\n")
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
    (crate / "lib.rs").write_text("// two\n")
    (tmp_path / "engine" / "kernel-rs" / "target").mkdir()
    (tmp_path / "engine" / "kernel-rs" / "target" / "x").write_text("built\n")
    (tmp_path / "engine" / "sweep-rs").mkdir()
    (tmp_path / "engine" / "sweep-rs" / "new.rs").write_text("\n")
    assert owed_gates.changed_paths(tmp_path) == ["engine/kernel-rs/src/lib.rs", "engine/sweep-rs/new.rs"]
    lines = owed_gates.summary_lines(tmp_path)
    assert lines[1].startswith("Owed outside the cycle")
    assert lines[2].split() == ["make", "kernel-gate", "(engine/kernel-rs/src/lib.rs)"]
    assert lines[3].startswith("  make sweep-check") and lines[3].endswith(
        "(engine/kernel-rs/src/lib.rs, engine/sweep-rs/new.rs)"
    )
