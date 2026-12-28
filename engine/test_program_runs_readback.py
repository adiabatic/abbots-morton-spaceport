"""The read-back cases of whole fonts, read back by the build binary (`ams-build readback`): each of `make_readback_fixtures.BUILT_CASES` over the fonts its writer builds when the tests run, held to its entry in `engine/build-blood/fixtures/whole-read-backs/cases.json` and, where it has one, to its golden there.

`read_back_full`, `read_back_undispatched` and `read_back_cosmetic` build the three bases and every file their cases read (`make_readback_fixtures.build`) once a run, a fixture each so that workers build them at once. The facts' font half of every font they build is what `Shaper` reads of it (`engine/test_shaper.py`'s `font_half_refusals`), and no font of theirs is refused there. A case is refused as its entry's `refused` says, with that phrase, or else its report holds what its entry's `expect` says (`unmet`) and, for a case of `golden/`, is its golden, the summary with the case's folder written as `LAID` and the coverage check's message. With `--leave-goldens`, which `uv run python -m engine.tools.goldens whole-read-backs` passes, the test leaves the summary and the message of each case of `golden/` as its goldens (`engine/tools/goldens.py`) instead of holding them to the ones there.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import make_readback_fixtures
from engine.pipeline import readback_exec
from engine.test_shaper import font_half_refusals, one_facts  # noqa: F401 (`one_facts` is a fixture)
from engine.tools import goldens

CASES = make_readback_fixtures.CASES
GOLDEN = make_readback_fixtures.FIXTURES / "golden"
# The goldens' folder by its path from engine/, as `goldens.leave` names a golden.
GOLDEN_PLACE = "build-blood/fixtures/whole-read-backs/golden"
# Where the goldens' reports name a case's files: the folder the build package's tests lay a case in.
LAID = "target/test-scratch/readback"
# How many divergence lines a report lists, before a line that counts the rest.
LISTED = 50


@pytest.fixture(scope="session")
def read_back_full(build_once) -> Path:
    return build_once("read-back-full", lambda directory: make_readback_fixtures.build("full", directory))


@pytest.fixture(scope="session")
def read_back_undispatched(build_once) -> Path:
    return build_once(
        "read-back-undispatched", lambda directory: make_readback_fixtures.build("undispatched", directory)
    )


@pytest.fixture(scope="session")
def read_back_cosmetic(build_once) -> Path:
    return build_once(
        "read-back-cosmetic", lambda directory: make_readback_fixtures.build("cosmetic", directory)
    )


def _entries() -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in json.loads(CASES.read_text())}


def unmet(expect: dict[str, Any] | None, report: dict[str, Any]) -> list[str]:
    """What `expect`, a case's `expect`, says of `report` and the report does not hold, as `make_readback_fixtures`' module docstring states its members. A case with no `expect`, or with an `expect` that has no `pass`, that has neither `divergences` nor `count`, or that holds a member of a kind not known here, is at fault too, and so is a report whose listed divergences do not agree with its count."""
    listed = report["divergences"]
    count = report["divergence_count"]
    faults = []
    if len(listed) != min(count, LISTED + 1) or (
        count > LISTED and listed[LISTED] != f"… and {count - LISTED} more"
    ):
        faults.append(f"it counts {count} divergences and lists {len(listed)}")
    if expect is None:
        return [*faults, "it has no `expect`"]
    if "pass" not in expect:
        faults.append("its `expect` has no `pass`")
    if "divergences" not in expect and "count" not in expect:
        faults.append("its `expect` has neither `divergences` nor `count`")
    for key, want in expect.items():
        if key in ("pass", "divergences"):
            if report.get(key) != want:
                faults.append(f"{key} is {json.dumps(report.get(key))}, not {json.dumps(want)}")
        elif key == "count":
            if count != want:
                faults.append(f"it counts {count} divergences, not {json.dumps(want)}")
        elif key == "checked" and isinstance(want, dict):
            for name, value in want.items():
                if report["checked"].get(name) != value:
                    faults.append(
                        f"checked.{name} is {json.dumps(report['checked'].get(name))}, not {json.dumps(value)}"
                    )
        elif key == "lines" and isinstance(want, list):
            for needle in want:
                parts = [needle] if isinstance(needle, str) else needle
                if not any(_holds_in_order(line, parts) for line in listed):
                    faults.append(f"no divergence line holds {json.dumps(needle)}")
        elif key == "named" and isinstance(want, dict):
            for part, lines in want.items():
                held = [line for line in listed if part in line]
                if held != lines:
                    faults.append(f"the lines that hold {json.dumps(part)} are {held}, not {lines}")
        else:
            faults.append(
                f"its `expect` holds {json.dumps(key)}: {json.dumps(want)}, which this test cannot read"
            )
    return faults


def _holds_in_order(line: str, parts: list[str]) -> bool:
    """Whether `line` holds every one of `parts`, each after the one before it."""
    at = 0
    for part in parts:
        found = line.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


@pytest.mark.parametrize("case", make_readback_fixtures.BUILT_CASES, ids=lambda case: case.name)
def test_a_built_case_reads_back_as_its_case_says(case, request, tmp_path, pytestconfig):
    leaving = pytestconfig.getoption("--leave-goldens")
    built = request.getfixturevalue(f"read_back_{case.base}")
    entry = _entries()[case.name]
    asked = make_readback_fixtures.request(case, built, tmp_path)
    try:
        answer = readback_exec.run(asked)
    except readback_exec.ReadbackRunError as error:
        assert (
            entry["refused"] is not None
        ), f"it is refused, and `refused` in {CASES.name} says it is not: {error}"
        assert entry["refused"] in str(error)
        return
    assert (
        entry["refused"] is None
    ), f"it is reported, and `refused` in {CASES.name} says it is refused with {entry['refused']!r}"
    faults = unmet(entry.get("expect"), answer.report)
    assert not faults, "what `expect` says does not hold:\n" + "\n".join(faults)
    if case.coverage is None:
        assert answer.coverage is None
    if not (GOLDEN / f"{case.name}.json").exists():
        return
    summary = answer.summary.replace(str(tmp_path), f"{LAID}/{case.name}")
    files = {f"{case.name}.json": summary}
    if case.coverage is not None:
        files[f"{case.name}.coverage"] = json.dumps(answer.coverage, ensure_ascii=False) + "\n"
    for name, text in files.items():
        if not goldens.leave(leaving, f"{GOLDEN_PLACE}/{name}", text):
            assert text == (GOLDEN / name).read_text(), name


def test_the_entries_are_the_built_cases_in_their_order():
    """`cases.json` lists the cases by the names of `BUILT_CASES` in their order, each with its refusal as `BUILT_CASES` states it."""
    entries = json.loads(CASES.read_text())
    assert [(entry["name"], entry["refused"]) for entry in entries] == [
        (case.name, case.refused) for case in make_readback_fixtures.BUILT_CASES
    ]


def test_the_goldens_of_whole_read_backs_are_of_cases_that_are_not_refused():
    """`golden/` holds `<case>.json` only for cases that are not refused, and beside it `<case>.coverage` exactly for each of those that asks for the coverage check."""
    covered = {case.name for case in make_readback_fixtures.BUILT_CASES if case.coverage is not None}
    reported = {case.name for case in make_readback_fixtures.BUILT_CASES if case.refused is None}
    held = {path.stem for path in GOLDEN.glob("*.json")}
    assert held <= reported
    wanted = {f"{name}.json" for name in held} | {f"{name}.coverage" for name in held & covered}
    assert {path.name for path in GOLDEN.iterdir()} == wanted


def _word(font: bytes, at: int) -> int:
    return struct.unpack_from(">H", font, at)[0]


def _table(font: bytes, tag: str) -> tuple[int, int]:
    """Where the font's table directory names the table `tag`, and where the table is."""
    for index in range(_word(font, 4)):
        record = 12 + 16 * index
        if font[record : record + 4] == tag.encode():
            return record, struct.unpack_from(">L", font, record + 8)[0]
    raise AssertionError(f"the font holds no {tag}")


def _refusal(at: Path, font: bytes | None, plan: bytes) -> str:
    """What read-back answers of `font`, or of no font file, and `plan`, laid in `at`: the refusal's message, or `reported`."""
    at.mkdir()
    if font is not None:
        (at / "font.otf").write_bytes(font)
    (at / "plan.json").write_bytes(plan)
    asked = {
        "format": readback_exec.FORMAT,
        "font": str(at / "font.otf"),
        "bold": None,
        "plan": str(at / "plan.json"),
        "variation_sequences": [],
        "coverage": None,
        "intent": None,
    }
    try:
        readback_exec.run(asked)
    except readback_exec.ReadbackRunError as error:
        return str(error)
    return "reported"


def test_a_font_that_a_shaper_reads_otherwise_than_the_compile_wrote_it_is_refused_and_so_is_a_file_that_is_no_font_or_no_plan(
    read_back_undispatched, tmp_path
):
    """`undispatched` with a byte edit that a shaper reads otherwise than the compile writes it, cut short, a TrueType header, a missing file, or a plan that is no object: each is refused, naming the file."""
    font = (read_back_undispatched / "font.otf").read_bytes()
    plan = (read_back_undispatched / "plan.json").read_bytes()
    assert _refusal(tmp_path / "sound", font, plan) == "reported"
    gsub = _table(font, "GSUB")[1]
    features = gsub + _word(font, gsub + 6)
    calt = next(
        features + _word(font, record + 4)
        for record in (features + 2 + 6 * index for index in range(_word(font, features)))
        if font[record : record + 4] == b"calt"
    )
    lookups = gsub + _word(font, gsub + 8)
    # An extension lookup of more than one subtable, whose second takes another type than its first.
    second = next(
        lookup + _word(font, lookup + 8)
        for lookup in (
            lookups + _word(font, lookups + 2 + 2 * index) for index in range(_word(font, lookups))
        )
        if _word(font, lookup) == 7 and _word(font, lookup + 4) > 1
    )
    edits = [
        (_table(font, "maxp")[1], b"\0\1", "its maxp is of version 0x00015000"),
        (_table(font, "hhea")[1], b"\0\2", "its hhea is of version 2.0"),
        (_table(font, "cmap")[1], b"\0\1", "its cmap is of version 1"),
        (calt, b"\0\4", "its calt feature holds params"),
        (second + 2, b"\0\1", "subtables are of two types"),
        (_table(font, "OS/2")[0] + 8, b"\0\0\0\0", "its OS/2 table starts inside the table directory"),
    ]
    for number, (at, data, part) in enumerate(edits):
        edited = font[:at] + data + font[at + len(data) :]
        folder = tmp_path / f"edit-{number}"
        told = _refusal(folder, edited, plan)
        assert told.startswith(f"{folder / 'font.otf'}: ") and part in told, told
    for number, (file, font_bytes, plan_bytes, part) in enumerate(
        [
            ("font.otf", font[:600], plan, "past"),
            ("font.otf", b"\0\1\0\0 a TrueType header", plan, "not a CFF-flavored OpenType font"),
            ("font.otf", None, plan, "No such file"),
            ("plan.json", font, b"[]", "not an object"),
        ]
    ):
        folder = tmp_path / f"file-{number}"
        told = _refusal(folder, font_bytes, plan_bytes)
        assert told.startswith(f"{folder / file}: ") and part in told, told


def test_the_runs_for_blood_compare_read_back_each_built_case_as_its_case_says(
    read_back_full, read_back_undispatched, read_back_cosmetic, monkeypatch, tmp_path
):
    """`program_runs`, the runs `make blood-compare ARGS=--runs` compares, gives one `ams-build readback` run for each built case, by its name, whose files are made from the bases' builds; laid and run, a case read-back refuses exits 1 with its phrase, and one it reports exits 0 with the verdict its `expect` states."""
    import shutil
    import subprocess

    from engine.fixtures import program_runs
    from engine.pipeline import build_exec

    builds = {"full": read_back_full, "undispatched": read_back_undispatched, "cosmetic": read_back_cosmetic}
    monkeypatch.setattr(
        make_readback_fixtures,
        "build",
        lambda base, directory: shutil.copytree(builds[base], directory, dirs_exist_ok=True, symlinks=True),
    )
    scratch = tmp_path / "scratch"
    runs = make_readback_fixtures.program_runs(scratch)
    assert [run.name for run in runs] == [
        f"whole-read-backs/{case.name}" for case in make_readback_fixtures.BUILT_CASES
    ]
    build_exec.ensure_built()
    entries = _entries()
    for run, case in zip(runs, make_readback_fixtures.BUILT_CASES):
        if case.name not in ("undispatched", "full-intent-gdef-carets", "full-retargeted"):
            continue
        at = tmp_path / case.name
        program_runs.lay(run, at, lambda made: (scratch / made.replace(":", "/", 1)).read_bytes())
        done = subprocess.run(
            [str(build_exec.BINARY), *(word.replace(program_runs.AT, str(at)) for word in run.arguments)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        refused = entries[case.name]["refused"]
        if refused is not None:
            assert done.returncode == 1 and refused in done.stderr, done.stderr
        else:
            assert done.returncode == 0, done.stderr
            summary = json.loads(json.loads(done.stdout)["summary"])
            assert summary["pass"] is entries[case.name]["expect"]["pass"]


@pytest.mark.usefixtures("one_facts")
def test_the_facts_font_half_of_every_font_the_built_cases_read_is_what_fonttools_reads(
    read_back_full, read_back_undispatched, read_back_cosmetic, tmp_path
):
    """Over each font the bases' builds hold alone, the binary gives the glyph order, advances and outline classes `Shaper` reads, and refuses none of them."""
    fonts = [
        font
        for build in (read_back_full, read_back_undispatched, read_back_cosmetic)
        for font in sorted(build.glob("*.otf"))
    ]
    assert len(fonts) > 50
    assert font_half_refusals(fonts, tmp_path) == {}
