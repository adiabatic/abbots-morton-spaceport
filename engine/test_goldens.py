"""Tests of the writer of the Blood packages' goldens (`engine/tools/goldens.py`): what it makes of what the tests leave, that it writes nothing unless every one of them passed, and what it reports. The test runs are stand-ins, so none of it needs `blood`."""

from __future__ import annotations

import gzip
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from engine.tools import blood_build, blood_harfbuzz, goldens

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = "build-blood/fixtures"
CASES = f"{FIXTURES}/some/cases.json"
WHOLE = f"{FIXTURES}/some/summary.json"
PACKED = f"{FIXTURES}/some/answer.json.gz"
SUMMARY = '{\n  "pass": true,\n  "count": 0,\n  "name": "·Tea"\n}\n'
LISTED = """{"a group":[
{"name":"one","files":{"r":[[1,"a","b"]]},"refused":"no"},
{"name":"two","summary":[[4,"\\"pass\\": true,","\\"pass\\": false,"]]}
]}
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A checkout with a group of one test file, a golden, a packed one and a file of cases."""
    tests = tmp_path / "engine" / "build-blood" / "some_tests.blood"
    tests.parent.mkdir(parents=True)
    tests.write_text(
        '@tag("golden", "golden-some")\ntest "a" {}\n@tag("golden", "golden-other")\ntest "b" {}\n@tag("golden", "golden-some")\ntest "c" {}\n'
    )
    for file, data in (
        (CASES, LISTED.encode()),
        (WHOLE, SUMMARY.encode()),
        (PACKED, gzip.compress(b"{}\n", mtime=0)),
    ):
        path = tmp_path / "engine" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return tmp_path


@pytest.fixture
def runs(monkeypatch) -> dict[str, Any]:
    """What the stand-in for the test runs leaves and which of its two runs fails, with the folders it was given."""
    said: dict[str, Any] = {"left": [], "fails": None, "folders": []}

    def run(root, names, folder):
        said["folders"].append(folder)
        if folder is not None:
            for number, item in enumerate(said["left"]):
                (folder / f"{number}.json").write_text(json.dumps(item))
        if said["fails"] == ("writing" if folder is not None else "holding"):
            raise goldens.GoldenError("test c failed")

    monkeypatch.setattr(goldens, "run_tests", run)
    return said


def _held(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


def test_a_group_is_the_files_whose_tests_carry_its_tag(root):
    assert goldens.groups(root) == {
        "mini-build": ["engine/test_after_tables_cli.py"],
        "other": ["engine/build-blood/some_tests.blood"],
        "some": ["engine/build-blood/some_tests.blood"],
        "whole-read-backs": ["engine/test_program_runs_readback.py"],
    }


def test_the_checked_in_groups_have_their_tests():
    held = goldens.groups(REPO_ROOT)
    assert {"emit", "readback", "check-sets", "kern-inventory", "sweep-facts"} <= set(held)
    for path in (REPO_ROOT / "engine").glob("*-blood/*_tests.blood"):
        text = path.read_text(encoding="utf-8")
        assert text.count('"golden-') == len(goldens._TAGGED.findall(text)), path.name
    for test in goldens.PYTHON_GROUPS.values():
        file, name = test.split("::")
        assert f"def {name}(" in (REPO_ROOT / file).read_text()


def test_only_a_golden_that_is_another_is_written_and_named(root, runs):
    new = f"{FIXTURES}/some/new.json"
    runs["left"] = [
        {"file": WHOLE, "text": SUMMARY},
        {"file": PACKED, "text": '{"a": 1}\n'},
        {"file": new, "text": "new\n"},
    ]
    before = _held(root)
    assert goldens.write(root, ["some"]) == [
        f"changed: engine/{PACKED}",
        f"new: engine/{new}",
        "files held: 3; new, changed or removed: 2",
    ]
    after = _held(root)
    assert (
        gzip.decompress(after.pop(f"engine/{PACKED}")) == b'{"a": 1}\n'
        and after.pop(f"engine/{new}") == b"new\n"
    )
    assert after == {name: data for name, data in before.items() if name in after}
    assert [folder is None for folder in runs["folders"]] == [False, True]
    assert goldens.write(root, ["some"]) == ["files held: 3; new, changed or removed: 0"]


def test_a_golden_that_no_test_left_is_removed_from_a_folder_of_goldens_alone(root, runs):
    kept, gone, elsewhere = (
        f"{FIXTURES}/{name}" for name in ("a/golden/b/kept", "a/golden/c/gone", "b/golden/kept")
    )
    for file in (kept, gone, elsewhere):
        (root / "engine" / file).parent.mkdir(parents=True)
        (root / "engine" / file).write_text("held")
    runs["left"] = [{"file": kept, "text": "held"}, {"file": WHOLE, "text": SUMMARY}]
    before = _held(root)
    runs["fails"] = "writing"
    with pytest.raises(goldens.GoldenError):
        goldens.write(root, ["some"])
    assert _held(root) == before
    runs["fails"] = None
    assert goldens.write(root, ["some"]) == [
        f"removed: engine/{gone}",
        "files held: 2; new, changed or removed: 1",
    ]
    assert before.keys() - _held(root).keys() == {f"engine/{gone}"}


def test_an_answer_among_inputs_moves_its_case_alone(root):
    def made(*items: dict[str, Any]) -> str | None:
        return goldens.texts(root, items)[CASES]

    one, two = (
        {"file": CASES, "at": ["a group", "0"]},
        {"file": CASES, "at": ["a group", "1"]},
    )
    assert (
        made(
            {**one, "set": {"refused": "no"}, "without": ["summary"]},
            {**two, "set": {}, "without": ["refused"]},
        )
        == LISTED
    )
    assert made({**one, "set": {"refused": "·It"}, "without": []}) == LISTED.replace('"no"', '"·It"')
    edits = {**two, "edits": "summary", "base": WHOLE}
    said = SUMMARY.replace("true", "false")
    # Edits that say the same stand as they are.
    assert made({**edits, "text": said}) == LISTED
    assert made({**edits, "text": SUMMARY}) == LISTED.replace(
        ',"summary":[[4,"\\"pass\\": true,","\\"pass\\": false,"]]', ""
    )
    other = made({**edits, "text": said.replace("0", "1")})
    assert other is not None and other != LISTED
    assert goldens.edited(SUMMARY, json.loads(other)["a group"][1]["summary"]) == said.replace("0", "1")
    # The edits are of the golden that is written with them.
    moved = SUMMARY.replace("pass", "passes")
    both = goldens.texts(
        root,
        [
            {**edits, "text": moved.replace("true", "false")},
            {"file": WHOLE, "text": moved},
        ],
    )
    held = json.loads(both[CASES] or "")["a group"][1]["summary"]
    assert (
        goldens.edited(moved, held) == moved.replace("true", "false")
        and goldens.edited(SUMMARY, held) is None
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        SUMMARY,
        SUMMARY.replace("·Tea", "·Tea, ·It [é]"),
        SUMMARY + "more",
        SUMMARY[9:],
    ],
)
def test_edits_make_the_text_they_were_made_for(text):
    assert goldens.edited(SUMMARY, goldens.edits_of(SUMMARY, text)) == text


@pytest.mark.parametrize("damage", ["", '{"a group": [', '{"a group": []}', "[]"])
def test_a_file_of_cases_that_is_gone_or_damaged_is_not_made_anew(root, damage):
    path = root / "engine" / CASES
    path.write_text(damage)
    items = [{"file": CASES, "at": ["a group", "0"], "set": {}, "without": []}]
    with pytest.raises(goldens.GoldenError, match="restore it with git|each case on a line of its own"):
        goldens.texts(root, items)
    path.unlink()
    with pytest.raises(goldens.GoldenError, match="restore it with git"):
        goldens.texts(root, items)


@pytest.mark.parametrize(
    "file",
    [
        "build-blood/emit.blood",
        "kernel-blood/tests/golden/a",
        f"{FIXTURES}/../emit.blood",
        "/a",
    ],
)
def test_a_golden_outside_the_packages_fixtures_is_refused(root, file):
    with pytest.raises(goldens.GoldenError, match="is no place for a golden"):
        goldens.texts(root, [{"file": file, "text": ""}])


def test_a_failed_run_or_one_that_leaves_nothing_writes_nothing(root, runs):
    before = _held(root)
    with pytest.raises(goldens.GoldenError, match="left no golden: nothing is written"):
        goldens.write(root, ["some"])
    runs["left"] = [{"file": WHOLE, "text": "another"}]
    runs["fails"] = "writing"
    with pytest.raises(goldens.GoldenError, match="test c failed\n.*nothing is written"):
        goldens.write(root, ["some"])
    with pytest.raises(
        goldens.GoldenError,
        match="no group none: the groups are mini-build, other, some, whole-read-backs",
    ):
        goldens.write(root, ["some", "none"])
    assert _held(root) == before


def test_a_test_that_fails_with_the_written_goldens_is_no_success(root, runs):
    runs["left"] = [{"file": WHOLE, "text": "another"}]
    runs["fails"] = "holding"
    with pytest.raises(
        goldens.GoldenError,
        match=f"test c failed\nchanged: engine/{WHOLE}\nthe goldens are written, and a test fails",
    ):
        goldens.write(root, ["some"])
    assert (root / "engine" / WHOLE).read_text() == "another"


def test_a_python_test_leaves_its_golden_only_where_it_is_asked(tmp_path, monkeypatch):
    monkeypatch.setenv(goldens.VARIABLE, str(tmp_path))
    assert not goldens.leave(None, WHOLE, "a")
    assert goldens.leave(str(tmp_path), WHOLE, "a")
    assert [json.loads(path.read_text()) for path in tmp_path.iterdir()] == [{"file": WHOLE, "text": "a"}]


def test_every_file_of_cases_is_in_a_form_the_tool_writes():
    home = REPO_ROOT / "engine" / "build-blood"
    named: set[str] = set()
    for path in home.glob(f"*{blood_build.TEST_SUFFIX}"):
        text = path.read_text(encoding="utf-8")
        constants = dict(re.findall(r'^priv const (\w+): str = "([^"]*)"', text, re.MULTILINE))
        for file in re.findall(r'leave_(?:members|edits)\("([^"]+)"', text):
            named.add(
                re.sub(
                    r"\$(\w+)",
                    lambda found, held=constants: held.get(found[1], "fixtures/check-sets"),
                    file,
                )
            )
    assert len(named) > 5
    for file in sorted(named):
        text = goldens._unpacked(home / file)
        assert text is not None, file
        goldens._is_by_line(file, text)


def test_the_blood_helpers_read_the_variable_the_tool_sets():
    for package in ("build-blood", "sweep-blood"):
        helper = (REPO_ROOT / "engine" / package / "golden_files_tests.blood").read_text(encoding="utf-8")
        assert f'LEFT_VARIABLE: str = "{goldens.VARIABLE}"' in helper


def test_a_run_is_the_tagged_tests_uncached_in_blood(root, monkeypatch, tmp_path_factory):
    ran: list[tuple[list[str], str | None]] = []

    def run(command, *, cwd, env, **_):
        ran.append((command[1:], env.get(goldens.VARIABLE)))
        assert command[0] != "blood" or env["BLOOD_NO_VERDICT_CACHE"] == "1"
        return subprocess.CompletedProcess(command, int("golden-other" in command), "what it said\n")

    monkeypatch.setattr(goldens.subprocess, "run", run)
    monkeypatch.setattr(blood_build, "find_compiler", lambda root: "blood")
    monkeypatch.setattr(blood_build, "pinned_version", lambda root: "0.0.0")
    monkeypatch.setattr(blood_build, "_ensure_packages", lambda command, root: None)
    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", lambda root: None)
    folder = tmp_path_factory.mktemp("left")
    for given in (folder, None):
        goldens.run_tests(root, ["mini-build", "some"], given)
        left = None if given is None else str(given)
        leaving = [] if given is None else [f"--leave-goldens={given}"]
        assert ran == [
            (["test", "--all-reaching", "--tag", "golden-some"], left),
            (["-m", "pytest", "-q", *leaving, goldens.PYTHON_GROUPS["mini-build"]], left),
        ]
        ran.clear()
    goldens.run_tests(root, list(goldens.groups(root)), None)
    (blood, _), _python = ran
    assert blood == ["test", "--all-reaching", "--tag", "golden"]
    ran.clear()
    monkeypatch.setitem(goldens.PYTHON_GROUPS, "some", "engine/test_some.py::test_some")
    goldens.run_tests(root, ["some"], folder)
    assert ran == [
        (["test", "--all-reaching", "--tag", "golden-some"], str(folder)),
        (["-m", "pytest", "-q", f"--leave-goldens={folder}", "engine/test_some.py::test_some"], str(folder)),
    ], "a group with Blood tests and a Python test runs both"
    with pytest.raises(goldens.GoldenError, match="^what it said$"):
        goldens.run_tests(root, ["other"], folder)
