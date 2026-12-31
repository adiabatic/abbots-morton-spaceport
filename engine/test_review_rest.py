"""Tests that a review corpus says everything two fonts differ in (`engine/sweep-blood/review_rest.blood`): whole corpora of the mini fixture alphabet, whose font is given what the shipped font has beside its letters (kerning, mark attachment and composition outside Quikscript, a set that settles nothing, a second character map and variation sequences), compared with one accepted snapshot of it. Each edit of the font is a unit or a line the corpus build prints, and a font that differs only in its stamps is neither."""

from __future__ import annotations

import copy
import dataclasses
import json
import random
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

from engine.fixtures import rune_store
from engine.pipeline.model import Bitmap, Condition, GlyphRecord, PolicyRecord, When
from engine.review import build, snapshot
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_review_diff_units import _copy, _current, _kern_table, _mini_build, _without_tea_extension
from engine.test_review_identity import _renamed_half

DOT = "periodcentered"
MARK = "periodcentered.lowered"
MARK_POINT = 0x0307
VS1 = 0xFE00
TEA, SEE = 0xE652, 0xE65A
PIXEL = 50


def _glyph(name: str, *rows: str, y_offset: int = 0) -> GlyphRecord:
    return GlyphRecord(name=name, bitmap=rows, y_offset=y_offset)


# The font's Latin letters, a mark and a digit, each drawn its own way, and an alternate no code point has.
LATIN = (
    _glyph("a", "###", "# #", "###"),
    _glyph("b", "#  ", "###", "###"),
    _glyph("b.alt", "#  ", "# #", "###"),
    _glyph("f", "###", "#  ", "## ", "#  "),
    _glyph("i", "#", " ", "#", "#"),
    _glyph("dotlessi", "#", "#"),
    _glyph("j", " #", "  ", " #", "##", y_offset=-1),
    _glyph("five", "###", "#  ", "###", "  #", "###"),
    _glyph("uni0301", "##", y_offset=6),
)


def _is_mark(name: str) -> bool:
    return name == MARK or name.startswith("uni03")


@dataclasses.dataclass(frozen=True)
class Font:
    """What a build of the mini alphabet's font is given beside its letters. `leaves_space_for_j` picks the glyphs of the class that kerns before a `j`, which as in the shipped font is every glyph but the marks, `skips_marks` is whether the `kern` lookups pass over marks, as nearly all of the shipped font's do, and `midword` the ones the namer dot keeps its height after."""

    glyphs: tuple[GlyphRecord, ...] = LATIN
    against_f: tuple[str, ...] = ("a",)
    leaves_space_for_j: Callable[[str], bool] = lambda name: not _is_mark(name)
    skips_marks: bool = True
    by_f: int = -50
    overlay_kern: int = -50
    letters_kern: int = -50
    acute_at: tuple[int, int] = (100, 300)
    alternates_acute_at: tuple[int, int] = (100, 300)
    acute_by: tuple[int, int] = (0, 0)
    combining: tuple[str, ...] = ("uni0301",)
    midword: tuple[str, ...] = ("a", "b", "f", "five", "i", "j")
    locked_see: str = "qsSee.ss10"
    kern_rows: tuple[tuple, ...] = ()
    composed: tuple[Any, ...] = ()
    more: tuple[Any, ...] = ()

    def glyph_classes(self) -> dict[str, int]:
        """The GDEF class of each glyph that has one: 3 for the marks, 1 for the space, the dot and the letters."""
        latin = {glyph.name: 3 if _is_mark(glyph.name) else 1 for glyph in self.glyphs}
        return {"space": 1, DOT: 1, MARK: 3, **latin}

    def features(self, names: list[str]) -> list[Any]:
        """The feature statements of the font beside the runes': `composed` among the `ccmp` substitutions, and `more` after everything."""
        spaced = [name for name in names if self.leaves_space_for_j(name)]

        def kern(value: int) -> list[int]:
            return [0, 0, value, 0]

        def lookup(name: str, *statements: Any) -> dict[str, Any]:
            return {"lookup": name, "skips_marks": self.skips_marks, "statements": list(statements)}

        return [
            {"mark_class": "@ABOVE", "glyphs": MARK, "anchor": [0, 0]},
            {"mark_class": "@ACUTE", "glyphs": "uni0301", "anchor": list(self.acute_by)},
            {
                "feature": "ccmp",
                "statements": [
                    {"sub": [DOT, "space"], "by": "uni200C"},
                    {
                        "chain": "sub",
                        "before": [],
                        "at": [["i"]],
                        "after": [list(self.combining)],
                        "by": "dotlessi",
                    },
                    *self.composed,
                ],
            },
            {
                "feature": "ss12",
                "statements": [
                    {"sub": [DOT], "by": MARK},
                    {"sub": ["qsSee.noentry"], "by": "qsSee.ss10"},
                    {"sub": ["qsSee.normal.locked"], "by": self.locked_see},
                ],
            },
            {
                "lookup": "by_letter",
                "statements": [
                    {"pos": ["qsPea.full"], "value": kern(self.letters_kern)},
                    {"pos": ["five"], "value": kern(-50)},
                ],
            },
            {
                "feature": "kern",
                "statements": [
                    lookup(
                        "pairs",
                        {"pos": [DOT, DOT], "value": kern(-50)},
                        {"pos": [["f"], list(self.against_f)], "value": kern(self.by_f)},
                    ),
                    lookup("before_j", {"pos": [spaced, ["j"]], "value": kern(-50)}),
                    lookup(
                        "overlay",
                        {
                            "pos": [["qsPea.ss10", "qsTea.ss10"], ["qsPea.ss10"]],
                            "value": kern(self.overlay_kern),
                        },
                    ),
                    lookup(
                        "letters",
                        {
                            "chain": "pos",
                            "before": [],
                            "at": [["qsPea.full", "by_letter"]],
                            "after": ["qsMay.loop"],
                        },
                        {
                            "chain": "pos",
                            "before": [],
                            "at": [["five", "by_letter"]],
                            "after": ["qsPea.full"],
                        },
                    ),
                ],
            },
            {
                "feature": "mark",
                "statements": [
                    {"base": DOT, "anchors": [[100, 300, "@ABOVE"]]},
                    {"base": "a", "anchors": [[*self.acute_at, "@ACUTE"]]},
                    {"base": "b.alt", "anchors": [[*self.alternates_acute_at, "@ACUTE"]]},
                ],
            },
            *self.more,
        ]


def _opened(path: Path) -> TTFont:
    """The font, whose modification time and bounding boxes a save leaves as they are, so an edit that edits nothing gives the same bytes."""
    return TTFont(path, recalcTimestamp=False, recalcBBoxes=False)


def _table(font: TTFont, tag: str) -> Any:
    """One table of the font, whose fields fontTools declares no types for."""
    return font[tag]


def _built(out: Path, inputs: str, spec=None, font: Font = Font()) -> Path:
    """A build of `spec`, the mini alphabet as it is where none is given, whose font holds what `font` says and is written by a second pass through fontTools."""
    built = _mini_build(
        spec or kernable_spec(),
        out,
        inputs,
        beside=font.glyphs,
        midword=font.midword,
        fea=font.features,
    )
    if font.kern_rows:
        (built / "kern.tsv").write_text(_kern_table(font.kern_rows), encoding="utf-8")
    path = built / "Senior-Regular.otf"
    opened = _opened(path)
    _finished(opened, font)
    opened.save(path)
    # A second pass through fontTools is what every edit below is written by, so an edit differs from the accepted font in the edit alone.
    _opened(path).save(path)
    return built


def _finished(font: TTFont, holds: Font) -> None:
    """Give the font its glyph classes (`Font.glyph_classes`), a glyph nothing reaches, a code point for the mark, and a variation sequence that names a glyph and one that keeps its base's."""
    _table(font, "GDEF").table.GlyphClassDef.classDefs = holds.glyph_classes()
    _added_glyph("speck")(font)
    for table in _table(font, "cmap").tables:
        table.cmap[MARK_POINT] = MARK
    variations = CmapSubtable.newSubtable(14)
    variations.platformID, variations.platEncID, variations.language = 0, 5, 0xFF
    variations.cmap = {}
    variations.uvsDict = {VS1: [(TEA, "qsTea.full"), (SEE, None)]}
    _table(font, "cmap").tables.append(variations)


def _accepted_world(build_once, name: str, font: Font = Font()) -> tuple[Path, Path, snapshot.Snapshot]:
    """The directory `build_once` makes under `name` once a run, the accepted build of `font` in it, and that build's snapshot, current under its `home`."""

    def make(root: Path) -> None:
        accepted = _built(root / "accepted", "fp-accepted", font=font)
        snapshot.take(accepted, root / "home", repo_root=rune_store.checkout(kernable_spec()))

    root = build_once(name, make)
    return root, root / "accepted", _current(root / "home")


@pytest.fixture(scope="module")
def world(build_once):
    return _accepted_world(build_once, "review-rest")


class Corpus:
    def __init__(self, out: Path, manifest: dict) -> None:
        self.manifest = manifest
        self.unshown = manifest["font_changes"]["unshown"]
        self.units = [
            unit
            for meta in manifest["classes"]
            for shard in meta["shards"]
            for unit in json.loads((out / shard).read_text(encoding="utf-8"))
        ]
        self.human = [unit for unit in self.units if unit["id"] in set(manifest["human_unit_ids"])]

    def one(self, start: str) -> dict:
        (unit,) = [
            unit for unit in self.units if any(part.startswith(start) for part in unit["row_key"].split("; "))
        ]
        return unit


def _against(world, new: Path, spec=None) -> Corpus:
    _root, _accepted, taken = world
    out = new.parent / f"out-{new.name}"
    manifest = build.build_table_diff(
        out, taken.directory, new, checkout=rune_store.checkout(spec or kernable_spec())
    )
    return Corpus(out, manifest)


def _edited(world, tmp_path: Path, edit) -> Corpus:
    """The corpus of the accepted build with its font edited by `edit`."""
    _root, accepted, _taken = world
    new = _copy(accepted, tmp_path / "new")
    path = new / "Senior-Regular.otf"
    font = _opened(path)
    edit(font)
    font.save(path)
    assert path.read_bytes() != (accepted / "Senior-Regular.otf").read_bytes()
    return _against(world, new)


# ---------------------------------------------------------------- the edits


def _lookups(font: TTFont, table: str, tag: str):
    layout = _table(font, table).table
    (record,) = [record for record in layout.FeatureList.FeatureRecord if record.FeatureTag == tag]
    return [layout.LookupList.Lookup[index] for index in record.Feature.LookupListIndex]


def _subtables(font: TTFont, table: str, tag: str):
    return [
        getattr(subtable, "ExtSubTable", subtable)
        for lookup in _lookups(font, table, tag)
        for subtable in lookup.SubTable
    ]


def _kern(font: TTFont) -> None:
    (pairs,) = [one for one in _subtables(font, "GPOS", "kern") if getattr(one, "PairSet", None)]
    row = pairs.PairSet[pairs.Coverage.glyphs.index(DOT)]
    row.PairValueRecord[0].Value1.XAdvance = -100


def _no_kern(font: TTFont) -> None:
    layout = _table(font, "GPOS").table
    records = [record for record in layout.FeatureList.FeatureRecord if record.FeatureTag != "kern"]
    keep = [layout.FeatureList.FeatureRecord.index(record) for record in records]
    layout.FeatureList.FeatureRecord, layout.FeatureList.FeatureCount = records, len(records)
    for script in layout.ScriptList.ScriptRecord:
        languages = [
            script.Script.DefaultLangSys,
            *(record.LangSys for record in script.Script.LangSysRecord),
        ]
        for language in filter(None, languages):
            language.FeatureIndex = [keep.index(at) for at in language.FeatureIndex if at in keep]
            language.FeatureCount = len(language.FeatureIndex)


def _overlay(font: TTFont):
    """The subtable that kerns the letters' `ss10` glyphs."""
    (classes,) = [
        one
        for one in _subtables(font, "GPOS", "kern")
        if "qsPea.ss10" in one.Coverage.glyphs and "a" not in one.Coverage.glyphs
    ]
    return classes


def _kern_class(font: TTFont) -> None:
    classes = _overlay(font)
    classes.Coverage.glyphs = [
        name for name in font.getGlyphOrder() if name in {*classes.Coverage.glyphs, "qsSee.ss10"}
    ]
    if classes.ClassDef1.classDefs:
        classes.ClassDef1.classDefs["qsSee.ss10"] = classes.ClassDef1.classDefs["qsPea.ss10"]


def _mark(font: TTFont) -> None:
    for attach in _subtables(font, "GPOS", "mark"):
        if DOT in attach.BaseCoverage.glyphs:
            record = attach.BaseArray.BaseRecord[attach.BaseCoverage.glyphs.index(DOT)]
            (anchor,) = filter(None, record.BaseAnchor)
            anchor.YCoordinate += PIXEL


def _compose(font: TTFont) -> None:
    (ligatures,) = [one for one in _subtables(font, "GSUB", "ccmp") if hasattr(one, "ligatures")]
    ligatures.ligatures[DOT][0].LigGlyph = "qsPea.ss10"


def _set_does_otherwise(font: TTFont) -> None:
    for subtable in _subtables(font, "GSUB", "ss12"):
        if DOT in subtable.mapping:
            subtable.mapping[DOT] = "qsPea.ss10"


def _set_does_otherwise_out_of_sight(font: TTFont) -> None:
    for subtable in _subtables(font, "GSUB", "ss12"):
        if "qsSee.noentry" in subtable.mapping:
            subtable.mapping["qsSee.noentry"] = "qsPea.ss10"


def _remapped(font: TTFont) -> None:
    for table in _table(font, "cmap").tables:
        if table.format != 14:
            table.cmap[0xB7] = MARK


def _mapped(font: TTFont) -> None:
    for table in _table(font, "cmap").tables:
        if table.format != 14:
            table.cmap[0x2022] = DOT


def _unmapped(font: TTFont) -> None:
    for table in _table(font, "cmap").tables:
        if table.format != 14:
            # The subtables fontTools reads from one offset share one dictionary.
            table.cmap.pop(MARK_POINT, None)


def _one_map_only(font: TTFont) -> None:
    table = next(
        table for table in _table(font, "cmap").tables if table.platformID == 0 and table.format != 14
    )
    table.cmap = dict(table.cmap)
    table.cmap[0xB7] = MARK


def _map_gone(font: TTFont) -> None:
    _table(font, "cmap").tables = [
        table for table in _table(font, "cmap").tables if table.platformID != 0 or table.format == 14
    ]


def _sequences(font: TTFont, given: dict) -> None:
    (table,) = [table for table in _table(font, "cmap").tables if table.format == 14]
    # A subtable is compiled from the bytes it was read from until its sequences are read.
    assert table.uvsDict != given
    table.uvsDict = given


def _variation(font: TTFont) -> None:
    _sequences(font, {VS1: [(TEA, "qsSee.ss10"), (SEE, None)]})


def _no_variation(font: TTFont) -> None:
    _sequences(font, {VS1: [(TEA, "qsTea.full")]})


def _renamed_glyph(old: str, new: str):
    def edit(font: TTFont) -> None:
        # Every table that names glyphs is read under the old names before the order moves.
        font.ensureDecompiled(recurse=True)
        top = _table(font, "CFF ").cff.topDictIndex[0]
        order = [new if name == old else name for name in font.getGlyphOrder()]
        charstrings = top.CharStrings.charStrings
        charstrings[new] = charstrings.pop(old)
        top.charset = order
        font.setGlyphOrder(order)
        _table(font, "hmtx").metrics[new] = _table(font, "hmtx").metrics.pop(old)

    return edit


def _added_glyph(name: str):
    """An edit that adds a speck a pixel square, which no code point, rule or text reaches."""

    def edit(font: TTFont) -> None:
        pen = T2CharStringPen(200, None)
        pen.moveTo((0, 0))
        for point in ((PIXEL, 0), (PIXEL, PIXEL), (0, PIXEL)):
            pen.lineTo(point)
        pen.closePath()
        cff = _table(font, "CFF ").cff
        top = cff.topDictIndex[0]
        strings = top.CharStrings
        strings.charStringsIndex.append(pen.getCharString(top.Private, cff.GlobalSubrs))
        strings.charStrings[name] = len(strings.charStringsIndex) - 1
        order = [*font.getGlyphOrder(), name]
        top.charset = order
        font.setGlyphOrder(order)
        _table(font, "hmtx").metrics[name] = (200, 0)

    return edit


def _field(tag: str, name: str, by: int = 1):
    def edit(font: TTFont) -> None:
        table = _table(font, tag)
        setattr(table, name, getattr(table, name) + by)

    return edit


def _named(identifier: int, text: str):
    def edit(font: TTFont) -> None:
        _table(font, "name").setName(text, identifier, 3, 1, 0x409)

    return edit


def _gdef(font: TTFont) -> None:
    _table(font, "GDEF").table.GlyphClassDef.classDefs[MARK] = 1


def _top(font: TTFont) -> None:
    _table(font, "CFF ").cff.topDictIndex[0].UnderlinePosition = -123


def _private(font: TTFont) -> None:
    _table(font, "CFF ").cff.topDictIndex[0].Private.BlueValues = [-10, 0, 500, 510]


def _new_table(font: TTFont) -> None:
    table: Any = newTable("DSIG")
    table.ulVersion, table.usFlag, table.usNumSigs, table.signatureRecords = 1, 0, 0, []
    font["DSIG"] = table


def _no_gasp(font: TTFont) -> None:
    del font["gasp"]


def _gasp(font: TTFont) -> None:
    _table(font, "gasp").gaspRange = {8: 1, 0xFFFF: 2}


def _calt(font: TTFont) -> None:
    lookups = _table(font, "GSUB").table.LookupList.Lookup
    (single,) = [lookup.SubTable[0] for index, lookup in enumerate(lookups) if index == 9]
    source = sorted(single.mapping)[0]
    single.mapping[source] = "qsPea.ss10"


def _flag(font: TTFont) -> None:
    """The first kern lookup no longer passes over marks."""
    first, *_others = _lookups(font, "GPOS", "kern")
    assert first.LookupFlag == 8
    first.LookupFlag = 0


def _cursive(font: TTFont) -> None:
    layout = _table(font, "GPOS").table
    layout.LookupList.Lookup[0].LookupFlag ^= 1


def _regrouped(font: TTFont) -> None:
    """The pairs of the first kern lookup put in a lookup of their own each."""
    layout = _table(font, "GPOS").table
    (record,) = [record for record in layout.FeatureList.FeatureRecord if record.FeatureTag == "kern"]
    first = layout.LookupList.Lookup[record.Feature.LookupListIndex[0]]
    another = copy.deepcopy(first)
    first.SubTable, another.SubTable = first.SubTable[:1], another.SubTable[1:]
    assert first.SubTable and another.SubTable
    first.SubTableCount, another.SubTableCount = len(first.SubTable), len(another.SubTable)
    layout.LookupList.Lookup.append(another)
    layout.LookupList.LookupCount += 1
    record.Feature.LookupListIndex.append(layout.LookupList.LookupCount - 1)
    record.Feature.LookupCount += 1


def _feature_variations(font: TTFont) -> None:
    """A substitution of the kerning feature's lookups under a condition no font without axes meets, beside a glyph more, which numbers nothing anew but the order."""
    from fontTools.ttLib.tables import otTables

    tables: Any = otTables
    _added_glyph("another")(font)
    layout = _table(font, "GSUB").table
    variations = tables.FeatureVariations()
    variations.Version, variations.FeatureVariationRecord = 0x00010000, []
    record = tables.FeatureVariationRecord()
    record.ConditionSet = tables.ConditionSet()
    record.ConditionSet.ConditionTable = []
    record.FeatureTableSubstitution = tables.FeatureTableSubstitution()
    record.FeatureTableSubstitution.Version = 0x00010000
    record.FeatureTableSubstitution.SubstitutionRecord = []
    variations.FeatureVariationRecord.append(record)
    layout.Version, layout.FeatureVariations = 0x00010001, variations


def _script(font: TTFont) -> None:
    layout = _table(font, "GPOS").table
    record = copy.deepcopy(layout.ScriptList.ScriptRecord[0])
    record.ScriptTag = "latn"
    layout.ScriptList.ScriptRecord.append(record)
    layout.ScriptList.ScriptRecord.sort(key=lambda one: one.ScriptTag)
    layout.ScriptList.ScriptCount += 1


UNITS = {
    "a kern pair": (_kern, "glyph pairs U+00B7+00B7: the first's advance -1 -> the first's advance -2"),
    "no kerning": (
        _no_kern,
        "glyph pairs U+00B7+00B7: the first's advance -1 -> unadjusted",
        "GPOS kern: 168 pairs of glyphs no unit shows: 165 glyphs of 9 Quikscript letters, b.alt before j, advance -1 -> no kerning; qsPea.ss10, qsTea.ss10 before qsPea.ss10, advance -1 -> no kerning",
        "GPOS kern: its contextual rules differ, with no changed row in the kern table",
    ),
    "a mark's attachment": (_mark, "glyph pairs U+00B7+0307: "),
    "a composition": (
        _compose,
        "glyph pairs U+00B7+0020: uni200C -> qsPea.ss10",
    ),
    "what a set does": (_set_does_otherwise, f"glyph set ss12 on U+00B7: {MARK} -> qsPea.ss10"),
    "a code point's glyph": (_remapped, f"glyph at U+00B7: {DOT} -> {MARK}"),
    "a new code point": (_mapped, f"glyph at U+2022: none -> {DOT}"),
    "a code point gone": (_unmapped, f"glyph at U+0307: {MARK} -> none"),
    "a variation sequence": (_variation, "glyph at U+E652 U+FE00: qsTea.full -> qsSee.ss10"),
    "a variation sequence gone": (_no_variation, "glyph at U+E65A U+FE00: its base's glyph -> none"),
    "a glyph no text holds": (_added_glyph("another"), "glyph another: added"),
}

LINES = {
    "what a set does to no letter alone": (
        _set_does_otherwise_out_of_sight,
        "GSUB ss12: 2 changed rules no unit shows: without \u201cqsSee.noentry becomes qsSee.ss10\u201d; with \u201cqsSee.noentry becomes qsPea.ss10\u201d",
    ),
    "a glyph no text kerns joining a kern class": (
        _kern_class,
        "GPOS kern: 1 pair of glyphs no unit shows: qsSee.ss10 before qsPea.ss10, no kerning -> advance -1",
    ),
    "a map that is not the best": (
        _one_map_only,
        "the character map for platform 0, encoding 3, gives 1 code point another glyph: U+00B7",
    ),
    "a map gone": (_map_gone, "the character map for platform 0, encoding 3, is gone"),
    "a glyph no text holds renamed": (
        _renamed_glyph("speck", "fleck"),
        "1 glyph drawn as before under another name, in no text the corpus shows: speck -> fleck",
    ),
    "the line height": (_field("hhea", "ascent", 50), "hhea ascender: "),
    "the typographic height": (_field("OS/2", "sTypoAscender", 50), "OS/2 sTypoAscender: "),
    "the underline": (_field("post", "underlinePosition"), "post underlinePosition: "),
    "the strikeout line": (_field("OS/2", "yStrikeoutPosition"), "OS/2 yStrikeoutPosition: "),
    "the header's flags": (_field("head", "flags", 4), "head flags: "),
    "the family name": (_named(1, "Another"), "name 1, the family name: "),
    "a version string that is no version": (_named(5, "nonsense"), "name 5, the version: "),
    "a GDEF class": (_gdef, f"the GDEF class of 1 glyph: {MARK} mark -> base"),
    "the CFF's top dictionary": (_top, "the CFF's top dictionary operator 12 3: "),
    "the CFF's private dictionary": (_private, "the CFF's private dictionary: "),
    "a new table": (_new_table, "the DSIG table is new"),
    "a table gone": (_no_gasp, "the gasp table is gone"),
    "another table": (_gasp, "the gasp table differs, "),
    "a settling rule with no changed row": (
        _calt,
        "GSUB calt: its contextual rules differ, with no changed row",
    ),
    "a lookup's flag": (
        _flag,
        "GPOS kern: lookups that skip marks (flag 8) in the accepted build skip nothing (flag 0), so a mark between two glyphs keeps them apart: they adjust 2 pairs of glyphs (f before a; periodcentered before periodcentered)",
    ),
    "a kern lookup split in two": (
        _regrouped,
        "GPOS kern: its lookups hold the same rules in another order, grouping or with other flags",
    ),
    "a cursive lookup's flag": (_cursive, "GPOS curs: its lookups hold the same rules in another"),
    "another script": (_script, "GPOS lists its features for other scripts: "),
}


@pytest.mark.parametrize("name", UNITS)
def test_a_change_beside_the_tables_and_the_letters_is_a_unit_the_owner_judges(world, tmp_path, name):
    edit, key, *lines = UNITS[name]
    corpus = _edited(world, tmp_path, edit)
    unit = corpus.one(key)
    assert unit in corpus.human, unit["row_key"]
    assert unit["class"] == "glyphs"
    assert corpus.unshown == lines


def _with_a_acute(accent: str = "  ##") -> Font:
    """The accepted font with a glyph for á, as wide as the `a` and drawn over its whole advance, with `accent` as its top row. The default is where the font without the glyph attaches the accent to the `a`."""
    rows = (accent, *["    "] * 9, "### ", "# # ", "### ")
    return _font(glyphs=(*LATIN, GlyphRecord(name="aacute", bitmap=rows, advance_width=4)))


def _machine_approved(corpus: Corpus, unit: dict) -> bool:
    """Whether a machine check approves the unit, with what the manifest says of it held to that: an approved one is counted in its class and is no human unit, and any other is one."""
    approved = unit["ink_identical"] or unit["picture_identical"]
    assert (unit in corpus.human) is not approved
    (meta,) = [meta for meta in corpus.manifest["classes"] if meta["id"] == unit["class"]]
    assert meta["unit_count"] == len(corpus.units)
    assert meta["machine_approved_count"] == len(corpus.units) - len(corpus.human)
    return approved


def test_an_added_character_that_draws_as_its_parts_did_is_machine_approved(world, tmp_path):
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=_with_a_acute()))
    unit = corpus.one("glyph at U+00E1: none -> aacute")
    assert unit["row_key"].startswith("glyph aacute: added; ")
    assert _machine_approved(corpus, unit)
    why = "the accepted build has no U+00E1 and draws the same picture from its parts, a + uni0301"
    assert unit["summary"].endswith(f"; {why}")
    assert unit["explain"].endswith(f"\nmachine-approved: {why}")


def test_an_added_character_that_draws_otherwise_than_its_parts_is_judged(world, tmp_path):
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=_with_a_acute(" ## ")))
    unit = corpus.one("glyph at U+00E1: none -> aacute")
    assert not _machine_approved(corpus, unit)
    assert "same picture" not in unit["summary"] + unit["explain"]


def test_an_added_character_that_draws_the_missing_glyph_box_is_judged(world, tmp_path):
    """The new map gives U+2022 to `.notdef`, the box that the accepted font draws for a character it lacks."""

    def edit(font: TTFont) -> None:
        for table in _table(font, "cmap").tables:
            if table.format != 14:
                table.cmap[0x2022] = ".notdef"

    corpus = _edited(world, tmp_path, edit)
    unit = corpus.one("glyph at U+2022: none -> .notdef")
    assert not _machine_approved(corpus, unit)
    assert (unit["before"]["glyphs"], unit["after"]["cells"]) == ([".notdef"], [".notdef"])


def test_an_added_character_drawn_as_the_missing_glyph_box_is_judged(world, tmp_path):
    """U+2022 has a glyph of its own with the box's picture, so only the accepted font shapes it with `.notdef`."""
    box = GlyphRecord(name="bullet", bitmap=(" ####  ",) * 5, advance_width=7)
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=_font(glyphs=(*LATIN, box))))
    unit = corpus.one("glyph at U+2022: none -> bullet")
    assert not _machine_approved(corpus, unit)
    assert (unit["before"]["glyphs"], unit["after"]["cells"]) == ([".notdef"], ["bullet"])


def test_a_character_gone_is_judged_though_its_parts_draw_the_same_picture(world, tmp_path):
    """The runs draw alike, as the added character's do in the other direction, and the font has a character less."""
    _root, without, _taken = world
    accepted = _built(tmp_path / "accepted", "fp-accepted", font=_with_a_acute())
    taken = snapshot.take(accepted, tmp_path / "home", repo_root=rune_store.checkout(kernable_spec()))
    corpus = _against((tmp_path, accepted, taken), _copy(without, tmp_path / "new"))
    unit = corpus.one("glyph at U+00E1: aacute -> none")
    assert unit["row_key"].startswith("glyph aacute: removed; ")
    assert not _machine_approved(corpus, unit)
    assert (unit["before"]["glyphs"], unit["after"]["cells"]) == (["aacute"], ["a", "uni0301"])


def test_an_added_variation_sequence_that_draws_its_base_is_judged(world, tmp_path):
    """The accepted font shapes a selector it has no sequence for as a space of no width, so both fonts draw the `a` alone."""

    def edit(font: TTFont) -> None:
        _sequences(font, {VS1: [(ord("a"), None), (TEA, "qsTea.full"), (SEE, None)]})

    corpus = _edited(world, tmp_path, edit)
    unit = corpus.one("glyph at U+0061 U+FE00: none -> its base's glyph")
    assert not _machine_approved(corpus, unit)
    assert (unit["before"]["glyphs"], unit["after"]["cells"]) == (["a", "space"], ["a"])


@pytest.mark.parametrize("name", LINES)
def test_a_change_no_unit_can_show_is_a_line(world, tmp_path, name):
    edit, line = LINES[name]
    corpus = _edited(world, tmp_path, edit)
    assert [said for said in corpus.unshown if said.startswith(line)], corpus.unshown
    assert corpus.units == []


def test_stamps_alone_are_no_change(world, tmp_path):
    def stamped(font: TTFont) -> None:
        _table(font, "head").fontRevision = 99.0
        _table(font, "head").created += 100
        for record in [record for record in _table(font, "name").names if record.nameID in (3, 5)]:
            text = "Version 99.000" if record.nameID == 5 else "another build"
            _table(font, "name").setName(
                text, record.nameID, record.platformID, record.platEncID, record.langID
            )

    corpus = _edited(world, tmp_path, stamped)
    assert (corpus.units, corpus.unshown) == ([], [])


def test_the_build_prints_every_line(world, tmp_path, capfd):
    corpus = _edited(world, tmp_path, _no_gasp)
    printed = capfd.readouterr().err
    assert (
        "1 difference between the fonts that no unit shows, which an accept takes with the units:" in printed
    )
    assert all(f"  {line}\n" in printed for line in corpus.unshown)


def _table_spans(data: bytes) -> dict[str, tuple[int, int]]:
    count = struct.unpack(">H", data[4:6])[0]
    spans = {}
    for at in range(count):
        tag, _sum, offset, length = struct.unpack(">4sLLL", data[12 + 16 * at : 28 + 16 * at])
        spans[tag.decode("ascii")] = (offset, length)
    return spans


def _stamps(font: TTFont, data: bytes) -> dict[str, set[int]]:
    """The bytes of each table that are stamps: `head`'s font revision, checksum and two times, and the name table's version strings and unique identifiers, but for the version's first word, without which it is no version."""
    table = data[slice(*_span(data, "name"))]
    names: set[int] = set()
    for record in _table(font, "name").names:
        if record.nameID in (3, 5):
            text = record.toBytes()
            skipped = len("Version ".encode(record.getEncoding())) if record.nameID == 5 else 0
            at = table.index(text)
            names |= set(range(at + skipped, at + len(text)))
    return {"head": {*range(4, 12), *range(20, 36)}, "name": names}


def _span(data: bytes, tag: str) -> tuple[int, int]:
    offset, length = _table_spans(data)[tag]
    return offset, offset + length


def test_any_byte_of_any_table_that_differs_is_a_unit_a_line_or_a_refusal(world, tmp_path):
    """One byte of each table, and more of the large ones, is changed at a place a fixed seed picks. A font the build then cannot read refuses the corpus, and any other gives a unit or a line."""
    _root, accepted, _taken = world
    data = (accepted / "Senior-Regular.otf").read_bytes()
    stamps = _stamps(_opened(accepted / "Senior-Regular.otf"), data)
    rng = random.Random(20261222)
    silent = []
    refused = said = 0
    new = _copy(accepted, tmp_path / "new")
    for tag, (offset, length) in sorted(_table_spans(data).items()):
        for _ in range(6 if length > 400 else 3):
            at = rng.randrange(length)
            if at in stamps.get(tag, ()):
                continue
            changed = bytearray(data)
            changed[offset + at] ^= 1 << rng.randrange(8)
            (new / "Senior-Regular.otf").write_bytes(changed)
            try:
                corpus = _against(world, new)
            except SystemExit:
                refused += 1
                continue
            said += 1
            if not corpus.units and not corpus.unshown:
                silent.append((tag, at))
    assert silent == []
    assert said > 25 and refused < said


ACCEPTED = Font()


def _tea(**changes):
    """The mini spec with ·Tea's policy changed."""
    spec = kernable_spec()
    tea = spec.runes["qsTea"]
    policy = dataclasses.replace(tea.policy, **{name: made(tea.policy) for name, made in changes.items()})
    return dataclasses.replace(spec, runes={**spec.runes, "qsTea": dataclasses.replace(tea, policy=policy)})


def _without_half_day():
    """The mini spec with ·Day's half stance dropped, whose full stance's glyphs join nothing at the baseline before them."""
    spec = kernable_spec()
    day = spec.runes["qsDay"]

    def kept(records):
        return tuple(record for record in records if record.stance != "half")

    policy = dataclasses.replace(
        day.policy,
        order=("full",),
        refuse=kept(day.policy.refuse),
        extend=kept(day.policy.extend),
        contract=kept(day.policy.contract),
    )
    edited = dataclasses.replace(day, stances={"full": day.stances["full"]}, policy=policy)
    return dataclasses.replace(spec, runes={**spec.runes, "qsDay": edited})


def _see_drawn(*rows: str):
    """The mini spec with ·See's one stance drawn as `rows`."""
    spec = kernable_spec()
    see = spec.runes["qsSee"]
    normal = dataclasses.replace(see.stances["normal"], bitmap=Bitmap(rows))
    return dataclasses.replace(
        spec,
        runes={**spec.runes, "qsSee": dataclasses.replace(see, stances={**see.stances, "normal": normal})},
    )


HALF_TEA = ("#", "#", "#", "#", "#", " ", " ", " ", " ")
SHORT_SEE = ("####", "#   ", "####", "   #", "   #", "####")
REFUSED = PolicyRecord(
    kind="refuse",
    stance="half",
    entry="x-height",
    when=When(left=Condition(family=("qsUtter", "qsDay_qsUtter"))),
)
KERNED = (("qsPea", "qsPea", "qsMay", "qsMay[loop]", -2, "glyph_data/runes/qsPea.yaml:kern[0]", "all", ""),)


def _drawn(name: str, *rows: str) -> tuple[GlyphRecord, ...]:
    """The Latin glyphs with one drawn as `rows`, or with that one more."""
    return (*(record for record in LATIN if record.name != name), _glyph(name, *rows))


ORDINARY = {
    "a letter's extension taken out": lambda: (_without_tea_extension(kernable_spec()), ACCEPTED),
    "a longer extension": lambda: (
        _tea(extend=lambda policy: tuple(dataclasses.replace(one, by=2) for one in policy.extend)),
        ACCEPTED,
    ),
    "a stance renamed": lambda: (
        _renamed_half("demi", kernable_spec().runes["qsTea"].stances["half"].bitmap),
        ACCEPTED,
    ),
    "a new stance": lambda: (_renamed_half("demi", Bitmap(HALF_TEA)), ACCEPTED),
    "a stance redrawn": lambda: (_renamed_half("half", Bitmap(HALF_TEA)), ACCEPTED),
    "a stance dropped": lambda: (_without_half_day(), ACCEPTED),
    "a refusal": lambda: (_tea(refuse=lambda policy: (*policy.refuse, REFUSED)), ACCEPTED),
    "a letter of another height": lambda: (_see_drawn(*SHORT_SEE), ACCEPTED),
    "a letter kern": lambda: (None, _font(letters_kern=-100, kern_rows=KERNED)),
    "a Latin kern value": lambda: (None, _font(by_f=-100)),
    "a letter added to a Latin kern": lambda: (None, _font(against_f=("a", "b"))),
    "a letter taken out of a Latin kern": lambda: (None, _font(against_f=("b",))),
    "a Latin letter redrawn": lambda: (None, _font(glyphs=_drawn("b", "#   ", "####", "#  #", "####"))),
    "a new Latin letter": lambda: (
        None,
        _font(glyphs=_drawn("c", "###", "#  ", "###"), midword=(*ACCEPTED.midword, "c")),
    ),
    "a new combining mark": lambda: (
        None,
        _font(
            glyphs=(*LATIN, _glyph("uni0300", "# ", " #", y_offset=6)),
            combining=("uni0300", "uni0301"),
            more=(
                {"mark_class": "@GRAVE", "glyphs": "uni0300", "anchor": [0, 0]},
                {"feature": "mark", "statements": [{"base": "a", "anchors": [[100, 300, "@GRAVE"]]}]},
            ),
        ),
    ),
    "a mark's place": lambda: (None, _font(acute_at=(100, 350))),
    "a rune edit beside a Latin kern": lambda: (
        _without_tea_extension(kernable_spec()),
        _font(against_f=("a", "b")),
    ),
}


def _font(**changes) -> Font:
    return dataclasses.replace(ACCEPTED, **changes)


@pytest.mark.parametrize("name", ORDINARY)
def test_an_ordinary_edit_is_units_and_no_line(world, tmp_path, name):
    """An edit of a letter changes the settling rules, the cursive anchors, the glyphs and every rule that lists all glyphs together, and one of a Latin letter or its kerning the rules that hold it, which their units show, so no line repeats or misstates them."""
    spec, font = ORDINARY[name]()
    corpus = _against(world, _built(tmp_path / "new", "fp-new", spec, font), spec)
    assert corpus.units
    assert corpus.unshown == [], corpus.unshown
    if name == "a stance renamed":
        assert corpus.human == [unit for unit in corpus.human if not unit["codepoints"]]


def _keys(corpus: Corpus, start: str) -> list[str]:
    return sorted(unit["row_key"] for unit in corpus.units if unit["row_key"].startswith(start))


def test_a_namer_dot_rule_changed_beside_a_changed_row_is_a_unit(world, tmp_path):
    """The dot keeps its height after a digit no longer, in the same edit as a join row that changed."""
    spec = _without_tea_extension(kernable_spec())
    font = _font(midword=tuple(name for name in ACCEPTED.midword if name != "five"))
    corpus = _against(world, _built(tmp_path / "new", "fp-new", spec, font), spec)
    assert _keys(corpus, "join ")
    keys = _keys(corpus, "glyph contexts ")
    assert all(
        key.startswith("glyph contexts U+0035+00B7+") and key.endswith(f": {DOT} -> {MARK}") for key in keys
    )
    unit = corpus.one("glyph contexts U+0035+00B7+E667")
    assert unit in corpus.human and unit["kerning"] is False
    assert (
        "of three characters are drawn differently in the middle: periodcentered.lowered, where the accepted build has periodcentered"
        in unit["explain"]
    )
    assert "every text: U+0035+00B7+E667" in unit["explain"]
    assert corpus.unshown == []


def test_an_accent_attached_where_a_glyph_was_composed_is_units_and_no_line(tmp_path):
    """The new lookup that attaches the accent lists the mark with the anchor every other lookup gives it, which without a base's does nothing."""
    letter = _glyph("e", "###", "## ", "###")
    composed = _glyph("eacute", "## ", "###", "## ", "###")
    accepted = _font(glyphs=(*LATIN, letter, composed), composed=({"sub": ["e", "uni0301"], "by": "eacute"},))
    attached = _font(
        glyphs=(*LATIN, letter),
        more=({"feature": "mark", "statements": [{"base": "e", "anchors": [[100, 300, "@ACUTE"]]}]},),
    )
    taken = snapshot.take(
        _built(tmp_path / "accepted", "fp-accepted", font=accepted),
        tmp_path / "home",
        repo_root=rune_store.checkout(kernable_spec()),
    )
    corpus = _against((tmp_path, None, taken), _built(tmp_path / "new", "fp-new", font=attached))
    assert corpus.one("glyph eacute: ")["codepoints"] == "00E9"
    assert corpus.unshown == []


def test_a_mark_s_own_place_changed_is_said_of_a_base_no_text_reaches(world, tmp_path):
    font = _font(acute_by=(0, 50))
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=font))
    assert corpus.one("glyph pairs U+0061+0301")
    assert corpus.unshown == [
        "GPOS mark: 2 changed rules no unit shows: without \u201cb.alt takes uni0301 at (100, 300) by (0, 0)\u201d; with \u201cb.alt takes uni0301 at (100, 300) by (0, 50)\u201d"
    ]


def test_a_pair_kerned_otherwise_in_the_texts_of_a_changed_dot_rule_is_a_line(tmp_path):
    """The dot is lowered after a digit, and the lowered dot is kerned otherwise before ·Low, in one edit: the units of the dot's texts hold both glyphs side by side, and are drawn with kerning off."""

    def kern(by: int) -> tuple[Any, ...]:
        pair = {"pos": ["periodcentered.lowered", ["qsLow", "qsLow.sole"]], "value": [0, 0, by, 0]}
        return ({"feature": "kern", "statements": [pair]},)

    taken = snapshot.take(
        _built(tmp_path / "accepted", "fp-accepted", font=_font(more=kern(-50))),
        tmp_path / "home",
        repo_root=rune_store.checkout(kernable_spec()),
    )
    midword = tuple(name for name in ACCEPTED.midword if name != "five")
    font = _font(midword=midword, more=kern(-100))
    corpus = _against((tmp_path, None, taken), _built(tmp_path / "new", "fp-new", font=font))
    unit = corpus.one("glyph contexts U+0035+00B7+E667")
    assert unit["kerning"] is False
    assert corpus.unshown == [
        "GPOS kern: 2 pairs of glyphs no unit shows: periodcentered.lowered before qsLow, qsLow.sole, advance -1 -> advance -2"
    ]


def test_a_namer_dot_rule_no_text_of_three_characters_shows_is_a_line_beside_a_changed_row(world, tmp_path):
    spec = _without_tea_extension(kernable_spec())
    font = _font(midword=(*ACCEPTED.midword, "b.alt"))
    corpus = _against(world, _built(tmp_path / "new", "fp-new", spec, font), spec)
    assert _keys(corpus, "join ") and not _keys(corpus, "glyph contexts ")
    (line,) = corpus.unshown
    assert line.startswith(
        "GSUB calt: 1 changed rule no unit shows: \u201cperiodcentered is kept as it is after "
    )
    assert line.endswith("\u201d with b.alt")


def test_letters_taken_out_of_a_class_that_kerns_a_latin_letter_are_a_line_beside_its_unit(world, tmp_path):
    font = _font(against_f=("a", "b"), leaves_space_for_j=lambda name: not name.startswith("qsTea"))
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=font))
    assert [unit["row_key"] for unit in corpus.units] == [
        "glyph pairs U+0066+0062: unadjusted -> the first's advance -1"
    ]
    (line,) = corpus.unshown
    assert line == (
        "GPOS kern: 32 pairs of glyphs no unit shows: 32 glyphs of qsTea before j, advance -1 -> no kerning"
    )


def test_a_composition_says_the_glyphs_and_an_approval_is_of_them_alone(world, tmp_path):
    """Two builds compose one pair into two glyphs that draw alike, so their units show the same pictures and are two units."""
    corpora = []
    for name, first in (("one", "speck"), ("two", "another")):

        def edit(font: TTFont, name=first) -> None:
            _added_glyph("another")(font)
            (ligatures,) = [one for one in _subtables(font, "GSUB", "ccmp") if hasattr(one, "ligatures")]
            ligatures.ligatures[DOT][0].LigGlyph = name

        (tmp_path / name).mkdir()
        corpora.append(_edited(world, tmp_path / name, edit))
    units = [corpus.one("glyph pairs U+00B7+0020: uni200C -> ") for corpus in corpora]
    assert [unit["row_key"].split(" -> ")[1] for unit in units] == ["speck", "another"]
    assert "U+00B7+0020 is speck, where the accepted build has uni200C" in units[0]["explain"]
    assert "every pair: U+00B7+0020 uni200C -> speck" in units[0]["explain"]
    assert units[0]["id"] != units[1]["id"]


def test_the_first_unit_of_a_difference_lists_its_pairs_and_the_others_name_it(world, tmp_path):
    """The new build kerns no pair outside Quikscript before `j`: one difference, whose units each show one pair."""
    font = _font(leaves_space_for_j=lambda name: name.startswith("qs"))
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=font))
    units = [unit for unit in corpus.units if unit["row_key"].startswith("glyph pairs ")]
    assert len(units) > 2
    listing = [
        line for unit in units for line in unit["explain"].split("\n") if line.startswith("  every pair: ")
    ]
    (full,) = [line for line in listing if " listed in " not in line]
    (first,) = [unit for unit in units if f"This is unit 1 of the {len(units)} " in unit["explain"]]
    assert full in first["explain"].split("\n")
    shown = first["row_key"].removeprefix("glyph pairs ").split(":")[0]
    pointer = f"  every pair: listed in unit 1 of the {len(units)}, which shows {shown}"
    assert sorted(listing) == sorted([full] + [pointer] * (len(units) - 1))
    owned = [
        line.removeprefix("  the verdict is for: ").split()
        for unit in units
        for line in unit["explain"].split("\n")
        if line.startswith("  the verdict is for: ")
    ]
    assert sorted(full.split()[2:]) == sorted(text for texts in owned for text in texts)


@pytest.mark.parametrize("redrawn", [False, True])
def test_a_rule_is_shown_by_a_unit_that_holds_a_glyph_of_each_of_its_places(world, tmp_path, redrawn):
    """The mark moves on a letter, which a unit shows, and on an alternate no code point has, which nothing does, though the unit holds the mark, and another unit the alternate when it is redrawn too."""
    alternate = _glyph("b.alt", "#  ", "###", "# #")
    glyphs = tuple(alternate if redrawn and glyph.name == "b.alt" else glyph for glyph in LATIN)
    font = _font(acute_at=(100, 350), alternates_acute_at=(100, 350), glyphs=glyphs)
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=font))
    assert _keys(corpus, "glyph pairs U+0061+0301")
    assert bool(_keys(corpus, "glyph b.alt")) == redrawn
    assert corpus.unshown == [
        "GPOS mark: 2 changed rules no unit shows: without \u201cb.alt takes uni0301 at (100, 300) by (0, 0)\u201d; with \u201cb.alt takes uni0301 at (100, 350) by (0, 0)\u201d"
    ]


def test_a_unit_drawn_otherwise_under_one_of_its_configurations_alone_is_judged_again(tmp_path):
    """The pair stands for every configuration, and ss03 draws its `b` as an alternate: once the alternate is drawn again, the pair's pictures under ss03 are others, though those under the first configuration are the same, so the pair is another unit."""
    accepted = _font(more=({"feature": "ss03", "statements": [{"sub": ["b"], "by": "b.alt"}]},))
    taken = snapshot.take(
        _built(tmp_path / "accepted", "fp-accepted", font=accepted),
        tmp_path / "home",
        repo_root=rune_store.checkout(kernable_spec()),
    )
    kerned = dataclasses.replace(accepted, against_f=("a", "b"))
    alternate = _glyph("b.alt", "#  ", "###", "# #")
    glyphs = tuple(alternate if glyph.name == "b.alt" else glyph for glyph in LATIN)
    ids = []
    for name, font in (("first", kerned), ("again", dataclasses.replace(kerned, glyphs=glyphs))):
        corpus = _against((tmp_path, None, taken), _built(tmp_path / name, f"fp-{name}", font=font))
        unit = corpus.one("glyph pairs U+0066+0062")
        assert [group["configs"] for group in unit["render_groups"]] == [
            [config for config in unit["configs"] if ("ss03" in config) == drawn] for drawn in (False, True)
        ]
        ids.append(unit["id"])
    assert ids[0] != ids[1]


def test_a_glyph_renamed_and_redrawn_is_two_units(world, tmp_path):
    def edit(font: TTFont) -> None:
        _renamed_glyph("speck", "fleck")(font)
        _table(font, "hmtx").metrics["fleck"] = (300, 0)

    corpus = _edited(world, tmp_path, edit)
    assert sorted(unit["row_key"] for unit in corpus.units) == ["glyph fleck: added", "glyph speck: removed"]
    assert not any("under another name" in line for line in corpus.unshown)


def test_a_contextual_kern_with_no_changed_kern_row_is_a_line(world, tmp_path):
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=_font(letters_kern=-100)))
    assert corpus.units == []
    assert corpus.unshown == ["GPOS kern: its contextual rules differ, with no changed row in the kern table"]


def test_what_a_set_does_to_a_letter_after_a_zwnj_alone_is_a_unit(world, tmp_path):
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=_font(locked_see="qsPea.ss10")))
    assert [unit["row_key"] for unit in corpus.units] == [
        "glyph set ss12 on U+200C U+E65A: qsSee.ss10 -> qsPea.ss10"
    ]
    assert corpus.unshown == []


def test_a_pair_that_moves_no_ink_is_judged_all_the_same(world, tmp_path):
    """The offset of a glyph that draws nothing changes no picture, and the unit that says so is the owner's."""
    font = _font(more=({"feature": "kern", "statements": [{"pos": ["space", "b"], "value": [50, 0, 0, 0]}]},))
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=font))
    unit = corpus.one("glyph pairs U+0020+0062: ")
    assert unit in corpus.human


def test_units_that_move_no_ink_and_differ_in_width_are_two_queue_cards(world, tmp_path):
    """A kern before a space moves nothing the unit draws, so its card is of how much the text grows or shrinks."""
    font = _font(
        more=(
            {
                "feature": "kern",
                "statements": [
                    {"pos": ["a", "space"], "value": [0, 0, -50, 0]},
                    {"pos": ["b", "space"], "value": [0, 0, -100, 0]},
                ],
            },
        )
    )
    corpus = _against(world, _built(tmp_path / "new", "fp-new", font=font))
    clusters = {unit["row_key"].split(":")[0]: unit["cluster"] for unit in corpus.units}
    assert len(clusters) == 2 and len(set(clusters.values())) == 2, clusters


def test_a_part_of_a_layout_table_this_does_not_read_is_said_beside_a_new_glyph(world, tmp_path):
    corpus = _edited(world, tmp_path, _feature_variations)
    assert corpus.unshown == ["GSUB holds feature variations, which this does not read, and differs"]


def test_a_flag_changed_beside_changed_rules_is_said(world, tmp_path):
    """The flag has its own line with the pairs it governs, whatever else of the feature differs."""

    def edit(font: TTFont) -> None:
        _kern_class(font)
        _flag(font)

    corpus = _edited(world, tmp_path, edit)
    assert corpus.unshown == [
        "GPOS kern: 1 pair of glyphs no unit shows: qsSee.ss10 before qsPea.ss10, no kerning -> advance -1 by lookups that skip marks (flag 8)",
        LINES["a lookup's flag"][1],
    ]


@pytest.fixture(scope="module")
def stopped_by_marks(build_once):
    """An accepted build whose `kern` lookups skip nothing, with the marks in the class that kerns before a `j`."""
    font = _font(skips_marks=False, leaves_space_for_j=lambda name: True)
    return _accepted_world(build_once, "review-rest-stopped-by-marks", font)


PAST_MARKS = "GPOS kern: lookups that skip nothing (flag 0) in the accepted build skip marks (flag 8), so they take two glyphs with a mark between them as if they were side by side: they adjust "
MARKS_BEFORE_J = "GPOS kern: 2 pairs of glyphs no unit shows: periodcentered.lowered, uni0301 before j, advance -1 -> no kerning"


def test_kern_lookups_that_come_to_skip_marks_are_one_line_and_change_no_pair_but_a_mark_s(
    stopped_by_marks, tmp_path
):
    """The marks stay in the class, so the fonts differ in the lookups' flags alone: every other pair is kerned as it was, by the pair lookups and by the contextual one, and a pair that a mark leads is not kerned."""
    _root, accepted, _taken = stopped_by_marks
    new = _copy(accepted, tmp_path / "new")
    font = _opened(new / "Senior-Regular.otf")
    for lookup in _lookups(font, "GPOS", "kern"):
        assert lookup.LookupFlag == 0
        lookup.LookupFlag = 8
    font.save(new / "Senior-Regular.otf")
    corpus = _against(stopped_by_marks, new)
    assert corpus.units == []
    marks, flags = corpus.unshown
    assert marks == MARKS_BEFORE_J
    assert flags.startswith(PAST_MARKS) and flags.endswith(") and hold contextual rules")


def test_a_pair_kerned_otherwise_by_lookups_that_come_to_skip_marks_is_a_unit(stopped_by_marks, tmp_path):
    corpus = _against(stopped_by_marks, _built(tmp_path / "new", "fp-new", font=_font(by_f=-100)))
    assert [unit["row_key"] for unit in corpus.human] == [
        "glyph pairs U+0066+0061: the first's advance -1 -> the first's advance -2"
    ]
    marks, flags = corpus.unshown
    assert marks == MARKS_BEFORE_J and flags.startswith(PAST_MARKS)


@pytest.mark.parametrize("flag", [1, 2, 4, 0x10, 0x100])
def test_a_kern_lookup_s_flag_alone_is_never_silent(world, tmp_path, flag):
    """Whatever bit of the flag changes, the pairs that it stops are units or lines, and the ones it leaves are the flag's own line."""

    def edit(font: TTFont) -> None:
        first = _lookups(font, "GPOS", "kern")[0]
        first.LookupFlag, first.MarkFilteringSet = flag, 0

    corpus = _edited(world, tmp_path, edit)
    kern = [line for line in corpus.unshown if line.startswith("GPOS kern: ")]
    if flag == 2:
        # The bases are skipped, and both glyphs of each pair are bases.
        assert sorted(unit["row_key"] for unit in corpus.human) == [
            f"glyph pairs {pair}: the first's advance -1 -> unadjusted"
            for pair in ("U+0066+0061", "U+00B7+00B7")
        ]
        assert kern == []
    else:
        assert corpus.units == []
        assert len(kern) == 1 and "they adjust 2 pairs of glyphs" in kern[0]


def test_a_mark_lookups_flag_changed_beside_a_changed_rule_is_said(world, tmp_path):
    def edit(font: TTFont) -> None:
        _mark(font)
        _lookups(font, "GPOS", "mark")[0].LookupFlag = 1

    corpus = _edited(world, tmp_path, edit)
    assert corpus.unshown == [
        "GPOS mark: its lookups hold the same rules in another order, grouping or with other flags"
    ]
