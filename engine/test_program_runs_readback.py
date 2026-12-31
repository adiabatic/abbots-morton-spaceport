"""The read-back cases of whole fonts, read back by `ams readback`: each of `make_readback_fixtures.BUILT_CASES` over the fonts its writer builds when the tests run, held to its entry in `engine/build-blood/fixtures/whole-read-backs/cases.json`.

`read_back_full`, `read_back_undispatched` and `read_back_cosmetic` build the three bases and every file their cases read (`make_readback_fixtures.build`) once a run, a fixture each so that workers build them at once. The facts' font half of every font they build is what `Shaper` reads of it (`engine/test_shaper.py`'s `font_half_refusals`), and no font of theirs is refused there. A case is refused as its entry's `refused` says, with that phrase, or else its report and the coverage check's message hold what its entry's `expect` says (`unmet`), which is written by hand from what the case is for. The counts that follow from a font, which fontTools reads (`_font_counts`), are held so for each base and for each case of foreign Latin features, and a base's counts of its plan's items too.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.fixtures import make_readback_fixtures
from engine.pipeline import readback_exec
from engine.test_shaper import font_half_refusals, one_facts  # noqa: F401 (`one_facts` is a fixture)
from engine.tools import ams_program

CASES = make_readback_fixtures.CASES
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


def unmet(expect: dict[str, Any] | None, report: dict[str, Any], coverage: str | None = None) -> list[str]:
    """What `expect`, a case's `expect`, says of `report` and of `coverage`, the coverage check's message or None, and they do not hold, as `make_readback_fixtures`' module docstring states its members. A case with no `expect`, or with an `expect` that has no `pass`, that has neither `divergences` nor `count`, or that holds a member of a kind not known here, is at fault too, and so is a report whose listed divergences do not agree with its count."""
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
                held = _member(report["checked"], name)
                if held != value:
                    faults.append(f"checked.{name} is {json.dumps(held)}, not {json.dumps(value)}")
        elif key == "coverage" and (want is None or isinstance(want, list)):
            if want is None and coverage is not None:
                faults.append(f"the coverage check says {json.dumps(coverage)}, not nothing")
            elif want is not None and (coverage is None or not _holds_in_order(coverage, want)):
                faults.append(
                    f"the coverage check says {json.dumps(coverage)}, which does not hold {json.dumps(want)}"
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


def _member(checked: dict[str, Any], name: str) -> Any:
    """The value of `checked` at `name`, whose dots name the members of members, or None where one of them is missing."""
    value: Any = checked
    for part in name.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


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
def test_a_built_case_reads_back_as_its_case_says(case, request, tmp_path):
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
    faults = unmet(entry.get("expect"), answer.report, answer.coverage)
    assert not faults, "what `expect` says does not hold:\n" + "\n".join(faults)
    assert ("coverage" in entry["expect"]) == (
        case.coverage is not None
    ), "`expect` states the coverage check's message exactly where the case asks for the check"
    if case.coverage is None:
        assert answer.coverage is None
    assert answer.report["font"] == asked["font"]


def _gsub_positions(font: TTFont) -> int:
    """The substitutions the font's GSUB holds, counted through fontTools: each glyph a single or multiple substitution covers, each ligature, and each lookup record of a contextual or chained-context rule."""
    total = 0
    for lookup in font["GSUB"].table.LookupList.Lookup:
        for subtable in lookup.SubTable:
            if lookup.LookupType == 7:
                subtable = subtable.ExtSubTable
            kind = type(subtable).__name__
            if kind in ("SingleSubst", "MultipleSubst"):
                total += len(subtable.mapping)
            elif kind == "LigatureSubst":
                total += sum(len(ligatures) for ligatures in subtable.ligatures.values())
            elif kind in ("ContextSubst", "ChainContextSubst") and subtable.Format == 3:
                total += len(subtable.SubstLookupRecord)
            elif kind in ("ContextSubst", "ChainContextSubst"):
                chain = "Chain" if kind == "ChainContextSubst" else ""
                sets, rule = (
                    ("SubClassSet", "SubClassRule") if subtable.Format == 2 else ("SubRuleSet", "SubRule")
                )
                rules = [
                    one
                    for held in getattr(subtable, chain + sets)
                    if held
                    for one in getattr(held, chain + rule)
                ]
                total += sum(len(one.SubstLookupRecord) for one in rules)
            else:
                raise AssertionError(f"the font's GSUB holds a {kind}, which this count does not read")
    return total


def _font_counts(font: TTFont) -> dict[str, int]:
    """The counts of a report's `checked` that follow from the font alone, read through fontTools: its features and lookups, and every substitution its GSUB holds (`_gsub_positions`)."""
    gsub, gpos = font["GSUB"].table, font["GPOS"].table
    return {
        "gsub_features": len(gsub.FeatureList.FeatureRecord),
        "gpos_features": len(gpos.FeatureList.FeatureRecord),
        "gsub_lookups_flag_checked": len(gsub.LookupList.Lookup),
        "gsub_budget.lookups": len(gsub.LookupList.Lookup),
        "gpos_lookups_flag_checked": len(gpos.LookupList.Lookup),
        "boundary_glyphs.substituted_positions": _gsub_positions(font),
    }


@pytest.mark.parametrize("base", list(make_readback_fixtures.BASES))
def test_a_base_reads_back_counting_what_its_font_and_its_plan_hold(base, request, tmp_path):
    """Each base reads back counting every feature and lookup of its font as fontTools reads it, every substitution there in the check of the boundary glyphs, and every item of its plan that a stage's check holds the font to: each letter the ss10 input substitution replaces and each copy it makes, which no GPOS lookup anchors, each marker substitution, each plain and guarded formation, each glyph of the ZWNJ lock and each settlement rule. So a count of the report is held to a reading that shares no code with read-back."""
    built = request.getfixturevalue(f"read_back_{base}")
    case = next(case for case in make_readback_fixtures.BUILT_CASES if case.name == base)
    report = readback_exec.run(make_readback_fixtures.request(case, built, tmp_path)).report
    font = TTFont(str(built / f"{case.font}.otf"))
    plan = json.loads((built / f"{case.plan}.json").read_text())["gsub"]
    copies = len(set(plan["ss10_input"].values()))
    guarded = "qs_formation_guarded" in plan["calt_stages"]
    want = {
        **_font_counts(font),
        "ss10_substitutions": len(plan["ss10_input"]),
        "isolation.cmap_letters": len(plan["ss10_input"]),
        "isolation.copies": copies,
        "anchorless_copies": copies,
        "marker_substitutions": sum(len(line) for line in plan["marker_lines"].values()),
        "plain_ligatures": len(plan["formation_plain"]),
        "guarded_rows": len(plan["formation_guarded_rows"]) if guarded else None,
        "zwnj_lock_members": len(plan["locked_glyphs"]),
        "settle_rules": plan["rule_count"],
    }
    assert report["pass"] is True
    assert {name: _member(report["checked"], name) for name in want} == want


# The cases of `full` compiled again with foreign Latin features that read back to a report, and the case made from one of them.
FOREIGN_CASES = [
    *(
        name
        for name, _extra, _description, refused in make_readback_fixtures.FOREIGN_FEATURES
        if refused is None
    ),
    make_readback_fixtures.CONTEXTUAL_CASE,
]


@pytest.mark.parametrize("name", FOREIGN_CASES)
def test_a_foreign_case_reads_back_counting_what_its_font_holds(name, read_back_full, tmp_path):
    """Each case of foreign Latin features reads back counting every feature and lookup of its font as fontTools reads it and every substitution there in the check of the boundary glyphs, a multiple substitution's among them, as a base does (`_font_counts`)."""
    case = next(case for case in make_readback_fixtures.BUILT_CASES if case.name == name)
    report = readback_exec.run(make_readback_fixtures.request(case, read_back_full, tmp_path)).report
    want = _font_counts(TTFont(str(read_back_full / f"{case.font}.otf")))
    assert {name: _member(report["checked"], name) for name in want} == want


def test_the_entries_are_the_built_cases_in_their_order():
    """`cases.json` lists the cases by the names of `BUILT_CASES` in their order, each with its refusal as `BUILT_CASES` states it."""
    entries = json.loads(CASES.read_text())
    assert [(entry["name"], entry["refused"]) for entry in entries] == [
        (case.name, case.refused) for case in make_readback_fixtures.BUILT_CASES
    ]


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
    """`program_runs`, the runs `make blood-compare ARGS=--runs` compares, gives one `ams readback` run for each built case, by its name, whose files are made from the bases' builds; laid and run, a case read-back refuses exits 1 with its phrase, and one it reports exits 0 with the verdict its `expect` states."""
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
    ams_program.ensure_built()
    entries = _entries()
    for run, case in zip(runs, make_readback_fixtures.BUILT_CASES):
        if case.name not in ("undispatched", "full-intent-gdef-carets", "full-retargeted"):
            continue
        at = tmp_path / case.name
        program_runs.lay(run, at, lambda made: (scratch / made.replace(":", "/", 1)).read_bytes())
        done = subprocess.run(
            [*build_exec.COMMAND, *(word.replace(program_runs.AT, str(at)) for word in run.arguments)],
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
