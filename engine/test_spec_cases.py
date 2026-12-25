"""Tests of the writer of the spec loader's case answers (`engine/tools/spec_cases.py`): which folders it refuses, what it reports, and the line a new case gets. The writing test is a stand-in, so none of it needs `blood`; `engine/spec-blood/case_tests.blood` holds what that test writes to the checked-in answers."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from engine.tools import blood_build, blood_harfbuzz, spec_cases

REPO_ROOT = Path(__file__).resolve().parents[1]
CRATE_CASES = REPO_ROOT / "engine" / "spec-rs" / "tests" / "cases"
TESTS = """/// The name of every case, one a line.
priv const CASE_NAMES: str = \"\"\"
    a_case
    c_case
    \"\"\"

priv fn after() {}
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A checkout with two answered cases, both of them listed."""
    for name in ("a_case", "c_case"):
        _case(tmp_path, name)
        (tmp_path / spec_cases.CASES / name / spec_cases.ANSWER).write_text("old\n")
    (tmp_path / spec_cases.TESTS).write_text(TESTS)
    return tmp_path


def _case(root: Path, name: str, omissions: str = "false") -> Path:
    folder = root / spec_cases.CASES / name
    (folder / "runes").mkdir(parents=True)
    (folder / "runes" / "qsIt.yaml").write_text("rune: qsIt\n")
    (folder / "script.yaml").write_text("families: {}\n")
    (folder / "case.json").write_text(f'{{"test": "a test", "omissions": {omissions}}}\n')
    return folder


@pytest.fixture
def written(monkeypatch) -> list[list[str]]:
    """The names each run of the writing test was given, a run that answers every case but `a_case` anew."""
    runs: list[list[str]] = []

    def run(root, names):
        runs.append(list(names))
        for name in names:
            (root / spec_cases.CASES / name / spec_cases.ANSWER).write_text(
                "old\n" if name == "a_case" else "new\n"
            )

    monkeypatch.setattr(spec_cases, "_run_writer", run)
    return runs


def test_every_case_is_written_and_each_answer_that_moved_is_named(root, written):
    (root / spec_cases.CASES / ".DS_Store").write_text("")
    assert spec_cases.write(root, []) == [
        "changed: engine/spec-blood/fixtures/cases/c_case/expected.json",
        "cases answered: 2",
    ]
    assert written == [["a_case", "c_case"]]
    assert (root / spec_cases.TESTS).read_text() == TESTS


def test_a_new_case_is_answered_and_listed_in_its_place(root, written):
    _case(root, "b_case")
    assert spec_cases.write(root, ["b_case"]) == [
        "new: engine/spec-blood/fixtures/cases/b_case/expected.json",
        "listed in engine/spec-blood/case_tests.blood: b_case",
        "cases answered: 1",
    ]
    assert written == [["b_case"]]
    assert (root / spec_cases.TESTS).read_text() == TESTS.replace("    c_case\n", "    b_case\n    c_case\n")


@pytest.mark.parametrize(
    ("omissions", "taken", "missing"),
    [
        ("false", "case.json", 'a case.json whose "omissions" is true or false'),
        ("1", None, 'a case.json whose "omissions" is true or false'),
        ("false", "script.yaml", "script.yaml"),
        ("false", "runes/qsIt.yaml", "a rune file in runes/"),
        ("true", None, "ligature-omissions.yaml"),
    ],
)
def test_a_folder_that_lacks_a_file_stops_the_command_before_it_writes(
    root, written, omissions, taken, missing
):
    folder = _case(root, "b_case", omissions)
    if taken is not None:
        (folder / taken).unlink()
    with pytest.raises(spec_cases.CaseError, match="b_case lacks") as raised:
        spec_cases.write(root, [])
    assert str(raised.value).splitlines() == [
        f"{spec_cases.CASES}/b_case lacks {missing}",
        "nothing is written",
    ]
    assert written == []


@pytest.mark.parametrize("name", ["no_such_case", "C_case", "../cases/a_case", ""])
def test_a_name_that_is_no_cases_folder_is_refused(root, written, name):
    with pytest.raises(spec_cases.CaseError, match="nothing is written"):
        spec_cases.write(root, ["a_case", name])
    assert written == []


def test_the_writing_test_is_run_by_name_with_the_cases_in_its_variable(root, monkeypatch):
    """The names the command shares with the Blood source are the ones that stand there."""
    source = (REPO_ROOT / spec_cases.TESTS).read_text(encoding="utf-8")
    assert f'\ntest "{spec_cases.TEST}" {{' in source
    assert f'WRITTEN_VARIABLE: str = "{spec_cases.VARIABLE}"' in source
    assert spec_cases._LISTED.search(source)
    ran = []
    status = 0

    def run(command, **options):
        ran.append((command, options["cwd"], options["env"][spec_cases.VARIABLE]))
        return subprocess.CompletedProcess(command, status, "what it said\n")

    monkeypatch.setattr(blood_build, "find_compiler", lambda root: "blood")
    monkeypatch.setattr(blood_build, "pinned_version", lambda root: "0.0.1")
    monkeypatch.setattr(blood_build, "_ensure_packages", lambda command, root: None)
    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", lambda root: None)
    monkeypatch.setattr(spec_cases.subprocess, "run", run)
    spec_cases._run_writer(root, ["a_case", "c_case"])
    assert ran == [
        (["blood", "test", "--exact", "-k", spec_cases.TEST], root / spec_cases.PACKAGE, "a_case\nc_case")
    ]
    for status, outcome in ((1, "failed: some answers may be"), (2, "did not run: nothing is")):
        with pytest.raises(spec_cases.CaseError, match=f"what it said\nthe writing test {outcome} written"):
            spec_cases._run_writer(root, ["a_case"])


@pytest.mark.skipif(not CRATE_CASES.is_dir(), reason="the crate and its copy of the cases are gone")
def test_the_crates_copy_of_the_cases_is_the_packages():
    """The Rust loader's tests read `engine/spec-rs/tests/cases/`, so a case is changed in both places."""
    crate, package = (
        {
            path.relative_to(home).as_posix(): path.read_bytes()
            for path in home.rglob("*")
            if path.is_file() and not path.name.startswith(".")
        }
        for home in (CRATE_CASES, REPO_ROOT / spec_cases.CASES)
    )
    differing = sorted(name for name in crate.keys() | package.keys() if crate.get(name) != package.get(name))
    assert differing == []
