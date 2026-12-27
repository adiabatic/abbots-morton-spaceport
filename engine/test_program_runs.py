"""Tests for the reader of the programs' runs, `engine/fixtures/program_runs.py`: a case folder's named edits of its base, the files a run lays and where, what it makes through its caller, the kept cases read as runs, and the refusals of a case that cannot be read."""

import gzip
import json
import os

import pytest

from engine.fixtures import program_runs


def write_case(folder, runs, base):
    for name, text in base.items():
        (folder / "base" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "base" / name).write_text(text, encoding="utf-8")
    (folder / "runs.json").write_text(json.dumps(runs), encoding="utf-8")


BASE = {
    "request.json": json.dumps({"format": 2, "out": "@AT@/out.otf", "keep": [1, 2]}),
    "letters.yaml": "advance: 5\nheight: 7\n",
    "tool": "#!/bin/sh\nexit 0\n",
}


def test_a_case_lays_its_base_with_each_runs_named_edits(tmp_path):
    case = tmp_path / "rules"
    write_case(
        case,
        [
            {
                "name": "a format of 3 is refused",
                "program": "ams-build",
                "set": [
                    {"file": "request.json", "path": ["format"], "value": 3},
                    {"file": "request.json", "path": ["keep", 0]},
                ],
                "replace": [{"file": "letters.yaml", "old": "advance: 5", "new": "advance: 5.5"}],
                "files": {"extra.yaml": "at @AT@\n"},
                "made": {"base.otf": "compile:gold/R.otf"},
                "arguments": ["compile", "@AT@/request.json"],
                "expect": {"status": 1, "refused": "its format is 3"},
            },
            {
                "name": "and again",
                "program": "ams-build",
                "goes_on": True,
                "replace": [{"file": "letters.yaml", "old": "height: 7", "new": "height: 8"}],
            },
        ],
        BASE,
    )
    first, second = program_runs.read_case(case)
    assert first.name == "rules/a format of 3 is refused" and first.case == "rules"
    assert first.program == "ams-build"
    assert first.arguments == ("compile", "@AT@/request.json")
    assert (first.input, first.goes_on) == ("", False)
    assert json.loads(first.files["request.json"]) == {"format": 3, "out": "@AT@/out.otf", "keep": [2]}
    assert first.files["letters.yaml"] == b"advance: 5.5\nheight: 7\n"
    assert first.files["extra.yaml"] == b"at @AT@\n"
    assert first.made == {"base.otf": "compile:gold/R.otf"}
    assert first.expect == {"status": 1, "refused": "its format is 3"}
    assert first.executable == {"tool"}
    assert second.goes_on
    assert second.files == {"letters.yaml": b"advance: 5\nheight: 8\n"}

    at = tmp_path / "at"
    asked = []
    program_runs.lay(first, at, lambda made: asked.append(made) or b"font")
    assert asked == ["compile:gold/R.otf"]
    assert (at / "extra.yaml").read_text() == f"at {at}\n"
    assert json.loads((at / "request.json").read_text())["out"] == f"{at}/out.otf"
    assert (at / "base.otf").read_bytes() == b"font"
    assert os.access(at / "tool", os.X_OK) and not os.access(at / "letters.yaml", os.X_OK)
    assert {(at / name).stat().st_mtime for name in ("tool", "base.otf")} == {program_runs.TIME}
    kept = tmp_path / "kept"
    program_runs.lay(first, kept, lambda _made: b"", place=program_runs.AT)
    assert (kept / "extra.yaml").read_text() == "at @AT@\n"


def test_a_case_folder_under_a_package_runs_its_program(tmp_path, monkeypatch):
    home = tmp_path / "sweep-blood" / "fixtures" / "runs"
    monkeypatch.setattr(program_runs, "ENGINE", tmp_path)
    monkeypatch.setattr(program_runs, "CASES", {home: "ams-sweep"})
    monkeypatch.setattr(program_runs, "KEPT", {})
    write_case(home / "land", [{"name": "carry", "arguments": ["land"]}], {"a.txt": "a"})
    (run,) = program_runs.program_runs(tmp_path / "scratch")
    assert (run.name, run.program, run.files) == (
        "sweep-blood/fixtures/runs/land/carry",
        "ams-sweep",
        {"a.txt": b"a"},
    )


@pytest.mark.parametrize(
    ("runs", "said"),
    [
        (
            [{"name": "x", "program": "p", "replace": [{"file": "letters.yaml", "old": "9", "new": "6"}]}],
            "occurs 0 times",
        ),
        (
            [{"name": "x", "program": "p", "replace": [{"file": "letters.yaml", "old": "h", "new": "6"}]}],
            "occurs 2 times",
        ),
        (
            [
                {
                    "name": "x",
                    "program": "p",
                    "set": [{"file": "request.json", "path": ["no", "such"], "value": 1}],
                }
            ],
            "names nothing",
        ),
        (
            [{"name": "x", "program": "p", "files": {}, "set": [{"file": "gone.json", "path": ["a"]}]}],
            "base/ has no gone.json",
        ),
        ([{"name": "x", "program": "p"}, {"name": "x", "program": "p"}], "a run needs a name of its own"),
        ([{"name": "a/b", "program": "p"}], "a run needs a name of its own"),
        ([{"name": "x"}], "names no program"),
        ([{"name": "x", "program": "p", "goes_on": True}], "the first run cannot go on"),
    ],
)
def test_a_case_that_cannot_be_read_is_refused(runs, said, tmp_path):
    write_case(tmp_path / "bad", runs, {"letters.yaml": "height: 5\n", "request.json": "{}"})
    with pytest.raises(program_runs.CaseError, match=said):
        program_runs.read_case(tmp_path / "bad")


def test_an_edit_is_registered_once():
    @program_runs.register_edit("test-reversed")
    def reversed_bytes(data: bytes) -> bytes:
        return data[::-1]

    try:
        assert program_runs.EDITS["test-reversed"](b"ab") == b"ba"
        program_runs.register_edit("test-reversed")(reversed_bytes)
        with pytest.raises(ValueError, match="two edits are registered as test-reversed"):
            program_runs.register_edit("test-reversed")(lambda data: data)
    finally:
        del program_runs.EDITS["test-reversed"]


def test_a_kept_case_is_read_as_its_runs_without_their_answers(tmp_path):
    kept = {
        "about": "a case",
        "masks": ["seconds"],
        "files": {"f.otf": "\x00\xff", "page.html": "@AT@"},
        "runs": [
            {
                "name": "first",
                "files": {},
                "arguments": ["shape", "@AT@/f.otf"],
                "input": "",
                "goes_on": False,
                "told": "",
                "status": 0,
            },
            {
                "name": "second",
                "files": {"more.txt": "é"},
                "arguments": [],
                "input": "x",
                "goes_on": True,
                "told": None,
            },
        ],
    }
    path = tmp_path / "shape.json.gz"
    path.write_bytes(gzip.compress(json.dumps(kept).encode()))
    first, second = program_runs.read_kept(path, "ams-sweep")
    assert first.name == f"{tmp_path.name}/shape/first" and first.program == "ams-sweep"
    assert first.files == {"f.otf": b"\x00\xff", "page.html": b"@AT@"}
    assert (first.masks, first.told, first.expect) == (("seconds",), True, {})
    assert second.goes_on and second.files == {"more.txt": b"\xe9"} and not second.told
    built = {"files": {"request.json": "{}"}, "runs": [{"name": "r", "files": {"a": "b"}, "refused": True}]}
    path = tmp_path / "rules.json.gz"
    path.write_bytes(gzip.compress(json.dumps(built).encode()))
    (run,) = program_runs.read_kept(path, "ams-build")
    assert run.arguments == ("compile", "@AT@/request.json")
    assert run.files == {"request.json": b"{}", "a": b"b"}


def test_the_kept_cases_of_both_packages_are_read():
    runs = program_runs.program_runs(program_runs.ENGINE)
    cases = {run.case for run in runs}
    for home in program_runs.KEPT:
        for path in home.glob("*.json.gz"):
            assert f"{program_runs._case_name(home)}/{path.name.removesuffix('.json.gz')}" in cases
    assert len({run.name for run in runs}) == len(runs)
