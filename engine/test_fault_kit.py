"""Tests for engine/tools/fault_kit.py: selection over a synthetic tree, the result classification, whole runs against synthetic git repos under tmp_path whose step is a stub script, the kit's tree made from a synthetic checkout, each row's alphabet against the rune store, the Manual pins and the kern stage, each row's patch against the work tree's sources, and the meter gate over synthetic readings."""

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.fixtures import drawn_glyphs, pin_scope, table_runs
from engine.pipeline import kern, spec_load
from engine.review import store_lock
from engine.review.landing import clone_tree
from engine.tools import (
    blood_build,
    blood_harfbuzz,
    build_record,
    fault_kit,
    harfbuzz_source,
    pins_exec,
    write_meter,
)
from engine.tools.contracts_closure import ImportGraph
from engine.tools.write_meter import Member, WriteReading

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = fault_kit.load_manifest()

GATES = {
    "string-replay": {
        "modules": ["engine.pipeline.replay"],
        "kernel": True,
        "files": ["engine/pipeline/run.py"],
    },
    "witness": {"modules": ["engine.pipeline.witness"], "kernel": True, "files": []},
    "read-back": {"modules": ["engine.pipeline.readback_exec"], "kernel": False, "files": []},
    "conform": {"modules": ["engine.pipeline.conform"], "kernel": True, "files": []},
}
MODULES = {
    "__init__.py": "",
    "run.py": "",
    "replay.py": "from engine.pipeline import settle\n",
    "settle.py": "",
    "witness.py": "from engine.pipeline import settle\n",
    "readback_exec.py": "from engine.pipeline import pack\n",
    "pack.py": "",
    "conform.py": "from engine.pipeline import shaping\n",
    "shaping.py": "",
    "emit.py": "",
    "gpos.py": "",
}
STUB = """import os
import sys
from pathlib import Path

print("alphabet", os.environ.get("AMS_RUNES"))
faulted = "FAULT = True" in Path("engine/pipeline/gate.py").read_text()
checked = "CHECKED = True" in Path("engine/pipeline/check.py").read_text()
out = Path("engine/out/build")
out.mkdir(parents=True, exist_ok=True)
(out / "effect.txt").write_text("faulted\\n" if faulted else "clean\\n")
if faulted:
    (out / "faulted-only.txt").write_text("left by the faulted build\\n")
if faulted and checked:
    (out / "summary.json").write_text('{"divergence": "qsAh"}\\n')
    sys.exit("gate: the fault is caught")
"""


def _header_patch(path: str) -> str:
    return f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-x\n+y\n"


def _step(gate: str, exit_status: int = 1) -> dict:
    return {"argv": ["true", gate], "gate": gate, "exit": exit_status}


def _manifest(directory: Path, rows: list[dict], patches: dict[str, str], gates: dict | None = None):
    (directory / "faults").mkdir(parents=True, exist_ok=True)
    for row_id, text in patches.items():
        (directory / "faults" / f"{row_id}.patch").write_text(text)
    data = {"format": fault_kit.FORMAT, "gates": gates if gates is not None else GATES, "rows": rows}
    return fault_kit.parse_manifest(data, directory)


def _selection_kit(tmp_path: Path):
    """A tree whose gates have small import closures, and three rows shaped like the manifest's: 01 a kernel fault caught by the replay and the sweep with the witness unreached, 05 a Python fault caught by read-back and the sweep, 08 a Python fault only read-back catches."""
    tree = tmp_path / "tree"
    (tree / "engine" / "pipeline").mkdir(parents=True)
    for name, source in MODULES.items():
        (tree / "engine" / "pipeline" / name).write_text(source)

    def row(row_id: str, steps: list[dict], **extra) -> dict:
        return {
            "id": row_id,
            "slug": f"fault-{row_id}",
            "patch": f"faults/{row_id}.patch",
            "alphabet": ["qsAh"],
            "effect": ["engine/out/build/effect.txt"],
            "steps": steps,
            **extra,
        }

    manifest = _manifest(
        tmp_path / "perf",
        [
            row("01", [_step("string-replay"), _step("conform")], unreached=["witness"]),
            row("05", [_step("read-back"), _step("conform")]),
            row("08", [_step("read-back")]),
        ],
        {
            "01": _header_patch("engine/kernel-blood/liveness.blood"),
            "05": _header_patch("engine/pipeline/emit.py"),
            "08": _header_patch("engine/pipeline/gpos.py"),
        },
    )
    return manifest, tree


def _selected(manifest, tree: Path, *changed: str) -> list[str]:
    return [row.id for row in fault_kit.select(manifest, "auto", frozenset(changed), tree).rows]


def test_a_change_inside_a_gates_import_closure_selects_only_its_rows(tmp_path):
    manifest, tree = _selection_kit(tmp_path)
    assert _selected(manifest, tree, "engine/pipeline/shaping.py") == ["01", "05"]
    assert _selected(manifest, tree, "engine/pipeline/pack.py") == ["05", "08"]


def test_a_kernel_change_selects_only_the_rows_of_the_gates_the_kernel_feeds(tmp_path):
    manifest, tree = _selection_kit(tmp_path)
    assert _selected(manifest, tree, "engine/kernel-blood/engine.blood") == ["01", "05"]
    assert _selected(manifest, tree, "engine/kernel-blood/package.blood") == ["01", "05"]
    assert _selected(manifest, tree, "engine/package.lock") == ["01", "05"]
    assert _selected(manifest, tree, "engine/kernel-blood/engine_tests.blood") == []


def test_rows_that_patch_a_program_run_after_the_python_rows():
    """A row whose patch touches a package's sources sorts after every Python row, so the program is not compiled again for a Python row; the manifest's emission faults (05, 06, 08, 09, 10) and its compile faults (07, 15, 16, 17) patch the build package."""
    for row_id in ("05", "06", "07", "08", "09", "10", "15", "16", "17"):
        row = manifest_row(MANIFEST, row_id)
        assert row.compiles and all(
            path.startswith("engine/build-blood/") for path in row.patched_files
        ), row_id
    order = [row.compiles for row in fault_kit.run_order(MANIFEST.rows)]
    assert order == sorted(order)
    rows: list[Any] = [SimpleNamespace(compiles=True, id="01"), SimpleNamespace(compiles=False, id="02")]
    assert [row.id for row in fault_kit.run_order(rows)] == ["02", "01"]


def test_a_change_to_what_checks_or_makes_the_font_selects_the_rows_its_gates_catch():
    for path in (
        "engine/build-blood/build_inputs.blood",
        "engine/build-blood/after_tables.blood",
        "engine/build-blood/after_read_back.blood",
    ):
        covered = {row.id for row in fault_kit.select(MANIFEST, "auto", frozenset([path]), REPO_ROOT).rows}
        assert {"05", "07", "08", "15"} <= covered, path


def manifest_row(manifest, row_id: str):
    return next(row for row in manifest.rows if row.id == row_id)


@pytest.mark.parametrize(
    ("changed", "selected"),
    [
        ("engine/pipeline/gpos.py", ["08"]),
        ("engine/perf/faults/08.patch", ["08"]),
        ("engine/pipeline/emit.py", ["05"]),
        ("engine/perf/faults.yaml", ["01", "05", "08"]),
        ("engine/tools/fault_kit.py", ["01", "05", "08"]),
    ],
)
def test_a_change_to_a_patched_file_or_to_a_rows_patch_selects_that_row(tmp_path, changed, selected):
    manifest, tree = _selection_kit(tmp_path)
    assert _selected(manifest, tree, changed) == selected


def test_a_change_to_an_unreached_gate_is_reported_as_unreached(tmp_path):
    manifest, tree = _selection_kit(tmp_path)
    witness = fault_kit.select(manifest, "auto", frozenset(["engine/pipeline/witness.py"]), tree)
    assert [row.id for row in witness.rows] == ["01"]
    assert witness.unreached == {"witness": ("01",)}
    assert fault_kit.unreached_text(witness.unreached) == "unreached: witness (rows 01)"
    sweep = fault_kit.select(manifest, "auto", frozenset(["engine/pipeline/shaping.py"]), tree)
    assert sweep.unreached == {}


def _record(expected: int, exit_status: int | None, *, missing=(), changed=None, timed_out=False):
    return fault_kit.StepRecord(
        None, [], expected, exit_status, timed_out, 0.0, list(missing), [], [], changed, ""
    )


def test_a_row_is_caught_only_when_every_step_meets_its_exit_and_requirements():
    caught = [_record(1, 1), _record(1, 1)]
    assert fault_kit.classify(caught) == "caught"
    assert fault_kit.classify([_record(0, 0, changed=["tables"]), _record(1, 1)]) == "caught"
    assert fault_kit.classify([_record(1, 1), _record(1, 1, missing=["qsAh"])]) == "wrong-catch"
    assert fault_kit.classify([_record(1, 2)]) == "wrong-catch"
    assert fault_kit.classify([_record(1, None, timed_out=True)]) == "wrong-catch"


def test_an_exit_0_with_unchanged_effect_files_is_inert_and_with_changed_ones_missed():
    assert fault_kit.classify([_record(1, 0, changed=[])]) == "inert"
    assert fault_kit.classify([_record(0, 0, changed=[]), _record(1, 0, changed=[])]) == "inert"
    assert fault_kit.classify([_record(1, 0, changed=["engine/out/build/Senior-Regular.otf"])]) == "missed"
    assert (
        fault_kit.classify([_record(1, 1), _record(1, 0, changed=["engine/out/build/Senior-Regular.otf"])])
        == "missed"
    )
    assert fault_kit.classify([_record(1, 1, missing=["qsAh"]), _record(1, 0, changed=[])]) == "wrong-catch"
    assert fault_kit.classify([_record(1, None, timed_out=True), _record(1, 0, changed=[])]) == "wrong-catch"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _clone(
    tmp_path: Path, checked: bool = True, switch: bool = True, packages: bool = True
) -> tuple[Path, str]:
    """A repo shaped like the kit's tree: tracked sources, an ignored engine/out, the stub step at its root, and, unless `switch` or `packages` is false, a spec_load.py that has the alphabet switch and the kernel package's manifest. Returns it with its first commit."""
    repo = tmp_path / "kit" / "var" / "perf" / "clone"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "core.excludesFile", os.devnull)
    files = {
        ".gitignore": "engine/out/\n",
        "step.py": STUB,
        "engine/pipeline/gate.py": "FAULT = False\n",
        "engine/pipeline/check.py": f"CHECKED = {checked}\n",
    }
    if switch:
        files[fault_kit.SWITCH_FILE] = 'RUNES_ENV = "AMS_RUNES"\n'
    if packages:
        files[fault_kit.PACKAGE_FILE] = "Package {}\n"
    first = _commit(repo, files, "start")
    return repo, first


def _fault_patch(repo: Path, rel: str = "engine/pipeline/gate.py", text: str = "FAULT = True\n") -> str:
    """The patch that writes `text` into the tracked file `rel`."""
    original = (repo / rel).read_text()
    (repo / rel).write_text(text)
    patch = _git(repo, "diff") + "\n"
    (repo / rel).write_text(original)
    return patch


def _fault_row(row_id: str, alphabet: list[str], argv: list[str] | None = None) -> dict:
    """A row whose step the stub catches, once the patch sets its fault flag, by exiting 1 with a summary naming qsAh."""
    return {
        "id": row_id,
        "slug": "fault-flag-set",
        "patch": f"faults/{row_id}.patch",
        "alphabet": alphabet,
        "effect": ["engine/out/build/effect.txt"],
        "steps": [
            {
                "argv": argv or [sys.executable, "step.py"],
                "gate": "check",
                "exit": 1,
                "require": {
                    "output": ["the fault is caught"],
                    "files": {"engine/out/build/summary.json": ["qsAh"]},
                },
                "detail": {"output": ["gate:", "a line the stub never prints"]},
            }
        ],
    }


CHECK_GATES = {"check": {"modules": [], "kernel": False, "files": []}}


def _fault_manifest(tmp_path: Path, repo: Path, argv: list[str] | None = None):
    """One row, 01 on the alphabet qsAh,qsGay, whose patch sets the stub's fault flag."""
    row = _fault_row("01", ["qsGay", "qsAh"], argv)
    return _manifest(tmp_path / "perf", [row], {"01": _fault_patch(repo)}, CHECK_GATES)


def _run(
    tmp_path: Path, manifest, repo: Path, *, base: str | None = None, kit_root: Path | None = None, meter=None
):
    out = tmp_path / "faults.json"
    status = fault_kit.run_kit(
        manifest,
        root=repo,
        store=tmp_path / "controls",
        rows="all",
        changed=None,
        base=base,
        out=out,
        log_dir=tmp_path / "logs",
        kit_root=kit_root or tmp_path / "kit",
        meter=meter,
    )
    return status, json.loads(out.read_text())


def test_a_row_is_applied_run_checked_and_reverted(tmp_path):
    repo, head = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo)
    status, report = _run(tmp_path, manifest, repo)
    assert status == 0
    [row] = report["rows"]
    assert (row["result"], row["on_candidate"], row["on_base"]) == ("caught", "caught", None)
    [step] = row["steps"]
    assert step["exit"] == 1 and step["required_missing"] == []
    assert (step["detail_matched"], step["detail_missing"]) == (["gate:"], ["a line the stub never prints"])
    assert "the fault is caught" in Path(step["log"]).read_text()
    assert "alphabet qsAh,qsGay" in Path(step["log"]).read_text()
    assert row["alphabet"] == ["qsAh", "qsGay"]
    [control] = report["control"]
    assert (control["exit"], control["alphabet"], control["reused"]) == (0, ["qsAh", "qsGay"], False)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""
    out = repo / "engine" / "out" / "build"
    assert sorted(path.name for path in out.iterdir()) == ["effect.txt"]
    assert (out / "effect.txt").read_text() == "clean\n"


@pytest.mark.parametrize(
    ("base_checked", "candidate_files", "on_candidate", "result"),
    [
        (True, {"engine/pipeline/check.py": "CHECKED = False\n"}, "missed", "lost"),
        (True, {"engine/pipeline/gate.py": "FAULT = 0\n"}, "stale-patch", "re-author"),
        (False, {"notes.txt": "an unrelated edit\n"}, "missed", "drifted"),
    ],
)
def test_a_row_failing_on_the_candidate_is_rerun_on_the_base(
    tmp_path, base_checked, candidate_files, on_candidate, result
):
    repo, base = _clone(tmp_path, checked=base_checked)
    manifest = _fault_manifest(tmp_path, repo)
    candidate = _commit(repo, candidate_files, "candidate")
    status, report = _run(tmp_path, manifest, repo, base=base)
    assert status == 1
    [row] = report["rows"]
    on_base = "caught" if base_checked else "missed"
    assert (row["on_candidate"], row["on_base"], row["result"]) == (on_candidate, on_base, result)
    assert report["base"] == base
    assert _git(repo, "rev-parse", "HEAD") == candidate
    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / "engine" / "out" / "build" / "effect.txt").read_text() == "clean\n"


@pytest.mark.parametrize(
    "case", ["own checkout", "outside var/perf", "dirty clone", "failing control", "another run"]
)
def test_the_kit_refuses_its_own_checkout_a_dirty_clone_and_a_failing_control(tmp_path, case):
    repo, head = _clone(tmp_path)
    argv = [sys.executable, "-c", "raise SystemExit(3)"] if case == "failing control" else None
    manifest = _fault_manifest(tmp_path, repo, argv)
    if case == "dirty clone":
        (repo / "stray.txt").write_text("someone's work\n")
    kit_root = {"own checkout": repo, "outside var/perf": tmp_path / "another"}.get(case)
    with contextlib.ExitStack() as other:
        if case == "another run":
            other.enter_context(store_lock.hold_flock(store_lock.lock_path_for(repo), blocking=False))
        status, report = _run(tmp_path, manifest, repo, kit_root=kit_root)
    assert status == 2
    expected = {
        "own checkout": "own checkout",
        "outside var/perf": "not a scratch tree",
        "dirty clone": "not clean",
        "failing control": "exited 3",
        "another run": "another fault kit run holds",
    }[case]
    assert expected in report["refused"]
    assert report["rows"] == []
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ("?? stray.txt" if case == "dirty clone" else "")


def test_each_alphabet_keeps_its_control_until_the_sources_move(tmp_path):
    repo, _ = _clone(tmp_path)
    patch = _fault_patch(repo)
    rows = [_fault_row("01", ["qsAh"]), _fault_row("02", ["qsBay", "qsAh"])]
    manifest = _manifest(tmp_path / "perf", rows, {"01": patch, "02": patch}, CHECK_GATES)
    status, first = _run(tmp_path, manifest, repo)
    assert status == 0
    assert [(control["alphabet"], control["reused"]) for control in first["control"]] == [
        (["qsAh"], False),
        (["qsAh", "qsBay"], False),
    ]
    logs = {row["id"]: Path(row["steps"][0]["log"]).read_text() for row in first["rows"]}
    assert "alphabet qsAh\n" in logs["01"] and "alphabet qsAh,qsBay\n" in logs["02"]
    slots = sorted(path.name for path in (tmp_path / "controls").iterdir())
    assert slots == sorted(
        ["seed", *(f"tree-{fault_kit.alphabet_slug(alphabet)}" for alphabet in (["qsAh"], ["qsAh", "qsBay"]))]
    )
    unused = tmp_path / "controls" / "tree-000000000000"
    unused.mkdir()
    (unused / fault_kit.SNAPSHOT_MARKER).write_text("{}\n")
    status, second = _run(tmp_path, manifest, repo)
    assert status == 0
    assert not unused.exists()
    assert [row["result"] for row in second["rows"]] == ["caught", "caught"]
    assert [control["reused"] for control in second["control"]] == [True, True]
    _commit(repo, {"notes.txt": "the sources move\n"}, "moved")

    def stopped_in_the_snapshot(source: Path, target: Path) -> str:
        if target.parent.name.startswith("tree-"):
            target.mkdir()
            raise fault_kit.WriteCapReached("the gate stopped the snapshot partway")
        return clone_tree(source, target)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(fault_kit, "clone_tree", stopped_in_the_snapshot)
        status, _ = _run(tmp_path, manifest, repo)
    assert status == fault_kit.WRITE_CAP_STATUS
    (tmp_path / "controls" / "tree-000000000000.retired" / "out").mkdir(parents=True)
    status, third = _run(tmp_path, manifest, repo)
    assert status == 0
    assert [control["reused"] for control in third["control"]] == [False, False]
    assert (repo / "engine" / "out" / "build" / "effect.txt").read_text() == "clean\n"
    assert sorted(path.name for path in (tmp_path / "controls").iterdir()) == slots


def test_a_row_inert_on_both_sides_is_not_covered(tmp_path):
    repo, base = _clone(tmp_path)
    untouched = _fault_patch(
        repo, "engine/pipeline/check.py", "CHECKED = True  # the stub reads no comment\n"
    )
    manifest = _manifest(tmp_path / "perf", [_fault_row("01", ["qsAh"])], {"01": untouched}, CHECK_GATES)
    status, report = _run(tmp_path, manifest, repo, base=base)
    assert status == 1
    [row] = report["rows"]
    assert (row["on_candidate"], row["on_base"], row["result"]) == ("inert", "inert", "not-covered")
    assert row["note"] == fault_kit.NOT_COVERED_NOTE
    assert [control["alphabet"] for control in report["base_control"]] == [["qsAh"]]


@pytest.mark.parametrize(
    "said",
    [
        "engine.tools.ams_program.BuildError: the program did not build (blood exited 1):",
        "the conformance sweep failed: the program did not build (blood exited 1):",
    ],
)
def test_a_patch_whose_program_does_not_compile_is_stale_and_not_lost(tmp_path, said):
    """The patch applies, the step fails at the build the tools report, and the base, where the fault is caught, makes the row one to re-author."""
    repo, base = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo)
    broken = f"""import sys
from pathlib import Path

if "FAULT = True" in Path("engine/pipeline/gate.py").read_text():
    sys.exit("{said}\\nerror: refused")
out = Path("engine/out/build")
out.mkdir(parents=True, exist_ok=True)
(out / "effect.txt").write_text("clean\\n")
"""
    _commit(repo, {"step.py": broken}, "the patched program does not compile")
    status, report = _run(tmp_path, manifest, repo, base=base)
    assert status == 1
    [row] = report["rows"]
    assert (row["on_candidate"], row["on_base"], row["result"]) == ("stale-patch", "caught", "re-author")
    assert row["note"] == fault_kit.NOT_BUILT_NOTE
    assert [step["exit"] for step in row["steps"]] == [1]


@pytest.mark.parametrize(
    ("lacks", "said"),
    [
        ("switch", "no alphabet switch"),
        ("packages", "runs no Blood packages"),
        ("choice", "runs no Blood packages"),
    ],
)
def test_a_base_without_the_alphabet_switch_or_the_packages_is_not_run(tmp_path, lacks, said):
    repo, base = _clone(tmp_path, switch=lacks != "switch", packages=lacks != "packages")
    if lacks == "choice":
        base = _commit(repo, {fault_kit.CRATE_FILE: "[package]\n"}, "crates that the tools always run")
    manifest = _fault_manifest(tmp_path, repo)
    _commit(
        repo,
        {
            fault_kit.SWITCH_FILE: 'RUNES_ENV = "AMS_RUNES"\n',
            fault_kit.PACKAGE_FILE: "Package {}\n",
            "engine/pipeline/check.py": "CHECKED = False\n",
        },
        "what the base lacks, and a lost catch",
    )
    status, report = _run(tmp_path, manifest, repo, base=base)
    assert status == 1
    [row] = report["rows"]
    assert (row["on_candidate"], row["on_base"], row["result"]) == ("missed", None, "missed")
    assert said in report["base_control"]


def test_a_base_that_holds_the_crates_is_run_when_its_tools_can_choose_the_packages(tmp_path):
    repo, _first = _clone(tmp_path)
    files = {fault_kit.CRATE_FILE: "[package]\n", fault_kit.CHOICE_FILE: "ENV = 1\n"}
    base = _commit(repo, files, "crates, and a way to choose the packages")
    assert not fault_kit.runs_no_packages(repo, base)
    assert fault_kit.step_env(tmp_path, ["qsPea"])[fault_kit.CHOICE_ENV] == "blood"


def test_the_tree_is_the_work_tree_and_a_refresh_clones_only_what_moved(tmp_path):
    source = tmp_path / "main"
    source.mkdir()
    _git(source, "init", "-q")
    _git(source, "config", "core.excludesFile", os.devnull)
    head = _commit(
        source,
        {
            ".gitignore": "var/\nengine/out/\nsite/*.otf\n",
            "kept.txt": "kept\n",
            "edited.txt": "before\n",
            "deleted.txt": "gone\n",
        },
        "start",
    )
    (source / "edited.txt").write_text("after\n")
    (source / "deleted.txt").unlink()
    (source / "new.txt").write_text("untracked\n")
    out = source / "engine" / "out"
    out.mkdir(parents=True)
    (out / "settlement-default.tsv").write_bytes(b"rows")
    (out / "cycle-timings.ndjson").write_text("{}\n")
    root, store = source / "var" / "perf" / "kit", source / "var" / "perf" / "kit-controls"

    commit = fault_kit.prepare_tree(source, root, store)
    assert _git(root, "status", "--porcelain") == ""
    assert (_git(root, "rev-parse", "HEAD"), _git(root, "rev-parse", "HEAD^")) == (commit, head)
    assert _git(root, "ls-files").split() == [".gitignore", "edited.txt", "kept.txt", "new.txt"]
    assert (root / "edited.txt").read_text() == "after\n"
    assert list((store / "seed" / "out").iterdir()) == []

    kept = (root / "kept.txt").stat().st_mtime_ns
    edited = (root / "edited.txt").stat().st_mtime_ns
    (source / "edited.txt").write_text("again\n")
    (root / ".git" / "index.lock").write_text("")
    assert fault_kit.prepare_tree(source, root, store) not in (commit, head)
    assert (root / "kept.txt").stat().st_mtime_ns == kept
    assert (root / "edited.txt").stat().st_mtime_ns > edited
    assert (root / "edited.txt").read_text() == "again\n"

    clean = _commit(source, {}, "the edits")
    assert fault_kit.prepare_tree(source, root, store) == clean
    assert _git(root, "rev-parse", "HEAD") == clean
    assert _git(root, "status", "--porcelain") == ""

    foreign = source / "var" / "perf" / "someone-else"
    foreign.mkdir()
    (foreign / "work.txt").write_text("not the kit's\n")
    with pytest.raises(fault_kit.Refused, match="other than the kit's tree"):
        fault_kit.prepare_tree(source, foreign, store)
    assert (foreign / "work.txt").read_text() == "not the kit's\n"


def test_a_refresh_a_stop_cuts_short_keeps_the_record_of_the_paths_it_did_not_reach(tmp_path, monkeypatch):
    """The stop lands on the first path that moved; the paths after it keep the last run's entries, so the next refresh copies only that one."""
    source = tmp_path / "main"
    source.mkdir()
    _git(source, "init", "-q")
    _git(source, "config", "core.excludesFile", os.devnull)
    _commit(source, {".gitignore": "var/\n", "a.txt": "a\n", "b.txt": "b\n", "c.txt": "c\n"}, "start")
    root, store = source / "var" / "perf" / "kit", source / "var" / "perf" / "kit-controls"
    fault_kit.prepare_tree(source, root, store)
    (source / "a.txt").write_text("a again\n")
    clone = fault_kit._clone_file

    def stopped(origin: Path, target: Path) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(fault_kit, "_clone_file", stopped)
    with pytest.raises(KeyboardInterrupt):
        fault_kit.prepare_tree(source, root, store)
    record = json.loads((root / ".git" / fault_kit.SYNC_RECORD).read_text())
    assert sorted(record) == [".gitignore", "b.txt", "c.txt"]
    copied: list[str] = []

    def counted(origin: Path, target: Path) -> None:
        copied.append(origin.name)
        clone(origin, target)

    monkeypatch.setattr(fault_kit, "_clone_file", counted)
    fault_kit.prepare_tree(source, root, store)
    assert copied == ["a.txt"]
    assert (root / "a.txt").read_text() == "a again\n"


def test_the_defect_gate_covers_the_source_that_words_its_message():
    """Row 37's required text comes from `defect_failure` in the source of `ams build`, which no part's entries reach, so the gate names the source among its files and a change to it selects the row."""
    source = "engine/build-blood/build_command.blood"
    assert "defect-gate error(s): " in (REPO_ROOT / source).read_text(encoding="utf-8")
    assert source in fault_kit.gate_paths(MANIFEST.gates["defects"], ImportGraph(REPO_ROOT))
    chosen = fault_kit.select(MANIFEST, "auto", frozenset({source}), REPO_ROOT)
    assert "37" in [row.id for row in chosen.rows]


def test_every_rows_alphabet_narrows_the_store_and_holds_a_manual_pin_and_a_ligature(tmp_path):
    """`run_build` fails a build with no pin in scope, so each row's alphabet holds every Quikscript letter of some pin with a Senior run, which the gate then checks (`pin_scope.missing_letters`, #618's decision 59); it holds a ligature, since without one the formation lookup comes out empty and read-back fails the unfaulted build; and the switch accepts it. The pins are the pin pages' as the checker's collector reads them (`pins_exec.check_pins`, given no font), from copies this test makes, so the pages are among the inputs it reads."""
    spec = spec_load.load_spec(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )
    whole = pin_scope.spec_codepoints(spec)
    for page in pins_exec.PIN_PAGES:
        (tmp_path / page).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / page).write_bytes((REPO_ROOT / page).read_bytes())
    pins = [
        pin
        for pin in pins_exec.check_pins(tmp_path)
        if any(run.font == "senior" for run in pin.runs)
        and any(ord(character) in pin_scope.QUIKSCRIPT_CODEPOINTS for character in pin.text)
        and not pin_scope.missing_letters(pin.text, whole)
    ]
    assert pins
    for row in MANIFEST.rows:
        narrowed = spec_load.narrowed(spec, row.alphabet)
        alphabet = pin_scope.spec_codepoints(narrowed)
        assert any(not pin_scope.missing_letters(pin.text, alphabet) for pin in pins), row.id
        assert any(rune.sequence for rune in narrowed.runes.values()), row.id


@pytest.fixture(scope="module")
def store_spec():
    return spec_load.load_spec(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )


@pytest.mark.parametrize(
    "alphabet",
    sorted({row.alphabet for row in MANIFEST.rows}),
    ids=fault_kit.alphabet_slug,
)
def test_the_kern_stage_resolves_over_every_rows_alphabet(store_spec, alphabet):
    """Every control build runs the kern stage over its alphabet's tables, whose breaks are not the whole alphabet's: a narrowed alphabet reaches only some of a rune's cells, and some breaks the whole alphabet never does, so its sides and its records' match sets can differ from the whole alphabet's, and the stage leaves every record error to the whole alphabet's build (`engine/kernel-blood/kern_records.blood`'s **Precedence.** paragraph and what `engine/kernel-blood/kern_pairs.blood` says of `E-KERN-NARROWER`). Each alphabet's tables are built by the kernel from the rune store, and its kern records resolved over them as the control's build resolves them, so a rune or punctuation edit that would fail a control's kern stage fails here, in a gate that runs on such an edit; nothing else builds the kit's controls."""
    spec = spec_load.narrowed(store_spec, alphabet)
    assert spec.narrowed
    built, _digest = table_runs.build_tables(spec)
    _bare, _copies, ss10_copies = drawn_glyphs.mint_raw_glyphs(spec)
    resolution = kern.resolve(spec, built, drawn_glyphs.mint_cell_glyphs(spec, built[0]), ss10_copies)
    assert resolution.pairs


def test_every_row_names_known_gates_and_an_existing_patch_to_the_packages():
    """No effect file is a windows table's or its head's: both carry the stamp of the program's sources, which any patch to a package changes, so a fault that does nothing would pass for one its gate missed."""
    assert MANIFEST.rows
    home = fault_kit.MANIFEST.parent / "faults"
    assert sorted(home.iterdir()) == sorted(row.patch_file for row in MANIFEST.rows)
    for row in MANIFEST.rows:
        assert row.patch_file == home / f"{row.id}.patch"
        assert all(path.startswith(fault_kit.PROGRAM_HOMES) for path in row.patched_files), row.id
        assert row.patched_files, row.id
        assert set(row.gates) <= set(MANIFEST.gates), row.id
        assert not any("/windows-" in path for path in row.effect), row.id
    for gate in MANIFEST.gates.values():
        for module in gate.modules:
            assert fault_kit.module_files(fault_kit.ROOT, module), module


HUNK_HEADER = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _nearest_first(start: int, size: int) -> Iterator[int]:
    """The positions of an image of `size` lines from `start` outward, the later one first at each distance, in the order `git apply` tries them."""
    yield start
    for step in range(1, size + 1):
        if start + step <= size:
            yield start + step
        if start - step >= 0:
            yield start - step


def _misfits(patch_text: str, root: Path) -> list[str]:
    """Why `patch_text` does not apply to the files under `root`, as `git apply --check` decides it with its defaults, or nothing when it applies. Each hunk's body holds the lines its header counts, and its preimage, its context and removed lines, occurs line for line in the file as the earlier hunks left it, over no line an earlier hunk wrote: at the file's start when the hunk starts at its first line, at its end when the hunk has no trailing context, and otherwise searched outward from the line its new side names, nearest first. A header that creates, deletes or renames a file is reported, so the check never passes a patch it does not read."""
    lines = patch_text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    misfits: list[str] = []
    images: dict[str, tuple[list[str], list[bool]] | None] = {}
    path: str | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.startswith(
            ("--- ", "+++ ", "new file mode", "deleted file mode", "rename from", "copy from")
        ):
            name = line[len("--- a/") :].split("\t", 1)[0]
            if not line.startswith(("--- a/", "+++ b/")) or (line.startswith("+++ ") and name != path):
                misfits.append(f"{line}: not a header of a file the patch modifies in place")
                return misfits
            path = name
            continue
        header = HUNK_HEADER.match(line)
        if header is None:
            continue
        old_start, old_count, new_start, new_count = (
            int(number) if number is not None else 1 for number in header.groups()
        )
        kinds: list[str] = []
        before: list[str] = []
        after: list[str] = []
        while len(before) < old_count or len(after) < new_count:
            if index == len(lines):
                misfits.append(f"corrupt patch: the hunk at {path}:{old_start} ends early")
                return misfits
            body = lines[index]
            index += 1
            if body.startswith("\\"):
                continue
            kind, text = body[:1] or " ", body[1:]
            if kind not in " -+":
                misfits.append(f"corrupt patch: {body!r} in the hunk at {path}:{old_start}")
                return misfits
            kinds.append(kind)
            if kind != "+":
                before.append(text)
            if kind != "-":
                after.append(text)
        if path is None:
            misfits.append(f"corrupt patch: the hunk at line {old_start} names no file")
            return misfits
        if path not in images:
            try:
                source = (root / path).read_text(encoding="utf-8")
            except OSError as error:
                images[path] = None
                misfits.append(f"{path}: {error.strerror}")
            else:
                file_lines = source.split("\n")
                if file_lines[-1] == "":
                    file_lines.pop()
                images[path] = (file_lines, [False] * len(file_lines))
        held = images[path]
        if held is None:
            continue
        image, written = held
        at_start = old_start <= 1
        at_end = kinds[-1:] != [" "]
        found = next(
            (
                at
                for at in _nearest_first(min(max(new_start - 1, 0), len(image)), len(image))
                if (not at_start or at == 0)
                and (not at_end or at + len(before) == len(image))
                and image[at : at + len(before)] == before
                and not any(written[at : at + len(before)])
            ),
            None,
        )
        if found is None:
            images[path] = None
            misfits.append(f"patch failed: {path}:{old_start}")
        else:
            image[found : found + len(before)] = after
            written[found : found + len(before)] = [True] * len(after)
    return misfits


@pytest.mark.parametrize("row", MANIFEST.rows, ids=lambda row: row.id)
def test_every_rows_patch_applies_to_the_work_tree(row):
    """The kit applies each row's patch to its tree, a copy of this work tree, and reports a patch that does not apply as `stale-patch`, so the fault the row stands for goes unexercised; but the kit runs only by hand. This applies each row's patch to the work tree's files as `git apply --check` does (`_misfits`), so an edit that moves the lines a patch names fails here, in a gate that runs on that edit, and the patch is re-authored in the same change, by redoing the old patch's edit by hand and writing `git diff` over the row's patch file. It reads the patch and the files it patches in this process, where a spawned `git apply` would leave the test's inputs untraced, so the contracts lane reruns it on an edit to either."""
    assert _misfits(row.patch_file.read_text(encoding="utf-8"), fault_kit.ROOT) == []


def test_a_manifest_out_of_shape_is_refused(tmp_path):
    (tmp_path / "faults").mkdir()
    (tmp_path / "faults" / "01.patch").write_text(_header_patch("engine/kernel-blood/live.blood"))
    row = _fault_row("01", ["qsAh"])

    def parsed(row: dict, gate: dict):
        document = {
            "format": fault_kit.FORMAT,
            "gates": {"check": gate},
            "blood_parts": {
                "walk": {"entries": ["ams_kernel.walk"], "files": ["engine/kernel-blood/walk.blood"]}
            },
            "rows": [row],
        }
        return fault_kit.parse_manifest(document, tmp_path)

    gate = {**CHECK_GATES["check"], "blood": ["walk"]}
    held = parsed(row, gate)
    assert held.rows[0].patched_files == {"engine/kernel-blood/live.blood"} and held.rows[0].compiles
    assert held.gates["check"].blood == {
        "engine/kernel-blood/walk.blood",
        "engine/kernel-blood/package.blood",
        *fault_kit.BLOOD_WORKSPACE,
    }
    with pytest.raises(fault_kit.ManifestError, match="names no row of the manifest: 02"):
        fault_kit.select(held, "01,02", None, tmp_path)
    for wrong_row, wrong_gate in (
        ({**row, "patch": "faults/02.patch"}, gate),
        (row, {**gate, "blood": ["fold"]}),
        (row, {**gate, "kernel": "yes"}),
    ):
        with pytest.raises(fault_kit.ManifestError):
            parsed(wrong_row, wrong_gate)


@pytest.mark.parametrize(
    ("changed", "gates"),
    [
        (
            "engine/kernel-blood/fold.blood",
            {
                "enumeration",
                "fold",
                "re-settle",
                "string-replay",
                "witness",
                "set-table",
                "shipped-order",
                "conform",
                "deep-replay",
                "defects",
                "kern-inventory",
            },
        ),
        (
            "engine/package.lock",
            {
                "enumeration",
                "fold",
                "re-settle",
                "string-replay",
                "witness",
                "set-table",
                "shipped-order",
                "read-back",
                "conform",
                "deep-replay",
                "defects",
                "kern-inventory",
            },
        ),
        (
            "engine/build-blood/table_build.blood",
            {"enumeration", "fold", "re-settle", "string-replay", "witness", "set-table", "shipped-order"},
        ),
        (
            "engine/build-blood/table_gates.blood",
            {"string-replay", "witness", "set-table", "shipped-order", "conform"},
        ),
        ("engine/build-blood/emit_gsub.blood", {"shipped-order", "read-back", "defects", "kern-inventory"}),
        ("engine/build-blood/readback_gsub.blood", {"read-back"}),
        ("engine/sweep-blood/sweep_run.blood", {"conform"}),
        ("engine/build-blood/conform_gate.blood", {"conform"}),
        ("engine/build-blood/inventory_gate.blood", {"kern-inventory"}),
        ("engine/sweep-blood/check_inventory.blood", {"kern-inventory"}),
        ("engine/spec-blood/digests.blood", set()),
        ("engine/kernel-blood/fold_tests.blood", set()),
        ("engine/build-blood/explain.blood", set()),
        *(
            (
                source,
                {
                    "enumeration",
                    "fold",
                    "re-settle",
                    "string-replay",
                    "witness",
                    "set-table",
                    "shipped-order",
                    "read-back",
                    "defects",
                    "kern-inventory",
                },
            )
            for source in ("engine/build-blood/build_command.blood", "engine/build-blood/run_build.blood")
        ),
        ("engine/pipeline/run_build.py", set(MANIFEST.gates)),
    ],
)
def test_a_change_to_a_package_touches_the_gates_that_run_it(changed, gates):
    """Which gates a change touches, by the manifest's own parts."""
    assert fault_kit.touched_gates(MANIFEST, frozenset([changed]), REPO_ROOT) == gates


def test_a_snapshot_puts_the_programs_back(tmp_path):
    """A faulted binary is replaced by the control's as the build's output is, so the next row compiles only what its own patch changes."""
    root = tmp_path / "tree"
    (root / "engine" / "out").mkdir(parents=True)
    held = root / fault_kit.BLOOD_TARGET / "ams kernel"
    held.parent.mkdir(parents=True)
    held.write_text("clean")
    slot = tmp_path / "tree-slot"
    fault_kit.take_snapshot(root, slot, {})
    held.write_text("faulted")
    (root / "engine" / "out" / "stray").write_text("faulted")
    fault_kit.restore_out(root, slot)
    assert held.read_text() == "clean"
    assert not (root / "engine" / "out" / "stray").exists()


def test_the_tree_takes_the_programs_whose_sources_it_holds(tmp_path):
    """The HarfBuzz source and library come over with the program when the tree's sources build it, the HarfBuzz home again whenever the stamp of its tree or of its library moves. Neither a binary another edit's sources built nor a compiler store in the checkout's workspace comes over: the compiler ignores a store there, since it keeps each workspace's store in the user's cache. Nothing of what comes over dirties the tree, by the repository's own ignore files."""
    source = tmp_path / "main"
    source.mkdir()
    _git(source, "init", "-q")
    _git(source, "config", "core.excludesFile", os.devnull)
    files = {
        relative: (REPO_ROOT / relative).read_text()
        for relative in (
            ".gitignore",
            "engine/.gitignore",
            "engine/sweep-blood/.gitignore",
            "engine/package.lock",
        )
    }
    files |= {f"engine/{package}/main.blood": f"{package}\n" for package in blood_build.PACKAGES}
    _commit(source, files, "start")
    home = source / blood_harfbuzz.PACKAGE_HOME
    library = home / blood_harfbuzz.LIB_DIR
    for path, text in (
        (home / harfbuzz_source.STAMP_NAME, "stamp\n"),
        (library / blood_harfbuzz.ARCHIVE_STAMP_NAME, "library\n"),
        (source / blood_build.WORKSPACE / ".blood" / "store-main" / "objects", "store"),
    ):
        path.parent.mkdir(parents=True)
        path.write_text(text)
    target = source / fault_kit.BLOOD_TARGET
    target.mkdir(parents=True, exist_ok=True)
    built = target / blood_build.PROGRAM
    built.write_text("built")
    build_record.record_path(built).write_text(
        build_record.record_text(built, blood_build.sources_digest(source))
    )
    root = source / "var" / "perf" / "kit"
    store = source / "var" / "perf" / "controls"
    fault_kit.prepare_tree(source, root, store)
    assert _git(root, "status", "--porcelain") == ""
    assert (root / blood_harfbuzz.PACKAGE_HOME / harfbuzz_source.STAMP_NAME).read_text() == "stamp\n"
    kept = root / blood_harfbuzz.PACKAGE_HOME / blood_harfbuzz.LIB_DIR / blood_harfbuzz.ARCHIVE_STAMP_NAME
    assert kept.read_text() == "library\n"
    assert not (root / blood_build.WORKSPACE / ".blood").exists()
    warm = root / fault_kit.BLOOD_TARGET / blood_build.PROGRAM
    assert build_record.current(warm, build_record.record_path(warm), blood_build.sources_digest(root))

    warm.write_text("left faulted")
    (home / harfbuzz_source.STAMP_NAME).write_text("another\n")
    fault_kit.prepare_tree(source, root, store)
    assert warm.read_text() == "built"
    assert (root / blood_harfbuzz.PACKAGE_HOME / harfbuzz_source.STAMP_NAME).read_text() == "another\n"

    (library / blood_harfbuzz.ARCHIVE_STAMP_NAME).write_text("recompiled\n")
    (library / "libharfbuzz_ams.a").write_text("the new library")
    fault_kit.prepare_tree(source, root, store)
    assert kept.read_text() == "recompiled\n"
    assert (kept.parent / "libharfbuzz_ams.a").read_text() == "the new library"
    (library / blood_harfbuzz.ARCHIVE_STAMP_NAME).unlink()
    fault_kit.prepare_tree(source, root, store)
    assert kept.read_text() == "recompiled\n"


TWENTY_LINES = "".join(f"line {number}\n" for number in range(1, 21))


@pytest.mark.parametrize(
    ("line", "edit", "applies"),
    [
        (10, "none", True),
        (10, "two lines above", True),
        (10, "its context edited", False),
        (1, "a line above", False),
        (20, "a line below", False),
    ],
)
def test_the_patch_check_decides_as_git_apply_does(tmp_path, line, edit, applies):
    """`_misfits` stands in for `git apply --check`, so each case asks both: a hunk applies where its preimage moved, not where its context changed, and a hunk at the file's first line, or with no trailing context, only at the file's start or end."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, {"text.txt": TWENTY_LINES}, "start")
    patch = _fault_patch(repo, "text.txt", TWENTY_LINES.replace(f"line {line}\n", f"line {line} changed\n"))
    moved = {
        "none": TWENTY_LINES,
        "two lines above": "above\n" * 2 + TWENTY_LINES,
        "its context edited": TWENTY_LINES.replace("line 8\n", "line eight\n"),
        "a line above": "above\n" + TWENTY_LINES,
        "a line below": TWENTY_LINES + "below\n",
    }[edit]
    (repo / "text.txt").write_text(moved)
    (tmp_path / "row.patch").write_text(patch)
    checked = subprocess.run(
        ["git", "-C", str(repo), "apply", "--check", str(tmp_path / "row.patch")],
        capture_output=True,
        text=True,
    )
    assert (checked.returncode == 0, _misfits(patch, repo) == []) == (applies, applies), checked.stderr


PARENT = os.getppid()
SIBLING = 99_999
STALL = """import os
import subprocess
import sys
import time
from pathlib import Path

out = Path("engine/out/build")
out.mkdir(parents=True, exist_ok=True)
(out / "effect.txt").write_text("clean\\n")
if "FAULT = True" in Path("engine/pipeline/gate.py").read_text():
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    pids = Path(sys.argv[1])
    staged = pids.with_suffix(".staged")
    staged.write_text(f"{os.getpid()} {grandchild.pid}")
    staged.rename(pids)
    time.sleep(30)
"""


def _reading(
    members: list[Member],
    logical: int,
    *,
    device: bool,
    check: str | None = None,
    swap: int = 0,
    linux: bool = False,
) -> WriteReading:
    """A reading of coalition 7 by this process, whose logical writes are `logical`, with the device's and swap's counters only when `device` asks for them, as `write_meter.read` takes one; with `linux`, of cgroup 7, whose ledger has credited `logical` bytes written and a tenth of a byte in ten cancelled."""
    usage = dict.fromkeys(write_meter._COALITION_FIELDS, 0) | {
        "tasks_started": 10,
        "logical_immediate_writes": logical,
    }
    if linux:
        usage = {
            "write_bytes": logical + logical // 10,
            "cancelled_write_bytes": logical // 10,
            "processes": len(members),
        }
    now = time.monotonic()
    return WriteReading(
        os.getpid(),
        now,
        time.time(),
        7,
        usage,
        tuple(members),
        check,
        None,
        logical if device else None,
        swap if device else None,
    )


def _kit() -> list[Member]:
    """The kit and the parent it runs under."""
    return [Member(os.getpid(), PARENT, 0.0, 0), Member(PARENT, 1, 0.0, 0)]


@pytest.mark.parametrize("basis", ["shared", "device"])
def test_the_gate_refuses_a_run_whose_first_reading_is_not_in_the_own_basis(tmp_path, basis):
    """A sibling under the kit's parent, as the sleep-assertion child `caffeinate` forks is beside a kit under `uv run`, puts the reading in the shared basis; a failed self-check puts it in the device basis."""
    repo, head = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo)
    members = [*_kit(), Member(SIBLING, PARENT, 0.0, 0)] if basis == "shared" else _kit()
    check = "the scan did not find the reader in its own coalition" if basis == "device" else None
    status, report = _run(
        tmp_path, manifest, repo, meter=lambda device: _reading(members, 0, device=device, check=check)
    )
    assert status == 2
    assert f"in the {basis} basis" in report["refused"]
    assert (report["control"], report["rows"], report["writes"]) == ([], [], None)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""


def test_a_gated_run_records_its_writes_with_swap_beside_the_cap_and_never_in_it(tmp_path):
    repo, _ = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo)
    asked: list[bool] = []

    def meter(device: bool) -> WriteReading:
        later = bool(asked)
        asked.append(device)
        return _reading(_kit(), 1_000_000 if later else 0, device=device, swap=5_000_000_000 if later else 0)

    handler = signal.getsignal(fault_kit.GATE_SIGNAL)
    status, report = _run(tmp_path, manifest, repo, meter=meter)
    assert status == 0
    assert [row["result"] for row in report["rows"]] == ["caught"]
    writes = report["writes"]
    assert (writes["basis"], writes["bytes"], writes["swap_bytes"], writes["stopped"]) == (
        "own",
        1_000_000,
        5_000_000_000,
        None,
    )
    assert (writes["cap_bytes"], writes["watermark_bytes"]) == (
        fault_kit.WRITE_CAP_BYTES,
        fault_kit.WRITE_WATERMARK_BYTES,
    )
    assert asked[0] and asked[-1] and not any(asked[1:-1])
    assert writes["polls"] == len(asked) - 2
    assert signal.getsignal(fault_kit.GATE_SIGNAL) == handler


def test_a_gated_run_reads_a_linux_cgroups_ledger_as_it_reads_a_coalition(tmp_path):
    """The gate is the same on both platforms: a Linux reading's figure is its ledger's written less cancelled, in the own basis when the group holds only the kit and its parent."""
    repo, _ = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo)
    asked: list[bool] = []

    def meter(device: bool) -> WriteReading:
        later = bool(asked)
        asked.append(device)
        return _reading(_kit(), 2_000_000 if later else 1_000_000, device=device, linux=True)

    status, report = _run(tmp_path, manifest, repo, meter=meter)
    assert status == 0
    writes = report["writes"]
    assert (writes["basis"], writes["bytes"], writes["diskio_bytes"], writes["stopped"]) == (
        "own",
        1_000_000,
        None,
        None,
    )


def test_a_refusal_names_the_job_that_gives_the_kit_a_group_of_its_own_on_each_platform(tmp_path):
    repo, _ = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo)
    members = [*_kit(), Member(SIBLING, PARENT, 0.0, 0)]
    _, report = _run(
        tmp_path, manifest, repo, meter=lambda device: _reading(members, 0, device=device, linux=True)
    )
    assert (
        "a launchd job's coalition on macOS and a systemd user service's cgroup on Linux" in report["refused"]
    )


def test_off_darwin_a_mirror_rewrites_only_what_differs_and_deletes_what_the_source_lacks(
    tmp_path, monkeypatch
):
    """A file whose size, mode and mtime match its source's is kept as it is, inode and all; a changed file, a file where the source has a directory, a directory where it has a file, and a changed symlink are replaced; what the source lacks is deleted."""
    monkeypatch.setattr(fault_kit.sys, "platform", "linux")
    source, target = tmp_path / "source", tmp_path / "target"
    for tree in (source, target):
        (tree / "nested").mkdir(parents=True)
    (source / "same.bin").write_bytes(b"same")
    shutil.copy2(source / "same.bin", target / "same.bin")
    (source / "changed.bin").write_bytes(b"new")
    (target / "changed.bin").write_bytes(b"old")
    written = (source / "changed.bin").stat().st_mtime_ns
    os.utime(target / "changed.bin", ns=(written, written - 2_000_000_000))
    (source / "nested" / "deep.txt").write_text("deep\n")
    (source / "was-a-file").mkdir()
    (source / "was-a-file" / "inside.txt").write_text("inside\n")
    (target / "was-a-file").write_text("a file\n")
    (source / "was-a-dir").write_text("now a file\n")
    (target / "was-a-dir").mkdir()
    (target / "was-a-dir" / "stale.txt").write_text("stale\n")
    (source / "link").symlink_to("same.bin")
    (target / "link").symlink_to("changed.bin")
    (target / "extra.txt").write_text("extra\n")
    (target / "extra-dir").mkdir()
    (target / "extra-dir" / "x").write_text("x\n")
    kept = (target / "same.bin").stat().st_ino

    fault_kit.mirror_tree(source, target)

    def listing(tree: Path) -> list[tuple[str, str]]:
        return sorted(
            (
                path.relative_to(tree).as_posix(),
                os.readlink(path) if path.is_symlink() else path.read_text() if path.is_file() else "/",
            )
            for path in tree.rglob("*")
        )

    assert listing(target) == listing(source)
    assert (target / "same.bin").stat().st_ino == kept
    assert (target / "changed.bin").stat().st_mtime_ns == (source / "changed.bin").stat().st_mtime_ns
    fault_kit.mirror_tree(source, tmp_path / "fresh")
    assert listing(tmp_path / "fresh") == listing(source)


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_the_gate_stops_and_kills_every_member_but_the_kit_and_its_parent_at_the_watermark(
    tmp_path, monkeypatch
):
    """The stub step starts a grandchild in a session of its own, outside the step's process group, and stalls; once both have written their pids, the synthetic coalition holds them and its writes pass the watermark. The gate's signals reach only the stub's two processes, so a fault in the gate cannot signal this test's parent."""
    repo, _ = _clone(tmp_path)
    head = _commit(repo, {"stall.py": STALL}, "stall")
    pids = tmp_path / "stub.pids"
    manifest = _fault_manifest(tmp_path, repo, [sys.executable, "stall.py", str(pids)])

    def started() -> list[int]:
        return [int(pid) for pid in pids.read_text().split()] if pids.exists() else []

    def meter(device: bool) -> WriteReading:
        stub = started()
        members = _kit()
        if stub:
            members += [Member(stub[0], os.getpid(), 0.0, 0), Member(stub[1], stub[0], 0.0, 0)]
        return _reading(members, fault_kit.WRITE_WATERMARK_BYTES + 1 if stub else 0, device=device)

    sent: list[tuple[int, int]] = []
    send = fault_kit._send

    def recorded(pid: int, signum: int) -> None:
        sent.append((pid, signum))
        if pid in started():
            send(pid, signum)

    monkeypatch.setattr(fault_kit, "_send", recorded)
    status, report = _run(tmp_path, manifest, repo, meter=meter)
    stub, grandchild = started()
    assert status == fault_kit.WRITE_CAP_STATUS
    assert "watermark" in report["error"] and report["rows"] == []
    assert report["left"] == [row.id for row in manifest.rows]
    stopped = report["writes"]["stopped"]
    assert sorted(member["pid"] for member in stopped["members"]) == sorted([stub, grandchild])
    assert stopped["bytes"] > fault_kit.WRITE_WATERMARK_BYTES
    for pid in (stub, grandchild):
        assert [signum for target, signum in sent if target == pid] == [signal.SIGSTOP, signal.SIGKILL]
    assert {target for target, _ in sent} == {stub, grandchild}
    assert _gone(grandchild)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / "engine" / "out" / "build" / "effect.txt").read_text() == "clean\n"


def test_a_poll_that_fails_stops_the_run(tmp_path):
    repo, head = _clone(tmp_path)
    manifest = _fault_manifest(tmp_path, repo, [sys.executable, "-c", "import time; time.sleep(30)"])

    def meter(device: bool) -> WriteReading:
        if not device:
            raise OSError("the coalition cannot be read")
        return _reading(_kit(), 0, device=device)

    status, report = _run(tmp_path, manifest, repo, meter=meter)
    assert status == fault_kit.WRITE_CAP_STATUS
    assert "poll failed" in report["error"]
    assert report["writes"]["failure"] == "OSError: the coalition cannot be read"
    assert report["writes"]["stopped"] is None
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""
