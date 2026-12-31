"""What read-back holds a compiled Senior to beyond the plan and the intent a request carries: each glyph's ink and left side bearing, what the Latin features do, and what the tables beside the glyphs and the layout hold, each computed from the build's sources (`engine/build-blood/readback_ink.blood`, `readback_latin.blood` and `readback_face.blood`, from what `readback_sources.blood` reads).

The fonts are those of `engine/fixtures/readback_sources.py`, made when the tests run: the right fonts, compiled from the checkout `engine/build-blood/fixtures/whole-read-backs/right/` once a run (`right_fonts`), in which read-back finds nothing of the build's intent to report, fonts compiled from edits of it, and the wrong fonts of `readback_sources.WRONG`, each of which names the parts of the lines it must give, which are lines of the intent's checks (`INTENT_LINES`) or of the checks of Bold (`bold:`), and some the values of the report's `checked` it must give (`readback_sources.WRONG_CHECKED`). The read-back plan plans nothing, so the checks of the plan report the font's own features in the lines that begin as `NOTHING_PLANNED` says.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import program_runs, readback_runs
from engine.fixtures import readback_sources as sources
from engine.tools import ams_program

# How the lines begin that a report over the empty plan gives of the font's own features.
NOTHING_PLANNED = (
    "feature list: GSUB registers ['ccmp'], ",
    "feature list: GPOS registers ['kern', 'mark'], ",
    "bold: feature list: GPOS registers ['kern', 'mark'], ",
)
# The beginnings of the divergence lines the intent's checks write.
INTENT_LINES = ("advance:", "glyphs:", "cmap:", "GDEF:", "ink:", "Latin kern:", "ccmp:", "mark:", "tables:")


@pytest.fixture(scope="session")
def right_fonts(build_once) -> Path:
    """Regular and Bold compiled from the checkout, as `Regular.otf` and `Bold.otf`."""
    return build_once(
        sources.RIGHT_FONTS, lambda directory: sources.compile_fonts(sources.checkout(), directory)
    )


def report(name: str, right: Path, root: Path) -> dict[str, Any]:
    """The report of read-back over the fonts of the case `name`, laid under `root`, against its checkout and the empty plan."""
    case = sources.CASES[name]
    regular, bold = sources.make_fonts(case, right, root / "compile")
    texts = sources.checkout(**case.against)
    (root / "read-Regular.otf").write_bytes(regular)
    (root / "read-Bold.otf").write_bytes(bold)
    for file, data in sources.laid_files(texts).items():
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_bytes(data)
    return readback_runs.run(sources.request_at(texts, str(root))).report


def intent_lines(held: dict[str, Any]) -> list[str]:
    """The lines of the intent's checks in a report, which counts them all as `intent_divergences` and lists the first."""
    lines = [line for line in held["divergences"] if line.startswith(INTENT_LINES)]
    counted = held["checked"]["intent_divergences"]
    assert counted >= len(lines) and (counted == 0) == (not lines)
    return lines


def _planned_nothing(held: dict[str, Any]) -> bool:
    """Whether a report says no more than that the plan plans nothing."""
    lines = held["divergences"]
    return len(lines) == len(NOTHING_PLANNED) and all(
        line.startswith(start) for line, start in zip(lines, NOTHING_PLANNED)
    )


def test_the_right_fonts_hold_what_their_sources_say(right_fonts, tmp_path):
    """The fonts compiled from the checkout hold everything its sources say of them, and the checks reach every glyph, the kerned pairs, the two letters `ccmp` takes the dot from, the pairs `mark` attaches and the fields of the tables: the glyphs are the 14 of the glyph files, the two runes, `.notdef` and `uni200C`; `f` is kerned before three letters, and the 13 others before `j`, since `.notdef` is no record a rule could reach and a kern lookup passes over the three combining marks; the two top marks attach to five letters and the mark below to one; each font compares 48 fields, 11 of head, 12 of hhea, 20 of OS/2 and 5 of post, and 14 name records, the IDs 0 to 6, 8 to 11, 13, 14 and 19 that the metadata fills, since the empty plan labels no stylistic set."""
    held = report("right-fonts", right_fonts, tmp_path)
    assert _planned_nothing(held), held["divergences"]
    assert intent_lines(held) == []
    assert held["checked"]["ink"] == 18
    assert held["checked"]["latin"] == {"kern_pairs": 16, "ccmp_letters": 2, "mark_attachments": 11}
    assert held["checked"]["table_values"] == {"regular": 63, "bold": 63}


@pytest.mark.parametrize("name", sources.SELECTORS)
def test_every_selector_of_a_kern_rule_holds(name, right_fonts, tmp_path):
    """A Latin kern rule of each selector, and two of a pair of selectors of which one stands over the other, kern the pairs `SELECTORS` says, as the font does: `f` and `a` each reach their small capital too, and `f` its alternate, and the last rule's left is the 17 glyphs with a record that are no combining mark but `a`, `a.sc` and `qsPea`, and its right `a`, `a.sc` and `f`."""
    held = report(name, right_fonts, tmp_path)
    assert _planned_nothing(held), held["divergences"]
    assert held["checked"]["latin"]["kern_pairs"] == sources.SELECTORS[name][1]


@pytest.mark.parametrize("name", sources.RESPACINGS)
def test_a_latin_kern_rule_that_respaces_quikscript_text_diverges(name, right_fonts, tmp_path):
    """A Latin kern rule that kerns a rune, or `space`, before `space` respaces Quikscript text, and read-back says so of Regular and of Bold, in words that name the pair and the way out, though the font does what the rule says; one of a Latin letter before `space` passes."""
    held = report(name, right_fonts, tmp_path)
    assert intent_lines(held) == []
    pair = sources.RESPACINGS[name][1]
    if pair is None:
        assert _planned_nothing(held), held["divergences"]
        return
    respaced = [line for line in held["divergences"] if "kerns rune-owned pairs" in line]
    assert [line.startswith("bold: ") for line in respaced] == [False, True], held["divergences"]
    for line in respaced:
        assert f"such as {pair}, " in line
        assert "leave one of them out of the rule (`except_left` and `except_right` do)" in line


def test_metadata_that_leaves_a_field_out_diverges(right_fonts, tmp_path):
    """Metadata that leaves out fields the tables are written from is a divergence of its own, since nothing then says what those tables should hold."""
    assert intent_lines(report("metadata-left-out", right_fonts, tmp_path)) == [
        "tables: the metadata gives no cap_height, x_height, strikeout_position, which the font's tables are written from"
    ]


@pytest.mark.parametrize("name", sources.WRONG)
def test_each_wrong_font_diverges_on_what_is_wrong_with_it(name, right_fonts, tmp_path):
    assert set(sources.WRONG_CHECKED) <= set(sources.WRONG)
    held = report(name, right_fonts, tmp_path)
    intent_lines(held)
    lines = held["divergences"]
    missing = [part for part in sources.WRONG[name][1] if not any(part in line for line in lines)]
    assert not missing, f"no line holds {missing} of {lines}"
    for key, value in sources.WRONG_CHECKED.get(name, {}).items():
        assert held["checked"][key] == value, key


def test_the_runs_for_blood_compare_read_back_each_case(right_fonts, monkeypatch, tmp_path):
    """`program_runs`, the runs `make blood-compare ARGS=--runs` compares, gives one `ams readback` run for each case, by its name, whose fonts are made into the scratch folder; laid and run, a wrong font's run exits 0 with a report that holds the parts its case names. The right fonts stand for every compile, so the cases here are of edited bytes alone."""
    monkeypatch.setattr(
        sources,
        "compile_fonts",
        lambda texts, root, features=None: shutil.copytree(right_fonts, root, dirs_exist_ok=True),
    )
    monkeypatch.setattr(
        sources,
        "CASES",
        {name: sources.CASES[name] for name in ("right-fonts", "head", "cff-of-another-width")},
    )
    scratch = tmp_path / "scratch"
    runs = sources.program_runs(scratch)
    assert [run.name for run in runs] == [
        "whole-read-backs/sources-right-fonts",
        "whole-read-backs/sources-head",
        "whole-read-backs/sources-cff-of-another-width",
    ]
    ams_program.ensure_built()
    for run in runs[1:]:
        name = run.name.removeprefix("whole-read-backs/sources-")
        at = tmp_path / name
        program_runs.lay(run, at, lambda made: (scratch / made.replace(":", "/", 1)).read_bytes())
        done = subprocess.run(
            [
                *ams_program.command("build"),
                *(word.replace(program_runs.AT, str(at)) for word in run.arguments),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        lines = json.loads(json.loads(done.stdout)["summary"])["divergences"]
        assert all(any(part in line for line in lines) for part in sources.WRONG[name][1]), lines
