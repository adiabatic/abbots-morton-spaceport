"""The fonts of `ams-build compile` hold what the kept readings say: every case of `engine/fixtures/make_compile_readings.py`, compiled by the program and read through fontTools, a reader the program shares no code with, against `engine/fixtures/compile/<case>.json`.

Each case is a run of a case folder of `engine/build-blood/fixtures/compile-runs/`, whose bytes `make blood-compare ARGS=--runs` compares between two commits; a reading tells what a font holds, and can be checked by eye. What Mono takes from Departure Mono, its glyphs and its layout tables, is held to `reference/DepartureMono-Regular.otf` itself. The last tests show that a reading notices a change to each part of a font.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.DefaultTable import DefaultTable

from engine.fixtures import make_compile_readings as readings
from engine.pipeline import build_exec


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    build_exec.ensure_built()


@pytest.mark.parametrize("case", readings.CASES)
def test_the_fonts_hold_what_the_case_s_reading_says(case, tmp_path):
    kept = json.loads((readings.OUT / f"{case}.json").read_text(encoding="utf-8"))
    read = readings.case_reading(case, readings.compile_case(case, tmp_path))
    for part, held in kept.items():
        assert list(read[part]) == list(held), part
        for name in held:
            assert read[part][name] == held[name], (part, name)
    assert list(read) == list(kept)


def test_every_reading_is_a_case_s():
    assert {path.stem for path in readings.OUT.iterdir()} == set(readings.CASES)


# Mono and Departure Mono.


@pytest.fixture(scope="module")
def mono(tmp_path_factory) -> dict[str, Path]:
    return readings.compile_case("mono", tmp_path_factory.mktemp("mono"))


def _drawn(contours: list[list[list[int]]]) -> list[list[list[int]]]:
    """The contours in one order, each from its least point on."""
    return sorted(contour[(at := contour.index(min(contour))) :] + contour[:at] for contour in contours)


def _marks(font: TTFont) -> set[str]:
    """The glyphs the font classes as marks."""
    return {name for name, kind in font["GDEF"].table.GlyphClassDef.classDefs.items() if kind == 3}


# Where Mono parts from Departure Mono above a letter: the letters whose ring is a pixel higher, the combining rings, which are too, and how much higher than in Departure Mono a mark is held above each letter that Departure Mono holds it too low on.
RINGED = ("Aring", "Aringacute")
RINGS = ("uni030A", "uni030A.case")
RAISED = {"Aring": 50, "Aringacute": 50, "iotadieresistonos": 100, "upsilondieresistonos": 100}


def _pixels(contours: list[list[list[int]]]) -> set[tuple[int, int]]:
    """The pixels that a glyph of level and upright lines fills, each by its left edge and its bottom."""
    uprights = [
        (x, min(y, to), max(y, to), 1 if to > y else -1)
        for contour in contours
        for (x, y), (_, to) in zip(contour, contour[1:] + contour[:1], strict=True)
        if y != to
    ]
    least_x, most_x, least_y, most_y = _bounds(contours)
    return {
        (x, y)
        for x in range(least_x, most_x, 50)
        for y in range(least_y, most_y, 50)
        if sum(way for at, low, high, way in uprights if at > x and low <= y < high)
    }


def _bounds(contours: list[list[list[int]]]) -> list[int]:
    """The least and greatest x, then the least and greatest y, or nothing for a blank glyph."""
    return [
        extreme(point[axis] for contour in contours for point in contour)
        for axis in (0, 1)
        for extreme in (min, max)
        if contours
    ]


def test_mono_draws_departure_mono_s_glyphs(mono):
    """Regular draws each as Departure Mono does, but for the combining marks, which take no room and are drawn a cell to the left, the ring of Å and Ǻ, which is a pixel higher, the ogonek of ę, which is a pixel farther right, and the soft hyphen, which Mono leaves out. Bold has the same metrics and draws each half a pixel wider."""
    with (
        TTFont(readings.DEPARTURE) as departure,
        TTFont(mono["Regular"]) as regular,
        TTFont(mono["Bold"]) as bold,
    ):
        names = [name for name in departure.getGlyphOrder() if name not in (".notdef", "uni00AD")]
        assert len(names) > 1000
        for font in (regular, bold):
            assert "uni00AD" not in font.getGlyphOrder() and 0xAD not in (font["cmap"].getBestCmap() or {})
        marks = _marks(departure)
        for name in names:
            theirs, plain, wide = (readings.glyph(font, name) for font in (departure, regular, bold))
            contours, drawn, widened = (one.pop("contours") for one in (theirs, plain, wide))
            if name in marks:
                assert theirs["advance"] == 350, name
                theirs = {**theirs, "advance": 0, "width": 0, "lsb": theirs["lsb"] - 350}
                contours = [[[x - 350, y] for x, y in contour] for contour in contours]
            assert theirs == plain == wide, name
            bounds = _bounds(contours)
            if name in RINGED:
                # The ring stands on the A, which is 400 tall.
                assert _pixels(drawn) == {(x, y + 50 * (y >= 400)) for x, y in _pixels(contours)}, name
                bounds[3] += 50
            else:
                assert name == "eogonek" or _drawn(drawn) == _drawn(contours), name
            if bounds:
                bounds[1] += 25
            assert _bounds(widened) == bounds, name


def _unordered(value: Any) -> Any:
    """A read layout with the glyphs of each coverage and class in the order of their names: a font lists them in its glyph order, and Mono's is not Departure Mono's."""
    if isinstance(value, dict):
        return {name: _unordered(held) for name, held in value.items()}
    if isinstance(value, list):
        return [_unordered(held) for held in value]
    return " ".join(sorted(value.split(" "))) if isinstance(value, str) and "|" not in value else value


def _anchors(font: TTFont, index: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """What a lookup of the font that attaches marks holds: each mark's class and anchor, and each base's anchors by class, None where it has none. A glyph of two subtables is a base in the first."""
    marks: dict[str, Any] = {}
    bases: dict[str, Any] = {}
    for table in _lookup(font, "GPOS", index).SubTable:
        base = "Base" if table.LookupType == 4 else "Mark2"
        mark = "Mark" if table.LookupType == 4 else "Mark1"
        for name, record in zip(
            getattr(table, f"{mark}Coverage").glyphs, getattr(table, f"{mark}Array").MarkRecord, strict=True
        ):
            marks[name] = (record.Class, record.MarkAnchor.XCoordinate, record.MarkAnchor.YCoordinate)
        array = getattr(table, f"{base}Array")
        for name, record in zip(
            getattr(table, f"{base}Coverage").glyphs, getattr(array, f"{base}Record"), strict=True
        ):
            anchors = getattr(record, f"{base}Anchor")
            bases.setdefault(
                name, [anchor and (anchor.XCoordinate, anchor.YCoordinate) for anchor in anchors]
            )
    return marks, bases


@pytest.mark.parametrize("style", readings.STYLES)
def test_mono_s_layout_is_departure_mono_s(mono, style):
    """But for the anchors of the glyphs that marks attach to, which the next test reads, for the marks' own anchors, which are a cell to the left as their ink is and, for a ring, a pixel lower, and for Cyrillic і and ј, which lose the dot under an accent as i and j do, and for the places of the text cursor inside l· and L·."""
    with TTFont(readings.DEPARTURE) as departure, TTFont(mono[style]) as font:
        theirs, ours = readings.layout(departure), readings.layout(font)
        assert list(theirs) == list(readings.LAYOUT)
        gsub = departure["GSUB"].table
        lookups = gsub.LookupList.Lookup
        # The Cyrillic letters lose their dot in two more lookups, which `ccmp` runs too: after `smcp`, which has a small capital for the letters without a dot.
        undot, change = copy.deepcopy(lookups[1]), copy.deepcopy(lookups[24])
        for rule, letter, twin in zip(undot.SubTable, "ij", ("uni0456", "uni0458"), strict=True):
            assert rule.InputCoverage[0].glyphs == [letter]
            rule.InputCoverage[0].glyphs = [twin]
            (record,) = rule.SubstLookupRecord
            assert record.LookupListIndex == 24
            record.LookupListIndex = len(lookups) + 1
        (dotless,) = change.SubTable
        assert dotless.mapping == {"i": "dotlessi", "j": "uni0237"}
        dotless.mapping = {"uni0456": "dotlessi", "uni0458": "uni0237"}
        for record in gsub.FeatureList.FeatureRecord:
            assert (record.FeatureTag == "ccmp") == (1 in record.Feature.LookupListIndex)
            if record.FeatureTag == "ccmp":
                record.Feature.LookupListIndex.append(len(lookups))
        lookups += [undot, change]
        assert departure["GDEF"].table.LigCaretList is None
        carets = font["GDEF"].table.LigCaretList
        held = zip(carets.Coverage.glyphs, carets.LigGlyph, strict=True)
        assert {name: [caret.Coordinate for caret in ligature.CaretValue] for name, ligature in held} == {
            "Ldot": [200],
            "ldot": [225],
        }
        font["GDEF"].table.LigCaretList = None
        ours["GDEF"] = readings.layout(font)["GDEF"]
        for tag, table in {**theirs, "GSUB": readings.layout(departure)["GSUB"]}.items():
            assert tag == "GPOS" or _unordered(ours[tag]) == _unordered(table), tag
        kinds = [
            [lookup.LookupType for lookup in one["GPOS"].table.LookupList.Lookup] for one in (departure, font)
        ]
        assert kinds == [[4, 4, 4, 6, 6, 6]] * 2
        for index, kind in enumerate(kinds[0]):
            (marks, bases), (held_marks, held) = (_anchors(one, index) for one in (departure, font))
            assert held_marks == {
                name: (part, x - 350, y - 50 * (name in RINGS)) for name, (part, x, y) in marks.items()
            }, index
            assert kind == 4 or held == {
                name: [(x - 350, y) for x, y in on] for name, on in bases.items()
            }, index


@pytest.mark.parametrize("style", readings.STYLES)
def test_marks_attach_to_every_glyph_of_departure_mono_s_with_ink(mono, style):
    """Each has an anchor for the marks above it and one for the marks below it: Departure Mono's where that has one, higher for the letters of `RAISED`, and otherwise the middle of the cell at the top of its ink, or at the bottom of its ink or the baseline, whichever is lower."""
    with TTFont(readings.DEPARTURE) as departure, TTFont(mono[style]) as font:
        theirs, ours = ({}, {})
        for one, held in ((departure, theirs), (font, ours)):
            for index in (0, 1, 2):
                for name, anchors in _anchors(one, index)[1].items():
                    assert name not in held, name
                    held[name] = anchors
        marks = _marks(departure)
        expected = {}
        for name in departure.getGlyphOrder():
            bounds = _bounds(readings.glyph(departure, name)["contours"])
            if not bounds or name in marks or name in (".notdef", "uni00AD"):
                continue
            inks = [(175, bounds[3]), (175, min(0, bounds[2]))]
            expected[name] = [anchor or ink for anchor, ink in zip(theirs.get(name, inks), inks, strict=True)]
            if name in RAISED:
                (x, y), below = expected[name]
                expected[name] = [(x, y + RAISED[name]), below]
    assert len(expected) > 1000 and ours == expected


# What a reading notices.


@pytest.fixture(scope="module")
def senior(tmp_path_factory) -> Path:
    return readings.compile_case("senior", tmp_path_factory.mktemp("senior"))["Regular"]


def _lookup(font: Any, tag: str, index: int) -> Any:
    return font[tag].table.LookupList.Lookup[index]


def _advance(font: Any) -> None:
    # The edit is to the table's bytes: fontTools leaves the advances of a last run of equal ones out of an hmtx it compiles, and counts fewer in hhea.
    metrics = DefaultTable("hmtx")
    data = bytearray(font.getTableData("hmtx"))
    at = 4 * font.getGlyphID("qsPea")
    data[at : at + 2] = (int.from_bytes(data[at : at + 2]) + 50).to_bytes(2)
    metrics.data = bytes(data)
    font["hmtx"] = metrics


def _contour(font: Any) -> None:
    charstring = font["CFF "].cff.topDictIndex[0].CharStrings["qsPea"]
    charstring.decompile()
    charstring.program[charstring.program.index("hmoveto") - 1] += 50


def _mapping(font: Any) -> None:
    for table in font["cmap"].tables:
        if table.format != 14:
            table.cmap[0xE650] = "qsTea"


def _sequence(font: Any) -> None:
    (table,) = (table for table in font["cmap"].tables if table.format == 14)
    table.uvsDict[0xFE01] = [(0xE652, "qsOy")]


def _name(font: Any) -> None:
    font["name"].setName("Another Name", 4, 3, 1, 0x409)


def _ascent(font: Any) -> None:
    font["hhea"].ascent += 50


def _strikeout(font: Any) -> None:
    font["OS/2"].yStrikeoutPosition += 50


def _underline(font: Any) -> None:
    font["post"].underlinePosition += 50


def _mark(font: Any) -> None:
    font["GDEF"].table.GlyphClassDef.classDefs["uni0301"] = 1


def _latin_pair(font: Any) -> None:
    """A against the acute accent."""
    _lookup(font, "GPOS", 0).SubTable[0].ClassDef2.classDefs.clear()


def _rune_pair(font: Any) -> None:
    """·Pea before ·Oy, less the rule across a ZWNJ, which stays."""
    del _lookup(font, "GPOS", 4).SubTable[0].ChainPosRuleSet[0].ChainPosRule[0]


def _kern_value(font: Any) -> None:
    _lookup(font, "GPOS", 3).SubTable[0].Value.XAdvance += 50


def _anchor(font: Any) -> None:
    _lookup(font, "GPOS", 2).SubTable[0].EntryExitRecord[0].ExitAnchor.YCoordinate += 50


def _substitute(font: Any) -> None:
    _lookup(font, "GSUB", 1).SubTable[0].mapping["qsTea"] = "qsOy"


def _context(font: Any) -> None:
    _lookup(font, "GSUB", 2).SubTable[0].LookAheadCoverage[0].glyphs.remove("qsOy")


def _registration(font: Any) -> None:
    font["GSUB"].table.FeatureList.FeatureRecord[0].Feature.LookupListIndex.remove(2)


@pytest.mark.parametrize(
    ("part", "edit"),
    [
        ("glyphs", _advance),
        ("glyphs", _contour),
        ("cmap", _mapping),
        ("cmap", _sequence),
        ("names", _name),
        ("hhea", _ascent),
        ("OS/2", _strikeout),
        ("post", _underline),
        ("GDEF", _mark),
        ("GPOS", _latin_pair),
        ("GPOS", _rune_pair),
        ("GPOS", _kern_value),
        ("GPOS", _anchor),
        ("GSUB", _substitute),
        ("GSUB", _context),
        ("GSUB", _registration),
    ],
)
def test_a_reading_notices_a_change_to_a_font(senior, tmp_path, part, edit: Callable[[Any], None]):
    """An edit made in the compiled font changes the part of the reading that holds what it edits, and no other."""
    edited = tmp_path / "edited.otf"
    with TTFont(senior, recalcBBoxes=False, recalcTimestamp=False) as font:
        edit(font)
        font.save(edited)
    before, after = readings.reading(senior), readings.reading(edited)
    assert [name for name in before if after[name] != before[name]] == [part]
