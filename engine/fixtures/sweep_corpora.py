"""The session build `sweep-corpora`: pairs of small builds that the review corpus runs of `engine/sweep-blood/fixtures/runs/corpus-{letters,joins,ligature,rules,tables}/` compare, one change apart, and the font edits those runs name, for `engine/test_program_runs_commands.py` and for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`, through `engine/fixtures/sweep_commands.py`).

`build_into(directory)` writes one folder for each pair of `PAIRS`, each holding `snapshot/`, the snapshot the sweep binary takes of the build before (`snapshot.take`); `new/`, the build after, as a build leaves it: its font, its settlement, join and windows tables, its kern table and its kern inventory; and `spec.json`, the spec of the build after (`kernel_io.write_spec`). It writes `static/` as well, the app's files: two, one in a subdirectory, and a dot file the copy leaves out.

A build is made from the spec of `engine/test_sweep_boundary.py`'s `build_mini_spec` with only the runes a pair names (`LETTERS`, `LIGATURE`): the kernel builds its table (`table_build_exec.write_tables`), the build binary emits its features (`fixtures.emission`) and the compile makes its font (`compile_exec.build_font`), to which `_four_heights` adds a fourth `curs` lookup that places no text otherwise, so the review reads the junctions of its runs. The build after differs from the one before in one thing, which `PAIRS` names and its function makes; what its corpus shows follows, and the runs of the case folders state it:

- `anchor`: ·Tea's half stance exits at the x-height a pixel further right (`_anchor`): its cell that exits at y5 and that cell's copy after a ZWNJ move their exit anchor and nothing else, two glyph units, and no table row changes, so the scan shapes no text.
- `outline`: ·It's bar has a gap in its third row from the top, and keeps its width and its anchors (`_outline`): every one of the 14 glyphs of ·It changes its outline alone, the two that only a three-letter text shows sharing a unit; a glyph that no text reaches has its own name as its notation, and the ss10 copy is shown under ss10 alone.
- `extension`: ·It extends its baseline exit by two pixels after a live entry, not one (`_extension`): its two cells that exit so are renamed from `ex-ext-1` to `ex-ext-2`, so each join they make on the right moves from +1 to +2, the joins they take on the left keep their junction under the new name, and the rules that settle ·It to them change, ten join units; ·May's rules, whose backtrack classes name those cells, are regrouped and settle ·May alike, a settlement unit that needs no verdict.
- `refusal`: ·It has no refusal of a baseline exit before ·Tea, ·Roe and ·It when it is not entered (`_refusal`): ·It·It, which broke, joins at the baseline, so the four units are pairs of ·It whose texts hold ·It·It.
- `unlock`: ·Tea's half stance has no refusal of an x-height exit before ·Tea and the others (`_unlock`), so the half ·Tea that ss03 lets join at the x-height joins a ·Tea after it: ·Tea·Tea joins at the x-height under every configuration, and under ss03 ·May meets a half ·Tea that exits, a pair the build before did not have.
- `provenance`: the same refusal of ·Tea's half stance is cited at another place of its file (`_provenance`), so only the provenance of the rows it decides moves: one provenance unit, which takes no verdict.
- `kern`: the same spec on both sides, and kern tables that differ (`KERN_BEFORE`, `KERN_AFTER`) in one value, one pair gone and one added, with a kern inventory that gives the changed pair a witness text: three kerning units, which take no verdict and draw alike.
- `joins`: the same spec and font on both sides, and the join table after edited by hand (`JOIN_EDITS`): two rows change, one in its junction and one in its extension, one goes, one comes, and one keeps its value under fewer combinations of the sets: five join units, and the four that a text shows draw alike, since the font is the same.
- `same`: the same build on both sides, for the runs that give the build after a font edited otherwise (`FONT_EDITS`).
- `marked`: `same` with a GDEF table on both sides that classes every glyph as a base glyph (`_classed`), for the run whose font after classes one otherwise.
- `placed`: `same` with a variation sequence and two adjusted pairs of glyphs outside Quikscript on both sides (`_placed`, `PLACED`), for the runs whose font after maps the sequence to another glyph or adjusts the pairs otherwise.
- `ligature`: ·Day+Utter's full stance exits at the x-height a pixel further left (`_ligature`), over `LIGATURE`: its six cells that exit at y5 move their exit anchor, those that ss03 extends under ss03 alone and the others under the configurations without it.
- `tables`: the hand-written tables of `make_snapshot.write_table`, before and after, over the font of the build before of `same` on both sides, with the mini spec whole: the build after settles ·Tea after ·Day+Utter and before ·May another way, adds a window, drops one, and extends a join: a join unit with no text, since the font is not the tables', and a settlement unit that draws alike.

Every kern table but `kern`'s has no row. The tables are stamped `STAMP`.

`FONT_EDITS` are the edits a run names as `edit:corpora-<name>:<from>`, each a fontTools change of a compiled font that no table holds: names and the fields of OS/2 and post, the CFF's names, one rule of a stylistic set and five, the rules of `calt` on the middle dot, the GDEF table and the class of a glyph in it, a variation sequence and its glyph, a kern pair, the pairs outside Quikscript that `placed` adjusts, and a glyph gone.
"""

from __future__ import annotations

import dataclasses
import io
import json
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine.fixtures import program_runs as runs_module

NAME = "sweep-corpora"
STAMP = "fp-corpora"
LETTERS = ("qsTea", "qsIt", "qsMay")
LIGATURE = ("qsDay", "qsUtter", "qsDay_qsUtter", "qsTea")
HEADER = "# kern table\nleading\tleading_side\tfollowing\tfollowing_side\tby\trecord\tconfigs\tmixed\n"
EVERY_CONFIG = "default,ss03,ss04,ss05,ss03+ss05,ss07"
# The kern rows of the pair `kern`, before and after: ·Tea before ·It kerns -1 and then -2, ·May before ·Tea kerns +1 only before, and ·It before a space kerns +1 only after, under ss04 alone.
KERN_BEFORE = (
    ("qsTea", "qsTea", "qsIt", "qsIt", -1, "glyph_data/runes/qsTea.yaml:kern[0]", "default,ss03", ""),
    ("qsMay", "qsMay", "qsTea", "qsTea", 1, "glyph_data/runes/qsMay.yaml:kern[0]", EVERY_CONFIG, ""),
)
KERN_AFTER = (
    ("qsTea", "qsTea", "qsIt", "qsIt", -2, "glyph_data/runes/qsTea.yaml:kern[0]", "default,ss03", ""),
    ("qsIt", "qsIt", "space", "space", 1, "glyph_data/runes/qsIt.yaml:kern[0]", "ss04", ""),
)
# The join rows the pair `joins` edits, by their left and right glyphs: a new junction and extension, or None for a row that goes, and the rows it adds.
JOIN_EDITS = {
    ("qsTea.half.ex-y5", "qsIt.sole.en-y5.en-ext-1"): ("break", "0", "ffff"),
    ("qsMay.grounded-loop.ex-y0", "qsMay.loop.en-y0"): ("baseline", "1", "ffff"),
    ("qsIt.sole", "qsIt.sole"): None,
    ("qsMay.loop.ex-y5.ex-ext-1", "qsIt.sole.en-y5"): ("x-height", "1", "f0f0"),
}
JOIN_ADDED = (("qsTea.half.ex-y5", "qsTea.half.en-y5", "x-height", "1", "ffff"),)


def _rune(spec, name: str, **changes):
    return dataclasses.replace(
        spec, runes={**spec.runes, name: dataclasses.replace(spec.runes[name], **changes)}
    )


def _policy(spec, name: str, **changes):
    return _rune(spec, name, policy=dataclasses.replace(spec.runes[name].policy, **changes))


def _stance(spec, name: str, stance: str, **changes):
    stances = spec.runes[name].stances
    return _rune(spec, name, stances={**stances, stance: dataclasses.replace(stances[stance], **changes)})


def _exit_at(spec, name: str, stance: str, height: str, by: int):
    surface = spec.runes[name].stances[stance].surface
    row = surface.exits[height]
    exits = {**surface.exits, height: dataclasses.replace(row, x=row.x + by)}
    return _stance(spec, name, stance, surface=dataclasses.replace(surface, exits=exits))


def _anchor(spec):
    return _exit_at(spec, "qsTea", "half", "x-height", 1)


def _outline(spec):
    from engine.pipeline.model import Bitmap

    return _stance(spec, "qsIt", "sole", bitmap=Bitmap(("#", "#", " ", "#", "#", "#")))


def _extension(spec):
    extend = spec.runes["qsIt"].policy.extend
    assert extend[1].exit == "baseline" and extend[1].when.self_entry == "live" and extend[1].by == 1
    return _policy(spec, "qsIt", extend=(extend[0], dataclasses.replace(extend[1], by=2), *extend[2:]))


def _refusal(spec):
    refuse = spec.runes["qsIt"].policy.refuse
    assert refuse[2].provenance.path == "policy.refuse[5]"
    return _policy(spec, "qsIt", refuse=refuse[:2])


def _tea_half_refusal(spec) -> int:
    refuse = spec.runes["qsTea"].policy.refuse
    (place,) = [place for place, record in enumerate(refuse) if record.provenance.path == "policy.refuse[5]"]
    assert refuse[place].stance == "half" and refuse[place].exit == "x-height"
    return place


def _unlock(spec):
    refuse, place = spec.runes["qsTea"].policy.refuse, _tea_half_refusal(spec)
    return _policy(spec, "qsTea", refuse=(*refuse[:place], *refuse[place + 1 :]))


def _provenance(spec):
    refuse, place = spec.runes["qsTea"].policy.refuse, _tea_half_refusal(spec)
    record = refuse[place]
    moved = dataclasses.replace(
        record, provenance=dataclasses.replace(record.provenance, path="policy.refuse[6]")
    )
    return _policy(spec, "qsTea", refuse=(*refuse[:place], moved, *refuse[place + 1 :]))


def _ligature(spec):
    return _exit_at(spec, "qsDay_qsUtter", "full", "x-height", -1)


def _same(spec):
    return spec


# Each pair: the runes of its spec and what makes the spec after from the one before.
PAIRS: dict[str, tuple[tuple[str, ...], Callable]] = {
    "anchor": (LETTERS, _anchor),
    "outline": (LETTERS, _outline),
    "extension": (LETTERS, _extension),
    "refusal": (LETTERS, _refusal),
    "unlock": (LETTERS, _unlock),
    "provenance": (LETTERS, _provenance),
    "kern": (LETTERS, _same),
    "joins": (LETTERS, _same),
    "same": (LETTERS, _same),
    "marked": (LETTERS, _same),
    "placed": (LETTERS, _same),
    "ligature": (LIGATURE, _ligature),
}


def _kern_table(rows) -> str:
    return HEADER + "".join("\t".join(map(str, row)) + "\n" for row in rows)


def _build(spec, directory: Path) -> None:
    """Build `spec` into `directory`: its table, its font with a fourth `curs` lookup (`_four_heights`) and a kern table of no row."""
    from engine.pipeline import compile_exec, fixtures, table_build_exec

    table_build_exec.write_tables(spec, directory, STAMP, say=lambda line: None)
    emission = fixtures.emission(spec, directory, inputs=STAMP)
    font = directory / "Senior-Regular.otf"
    compile_exec.build_font(emission.glyphs, emission.code(), font)
    font.write_bytes(_four_heights(font.read_bytes()))
    (directory / "kern.tsv").write_text(HEADER, encoding="utf-8")


def _edit_joins(directory: Path) -> None:
    from engine.pipeline import table

    path = table.joins_path(directory)
    lines = path.read_text(encoding="utf-8").splitlines()
    out, edited = lines[:2], set()
    for line in lines[2:]:
        left, right, *_ = line.split("\t")
        if (left, right) in JOIN_EDITS:
            edited.add((left, right))
            if JOIN_EDITS[left, right] is None:
                continue
            line = "\t".join((left, right, *JOIN_EDITS[left, right]))
        out.append(line)
    assert edited == set(JOIN_EDITS), set(JOIN_EDITS) - edited
    assert not any(line.startswith(f"{row[0]}\t{row[1]}\t") for row in JOIN_ADDED for line in lines)
    out += ["\t".join(row) for row in JOIN_ADDED]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _empty_inventory() -> dict:
    return {"sides": [], "pairs": [], "texts": [], "configs": [], "glyphs": []}


def _kern_inventory() -> dict:
    """The kern inventory of the pair `kern`: the changed pair has a witness text, ·Tea·It·May under the default configuration; the added one has none."""
    return {
        "sides": [{"name": "qsTea"}, {"name": "qsIt"}, {"name": "space"}],
        "pairs": [{"lead": 0, "follow": 1, "witness": 0}, {"lead": 1, "follow": 2, "witness": None}],
        "texts": [{"cp": [0xE652, 0xE670, 0xE665], "config": 0, "glyphs": [0, 1]}],
        "configs": ["default"],
        "glyphs": [{"name": "qsTea.full"}, {"name": "qsIt.sole"}],
    }


def _take(before: Path, spec, out: Path, scratch: Path) -> None:
    """Take the snapshot of the build `before` and copy it to `out`."""
    from engine.review import snapshot

    taken = snapshot.take(before, scratch / f"home-{out.parent.name}", spec=spec)
    shutil.copytree(taken.directory, out)


def build_into(directory: Path) -> None:
    """Write the session build into `directory`, as the module docstring says."""
    from engine.fixtures import make_snapshot
    from engine.pipeline import fixtures, kernel_io
    from engine.test_sweep_boundary import build_mini_spec

    whole = build_mini_spec()
    with tempfile.TemporaryDirectory(prefix="ams-sweep-corpora-", dir=directory) as held:
        scratch = Path(held)
        for name, (runes, change) in PAIRS.items():
            base = dataclasses.replace(whole, runes={rune: whole.runes[rune] for rune in runes})
            after = change(base)
            pair = directory / name
            before = scratch / name / "before"
            _build(base, before)
            if name in DRESSED:
                font = before / "Senior-Regular.otf"
                font.write_bytes(DRESSED[name](font.read_bytes()))
            new = pair / "new"
            if change is _same:
                shutil.copytree(before, new)
            else:
                _build(after, new)
            if name == "kern":
                (before / "kern.tsv").write_text(_kern_table(KERN_BEFORE), encoding="utf-8")
                (new / "kern.tsv").write_text(_kern_table(KERN_AFTER), encoding="utf-8")
            if name == "joins":
                _edit_joins(new)
            inventory = _kern_inventory() if name == "kern" else _empty_inventory()
            (new / "kern-inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
            _take(before, base, pair / "snapshot", scratch)
            kernel_io.write_spec(after, pair / "spec.json")
        spec = fixtures.mini_spec()
        font = directory / "same" / "new" / "Senior-Regular.otf"
        for side, after in (("before", False), ("after", True)):
            build = scratch / "tables" / side
            build.mkdir(parents=True)
            make_snapshot.write_table(build, after=after)
            (build / "kern.tsv").write_text(HEADER, encoding="utf-8")
            shutil.copyfile(font, build / "Senior-Regular.otf")
        _take(scratch / "tables" / "before", spec, directory / "tables" / "snapshot", scratch)
        shutil.copytree(scratch / "tables" / "after", directory / "tables" / "new")
        (directory / "tables" / "new" / "kern-inventory.json").write_text(
            json.dumps(_empty_inventory(), indent=1) + "\n", encoding="utf-8"
        )
        kernel_io.write_spec(spec, directory / "tables" / "spec.json")
    static = directory / "static"
    (static / "sub").mkdir(parents=True)
    (static / "app.js").write_text("// the app\n", encoding="utf-8")
    (static / "sub" / "style.css").write_text("/* a style */\n", encoding="utf-8")
    (static / ".hidden").write_text("left out\n", encoding="utf-8")


def _font(data: bytes) -> Any:
    from fontTools.ttLib import TTFont

    return TTFont(io.BytesIO(data))


def _saved(font) -> bytes:
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _names(data: bytes) -> bytes:
    """The version string (name 5), a stamp, is another version; a designer (name 9) is added; OS/2's fsSelection is 64, the regular bit alone, and its version is 3; and the underline is 0 thick, at 0."""
    font = _font(data)
    names = font["name"]
    names.setName("Version 2.000", 5, 3, 1, 0x409)
    names.setName("A Designer", 9, 3, 1, 0x409)
    font["OS/2"].fsSelection = 64
    assert font["OS/2"].version == 4
    font["OS/2"].version = 3
    font["post"].underlineThickness = 0
    font["post"].underlinePosition = 0
    return _saved(font)


def _cff_names(data: bytes) -> bytes:
    """The CFF's font name and its full name are another."""
    font = _font(data)
    cff = font["CFF "].cff
    cff.fontNames = ["Renamed-Regular"]
    cff.topDictIndex[0].FullName = "Renamed Regular"
    return _saved(font)


def _set_rule(data: bytes) -> bytes:
    """ss10 leaves ·It as it is: the single substitution of the set has no rule `qsIt` -> `qsIt.ss10`."""
    font = _font(data)
    gsub = font["GSUB"].table
    (record,) = [record for record in gsub.FeatureList.FeatureRecord if record.FeatureTag == "ss10"]
    (lookup,) = [gsub.LookupList.Lookup[index] for index in record.Feature.LookupListIndex]
    mapping = lookup.SubTable[0].mapping
    assert mapping.pop("qsIt") == "qsIt.ss10"
    return _saved(font)


def _set_rules(data: bytes) -> bytes:
    """ss10 turns five more glyphs into ·Tea's, ·May's and ·It's copies, glyphs that only another rule makes and that ss10 alone never meets: the copies after a ZWNJ, `qsTea.noentry`, `qsMay.noentry` and `qsIt.noentry`, and ·Tea's copies of ss02 and ss03."""
    font = _font(data)
    gsub = font["GSUB"].table
    (record,) = [record for record in gsub.FeatureList.FeatureRecord if record.FeatureTag == "ss10"]
    (lookup,) = [gsub.LookupList.Lookup[index] for index in record.Feature.LookupListIndex]
    mapping = lookup.SubTable[0].mapping
    added = {
        "qsTea.noentry": "qsTea.ss10",
        "qsMay.noentry": "qsMay.ss10",
        "qsIt.noentry": "qsIt.ss10",
        "qsTea.ss02": "qsTea.ss10",
        "qsTea.ss03": "qsTea.ss10",
    }
    assert not set(added) & set(mapping)
    mapping.update(added)
    return _saved(font)


def _lowering(font) -> list:
    """The two chained contexts of `calt` on the middle dot, in order: the one that keeps it as it is before a ZWNJ and the one that lowers it before ·It."""
    gsub = font["GSUB"].table
    (record,) = [record for record in gsub.FeatureList.FeatureRecord if record.FeatureTag == "calt"]
    found = []
    for index in record.Feature.LookupListIndex:
        lookup = gsub.LookupList.Lookup[index]
        if lookup.LookupType == 6 and lookup.SubTable[0].InputCoverage[0].glyphs == ["periodcentered"]:
            found.append(lookup)
    (lookup,) = found
    keep, lower = lookup.SubTable
    assert keep.LookAheadCoverage[0].glyphs == ["uni200C"] and not keep.SubstLookupRecord
    assert "qsIt" in lower.LookAheadCoverage[0].glyphs and len(lower.SubstLookupRecord) == 1
    return [lookup, keep, lower]


def _unlowered(data: bytes) -> bytes:
    """`calt` has no rule that lowers the middle dot before ·It, so a text of three characters whose middle one is the dot and whose last one is ·It draws the dot as it is, not lowered."""
    font = _font(data)
    lookup, keep, _lower = _lowering(font)
    lookup.SubTable = [keep]
    lookup.SubTableCount = 1
    return _saved(font)


def _calt_rules(data: bytes) -> bytes:
    """`calt` has no rule that keeps the middle dot as it is before a ZWNJ, and its rule that lowers the dot before ·It lowers it before `qsTea.noentry` too, ·Tea's copy after a ZWNJ, which no text puts after the dot: neither changes how a text is drawn."""
    font = _font(data)
    lookup, _keep, lower = _lowering(font)
    coverage = lower.LookAheadCoverage[0]
    coverage.glyphs = sorted([*coverage.glyphs, "qsTea.noentry"], key=font.getGlyphID)
    lookup.SubTable = [lower]
    lookup.SubTableCount = 1
    return _saved(font)


def _classed(data: bytes) -> bytes:
    """The font gains a GDEF table that classes every glyph but `.notdef` as a base glyph. The pair `marked` has it on both sides."""
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables import otTables as tables

    otTables: Any = tables
    font = _font(data)
    assert "GDEF" not in font
    gdef: Any = newTable("GDEF")
    gdef.table = otTables.GDEF()
    gdef.table.Version = 0x00010000
    classes = otTables.GlyphClassDef()
    classes.classDefs = {name: 1 for name in font.getGlyphOrder() if name != ".notdef"}
    gdef.table.GlyphClassDef = classes
    gdef.table.AttachList = gdef.table.LigCaretList = gdef.table.MarkAttachClassDef = None
    font["GDEF"] = gdef
    return _saved(font)


def _mark(data: bytes) -> bytes:
    """The GDEF table classes `periodcentered` as a mark, not a base glyph."""
    font = _font(data)
    classes = font["GDEF"].table.GlyphClassDef.classDefs
    assert classes["periodcentered"] == 1
    classes["periodcentered"] = 3
    return _saved(font)


def _sequence(data: bytes) -> bytes:
    """The font gains a variation sequence, ·Tea with U+FE00 as `qsTea.full`, in a cmap subtable of format 14."""
    from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

    font = _font(data)
    table = CmapSubtable.newSubtable(14)
    table.platformID, table.platEncID, table.language = 0, 5, 0
    table.cmap = {}
    table.uvsDict = {0xFE00: [(0xE652, "qsTea.full")]}
    font["cmap"].tables.append(table)
    return _saved(font)


def _resequenced(data: bytes) -> bytes:
    """The variation sequence of ·Tea with U+FE00 is `qsIt.sole`, not `qsTea.full`. The pair `placed` has the sequence on both sides."""
    font = _font(data)
    (table,) = [table for table in font["cmap"].tables if table.format == 14]
    assert table.uvsDict == {0xFE00: [(0xE652, "qsTea.full")]}
    table.uvsDict = {0xFE00: [(0xE652, "qsIt.sole")]}
    return _saved(font)


def _pair_subtable(font, pairs: dict):
    """A pair adjustment subtable of `pairs`, each a pair of glyph names with the values of its first and second glyphs, by their fields, or None."""
    from fontTools.otlLib import builder

    values = {
        pair: tuple(None if value is None else builder.buildValue(value) for value in both)
        for pair, both in pairs.items()
    }
    return builder.buildPairPosGlyphsSubtable(values, font.getReverseGlyphMap())


def _with_kern(font, pairs: dict) -> None:
    """Give GPOS a `kern` feature of one lookup that adjusts `pairs` (`_pair_subtable`), in every language system."""
    from fontTools.otlLib import builder
    from fontTools.ttLib.tables import otTables as tables

    otTables: Any = tables
    gpos = font["GPOS"].table
    gpos.LookupList.Lookup.append(builder.buildLookup([_pair_subtable(font, pairs)]))
    gpos.LookupList.LookupCount = len(gpos.LookupList.Lookup)
    record = otTables.FeatureRecord()
    record.FeatureTag = "kern"
    record.Feature = otTables.Feature()
    record.Feature.LookupListIndex = [len(gpos.LookupList.Lookup) - 1]
    record.Feature.LookupCount = 1
    record.Feature.FeatureParams = None
    gpos.FeatureList.FeatureRecord.append(record)
    gpos.FeatureList.FeatureCount = len(gpos.FeatureList.FeatureRecord)
    for script in gpos.ScriptList.ScriptRecord:
        for system in [
            script.Script.DefaultLangSys,
            *(entry.LangSys for entry in script.Script.LangSysRecord),
        ]:
            if system is not None:
                system.FeatureIndex.append(len(gpos.FeatureList.FeatureRecord) - 1)
                system.FeatureCount = len(system.FeatureIndex)


def _kerned(data: bytes) -> bytes:
    """GPOS gains a `kern` feature of one pair, `qsIt.sole` before `qsTea.full` 50 units (a pixel) tighter, which no kern table holds."""
    font = _font(data)
    _with_kern(font, {("qsIt.sole", "qsTea.full"): (None, {"XAdvance": -50})})
    return _saved(font)


# The pairs of glyphs outside Quikscript that the pair `placed` adjusts on both sides: the middle dot before a space has its advance a pixel less, and a space before the middle dot has the dot half a pixel left.
PLACED = {
    ("periodcentered", "space"): ({"XAdvance": -50}, None),
    ("space", "periodcentered"): (None, {"XPlacement": -25}),
}


def _placed(data: bytes) -> bytes:
    """The font of the pair `placed` before and after: a variation sequence (`_sequence`) and a `kern` feature that adjusts the pairs of `PLACED`."""
    font = _font(_sequence(data))
    _with_kern(font, PLACED)
    return _saved(font)


def _replaced(data: bytes) -> bytes:
    """Of the pairs of `PLACED`, the middle dot before a space is unadjusted, and a space before the middle dot has the dot half a pixel left and a pixel lower."""
    font = _font(data)
    gpos = font["GPOS"].table
    (record,) = [record for record in gpos.FeatureList.FeatureRecord if record.FeatureTag == "kern"]
    (index,) = record.Feature.LookupListIndex
    lookup = gpos.LookupList.Lookup[index]
    lookup.SubTable = [
        _pair_subtable(font, {("space", "periodcentered"): (None, {"XPlacement": -25, "YPlacement": -50})})
    ]
    lookup.SubTableCount = 1
    return _saved(font)


def _four_heights(data: bytes) -> bytes:
    """The font with a fourth `curs` lookup, at the height of six pixels, whose one glyph, `.notdef`, exits there and that nothing enters: a font of these few letters joins at three heights, and the review reads the junctions of a font whose `curs` has four lookups, as a font of the whole spec has. No text is placed otherwise, and the other tables keep their bytes."""
    from fontTools.otlLib import builder
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    font = _font(data)
    gpos = font["GPOS"].table
    (record,) = [record for record in gpos.FeatureList.FeatureRecord if record.FeatureTag == "curs"]
    assert len(record.Feature.LookupListIndex) == 3
    attach = {".notdef": (None, builder.buildAnchor(0, 300))}
    gpos.LookupList.Lookup.append(
        builder.buildLookup([builder.buildCursivePosSubtable(attach, font.getReverseGlyphMap())])
    )
    gpos.LookupList.LookupCount = len(gpos.LookupList.Lookup)
    record.Feature.LookupListIndex.append(len(gpos.LookupList.Lookup) - 1)
    record.Feature.LookupCount = len(record.Feature.LookupListIndex)
    # The font is saved with GPOS alone written again: a font that fontTools reads and saves has its CFF written otherwise than the compile writes it, which the review tells.
    out = TTFont(io.BytesIO(data), recalcBBoxes=False, recalcTimestamp=False)
    written = DefaultTable("GPOS")
    written.data = font["GPOS"].compile(font)
    out["GPOS"] = written
    return _saved(out)


def _gone(data: bytes) -> bytes:
    """The glyph `qsIt.ss04.noentry`, the copy of ·It under ss04 after a ZWNJ, which no row of the settlement or join table names, is gone: the font is subset to every other glyph, its layout features kept, so the single substitutions that `calt`'s contextual rules call have no mapping to it, and fontTools works out OS/2's code page range again."""
    from fontTools import subset

    font = _font(data)
    options: Any = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.glyph_names = True
    options.notdef_outline = True
    options.layout_closure = False
    options.recalc_bounds = False
    options.drop_tables = []
    subsetter = subset.Subsetter(options)
    subsetter.populate(glyphs=[name for name in font.getGlyphOrder() if name != "qsIt.ss04.noentry"])
    subsetter.subset(font)
    return _saved(font)


# The pairs whose font before, and so after, is edited from the one built, and the edit.
DRESSED: dict[str, Callable[[bytes], bytes]] = {"marked": _classed, "placed": _placed}

FONT_EDITS: dict[str, Callable[[bytes], bytes]] = {
    "names": _names,
    "cff-names": _cff_names,
    "set-rule": _set_rule,
    "set-rules": _set_rules,
    "unlowered": _unlowered,
    "calt-rules": _calt_rules,
    "classed": _classed,
    "mark": _mark,
    "sequence": _sequence,
    "resequenced": _resequenced,
    "replaced": _replaced,
    "kerned": _kerned,
    "gone": _gone,
}

for _name, _edit in FONT_EDITS.items():
    runs_module.register_edit(f"corpora-{_name}")(_edit)
