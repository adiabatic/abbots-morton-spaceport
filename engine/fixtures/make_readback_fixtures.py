"""The read-back cases of whole fonts, in `engine/build-blood/fixtures/whole-read-backs/`, whose fonts and plans `build` makes when the tests run. `engine/test_program_runs_readback.py` reads them back.

`cases.json` there lists every case (`BUILT_CASES`), its entry its name, refusal, description and `expect`. `build` makes a case's files into a folder for its base, through the emit and compile path `engine/test_mini_fonts.py` takes (`compiled`: the build binary's emission and its compile), over the pipeline's mini fixture under `default` and `ss03`. The bases are three. `full` is the mini fixture with two kern records and a variation sequence, compiled as `run_build` compiles the shipped font (with the glyph files, `compile_exec.font_data`: the Latin features, the namer dot's mid-word glyphs, the variation glyphs) with Bold beside it, from the copies of glyph_data/'s glyph files and of postscript_glyph_names.yaml under `full/` there (`GLYPH_ROOT`, less what `_glyph_files` leaves out), which every base takes its glyph-name map from too, whose settlement lookup is dispatched and which carries the foreign lookups. `undispatched` is the mini fixture narrowed to `UNDISPATCHED_ALPHABET`, whose settlement lookup holds its rules itself. `cosmetic` is the mini fixture with a cosmetic set (`engine/test_cosmetic.py`'s `_redrawn_spec`).

The other cases are corruptions of them, each a named edit: of a font (`FONT_CORRUPTIONS`), among them the settlement dispatch's outer and nested lookups rewritten one format-3 subtable a rule and then broken (`_rewrite_outer`, `_rewrite_nested`, `_rewrite_whole`); of a Bold (`BOLD_CORRUPTIONS`); or of a plan (`PLAN_CORRUPTIONS`); with the coverage check's sidecars; corruptions read back against the build's intent for them, which the binary's own read-back computes (`_intent`) and `build` writes as JSON, of the font's glyphs, advances, cmap and GDEF (`INTENT_CORRUPTIONS`, and `BYTE_CORRUPTIONS` for an edit fontTools would undo as it saves); and `full` compiled again with Latin features of lookup types the copied Latin features do not use, or that pad its GSUB to either side of read-back's subtable offset floor (`FOREIGN_FEATURES`), two of them with a single substitution rewritten as a multiple one (`FOREIGN_SEQUENCES`) and one of those also with its contextual positioning rewritten as GPOS type 7 (`CONTEXTUAL_CASE`). An edit finds what it changes through fontTools and the plan (`gsub_rules`), never through read-back. The plans are the ones the emission writes, and a plan's corruption edits one. Only the cases whose name holds `intent` carry an intent; the others read back without one. Since the binary computes that intent, those cases show that a font which departs from it is refused, and not that the intent is right, which `engine/build-blood/intent_goldens_tests.blood` checks. `request` lays a case's files from its base's folder and gives its read-back request.

Each case carries a `description`, what it is in plain words, which is its edit's docstring, and, unless read-back refuses it, an `expect`, what its report must hold: `pass`; `lines`, each a substring, or a list of substrings in order, of one divergence line; `named`, for a substring, the whole list of the divergence lines that hold it; `divergences`, the whole list; `count`, the number of divergences the report counts, which every case has that has no `divergences`; `checked`, values of the report's `checked`, each by its name there, whose dots name a member of a member (`bold.overstruck`), and `null` for one the report leaves out, the counts and values the case is about; and `coverage`, which every case has that asks for the coverage check and no other: `null` where the sidecar covers the font, or else substrings, in order, of the check's message. A case it refuses names in `refused` the phrase its refusal holds. The writer writes each entry from `BUILT_CASES` and keeps its `expect`; a new case's `expect` is written by hand, from what the case is for.

Run it from the repository root: `uv run python -m engine.fixtures.make_readback_fixtures` writes the entries again. A change to the build binary, to the corruptions or to the copied glyph files can move what a case's report says, and a change to glyph_data/ itself does not: where `engine/test_program_runs_readback.py` then fails, change the case's `expect` by hand where the change is meant.

`engine/test_fixture_writers.py` holds `cases.json` to what this writes. `program_runs` gives the cases' read-backs to `make blood-compare ARGS=--runs`.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import struct
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

import yaml

from engine.fixtures.program_runs import AT, ProgramRun
from engine.pipeline import compile_exec, glyph_facts, readback_exec
from engine.tools import gsub_rules

FIXTURES = Path(__file__).resolve().parents[1] / "build-blood" / "fixtures" / "whole-read-backs"
CASES = FIXTURES / "cases.json"
# The checkout the bases compile from (`compile_exec.font_data`): copies of glyph_data/'s glyph files but the registry and of postscript_glyph_names.yaml, so that what a case's report says follows these and not glyph_data/.
GLYPH_ROOT = FIXTURES / "full"

# Where a settlement row of a plan holds its outcome.
OUTCOME = 3
# A built case's plan as the build binary emitted it, parsed (`engine/build-blood/emit.blood` specifies it).
Plan = dict[str, Any]


def plan_bytes(plan: Plan) -> bytes:
    """The plan written as the build binary writes one."""
    return (json.dumps(plan, separators=(",", ":")) + "\n").encode()


def _glyph_files(directory: Path) -> list[Path]:
    """The glyph files of `GLYPH_ROOT`, one that holds Latin kern rules for one weight alone (`weights`), or that set the ink of each weight apart (`apart`), as a copy under `directory` without those. A case carries its intent as it is, or none, and read-back then has no glyph files to hold Bold's Latin kerning to, so the rules are the same for both weights here. The one with `letters_with_marks` is a copy too, with a few of its letters and marks, which keeps the fonts small: a letter that loses its dot, the letter it becomes, and one with a mark on each side."""
    directory.mkdir(parents=True, exist_ok=True)
    files = []
    for path in compile_exec.font_data(GLYPH_ROOT)[0]:
        document = yaml.safe_load(path.read_text())
        kerning = document.get("kerning") or {}
        even = {name: rule for name, rule in kerning.items() if not {"weights", "apart"} & set(rule)}
        cut = document | ({"kerning": even} if even != kerning else {})
        if "letters_with_marks" in document:
            cut["letters_with_marks"] = {"letters": ["i", "dotlessi", "x"], "marks": ["uni030A", "uni0327"]}
        if cut != document:
            path = directory / path.name
            path.write_text(yaml.safe_dump(cut, sort_keys=False))
        files.append(path)
    return files


def _intent(font: Path, plan: Plan, sources: readback_exec.IntentSources) -> dict[str, Any]:
    """The build's intent for `font`, in the request's `intent` form, as the build binary computes it from `sources` when it reads the font back against `plan`. The cases carry it as it is, so a corruption of the font is held to the intent of the font it corrupts."""
    intent = readback_exec.verify(font, plan_bytes(plan), intent_sources=sources).intent
    assert intent is not None
    return intent


# The case whose font holds a GPOS contextual lookup (type 7), which the feature compiler writes as chained-context (type 8) for a rule of no backtrack and no lookahead and a Latin feature may still be compiled to elsewhere: `CONTEXTUAL_SOURCE`'s font with those lookups rewritten (`_as_contextual_positioning`).
CONTEXTUAL_SOURCE = "full-foreign-contextual"
CONTEXTUAL_CASE = "full-foreign-contextual-gpos7"


def _as_contextual_positioning(source: Path, target: Path) -> None:
    """Write the font at `source` to `target` with each GPOS chained-context lookup whose every subtable is format 3 with no backtrack and no lookahead written as a contextual positioning lookup (GPOS type 7) of the same rules."""
    from fontTools.ttLib import TTFont

    ot = gsub_rules.ot()
    font = TTFont(str(source), recalcTimestamp=False)
    try:
        rewritten = 0
        for lookup in font["GPOS"].table.LookupList.Lookup:
            if lookup.LookupType != 8 or not all(
                subtable.Format == 3 and not subtable.BacktrackCoverage and not subtable.LookAheadCoverage
                for subtable in lookup.SubTable
            ):
                continue
            subtables = []
            for chained in lookup.SubTable:
                subtable = ot.ContextPos()
                subtable.Format = 3
                subtable.Coverage = list(chained.InputCoverage)
                subtable.GlyphCount = len(subtable.Coverage)
                subtable.PosLookupRecord = list(chained.PosLookupRecord or [])
                subtable.PosCount = len(subtable.PosLookupRecord)
                subtables.append(subtable)
            lookup.LookupType = 7
            lookup.SubTable = subtables
            rewritten += 1
        assert rewritten, "the source holds no chained-context positioning lookup to rewrite"
        font.save(str(target))
    finally:
        font.close()


def _feature(font, table: str, tag: str):
    return next(record for record in font[table].table.FeatureList.FeatureRecord if record.FeatureTag == tag)


def _inner(subtable):
    return getattr(subtable, "ExtSubTable", subtable)


def _stage(font, plan: Plan, stage: str) -> int:
    return _feature(font, "GSUB", "calt").Feature.LookupListIndex[plan["gsub"]["calt_stages"].index(stage)]


def _write_format3(font, lookup, sequences) -> None:
    """Replace the chained-context lookup's subtables with one format-3 subtable per rule of `sequences`, input glyph by input glyph in sorted order, each over the rule's own input set and Extension-wrapped when the lookup is an Extension lookup."""
    ot = gsub_rules.ot()

    def coverage(glyphs):
        table = ot.Coverage()
        table.glyphs = sorted(glyphs, key=font.getGlyphID)
        return table

    subtables = []
    for glyph in sorted(sequences):
        for rule in sequences[glyph]:
            subtable = ot.ChainContextSubst()
            subtable.Format = 3
            subtable.BacktrackCoverage = [coverage(members) for members in rule.backtrack]
            subtable.BacktrackGlyphCount = len(rule.backtrack)
            subtable.InputCoverage = [coverage(rule.input)]
            subtable.InputGlyphCount = 1
            subtable.LookAheadCoverage = [coverage(members) for members in rule.lookahead]
            subtable.LookAheadGlyphCount = len(rule.lookahead)
            subtable.SubstLookupRecord = []
            for sequence_index, lookup_index in rule.records:
                record = ot.SubstLookupRecord()
                record.SequenceIndex = sequence_index
                record.LookupListIndex = lookup_index
                subtable.SubstLookupRecord.append(record)
            subtable.SubstCount = len(subtable.SubstLookupRecord)
            if lookup.LookupType == 7:
                wrapper = ot.ExtensionSubst()
                wrapper.Format = 1
                wrapper.ExtensionLookupType = 6
                wrapper.ExtSubTable = subtable
                subtable = wrapper
            subtables.append(subtable)
    lookup.SubTable = subtables
    lookup.SubTableCount = len(subtables)


def _calt_unregistered(font, plan: Plan) -> None:
    """Unregister the settlement stage from calt."""
    calt = _feature(font, "GSUB", "calt").Feature
    del calt.LookupListIndex[plan["gsub"]["calt_stages"].index("qs_settle")]
    calt.LookupCount = len(calt.LookupListIndex)


def _lookup_flag(font, plan: Plan) -> None:
    """Set LookupFlag 8 on the settlement lookup."""
    font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_settle")].LookupFlag = 8


def _kern_reads_marks(font, plan: Plan) -> None:
    """Set LookupFlag 0 on every lookup of the kern feature, so that a combining mark ends a pair."""
    gpos = font["GPOS"].table
    for record in gpos.FeatureList.FeatureRecord:
        if record.FeatureTag == "kern":
            for index in record.Feature.LookupListIndex:
                gpos.LookupList.Lookup[index].LookupFlag = 0


def _zwnj_advance(font, _plan: Plan) -> None:
    """Give uni200C an advance of 100."""
    font["hmtx"]["uni200C"] = (100, 0)


def _inked_zwnj(font, _plan: Plan) -> None:
    """Draw a square as uni200C."""
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    cff = font["CFF "].cff
    top = cff.topDictIndex[0]
    pen = T2CharStringPen(0, None)
    pen.moveTo((0, 0))
    pen.lineTo((50, 0))
    pen.lineTo((50, 100))
    pen.lineTo((0, 100))
    pen.closePath()
    top.CharStrings["uni200C"] = pen.getCharString(private=top.Private, globalSubrs=cff.GlobalSubrs)


def _reordered_settle(font, plan: Plan) -> None:
    """Swap two consecutive rules of the first input glyph, in sorted order, whose consecutive rules have different outcomes, the lookup rewritten one format-3 subtable a rule from its decompiled per-glyph sequences, each rule's input narrowed to the one glyph."""
    rules_of = {}
    for row in plan["gsub"]["settle_rules"]:
        rules_of.setdefault(row[0], []).append(row)
    glyph, index = next(
        (glyph, index)
        for glyph in sorted(rules_of)
        for index, (row, after) in enumerate(zip(rules_of[glyph], rules_of[glyph][1:]))
        if row[OUTCOME] != after[OUTCOME]
    )
    lookup = font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_settle")]
    sequences = {
        name: [dataclasses.replace(rule, input=frozenset({name})) for rule in rules]
        for name, rules in gsub_rules.per_glyph_sequences(lookup).items()
    }
    rules = sequences[glyph]
    rules[index], rules[index + 1] = rules[index + 1], rules[index]
    _write_format3(font, lookup, sequences)


def _permuted_calt(font, _plan: Plan) -> None:
    """Swap calt's first two stages."""
    calt = _feature(font, "GSUB", "calt").Feature
    calt.LookupListIndex[0], calt.LookupListIndex[1] = calt.LookupListIndex[1], calt.LookupListIndex[0]


def _drop_feature(font, table: str, tag: str) -> None:
    """Take the feature `tag` out of the feature list and every script of the GSUB or GPOS, and leave its lookups."""
    layout = font[table].table
    records = layout.FeatureList.FeatureRecord
    at = next(index for index, record in enumerate(records) if record.FeatureTag == tag)
    del records[at]
    layout.FeatureList.FeatureCount = len(records)
    for record in layout.ScriptList.ScriptRecord:
        lang = record.Script.DefaultLangSys
        lang.FeatureIndex = [index - (index > at) for index in lang.FeatureIndex if index != at]
        lang.FeatureCount = len(lang.FeatureIndex)


def _ss10_dropped(font, _plan: Plan) -> None:
    """Drop the ss10 feature."""
    _drop_feature(font, "GSUB", "ss10")


def _kern_dropped(font, _plan: Plan) -> None:
    """Drop the kern feature and the lookups after the curs lookups, the rune kern lookup and its value lookup, though the plan has a kern rule."""
    last = max(_feature(font, "GPOS", "curs").Feature.LookupListIndex)
    _drop_feature(font, "GPOS", "kern")
    lookups = font["GPOS"].table.LookupList
    del lookups.Lookup[last + 1 :]
    lookups.LookupCount = len(lookups.Lookup)


def _cursive_moved(font, _plan: Plan) -> None:
    """Move the first cursive anchor 50 units right."""
    for lookup in font["GPOS"].table.LookupList.Lookup:
        for subtable in lookup.SubTable:
            subtable = _inner(subtable)
            if type(subtable).__name__ == "CursivePos":
                record = subtable.EntryExitRecord[0]
                anchor = record.ExitAnchor or record.EntryAnchor
                anchor.XCoordinate += 50
                return


def _cmap_copy(font, plan: Plan) -> None:
    """Map a code point of its own to an ss10 copy."""
    copy = sorted(plan["gsub"]["ss10_input"].values())[0]
    for table in font["cmap"].tables:
        if table.format in (4, 12):
            table.cmap[0xE6F0] = copy


def _glyph_swap(font, _plan: Plan) -> None:
    """Swap two glyphs' ids, every table following the names, so the font means what it meant."""
    order = list(font.getGlyphOrder())
    for tag in font.keys():
        font[tag]
    order[3], order[4] = order[4], order[3]
    top = font["CFF "].cff.topDictIndex[0]
    charstrings = dict(top.CharStrings.charStrings)
    font.setGlyphOrder(order)
    top.charset = order
    top.CharStrings.charStrings = {name: charstrings[name] for name in order}


def _settle_on_a_ligature(font, plan: Plan) -> None:
    """Swap calt's settlement and plain formation stages, so the settlement stage names a ligature lookup, which read-back reports as a settlement lookup that does not decompile."""
    calt = _feature(font, "GSUB", "calt").Feature
    stages = plan["gsub"]["calt_stages"]
    settle, formation = stages.index("qs_settle"), stages.index("qs_formation")
    calt.LookupListIndex[settle], calt.LookupListIndex[formation] = (
        calt.LookupListIndex[formation],
        calt.LookupListIndex[settle],
    )


def _retargeted_nested(font, plan: Plan) -> None:
    """Map the first input glyph of the settlement dispatch's first bucket to another outcome in the lookup its first rule names."""
    lookups = font["GSUB"].table.LookupList.Lookup
    buckets = gsub_rules.per_glyph_buckets(list(lookups), _stage(font, plan, "qs_settle"))
    glyph = sorted(buckets)[0]
    _followers, _nested, rules = buckets[glyph][0]
    inner = _inner(lookups[rules[0].records[0][1]].SubTable[0])
    inner.mapping[glyph] = "qsPea" if inner.mapping[glyph] != "qsPea" else "qsTea"


def _wrapped(lookup, subtable, kind: int):
    """`subtable`, of lookup type `kind`, as `lookup` holds one: Extension-wrapped in an Extension lookup."""
    if lookup.LookupType != 7:
        return subtable
    wrapper = gsub_rules.ot().ExtensionSubst()
    wrapper.Format = 1
    wrapper.ExtensionLookupType = kind
    wrapper.ExtSubTable = subtable
    return wrapper


def _ss10_input(font):
    return font["GSUB"].table.LookupList.Lookup[_feature(font, "GSUB", "ss10").Feature.LookupListIndex[0]]


def _two_single_subtables(font, _plan: Plan) -> None:
    """Put ahead of the ss10 input substitution's subtable one that maps its first glyph to itself, which a shaper applies in its place, so under ss10 that letter stays in the join pipeline."""
    lookup = _ss10_input(font)
    glyph = min(_inner(lookup.SubTable[0]).mapping, key=font.getGlyphID)
    shadow = gsub_rules.ot().SingleSubst()
    shadow.mapping = {glyph: glyph}
    lookup.SubTable.insert(0, _wrapped(lookup, shadow, 1))
    lookup.SubTableCount = len(lookup.SubTable)


def _two_ligature_subtables(font, plan: Plan) -> None:
    """Put after the plain formation lookup's subtable a second that forms the first glyph's first ligature as another glyph, which a shaper never reaches."""
    ot = gsub_rules.ot()
    lookup = font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_formation")]
    sets = _inner(lookup.SubTable[0]).ligatures
    first = min(sets, key=font.getGlyphID)
    ligature = ot.Ligature()
    ligature.Component = list(sets[first][0].Component)
    ligature.CompCount = len(ligature.Component) + 1
    ligature.LigGlyph = first
    second = ot.LigatureSubst()
    second.ligatures = {first: [ligature]}
    lookup.SubTable.append(_wrapped(lookup, second, 4))
    lookup.SubTableCount = len(lookup.SubTable)


def _ligature_prefix_first(font, plan: Plan) -> None:
    """List, after the plain formation lookup's first ligature, one whose components extend its own, which a shaper, forming the first ligature of the set that matches, never forms."""
    ot = gsub_rules.ot()
    lookup = font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_formation")]
    sets = _inner(lookup.SubTable[0]).ligatures
    first = min(sets, key=font.getGlyphID)
    held = sets[first][0]
    longer = ot.Ligature()
    longer.Component = [*held.Component, first]
    longer.CompCount = len(longer.Component) + 1
    longer.LigGlyph = held.LigGlyph
    sets[first].append(longer)


def _guarded_formation_longer(font, plan: Plan) -> None:
    """Add, to the ligature lookup the first guarded formation row invokes, a ligature whose components are the row's and one more ·Tea, which a shaper, not held to the glyphs the row matched, forms in the row's place before a ·Tea."""
    ot = gsub_rules.ot()
    lookups = font["GSUB"].table.LookupList.Lookup
    sequence = next(
        sequence for sequence, _ahead, ligature in plan["gsub"]["formation_guarded_rows"] if ligature
    )
    guarded = _inner(lookups[_stage(font, plan, "qs_formation_guarded")].SubTable[0])
    assert guarded.Format == 1
    rules = guarded.ChainSubRuleSet[guarded.Coverage.glyphs.index(sequence[0])].ChainSubRule
    nested = next(rule.SubstLookupRecord[0].LookupListIndex for rule in rules if rule.SubstLookupRecord)
    held = _inner(lookups[nested].SubTable[0]).ligatures[sequence[0]]
    longer = ot.Ligature()
    longer.Component = [*sequence[1:], "qsTea"]
    longer.CompCount = len(longer.Component) + 1
    longer.LigGlyph = "qsTea_qsOy"
    held.insert(0, longer)


def _namer_guard_after_pea(font, plan: Plan) -> None:
    """Hold the namer dot's guard row, which keeps a dot before a ZWNJ from lowering, to a dot after ·Pea."""
    ot = gsub_rules.ot()
    coverage = ot.Coverage()
    coverage.glyphs = ["qsPea"]
    lookup = font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_namer_dot_word_start")]
    guard = _inner(lookup.SubTable[0])
    assert guard.Format == 3 and guard.LookAheadCoverage[0].glyphs == ["uni200C"]
    guard.BacktrackCoverage = [coverage]
    guard.BacktrackGlyphCount = 1


def _feature_split(table: str, tag: str) -> Callable[[Any, Plan], None]:
    def split(font, _plan: Plan) -> None:
        layout = font[table].table
        records = layout.FeatureList.FeatureRecord
        held = next(record for record in records if record.FeatureTag == tag)
        lookups = list(held.Feature.LookupListIndex)
        twin = copy.deepcopy(held)
        held.Feature.LookupListIndex, held.Feature.LookupCount = lookups[:1], 1
        twin.Feature.LookupListIndex, twin.Feature.LookupCount = lookups[1:], len(lookups) - 1
        records.insert(records.index(held) + 1, twin)
        layout.FeatureList.FeatureCount = len(records)
        for script in layout.ScriptList.ScriptRecord:
            lang = script.Script.DefaultLangSys
            lang.FeatureIndex, lang.FeatureCount = list(range(len(records))), len(records)

    split.__doc__ = f"Split {table}'s `{tag}` feature into two of that tag, the first holding its first lookup and the second the rest, both registered, of which a shaper applies only the first."
    return split


def _default_uvs(font, _plan: Plan) -> None:
    """Put each variation sequence's base character in its selector's default table too, where a shaper looks first, so the sequence draws the base character's own glyph."""
    for table in font["cmap"].tables:
        if table.format == 14:
            table.uvsDict = {
                selector: [(base, None) for base, _glyph in mappings] + mappings
                for selector, mappings in table.uvsDict.items()
            }


def _table(tag: str, data: bytes, description: str) -> Callable[[Any, Plan], None]:
    def add(font, _plan: Plan) -> None:
        from fontTools.ttLib.tables.DefaultTable import DefaultTable

        table = DefaultTable(tag)
        table.data = data
        font[tag] = table

    add.__doc__ = description
    return add


def _os2_version_1(font, _plan: Plan) -> None:
    """Write OS/2 as version 1, which holds no `usMaxContext`."""
    font["OS/2"].version = 1


def _advance_widened(font, _plan: Plan) -> None:
    """Widen qsPea's advance by 50 units in hmtx."""
    advance, bearing = font["hmtx"]["qsPea"]
    font["hmtx"]["qsPea"] = (advance + 50, bearing)


def _unicode_tables(font, formats: tuple[int, ...] = (4, 12)):
    """The cmap's subtables of `formats`, each mapping once: fontTools reads two records of one subtable into one mapping."""
    held: dict[int, Any] = {}
    for table in font["cmap"].tables:
        if table.format in formats:
            held.setdefault(id(table.cmap if table.format != 14 else table.uvsDict), table)
    return list(held.values())


def _letters_swapped(font, _plan: Plan) -> None:
    """Swap ·Pea's and ·Tea's code points in every Unicode subtable."""
    for table in _unicode_tables(font):
        pea, tea = (
            next(code for code, name in table.cmap.items() if name == glyph) for glyph in ("qsPea", "qsTea")
        )
        table.cmap[pea], table.cmap[tea] = "qsTea", "qsPea"


def _bmp_added(font, _plan: Plan) -> None:
    """Map U+E6F1, which no rune claims, to qsTea in every Unicode subtable."""
    for table in _unicode_tables(font):
        table.cmap[0xE6F1] = "qsTea"


def _bmp_dropped(font, _plan: Plan) -> None:
    """Map U+0041 to no glyph in every Unicode subtable."""
    for table in _unicode_tables(font):
        del table.cmap[0x41]


def _bmp_remapped(font, _plan: Plan) -> None:
    """Map U+0041 to B in every Unicode subtable."""
    for table in _unicode_tables(font):
        table.cmap[0x41] = "B"


def _bmp_in_format_4_alone(font, _plan: Plan) -> None:
    """Map U+0041 to B in the format-4 subtables alone, where the format-12 subtable maps it to A."""
    for table in _unicode_tables(font, (4,)):
        table.cmap[0x41] = "B"


def _full_added(font, _plan: Plan) -> None:
    """Map U+1F600, past the BMP, to qsPea in the format-12 subtable, which alone reaches past the BMP."""
    for table in _unicode_tables(font, (12,)):
        table.cmap[0x1F600] = "qsPea"


def _full_dropped(font, _plan: Plan) -> None:
    """Map U+10450, past the BMP, to no glyph in the format-12 subtable."""
    for table in _unicode_tables(font, (12,)):
        del table.cmap[0x10450]


def _full_remapped(font, _plan: Plan) -> None:
    """Map U+10450, past the BMP, to u10451 in the format-12 subtable."""
    for table in _unicode_tables(font, (12,)):
        table.cmap[0x10450] = "u10451"


def _variation_retargeted(font, _plan: Plan) -> None:
    """Map each variation sequence to the bare glyph of its base character."""
    best = font["cmap"].getBestCmap()
    for table in _unicode_tables(font, (14,)):
        table.uvsDict = {
            selector: [(base, best[base]) for base, _glyph in mappings]
            for selector, mappings in table.uvsDict.items()
        }


def _default_sequence_added(font, _plan: Plan) -> None:
    """Give each variation selector a default sequence for U+0041, which selects A's own glyph."""
    for table in _unicode_tables(font, (14,)):
        table.uvsDict = {selector: [(0x41, None), *mappings] for selector, mappings in table.uvsDict.items()}


def _classes(font) -> dict[str, int]:
    return font["GDEF"].table.GlyphClassDef.classDefs


def _rune_as_mark(font, _plan: Plan) -> None:
    """Class qsPea as a mark in GDEF, which HarfBuzz gives no advance."""
    _classes(font)["qsPea"] = 3


def _mark_unclassed(font, _plan: Plan) -> None:
    """Leave the combining acute, uni0301, out of GDEF's glyph classes."""
    del _classes(font)["uni0301"]


def _base_as_mark(font, _plan: Plan) -> None:
    """Class the base a as a mark in GDEF."""
    _classes(font)["a"] = 3


def _mark_attachment_class(font, _plan: Plan) -> None:
    """Give uni0301 mark attachment class 1 in GDEF."""
    definition = gsub_rules.ot().MarkAttachClassDef()
    definition.classDefs = {"uni0301": 1}
    font["GDEF"].table.MarkAttachClassDef = definition


def _mark_glyph_set(font, _plan: Plan) -> None:
    """Add a mark glyph set holding uni0301 to GDEF, as version 1.2."""
    ot = gsub_rules.ot()
    coverage = ot.Coverage()
    coverage.glyphs = ["uni0301"]
    sets = ot.MarkGlyphSetsDef()
    sets.MarkSetTableFormat = 1
    sets.Coverage = [coverage]
    sets.MarkSetCount = 1
    table = font["GDEF"].table
    table.MarkGlyphSetsDef = sets
    table.Version = 0x00010002


def _gdef_dropped(font, _plan: Plan) -> None:
    """Drop the GDEF table."""
    del font["GDEF"]


def _ligature_carets(font, _plan: Plan) -> None:
    """Give qsPea a ligature caret in GDEF."""
    ot = gsub_rules.ot()
    caret = ot.CaretValue()
    caret.Format = 1
    caret.Coordinate = 100
    glyph = ot.LigGlyph()
    glyph.CaretValue = [caret]
    glyph.CaretCount = 1
    carets = ot.LigCaretList()
    coverage = ot.Coverage()
    coverage.glyphs = ["qsPea"]
    carets.Coverage = coverage
    carets.LigGlyph = [glyph]
    carets.LigGlyphCount = 1
    font["GDEF"].table.LigCaretList = carets


def _long_metrics_cut(data: bytes) -> bytes:
    """Count one long metric fewer in hhea, so the glyphs from the last long metric's on take the advance of the one before it."""
    count = struct.unpack_from(">H", data, 4)[0]
    for index in range(count):
        tag, _sum, offset, _length = struct.unpack_from(">4sLLL", data, 12 + 16 * index)
        if tag == b"hhea":
            metrics = struct.unpack_from(">H", data, offset + 34)[0]
            edited = bytearray(data)
            struct.pack_into(">H", edited, offset + 34, metrics - 1)
            return bytes(edited)
    raise AssertionError("the font holds no hhea")


# The fewest subtables of a settlement lookup the compile dispatches (`OT_MIN_SUBTABLES` in `engine/build-blood/pack_gsub.blood`).
MIN_SUBTABLES = 64
# The least room read-back lets GSUB leave under its 16-bit offsets (`HEADROOM_FLOOR` in `engine/build-blood/readback_gsub.blood`), and the most bytes of rule tables it lets one format-2 subtable of the settlement hold (`GROUP_RULE_BYTES` there).
HEADROOM_FLOOR = 16_384
GROUP_RULE_BYTES_CEILING = 65_535 - HEADROOM_FLOOR


def _lookups(font) -> list[Any]:
    return font["GSUB"].table.LookupList.Lookup


def _mapping(lookup) -> dict[str, str]:
    """What a single-substitution lookup maps, its Extension subtables unwrapped; nothing for a lookup of another type."""
    mapping: dict[str, str] = {}
    for subtable in lookup.SubTable:
        inner = _inner(subtable)
        if type(inner).__name__ == "SingleSubst":
            mapping.update(inner.mapping)
    return mapping


def _plan_rows(plan: Plan, glyph: str | None = None) -> list[Any]:
    """The plan's settlement rows, or those of the input `glyph`, in the plan's order."""
    return [row for row in plan["gsub"]["settle_rules"] if glyph is None or row[0] == glyph]


def _row_shape(plan: Plan, row) -> tuple[tuple[frozenset[str], ...], tuple[frozenset[str], ...]]:
    """A settlement row's backtrack and lookahead as the slot sets of a `gsub_rules.LogicalRule`."""
    classes = plan["classes"]
    backtrack = () if row[1] is None else (frozenset(classes[row[1]]),)
    return backtrack, tuple(frozenset(classes[index]) for index in row[2])


def _named_followers(plan: Plan, glyph: str) -> set[str]:
    """The glyphs the first lookahead slots of `glyph`'s plan rows name."""
    return {follower for row in _plan_rows(plan, glyph) if row[2] for follower in plan["classes"][row[2][0]]}


def _buckets(font, plan: Plan):
    """The settlement's outer lookup and its dispatch decompiled per input glyph (`gsub_rules.per_glyph_buckets`)."""
    index = _stage(font, plan, "qs_settle")
    return index, gsub_rules.per_glyph_buckets(list(_lookups(font)), index)


def _nested(buckets) -> list[int]:
    """The nested lookups the outer rules of `buckets` name, in index order."""
    return sorted({nested for held in buckets.values() for _followers, nested, _rules in held})


def _whole_rule_site(buckets, plan: Plan) -> SimpleNamespace:
    """The first bucket, by input glyph in sorted order and then by the glyph's own order, whose nested rules are the plan rules its followers allow, unsplit, with a rule followed by another and holding a slot of two or more glyphs: its glyph, the nested lookup it names, the rule's index in the bucket, `backtrack` or `lookahead`, and the slot's index."""
    for glyph in sorted(buckets):
        for followers, nested, rules in buckets[glyph]:
            planned = [
                _row_shape(plan, row)
                for row in _plan_rows(plan, glyph)
                if not row[2] or (followers is not None and bool(set(plan["classes"][row[2][0]]) & followers))
            ]
            if [(rule.backtrack, rule.lookahead) for rule in rules] != planned:
                continue
            for index, rule in enumerate(rules[:-1]):
                for side in ("backtrack", "lookahead"):
                    for slot, members in enumerate(getattr(rule, side)):
                        if len(members) > 1:
                            return SimpleNamespace(
                                glyph=glyph, nested=nested, index=index, side=side, slot=slot
                            )
    raise AssertionError(
        "no bucket of the settlement dispatch holds an unsplit rule with a slot of two or more glyphs"
    )


def _with_slot(rule, side: str, slot: int, members: frozenset[str]):
    slots = list(getattr(rule, side))
    slots[slot] = members
    return dataclasses.replace(rule, **{side: tuple(slots)})


def _rewrite_nested(font, plan: Plan, edit: Callable[[dict, dict], None]) -> None:
    """Rewrite each nested lookup of the settlement's dispatch as `_write_format3` writes it, from its rules per input glyph once `edit` has changed them in place; `edit` takes those rules by nested lookup and the buckets they were read from. The outer lookup keeps its packed subtables."""
    lookups = _lookups(font)
    _index, buckets = _buckets(font, plan)
    sequences = {nested: gsub_rules.per_glyph_sequences(lookups[nested]) for nested in _nested(buckets)}
    edit(sequences, buckets)
    for nested, rules in sequences.items():
        _write_format3(font, lookups[nested], rules)


def _rewrite_outer(font, plan: Plan, edit: Callable[[dict], None]) -> None:
    """Rewrite the settlement's outer lookup as `_write_format3` writes it, one rule for each bucket of each input glyph, once `edit` has changed those rules in place: each has no backtrack, the bucket's followers as its one lookahead slot or none for the bucket with none, and one record at sequence index 0 that names the bucket's nested lookup."""
    index, buckets = _buckets(font, plan)
    sequences = {
        glyph: [
            gsub_rules.LogicalRule(
                (), frozenset({glyph}), () if followers is None else (followers,), ((0, nested),)
            )
            for followers, nested, _rules in held
        ]
        for glyph, held in buckets.items()
    }
    edit(sequences)
    _write_format3(font, _lookups(font)[index], sequences)


def _rewrite_whole(font, plan: Plan, edit: Callable[[dict], None]) -> None:
    """Rewrite an undispatched settlement lookup as `_write_format3` writes it, from its rules per input glyph, each rule's input narrowed to the one glyph, once `edit` has changed them in place."""
    lookup = _lookups(font)[_stage(font, plan, "qs_settle")]
    sequences = {
        glyph: [dataclasses.replace(rule, input=frozenset({glyph})) for rule in rules]
        for glyph, rules in gsub_rules.per_glyph_sequences(lookup).items()
    }
    edit(sequences)
    _write_format3(font, lookup, sequences)


def _split_pieces(arrangement: str) -> Callable[[Any, Plan], None]:
    def split(font, plan: Plan) -> None:
        def edit(sequences, buckets) -> None:
            found = _whole_rule_site(buckets, plan)
            rules = sequences[found.nested][found.glyph]
            rule, after = rules[found.index], rules[found.index + 1]
            members = getattr(rule, found.side)[found.slot]
            single = frozenset({min(members)})
            rest, alone = _with_slot(rule, found.side, found.slot, members - single), _with_slot(
                rule, found.side, found.slot, single
            )
            rules[found.index : found.index + 2] = {
                "consecutive": [rest, alone, after],
                "overlapping": [rest, rule, after],
                "partial": [rest, after],
                "out of order": [rest, after, alone],
            }[arrangement]

        _rewrite_nested(font, plan, edit)

    pieces = {
        "consecutive": "the rest of that slot and its one glyph, one after the other, which reassemble into the rule",
        "overlapping": "the rest of that slot and the whole rule, which overlap",
        "partial": "the rest of that slot alone, which leaves the glyph uncovered",
        "out of order": "the rest of that slot, the next planned rule and then the slot's one glyph, whose second piece sits after the next planned rule",
    }[arrangement]
    split.__doc__ = f"Rewrite the settlement dispatch's nested lookups one format-3 subtable a rule, and split the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`) into {pieces}."
    return split


def _outer_cut(font, plan: Plan) -> None:
    """Rewrite the settlement's outer lookup one format-3 rule a bucket (`_rewrite_outer`), and cut each glyph's first outer rule of several followers in two that name its nested lookup, which read-back joins as the pieces of one refined rule."""

    def cut(sequences) -> None:
        for rules in sequences.values():
            first = rules[0]
            if first.lookahead and len(first.lookahead[0]) > 1:
                followers = first.lookahead[0]
                one = frozenset({min(followers)})
                rules[0:1] = [
                    dataclasses.replace(first, lookahead=(followers - one,)),
                    dataclasses.replace(first, lookahead=(one,)),
                ]

    _rewrite_outer(font, plan, cut)


def _buckets_share_follower(font, plan: Plan) -> None:
    """Add, in the outer lookup rewritten one rule a bucket, the followers of the first glyph's second outer rule, of those with more than two outer rules of a lookahead, to its third, so two buckets of the glyph share a follower."""

    def overlap(sequences) -> None:
        glyph = next(
            glyph for glyph in sorted(sequences) if sum(bool(rule.lookahead) for rule in sequences[glyph]) > 2
        )
        rules = sequences[glyph]
        rules[2] = dataclasses.replace(rules[2], lookahead=(rules[2].lookahead[0] | rules[1].lookahead[0],))

    _rewrite_outer(font, plan, overlap)


def _bucket_missing_rule(font, plan: Plan) -> None:
    """Drop, from the nested lookups rewritten one format-3 subtable a rule, the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`), so the bucket lacks a rule its followers allow."""

    def drop(sequences, buckets) -> None:
        found = _whole_rule_site(buckets, plan)
        del sequences[found.nested][found.glyph][found.index]

    _rewrite_nested(font, plan, drop)


def _bucket_out_of_order(font, plan: Plan) -> None:
    """Swap, in the nested lookups rewritten one format-3 subtable a rule, the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`) and the rule after it, so the bucket holds its rules out of the plan's order."""

    def swap(sequences, buckets) -> None:
        found = _whole_rule_site(buckets, plan)
        rules = sequences[found.nested][found.glyph]
        rules[found.index], rules[found.index + 1] = rules[found.index + 1], rules[found.index]

    _rewrite_nested(font, plan, swap)


def _first_wide_outer_rule(sequences) -> tuple[str, int]:
    """The first glyph in sorted order, and the place of its first outer rule past its first, whose follower set holds more than one glyph."""
    return next(
        (glyph, position)
        for glyph in sorted(sequences)
        for position, rule in enumerate(sequences[glyph])
        if position and rule.lookahead and len(rule.lookahead[0]) > 1
    )


def _follower_moved(font, plan: Plan) -> None:
    """Move, in the outer lookup rewritten one rule a bucket, the last follower of the first outer rule past a glyph's first with several (`_first_wide_outer_rule`) to the outer rule before it, whose followers allow other plan rules."""

    def move(sequences) -> None:
        glyph, position = _first_wide_outer_rule(sequences)
        rules = sequences[glyph]
        moved = max(rules[position].lookahead[0])
        rules[position] = dataclasses.replace(
            rules[position], lookahead=(rules[position].lookahead[0] - {moved},)
        )
        rules[position - 1] = dataclasses.replace(
            rules[position - 1], lookahead=(rules[position - 1].lookahead[0] | {moved},)
        )

    _rewrite_outer(font, plan, move)


def _follower_without_bucket(font, plan: Plan) -> None:
    """Drop, in the outer lookup rewritten one rule a bucket, the last follower of the first outer rule past a glyph's first with several (`_first_wide_outer_rule`), so a follower the plan names has no bucket."""

    def drop(sequences) -> None:
        glyph, position = _first_wide_outer_rule(sequences)
        rule = sequences[glyph][position]
        sequences[glyph][position] = dataclasses.replace(
            rule, lookahead=(rule.lookahead[0] - {max(rule.lookahead[0])},)
        )

    _rewrite_outer(font, plan, drop)


def _follower_unnamed(font, plan: Plan) -> None:
    """Add, in the outer lookup rewritten one rule a bucket, to the first glyph's second outer rule the first other settlement input that no plan rule of the glyph names after it."""

    def add(sequences) -> None:
        glyph = sorted(sequences)[0]
        stray = min(set(sequences) - _named_followers(plan, glyph))
        rules = sequences[glyph]
        rules[1] = dataclasses.replace(rules[1], lookahead=(rules[1].lookahead[0] | {stray},))

    _rewrite_outer(font, plan, add)


def _zwnj_bucket_second(font, plan: Plan) -> None:
    """Swap, in the outer lookup rewritten one rule a bucket, the first two outer rules of the first glyph whose first holds `uni200C` among its followers, so the bucket that holds the ZWNJ comes after another."""

    def swap(sequences) -> None:
        glyph = next(
            glyph
            for glyph in sorted(sequences)
            if sequences[glyph][0].lookahead
            and "uni200C" in sequences[glyph][0].lookahead[0]
            and sequences[glyph][1].lookahead
        )
        rules = sequences[glyph]
        rules[0], rules[1] = rules[1], rules[0]

    _rewrite_outer(font, plan, swap)


def _bare_bucket_early(font, plan: Plan) -> None:
    """Swap, in the outer lookup rewritten one rule a bucket, the last two outer rules of the first glyph whose last has no lookahead, so the outer rule with no lookahead comes before another."""

    def swap(sequences) -> None:
        glyph = next(
            glyph
            for glyph in sorted(sequences)
            if len(sequences[glyph]) > 1 and not sequences[glyph][-1].lookahead
        )
        rules = sequences[glyph]
        rules[-2], rules[-1] = rules[-1], rules[-2]

    _rewrite_outer(font, plan, swap)


def _no_bare_bucket(font, plan: Plan) -> None:
    """Drop, in the outer lookup rewritten one rule a bucket, the outer rule with no lookahead of the first glyph that has one."""

    def drop(sequences) -> None:
        glyph = next(glyph for glyph in sorted(sequences) if not sequences[glyph][-1].lookahead)
        del sequences[glyph][-1]

    _rewrite_outer(font, plan, drop)


def _no_bare_bucket_anywhere(font, plan: Plan) -> None:
    """Drop, in the outer lookup rewritten one rule a bucket, every glyph's outer rule with no lookahead, from more glyphs than the ten read-back names."""

    def drop(sequences) -> None:
        for rules in sequences.values():
            assert not rules[-1].lookahead
            del rules[-1]

    _rewrite_outer(font, plan, drop)


def _nested_named_twice(font, plan: Plan) -> None:
    """Point, in the outer lookup rewritten one rule a bucket, the fourth outer rule of the first glyph with more than three outer rules of a lookahead at the nested lookup its second names."""

    def repoint(sequences) -> None:
        glyph = next(
            glyph for glyph in sorted(sequences) if sum(bool(rule.lookahead) for rule in sequences[glyph]) > 3
        )
        rules = sequences[glyph]
        rules[3] = dataclasses.replace(rules[3], records=rules[1].records)

    _rewrite_outer(font, plan, repoint)


def _not_a_dispatch(shape: str) -> Callable[[Any, Plan], None]:
    def reshape(font, plan: Plan) -> None:
        outcome = _stage(font, plan, "qs_settle") - 1

        def edit(sequences) -> None:
            glyph = sorted(sequences)[0]
            rule = sequences[glyph][0]
            sequences[glyph][0] = {
                "a backtrack": dataclasses.replace(rule, backtrack=(frozenset({glyph}),)),
                "two records": dataclasses.replace(rule, records=rule.records * 2),
                "two lookahead slots": dataclasses.replace(rule, lookahead=rule.lookahead * 2),
                "a single substitution": dataclasses.replace(rule, records=((0, outcome),)),
            }[shape]

        _rewrite_outer(font, plan, edit)

    given = {
        "a backtrack": "a backtrack of the glyph itself",
        "two records": "its record twice",
        "two lookahead slots": "its lookahead slot twice",
        "a single substitution": "a record that names the single substitution before the outer lookup in the place of its nested lookup",
    }[shape]
    reshape.__doc__ = f"Give the first glyph's first outer rule, in the outer lookup rewritten one rule a bucket, {given}, so it is no dispatch on the glyph after the input."
    return reshape


def _nested_registered(tag: str) -> Callable[[Any, Plan], None]:
    def register(font, plan: Plan) -> None:
        _index, buckets = _buckets(font, plan)
        feature = _feature(font, "GSUB", tag).Feature
        feature.LookupListIndex.append(_nested(buckets)[0])
        feature.LookupCount = len(feature.LookupListIndex)

    register.__doc__ = f"Register the settlement dispatch's first nested lookup under `{tag}` beside the feature's own lookups, so it applies whatever follows the glyph."
    return register


def _nested_named_elsewhere(font, plan: Plan) -> None:
    """Add to the namer dot lookup's first rule a record that names the settlement dispatch's first nested lookup."""
    _index, buckets = _buckets(font, plan)
    subtable = _inner(_lookups(font)[_stage(font, plan, "qs_namer_dot_word_start")].SubTable[0])
    record = gsub_rules.ot().SubstLookupRecord()
    record.SequenceIndex = 0
    record.LookupListIndex = _nested(buckets)[0]
    subtable.SubstLookupRecord.append(record)
    subtable.SubstCount = len(subtable.SubstLookupRecord)


def _nested_stray_rules(font, plan: Plan) -> None:
    """Copy the first bucket of the glyph with the fewest buckets into the last nested lookup that none of its outer rules name, in the nested lookups rewritten one format-3 subtable a rule."""

    def stray(sequences, buckets) -> None:
        glyph = min(buckets, key=lambda glyph: (len(buckets[glyph]), glyph))
        named = {nested for _followers, nested, _rules in buckets[glyph]}
        sequences[max(set(sequences) - named)][glyph] = list(buckets[glyph][0][2])

    _rewrite_nested(font, plan, stray)


def _nested_orphan(font, plan: Plan) -> None:
    """Append to GSUB's LookupList a copy of the settlement dispatch's last nested lookup, which no outer rule names."""
    _index, buckets = _buckets(font, plan)
    lookup_list = font["GSUB"].table.LookupList
    lookup_list.Lookup.append(copy.deepcopy(lookup_list.Lookup[_nested(buckets)[-1]]))
    lookup_list.LookupCount = len(lookup_list.Lookup)


def _nested_rule_retargeted(font, plan: Plan) -> None:
    """Point the record of the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`), in the nested lookups rewritten one format-3 subtable a rule, at the first other outcome lookup of the dispatch that maps the glyph to another outcome."""
    lookups = _lookups(font)

    def retarget(sequences, buckets) -> None:
        found = _whole_rule_site(buckets, plan)
        rules = sequences[found.nested][found.glyph]
        rule = rules[found.index]
        current = _mapping(lookups[rule.records[0][1]])[found.glyph]
        outcomes = sorted(
            {inner.records[0][1] for held in buckets.values() for _f, _n, inners in held for inner in inners}
        )
        other = next(
            index for index in outcomes if _mapping(lookups[index]).get(found.glyph, current) != current
        )
        rules[found.index] = dataclasses.replace(rule, records=((0, other),))

    _rewrite_nested(font, plan, retarget)


def _nested_input_widened(font, plan: Plan) -> None:
    """Widen the input of the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`), in the nested lookups rewritten one format-3 subtable a rule, to the first other glyph the nested lookup holds rules for."""

    def widen(sequences, buckets) -> None:
        found = _whole_rule_site(buckets, plan)
        other = min(set(sequences[found.nested]) - {found.glyph})
        rules = sequences[found.nested][found.glyph]
        rules[found.index] = dataclasses.replace(rules[found.index], input=frozenset({found.glyph, other}))

    _rewrite_nested(font, plan, widen)


def _nested_records(carried: str) -> Callable[[Any, Plan], None]:
    def carry(font, plan: Plan) -> None:
        def edit(sequences, buckets) -> None:
            found = _whole_rule_site(buckets, plan)
            rules = sequences[found.nested][found.glyph]
            (record,) = rules[found.index].records
            records = {
                "two records": (record, record),
                "no record": (),
                "a record at sequence index 1": ((1, record[1]),),
            }[carried]
            rules[found.index] = dataclasses.replace(rules[found.index], records=records)

        _rewrite_nested(font, plan, edit)

    given = {
        "two records": "its record twice",
        "no record": "no record",
        "a record at sequence index 1": "its record at sequence index 1",
    }[carried]
    carry.__doc__ = f"Give the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`), in the nested lookups rewritten one format-3 subtable a rule, {given}, where it carries one at sequence index 0."
    return carry


def _nested_names(named: str) -> Callable[[Any, Plan], None]:
    def repoint(font, plan: Plan) -> None:
        lookups = _lookups(font)

        def edit(sequences, buckets) -> None:
            found = _whole_rule_site(buckets, plan)
            other = {
                "a ligature lookup": _stage(font, plan, "qs_formation"),
                "a single substitution without the glyph": next(
                    index
                    for index, lookup in enumerate(lookups)
                    if lookup.LookupType == 1
                    and all(found.glyph not in subtable.mapping for subtable in lookup.SubTable)
                ),
                "no lookup of the list": len(lookups),
            }[named]
            rules = sequences[found.nested][found.glyph]
            rules[found.index] = dataclasses.replace(rules[found.index], records=((0, other),))

        _rewrite_nested(font, plan, edit)

    given = {
        "a ligature lookup": "the plain formation lookup",
        "a single substitution without the glyph": "the first single substitution that does not map the glyph",
        "no lookup of the list": "an index one past the last lookup",
    }[named]
    repoint.__doc__ = f"Point the record of the first whole rule of a bucket with a slot of two or more glyphs (`_whole_rule_site`), in the nested lookups rewritten one format-3 subtable a rule, at {given}, which gives the glyph no outcome."
    return repoint


def _input_slots(where: str, shape: str) -> Callable[[Any, Plan], None]:
    def reshape(font, plan: Plan) -> None:
        lookups = _lookups(font)
        index, buckets = _buckets(font, plan)
        target = index if where == "outer" else _nested(buckets)[0]
        if shape == "a second input slot in format 2":
            inner = next(inner for inner in map(_inner, lookups[target].SubTable) if inner.Format == 2)
            class_set = next(class_set for class_set in inner.ChainSubClassSet if class_set is not None)
            rule = class_set.ChainSubClassRule[0]
            rule.Input = [min(inner.InputClassDef.classDefs.values())]
            rule.InputGlyphCount = 2
            return
        if where == "outer":
            _rewrite_outer(font, plan, lambda sequences: None)
        else:
            _rewrite_nested(font, plan, lambda sequences, buckets: None)
        inner = next(inner for inner in map(_inner, lookups[target].SubTable) if inner.LookAheadCoverage)
        if shape == "a second input slot in format 3":
            inner.InputCoverage.append(inner.LookAheadCoverage.pop(0))
            inner.LookAheadGlyphCount = len(inner.LookAheadCoverage)
        else:
            inner.InputCoverage = []
        inner.InputGlyphCount = len(inner.InputCoverage)

    lookup = (
        "the settlement's outer lookup"
        if where == "outer"
        else "the settlement dispatch's first nested lookup"
    )
    done = {
        "a second input slot in format 3": f"Rewrite {lookup} one format-3 subtable a rule and move the first lookahead slot of its first rule with one into its input",
        "no input slot in format 3": f"Rewrite {lookup} one format-3 subtable a rule and empty the input of its first rule with a lookahead",
        "a second input slot in format 2": f"Give the first rule of {lookup}'s first format-2 subtable a second input class",
    }[shape]
    reshape.__doc__ = f"{done}, so the rule has other than one input slot."
    return reshape


def _unplanned_outer_rule(font, plan: Plan) -> None:
    """Add, to the outer lookup rewritten one rule a bucket, an outer rule with no lookahead for the namer dot, which the plan does not settle, naming the first glyph's first nested lookup."""

    def add(sequences) -> None:
        dot = plan["gsub"]["namer_dot_stage"][0]
        assert dot not in sequences
        records = sequences[sorted(sequences)[0]][0].records
        sequences[dot] = [gsub_rules.LogicalRule((), frozenset({dot}), (), records)]

    _rewrite_outer(font, plan, add)


def _unnamed_bucket(font, plan: Plan) -> None:
    """Add, to the outer lookup rewritten one rule a bucket, before the first glyph's outer rule with no lookahead, one that dispatches on the first other settlement input no plan rule of the glyph names to the nested lookup that rule names."""

    def add(sequences) -> None:
        glyph = sorted(sequences)[0]
        stray = min(set(sequences) - _named_followers(plan, glyph))
        rules = sequences[glyph]
        assert not rules[-1].lookahead
        rules.insert(len(rules) - 1, dataclasses.replace(rules[-1], lookahead=(frozenset({stray}),)))

    _rewrite_outer(font, plan, add)


def _glyph_without_outer_rule(font, plan: Plan) -> None:
    """Drop, from the outer lookup rewritten one rule a bucket, every outer rule of the first glyph, which the plan settles."""

    def drop(sequences) -> None:
        del sequences[sorted(sequences)[0]]

    _rewrite_outer(font, plan, drop)


def _lookup_headroom(font, plan: Plan) -> None:
    """Append to GSUB's LookupList references to the outcome lookup before the settlement's outer lookup until the LookupList's offset array alone passes the room the floor leaves under its 16-bit offsets; the serializer writes the shared lookup once, so only the array grows, and no feature reaches the appended entries."""
    lookup_list = font["GSUB"].table.LookupList
    outcome = lookup_list.Lookup[_stage(font, plan, "qs_settle") - 1]
    assert outcome.LookupType == 1
    appended = (65_535 - HEADROOM_FLOOR) // 2 + 1 - len(lookup_list.Lookup)
    lookup_list.Lookup = list(lookup_list.Lookup) + [outcome] * appended
    lookup_list.LookupCount = len(lookup_list.Lookup)


def _compiled_size(font, table) -> int:
    from fontTools.ttLib.tables.otBase import OTTableWriter

    writer = OTTableWriter()
    table.compile(writer, font)
    return len(writer.getAllData())


def _pad_group(font, lookup) -> None:
    """Pad the lookup's first format-2 subtable that has lookahead classes with copies of one of its rules, each with a longer lookahead than the last, so the serializer can share none of them, until its rule tables pass `GROUP_RULE_BYTES_CEILING`."""
    index, inner = next(
        (index, _inner(subtable))
        for index, subtable in enumerate(lookup.SubTable)
        if _inner(subtable).Format == 2 and _inner(subtable).LookAheadClassDef.classDefs
    )
    class_set = next(class_set for class_set in inner.ChainSubClassSet if class_set is not None)
    rule = class_set.ChainSubClassRule[0]
    pad = min(inner.LookAheadClassDef.classDefs.values())
    size = sum(
        _compiled_size(font, held)
        for held_set in inner.ChainSubClassSet or []
        if held_set is not None
        for held in held_set.ChainSubClassRule
    )
    while size <= GROUP_RULE_BYTES_CEILING:
        padded = copy.copy(rule)
        padded.LookAhead = list(rule.LookAhead or []) + [pad] * len(class_set.ChainSubClassRule)
        padded.LookAheadGlyphCount = len(padded.LookAhead)
        class_set.ChainSubClassRule.append(padded)
        size += _compiled_size(font, padded)
    class_set.ChainSubClassRuleCount = len(class_set.ChainSubClassRule)


def _oversize_outer_group(font, plan: Plan) -> None:
    """Pad a format-2 group of the settlement's outer lookup past the group ceiling (`_pad_group`), with rules of several lookahead slots."""
    _pad_group(font, _lookups(font)[_stage(font, plan, "qs_settle")])


def _oversize_nested_group(font, plan: Plan) -> None:
    """Pad a format-2 group of the settlement dispatch's first nested lookup past the group ceiling (`_pad_group`), with rules that are pieces of no plan rule."""
    _index, buckets = _buckets(font, plan)
    _pad_group(font, _lookups(font)[_nested(buckets)[0]])


def _reordered_packed(font, plan: Plan) -> None:
    """Reverse the rules of the first input class of a packed subtable of a nested lookup of the settlement dispatch whose rules name more than one outcome, so the font holds the build's rules with their order wrong."""
    lookups = _lookups(font)
    _index, buckets = _buckets(font, plan)
    for nested in _nested(buckets):
        for subtable in lookups[nested].SubTable:
            inner = _inner(subtable)
            if inner.Format != 2:
                continue
            for class_set in inner.ChainSubClassSet or []:
                if (
                    class_set is not None
                    and len(
                        {rule.SubstLookupRecord[0].LookupListIndex for rule in class_set.ChainSubClassRule}
                    )
                    > 1
                ):
                    class_set.ChainSubClassRule.reverse()
                    return
    raise AssertionError(
        "the nested settlement lookups hold no packed class of two rules of different outcomes"
    )


def _zwnj_substituted(font, _plan: Plan) -> None:
    """Map uni200C to qsPea in the ss10 input substitution."""
    _inner(_ss10_input(font).SubTable[0]).mapping["uni200C"] = "qsPea"


def _boundary_in_input(where: str, glyph: str) -> Callable[[Any, Plan], None]:
    def admit(font, plan: Plan) -> None:
        index, buckets = _buckets(font, plan)
        target = index if where == "outer" else _nested(buckets)[0]
        inner = next(
            candidate for candidate in map(_inner, _lookups(font)[target].SubTable) if candidate.Format == 2
        )
        populated = next(
            at for at, class_set in enumerate(inner.ChainSubClassSet) if at > 0 and class_set is not None
        )
        if glyph == "space":
            inner.InputClassDef.classDefs["space"] = populated
        else:
            assert glyph not in inner.InputClassDef.classDefs
            inner.ChainSubClassSet[0] = inner.ChainSubClassSet[populated]
        inner.Coverage.glyphs = sorted(set(inner.Coverage.glyphs) | {glyph}, key=font.getGlyphID)

    lookup = (
        "the settlement's outer lookup"
        if where == "outer"
        else "the settlement dispatch's first nested lookup"
    )
    admit.__doc__ = (
        f"Class `space` with the first populated input class of {lookup}'s first format-2 subtable and add it to the subtable's coverage."
        if glyph == "space"
        else f"Copy the rules of the first populated input class of {lookup}'s first format-2 subtable onto class 0, which is every glyph the ClassDef does not name, and add `{glyph}` to the subtable's coverage."
    )
    return admit


def _uncovered_letter(font, plan: Plan) -> None:
    """Map U+E6FF, in every cmap subtable, to the first marker copy of ss03, which has no ss10 copy."""
    stray = next(iter(plan["gsub"]["marker_lines"]["ss03"].values()))
    for table in _unicode_tables(font):
        table.cmap[0xE6FF] = stray


def _copy_forms(font, plan: Plan) -> None:
    """Give qsTea's ss10 copy, in the plain formation lookup, the ligatures of qsTea."""
    subtable = _inner(_lookups(font)[_stage(font, plan, "qs_formation")].SubTable[0])
    subtable.ligatures[plan["gsub"]["ss10_input"]["qsTea"]] = subtable.ligatures["qsTea"]


def _copy_marker(font, plan: Plan) -> None:
    """Map qsTea's ss10 copy, in ss03's marker substitution, to the first marker copy of ss03."""
    mapping = _inner(
        _lookups(font)[_feature(font, "GSUB", "ss03").Feature.LookupListIndex[0]].SubTable[0]
    ).mapping
    mapping[plan["gsub"]["ss10_input"]["qsTea"]] = next(iter(plan["gsub"]["marker_lines"]["ss03"].values()))


def _copy_zwnj_lock(font, plan: Plan) -> None:
    """Add qsTea's ss10 copy to the input of the ZWNJ lock's first format-3 subtable."""
    lookup = _lookups(font)[_stage(font, plan, "qs_zwnj")]
    inner = next(candidate for candidate in map(_inner, lookup.SubTable) if candidate.Format == 3)
    glyphs = inner.InputCoverage[0].glyphs
    glyphs.append(plan["gsub"]["ss10_input"]["qsTea"])
    glyphs.sort(key=font.getGlyphID)


def _curs_subtable(font):
    return _inner(
        font["GPOS"]
        .table.LookupList.Lookup[_feature(font, "GPOS", "curs").Feature.LookupListIndex[0]]
        .SubTable[0]
    )


def _copy_anchored(font, plan: Plan) -> None:
    """Register, in the first curs lookup, qsTea's ss10 copy with the anchors of the lookup's first glyph."""
    subtable = _curs_subtable(font)
    copied = plan["gsub"]["ss10_input"]["qsTea"]
    subtable.Coverage.glyphs = sorted(set(subtable.Coverage.glyphs) | {copied}, key=font.getGlyphID)
    subtable.EntryExitRecord.insert(subtable.Coverage.glyphs.index(copied), subtable.EntryExitRecord[0])
    subtable.EntryExitCount = len(subtable.EntryExitRecord)


def _cursive_registration_dropped(font, _plan: Plan) -> None:
    """Drop the first glyph of the first curs lookup with its anchors."""
    subtable = _curs_subtable(font)
    del subtable.Coverage.glyphs[0]
    del subtable.EntryExitRecord[0]
    subtable.EntryExitCount = len(subtable.EntryExitRecord)


def _guarded_formation_cut(font, plan: Plan) -> None:
    """Drop the guarded formation lookup's last subtable."""
    lookup = _lookups(font)[_stage(font, plan, "qs_formation_guarded")]
    lookup.SubTable = lookup.SubTable[:-1]
    lookup.SubTableCount = len(lookup.SubTable)


def _kern_values_shifted(font, _plan: Plan) -> None:
    """Take 50 units off the advance of every format-1 single positioning of GPOS, the value lookups of the rune kern lookup's rules."""
    for lookup in font["GPOS"].table.LookupList.Lookup:
        for subtable in lookup.SubTable:
            inner = _inner(subtable)
            if type(inner).__name__ == "SinglePos" and inner.Format == 1:
                inner.Value.XAdvance -= 50


def _rune_kern_unregistered(font, plan: Plan) -> None:
    """Take the lookups after the curs lookups out of the kern feature, the rune kern lookup the plan's kern rules give, and leave the Latin kern lookups before them."""
    curs = min(_feature(font, "GPOS", "curs").Feature.LookupListIndex)
    kern = _feature(font, "GPOS", "kern").Feature
    kern.LookupListIndex = [index for index in kern.LookupListIndex if index < curs]
    kern.LookupCount = len(kern.LookupListIndex)


def _invoked(lookup) -> list[int]:
    """The lookups the records of a contextual lookup's subtables name."""
    named = []
    for subtable in lookup.SubTable:
        inner = _inner(subtable)
        for record in getattr(inner, "SubstLookupRecord", None) or []:
            named.append(record.LookupListIndex)
        for rule_set in getattr(inner, "ChainSubRuleSet", None) or []:
            for rule in rule_set.ChainSubRule if rule_set is not None else []:
                named.extend(record.LookupListIndex for record in rule.SubstLookupRecord or [])
    return named


def _foreign_substitutes_rune(font, _plan: Plan) -> None:
    """Map qsIt to dotlessi in every single substitution a rule of a ccmp lookup names, a Latin lookup substituting a rune glyph."""
    lookups = _lookups(font)
    for index in _feature(font, "GSUB", "ccmp").Feature.LookupListIndex:
        for named in _invoked(lookups[index]):
            for subtable in lookups[named].SubTable:
                inner = _inner(subtable)
                if type(inner).__name__ == "SingleSubst":
                    inner.mapping["qsIt"] = "dotlessi"


def _foreign_kerns_runes(font, _plan: Plan) -> None:
    """Class qsIt with j on the right of the Latin kern lookups' class-pair subtables, so the two rules that kern the middle dot before `j`, the middle dot's own and the one for every glyph, kern pairs of rune glyphs too."""
    lookups = font["GPOS"].table.LookupList.Lookup
    curs = min(_feature(font, "GPOS", "curs").Feature.LookupListIndex)
    for index in _feature(font, "GPOS", "kern").Feature.LookupListIndex:
        if index > curs:
            continue
        for subtable in lookups[index].SubTable:
            inner = _inner(subtable)
            if inner.Format == 2 and "j" in inner.ClassDef2.classDefs:
                inner.ClassDef2.classDefs["qsIt"] = inner.ClassDef2.classDefs["j"]


def _foreign_after_plan(font, _plan: Plan) -> None:
    """Register ccmp's first lookup under calt too, after calt's own lookups."""
    calt = _feature(font, "GSUB", "calt").Feature
    calt.LookupListIndex.append(_feature(font, "GSUB", "ccmp").Feature.LookupListIndex[0])
    calt.LookupCount = len(calt.LookupListIndex)


def _variation_dropped(font, _plan: Plan) -> None:
    """Drop the cmap's format-14 subtable, which carries the variation sequence."""
    font["cmap"].tables = [table for table in font["cmap"].tables if table.format != 14]


def _bold_gpos_flagged(font, _plan: Plan) -> None:
    """Set LookupFlag 8 on Bold's first GPOS lookup of flag 0, where Regular's keeps its 0."""
    next(lookup for lookup in font["GPOS"].table.LookupList.Lookup if lookup.LookupFlag == 0).LookupFlag = 8


def _cosmetic_copy_widened(font, plan: Plan) -> None:
    """Widen the first ss06 copy's advance by 50 units in hmtx, so the copy moves the letters after it."""
    copied = next(iter(next(iter(plan["gsub"]["cosmetic_lines"].values())).values()))
    advance, bearing = font["hmtx"][copied]
    font["hmtx"][copied] = (advance + 50, bearing)


def _whole_split(font, plan: Plan) -> None:
    """Rewrite the settlement lookup one format-3 subtable a rule (`_rewrite_whole`), and split the first rule whose farthest lookahead slot holds several glyphs into two consecutive pieces, the rest of the slot and its first glyph."""

    def split(sequences) -> None:
        glyph, index, slot = next(
            (glyph, index, slot)
            for glyph in sorted(sequences)
            for index, rule in enumerate(sequences[glyph])
            for slot, members in enumerate(rule.lookahead)
            if len(members) > 1 and slot == len(rule.lookahead) - 1
        )
        rule = sequences[glyph][index]
        single = frozenset({min(rule.lookahead[slot])})
        sequences[glyph][index : index + 1] = [
            _with_slot(rule, "lookahead", slot, rule.lookahead[slot] - single),
            _with_slot(rule, "lookahead", slot, single),
        ]

    _rewrite_whole(font, plan, split)


def _differing_neighbors(plan: Plan) -> tuple[str, int]:
    """The first input glyph in sorted order with two consecutive plan rules of different outcomes, and the first of the two rules' index among the glyph's."""
    for glyph in sorted({row[0] for row in _plan_rows(plan)}):
        rows = _plan_rows(plan, glyph)
        for index, (row, after) in enumerate(zip(rows, rows[1:])):
            if row[OUTCOME] != after[OUTCOME]:
                return glyph, index
    raise AssertionError("no input glyph of the plan has two consecutive rules of different outcomes")


def _whole_neighbors(corruption: str) -> Callable[[Any, Plan], None]:
    def edit_whole(font, plan: Plan) -> None:
        glyph, index = _differing_neighbors(plan)

        def edit(sequences) -> None:
            rules = sequences[glyph]
            if corruption == "a retargeted outcome":
                rules[index] = dataclasses.replace(rules[index], records=rules[index + 1].records)
            else:
                del rules[index]

        _rewrite_whole(font, plan, edit)

    done = (
        "point the first one's record at the second one's outcome lookup"
        if corruption == "a retargeted outcome"
        else "drop the first"
    )
    edit_whole.__doc__ = f"Rewrite the settlement lookup one format-3 subtable a rule (`_rewrite_whole`), take the first glyph with two consecutive rules of different outcomes, and {done}."
    return edit_whole


def _whole_subtables(wanted: int) -> Callable[[Any, Plan], None]:
    def split(font, plan: Plan) -> None:
        def edit(sequences) -> None:
            held = sum(len(rules) for rules in sequences.values())
            assert held < wanted
            for glyph in sorted(sequences):
                rules = sequences[glyph]
                position = 0
                while position < len(rules) and held < wanted:
                    rule = rules[position]
                    side = next(
                        (
                            side
                            for side in ("lookahead", "backtrack")
                            if getattr(rule, side) and len(getattr(rule, side)[-1]) > 1
                        ),
                        None,
                    )
                    if side is None:
                        position += 1
                        continue
                    slot = len(getattr(rule, side)) - 1
                    members = getattr(rule, side)[slot]
                    single = frozenset({min(members)})
                    rules[position : position + 1] = [
                        _with_slot(rule, side, slot, single),
                        _with_slot(rule, side, slot, members - single),
                    ]
                    held += 1
            assert held == wanted, f"the rules split into {held} pieces, short of {wanted}"

        _rewrite_whole(font, plan, edit)

    split.__doc__ = f"Rewrite the settlement lookup one format-3 subtable a rule (`_rewrite_whole`) and split rules into consecutive pieces, one glyph of a farthest slot at a time, until the lookup holds {wanted} subtables, {'the fewest the compile dispatches' if wanted == MIN_SUBTABLES else 'one fewer than the compile dispatches'}."
    return split


def _whole_glyph_dropped(font, plan: Plan) -> None:
    """Drop, from the settlement lookup rewritten one format-3 subtable a rule, every rule of the first input glyph."""

    def drop(sequences) -> None:
        del sequences[sorted({row[0] for row in _plan_rows(plan)})[0]]

    _rewrite_whole(font, plan, drop)


def _whole_unplanned_glyph(font, plan: Plan) -> None:
    """Copy, in the settlement lookup rewritten one format-3 subtable a rule, the rules of the first input glyph to the namer dot, which the plan does not settle and no outcome lookup substitutes."""

    def copy_rules(sequences) -> None:
        dot = plan["gsub"]["namer_dot_stage"][0]
        assert dot not in sequences
        glyph = sorted({row[0] for row in _plan_rows(plan)})[0]
        sequences[dot] = [dataclasses.replace(rule, input=frozenset({dot})) for rule in sequences[glyph]]

    _rewrite_whole(font, plan, copy_rules)


def _whole_second_input_slot(font, plan: Plan) -> None:
    """Give the first rule of the settlement lookup's first format-2 subtable a second input class."""
    lookup = _lookups(font)[_stage(font, plan, "qs_settle")]
    inner = next(inner for inner in map(_inner, lookup.SubTable) if inner.Format == 2)
    class_set = next(class_set for class_set in inner.ChainSubClassSet if class_set is not None)
    rule = class_set.ChainSubClassRule[0]
    rule.Input = [min(inner.InputClassDef.classDefs.values())]
    rule.InputGlyphCount = 2


class Corruption(NamedTuple):
    """A font corruption: the case, the base it corrupts, the corruption, whose docstring is the case's description, and the phrase read-back's refusal holds when it refuses the font."""

    name: str
    base: str
    corrupt: Callable[[Any, Plan], None]
    refused: str | None = None


FONT_CORRUPTIONS: tuple[Corruption, ...] = (
    Corruption("undispatched-calt-unregistered", "undispatched", _calt_unregistered),
    Corruption("undispatched-lookup-flag", "undispatched", _lookup_flag),
    Corruption("undispatched-zwnj-advance", "undispatched", _zwnj_advance),
    Corruption("undispatched-inked-zwnj", "undispatched", _inked_zwnj),
    Corruption("undispatched-reordered-settle", "undispatched", _reordered_settle),
    Corruption("undispatched-permuted-calt", "undispatched", _permuted_calt),
    Corruption("undispatched-ss10-dropped", "undispatched", _ss10_dropped),
    Corruption("undispatched-kern-dropped", "undispatched", _kern_dropped),
    Corruption("undispatched-cursive-moved", "undispatched", _cursive_moved),
    Corruption("undispatched-cmap-copy", "undispatched", _cmap_copy),
    Corruption("undispatched-glyph-swap", "undispatched", _glyph_swap),
    Corruption("undispatched-settle-on-a-ligature", "undispatched", _settle_on_a_ligature),
    Corruption(
        "undispatched-os2-version-1", "undispatched", _os2_version_1, "its OS/2 table is of version 1"
    ),
    Corruption("full-kern-reads-marks", "full", _kern_reads_marks),
    Corruption("full-retargeted", "full", _retargeted_nested),
    Corruption(
        "full-two-single-subtables", "full", _two_single_subtables, "subtables 0 and 1 both cover qsPea"
    ),
    Corruption(
        "full-two-ligature-subtables",
        "full",
        _two_ligature_subtables,
        "the ligatures of qsTea, joined across its subtables in the order a shaper tries them, hold one component sequence twice",
    ),
    Corruption(
        "full-ligature-prefix-first",
        "full",
        _ligature_prefix_first,
        "the ligature set of qsTea lists a ligature after one whose components are a prefix of its own",
    ),
    Corruption("full-guarded-formation-longer", "full", _guarded_formation_longer),
    Corruption("full-namer-guard-after-pea", "full", _namer_guard_after_pea),
    Corruption(
        "full-kern-split",
        "full",
        _feature_split("GPOS", "kern"),
        "default language system registers two kern features",
    ),
    Corruption(
        "full-calt-split",
        "full",
        _feature_split("GSUB", "calt"),
        "default language system registers two calt features",
    ),
    Corruption("full-default-uvs", "full", _default_uvs, "in both its default and its non-default table"),
    Corruption(
        "full-morx",
        "full",
        _table(
            "morx",
            bytes.fromhex("0002000000000000"),
            "Add an AAT `morx` table of no chain, for which HarfBuzz shapes through AAT and leaves GSUB and GPOS unread.",
        ),
        "its table directory holds a morx table, which the font compiles do not write",
    ),
    Corruption(
        "full-mort",
        "full",
        _table(
            "mort",
            bytes.fromhex("0001000000000000"),
            "Add an AAT `mort` table of no chain, which a shaper may read in place of GSUB.",
        ),
        "its table directory holds a mort table, which the font compiles do not write",
    ),
    Corruption(
        "full-unknown-table",
        "full",
        _table("zzzz", bytes(8), "Add a table of a tag no shaper reads, `zzzz`."),
        "its table directory holds a zzzz table, which the font compiles do not write",
    ),
    Corruption("undispatched-whole-split", "undispatched", _whole_split),
    Corruption("undispatched-whole-retargeted", "undispatched", _whole_neighbors("a retargeted outcome")),
    Corruption("undispatched-whole-rule-dropped", "undispatched", _whole_neighbors("a dropped rule")),
    Corruption("undispatched-whole-under-the-minimum", "undispatched", _whole_subtables(MIN_SUBTABLES - 1)),
    Corruption("undispatched-whole-at-the-minimum", "undispatched", _whole_subtables(MIN_SUBTABLES)),
    Corruption("undispatched-whole-glyph-dropped", "undispatched", _whole_glyph_dropped),
    Corruption("undispatched-whole-unplanned-glyph", "undispatched", _whole_unplanned_glyph),
    Corruption("undispatched-whole-second-input-slot", "undispatched", _whole_second_input_slot),
    Corruption("full-split-consecutive", "full", _split_pieces("consecutive")),
    Corruption("full-split-overlapping", "full", _split_pieces("overlapping")),
    Corruption("full-split-partial", "full", _split_pieces("partial")),
    Corruption("full-split-out-of-order", "full", _split_pieces("out of order")),
    Corruption("full-outer-cut", "full", _outer_cut),
    Corruption("full-buckets-share-a-follower", "full", _buckets_share_follower),
    Corruption("full-bucket-missing-a-rule", "full", _bucket_missing_rule),
    Corruption("full-bucket-out-of-order", "full", _bucket_out_of_order),
    Corruption("full-follower-moved", "full", _follower_moved),
    Corruption("full-follower-without-a-bucket", "full", _follower_without_bucket),
    Corruption("full-follower-unnamed", "full", _follower_unnamed),
    Corruption("full-zwnj-bucket-second", "full", _zwnj_bucket_second),
    Corruption("full-bare-bucket-early", "full", _bare_bucket_early),
    Corruption("full-no-bare-bucket", "full", _no_bare_bucket),
    Corruption("full-no-bare-bucket-anywhere", "full", _no_bare_bucket_anywhere),
    Corruption("full-nested-named-twice", "full", _nested_named_twice),
    Corruption("full-not-a-dispatch-backtrack", "full", _not_a_dispatch("a backtrack")),
    Corruption("full-not-a-dispatch-two-records", "full", _not_a_dispatch("two records")),
    Corruption("full-not-a-dispatch-two-lookahead-slots", "full", _not_a_dispatch("two lookahead slots")),
    Corruption("full-not-a-dispatch-single-substitution", "full", _not_a_dispatch("a single substitution")),
    Corruption("full-nested-registered-ss02", "full", _nested_registered("ss02")),
    Corruption("full-nested-registered-ccmp", "full", _nested_registered("ccmp")),
    Corruption("full-nested-named-elsewhere", "full", _nested_named_elsewhere),
    Corruption("full-nested-stray-rules", "full", _nested_stray_rules),
    Corruption("full-nested-orphan", "full", _nested_orphan),
    Corruption("full-nested-rule-retargeted", "full", _nested_rule_retargeted),
    Corruption("full-nested-input-widened", "full", _nested_input_widened),
    Corruption("full-nested-two-records", "full", _nested_records("two records")),
    Corruption("full-nested-no-record", "full", _nested_records("no record")),
    Corruption("full-nested-record-past-the-input", "full", _nested_records("a record at sequence index 1")),
    Corruption("full-nested-names-a-ligature", "full", _nested_names("a ligature lookup")),
    Corruption(
        "full-nested-names-another-single", "full", _nested_names("a single substitution without the glyph")
    ),
    Corruption("full-nested-names-no-lookup", "full", _nested_names("no lookup of the list")),
    Corruption(
        "full-outer-second-input-format-3", "full", _input_slots("outer", "a second input slot in format 3")
    ),
    Corruption(
        "full-nested-second-input-format-3", "full", _input_slots("nested", "a second input slot in format 3")
    ),
    Corruption(
        "full-outer-second-input-format-2", "full", _input_slots("outer", "a second input slot in format 2")
    ),
    Corruption(
        "full-nested-second-input-format-2", "full", _input_slots("nested", "a second input slot in format 2")
    ),
    Corruption(
        "full-outer-no-input",
        "full",
        _input_slots("outer", "no input slot in format 3"),
        "a chained-context rule has no input glyph",
    ),
    Corruption(
        "full-nested-no-input",
        "full",
        _input_slots("nested", "no input slot in format 3"),
        "a chained-context rule has no input glyph",
    ),
    Corruption("full-unplanned-outer-rule", "full", _unplanned_outer_rule),
    Corruption("full-unnamed-bucket", "full", _unnamed_bucket),
    Corruption("full-glyph-without-outer-rule", "full", _glyph_without_outer_rule),
    Corruption("full-lookup-headroom", "full", _lookup_headroom),
    Corruption("full-oversize-outer-group", "full", _oversize_outer_group),
    Corruption("full-oversize-nested-group", "full", _oversize_nested_group),
    Corruption("full-reordered-packed", "full", _reordered_packed),
    Corruption("full-zwnj-substituted", "full", _zwnj_substituted),
    Corruption("full-space-in-outer-input", "full", _boundary_in_input("outer", "space")),
    Corruption("full-space-in-nested-input", "full", _boundary_in_input("nested", "space")),
    Corruption("full-zwnj-in-outer-class-zero", "full", _boundary_in_input("outer", "uni200C")),
    Corruption("full-zwnj-in-nested-class-zero", "full", _boundary_in_input("nested", "uni200C")),
    Corruption("full-uncovered-letter", "full", _uncovered_letter),
    Corruption("full-copy-forms", "full", _copy_forms),
    Corruption("full-copy-marked", "full", _copy_marker),
    Corruption("full-copy-in-the-zwnj-lock", "full", _copy_zwnj_lock),
    Corruption("full-copy-anchored", "full", _copy_anchored),
    Corruption("full-cursive-registration-dropped", "full", _cursive_registration_dropped),
    Corruption("full-guarded-formation-cut", "full", _guarded_formation_cut),
    Corruption("full-kern-values-shifted", "full", _kern_values_shifted),
    Corruption("full-rune-kern-unregistered", "full", _rune_kern_unregistered),
    Corruption("full-foreign-substitutes-a-rune", "full", _foreign_substitutes_rune),
    Corruption("full-foreign-kerns-runes", "full", _foreign_kerns_runes),
    Corruption("full-foreign-after-the-plan", "full", _foreign_after_plan),
    Corruption("full-variation-dropped", "full", _variation_dropped),
    Corruption("cosmetic-copy-widened", "cosmetic", _cosmetic_copy_widened),
)

# The corruptions of a base's Bold, read back beside the base's own Regular: the case, its base, the corruption, whose docstring is the case's description.
BOLD_CORRUPTIONS: tuple[tuple[str, str, Callable[[Any, Plan], None]], ...] = (
    ("full-bold-gpos-flagged", "full", _bold_gpos_flagged),
)

# The corruptions read back against the build's intent: each a font corruption as `FONT_CORRUPTIONS` holds them, the case read back with its base's intent and without Bold.
INTENT_CORRUPTIONS: tuple[Corruption, ...] = (
    Corruption("full-intent-advance", "full", _advance_widened),
    Corruption("full-intent-cmap-swapped", "full", _letters_swapped),
    Corruption("full-intent-cmap-bmp-added", "full", _bmp_added),
    Corruption("full-intent-cmap-bmp-dropped", "full", _bmp_dropped),
    Corruption("full-intent-cmap-bmp-remapped", "full", _bmp_remapped),
    Corruption(
        "full-intent-cmap-format-4-alone",
        "full",
        _bmp_in_format_4_alone,
        "its cmap's format-4 and format-12 subtables map a BMP character differently",
    ),
    Corruption("full-intent-cmap-full-added", "full", _full_added),
    Corruption("full-intent-cmap-full-dropped", "full", _full_dropped),
    Corruption("full-intent-cmap-full-remapped", "full", _full_remapped),
    Corruption("undispatched-intent-cmap-bmp-added", "undispatched", _bmp_added),
    Corruption("full-intent-variation-retargeted", "full", _variation_retargeted),
    Corruption("full-intent-default-sequence", "full", _default_sequence_added),
    Corruption("full-intent-gdef-rune-as-mark", "full", _rune_as_mark),
    Corruption("full-intent-gdef-mark-unclassed", "full", _mark_unclassed),
    Corruption("full-intent-gdef-base-as-mark", "full", _base_as_mark),
    Corruption("full-intent-gdef-mark-attachment", "full", _mark_attachment_class),
    Corruption("full-intent-gdef-mark-set", "full", _mark_glyph_set),
    Corruption("full-intent-gdef-dropped", "full", _gdef_dropped),
    Corruption("full-intent-gdef-carets", "full", _ligature_carets, "its GDEF holds a ligature caret list"),
)

# The corruptions of a font's saved bytes read back against the build's intent: the case, its base, the edit, whose docstring is the case's description.
BYTE_CORRUPTIONS: tuple[tuple[str, str, Callable[[bytes], bytes]], ...] = (
    ("full-intent-long-metrics", "full", _long_metrics_cut),
)

# The rules of each padding lookup of `_offset_padding`, fewer than the dispatch's subtable minimum (`OT_MIN_SUBTABLES` in `engine/build-blood/pack_gsub.blood`), so the compile leaves the lookups as they are.
PADDING_RULES = 60
# The padding lookups at which `full`'s GSUB, written repacked, first leaves less subtable offset headroom than read-back's floor.
SUBTABLE_FLOOR_PADDING = 99
# The Latin glyphs the padding's contexts are drawn from.
PADDING_CONTEXT = [chr(code) for code in range(ord("a"), ord("z") + 1)] + [
    chr(code) for code in range(ord("A"), ord("Z") + 1)
]


def _offset_padding(lookups: int) -> list[Any]:
    """Latin feature statements that fill the GSUB's offset budget: `lookups` Extension lookups registered in ccmp, each of `PADDING_RULES` chained rules apart by subtable breaks, every rule a context no other rule has around `a`, `b` or `c` that calls one nested substitution of those three, so every rule is a subtable of its own and each lookup a block of Extension subtables, which the repacked GSUB lays together after the lookups. The lookups touch Latin glyphs alone, as a foreign lookup may."""
    code: list[Any] = [
        {
            "lookup": "readback_fixture_padding",
            "statements": [{"sub": [glyph], "by": by} for glyph, by in (("a", "d"), ("b", "e"), ("c", "f"))],
        }
    ]
    width = len(PADDING_CONTEXT)
    for lookup in range(lookups):
        statements: list[Any] = []
        for rule in range(PADDING_RULES):
            index = lookup * PADDING_RULES + rule
            before = PADDING_CONTEXT[index % width]
            after = PADDING_CONTEXT[(index // width) % width]
            glyph = "abc"[(index // width**2) % 3]
            if rule:
                statements.append("subtable")
            statements.append(
                {
                    "chain": "sub",
                    "before": [before],
                    "at": [[glyph, "readback_fixture_padding"]],
                    "after": [after],
                }
            )
        code.append(
            {"lookup": f"readback_fixture_padding_{lookup}", "extension": True, "statements": statements}
        )
    code.append(
        {
            "feature": "ccmp",
            "statements": [{"use": f"readback_fixture_padding_{lookup}"} for lookup in range(lookups)],
        }
    )
    return code


def _contextual(
    substituted: tuple[str, str],
    name: str,
    called: tuple[str, str],
    around: tuple[str, str],
    kerned: tuple[str, str],
) -> list[Any]:
    """Latin feature statements of a single substitution of `substituted`'s first glyph by its second in ccmp, a GSUB contextual rule in ccmp over the two glyphs of `around` that calls the lookup `name`, substituting `called`'s first glyph by its second at the first, and a GPOS contextual rule in kern over the two glyphs of `kerned` that calls a lookup moving the first 10 units to the left at the first, each rule over a context of no backtrack and no lookahead."""
    first, second = around
    return [
        {"feature": "ccmp", "statements": [{"sub": [substituted[0]], "by": substituted[1]}]},
        {"lookup": name, "statements": [{"sub": [called[0]], "by": called[1]}]},
        {
            "feature": "ccmp",
            "statements": [{"chain": "sub", "before": [], "at": [[first, name], [second]], "after": []}],
        },
        {"lookup": "readback_fixture_kern", "statements": [{"pos": [kerned[0]], "value": [0, 0, -10, 0]}]},
        {
            "feature": "kern",
            "statements": [
                {
                    "lookup": "readback_fixture_chain",
                    "skips_marks": True,
                    "statements": [
                        {
                            "chain": "pos",
                            "before": [],
                            "at": [[kerned[0], "readback_fixture_kern"], [kerned[1]]],
                            "after": [],
                        }
                    ],
                }
            ],
        },
    ]


# The Latin features `build` compiles `full` again with: each case, its feature statements, its description, and the phrase read-back's refusal holds when it refuses the font. The first two hold a GSUB substitution of one glyph, which `FOREIGN_SEQUENCES` makes a multiple one, a GSUB contextual lookup and a GPOS contextual lookup, each over a context of no backtrack and no lookahead, the first over Latin glyphs alone and the second over rune glyphs; the next hold ligature lookups of several subtables that cover one first glyph, which a shaper tries in subtable order; the last two pad the GSUB to either side of read-back's subtable offset floor (`_offset_padding`).
FOREIGN_FEATURES: tuple[tuple[str, list[Any], str, str | None], ...] = (
    (
        "full-foreign-contextual",
        _contextual(("idieresis", "dotlessi"), "readback_fixture_b", ("a", "b"), ("a", "b"), ("a", "b")),
        "full with Latin features of a GSUB multiple substitution (`sub idieresis by dotlessi uni0308`), a GSUB contextual lookup and a GPOS contextual lookup over Latin glyphs, which read back as foreign lookups that leave the runes alone.",
        None,
    ),
    (
        "full-foreign-contextual-runes",
        _contextual(
            ("qsPea", "qsPea"),
            "readback_fixture_tea",
            ("qsTea", "qsPea"),
            ("qsTea", "qsPea"),
            ("qsPea", "qsTea"),
        ),
        "full with Latin features of a GSUB multiple substitution, a GSUB contextual lookup and a GPOS contextual lookup over rune glyphs, each a foreign lookup touching what only the plan's lookups may.",
        None,
    ),
    (
        "full-foreign-ligature-subtable-break",
        [
            {
                "feature": "ccmp",
                "statements": [{"sub": ["f", "i"], "by": "a"}, "subtable", {"sub": ["f", "l"], "by": "b"}],
            }
        ],
        "full with a Latin ligature lookup that a `subtable;` break splits into two subtables covering one first glyph, `f`: a shaper falls through from the first to the second, and it reads.",
        None,
    ),
    (
        "full-foreign-ligature-extension-split",
        [
            {
                "lookup": "readback_fixture_split",
                "extension": True,
                "statements": [
                    {"sub": ["a", "b", "c"], "by": "d"},
                    "subtable",
                    {"sub": ["a", "b"], "by": "c"},
                    "subtable",
                    {"sub": ["a", "c"], "by": "e"},
                ],
            },
            {"feature": "ccmp", "statements": [{"use": "readback_fixture_split"}]},
        ],
        "full with a Latin ligature lookup of three Extension subtables, each covering the first glyph `a`, the longest ligature first, as a feature compiler writes a set split for size: it reads.",
        None,
    ),
    (
        "full-foreign-ligature-prefix-across-subtables",
        [
            {
                "feature": "ccmp",
                "statements": [
                    {"sub": ["f", "i"], "by": "a"},
                    "subtable",
                    {"sub": ["f", "i", "l"], "by": "b"},
                ],
            }
        ],
        "full with a Latin ligature lookup whose second subtable forms `f i l` after its first forms `f i`, which a shaper, trying the subtables in order, never forms.",
        "the ligatures of f, joined across its subtables in the order a shaper tries them, list a ligature after one whose components are a prefix of its own",
    ),
    (
        "full-foreign-subtables-over-the-floor",
        _offset_padding(SUBTABLE_FLOOR_PADDING - 1),
        f"full with {SUBTABLE_FLOOR_PADDING - 1} padding Extension lookups in ccmp (`_offset_padding`), a GSUB write-fonts has repacked, its lookups laid before their subtables: its Extension subtables leave just more subtable offset headroom than the floor, as written, and it reads.",
        None,
    ),
    (
        "full-foreign-subtables-under-the-floor",
        _offset_padding(SUBTABLE_FLOOR_PADDING),
        f"full with {SUBTABLE_FLOOR_PADDING} padding Extension lookups in ccmp (`_offset_padding`): one lookup more leaves less subtable offset headroom than the floor, as written.",
        None,
    ),
)

# The glyph sequences that take the place of one glyph in the fonts of `FOREIGN_FEATURES`' first two cases: each case, and the sequence by the glyph (`gsub_rules.write_sequences`).
FOREIGN_SEQUENCES: dict[str, dict[str, list[str]]] = {
    "full-foreign-contextual": {"idieresis": ["dotlessi", "uni0308"]},
    "full-foreign-contextual-runes": {"qsPea": ["qsPea", "qsTea"]},
}


def _plan_retargeted(plan: Plan) -> None:
    """Retarget the plan's first settlement rule to another outcome."""
    rows = plan["gsub"]["settle_rules"]
    rows[0][OUTCOME] = next(row[OUTCOME] for row in rows if row[OUTCOME] != rows[0][OUTCOME])


def _plan_displaced(plan: Plan) -> None:
    """Displace every cursive registration of the plan to (-1, -1)."""
    for _height, registrations in plan["cursive"]:
        for registration in registrations:
            registration[1:] = [-1, -1], [-1, -1]


def _plan_unlisted_height(plan: Plan) -> None:
    """Register an exit of the first cursive glyph at y 7, a height the compile writes no `curs` lookup for, so the font lacks a registration the plan has."""
    glyph = min(
        registration[0] for _height, registrations in plan["cursive"] for registration in registrations
    )
    plan["cursive"] = sorted([*plan["cursive"], [7, [[glyph, None, [150, 350]]]]])


def _plan_unknown_stage(plan: Plan) -> None:
    """Name the settlement stage `qs_settled` among the plan's calt stages, a stage read-back has no check for, which leaves the plan's settlement rules under no stage."""
    stages = plan["gsub"]["calt_stages"]
    stages[stages.index("qs_settle")] = "qs_settled"


def _plan_kern_dropped(plan: Plan) -> None:
    """Give the plan no kern rule, though the font holds the rune kern lookup."""
    plan["kern"] = []


def _plan_midword_dropped(plan: Plan) -> None:
    """Leave the namer dot's mid-word glyphs out of the plan, so it plans the namer dot without the mid-word row and the lowering row after a ZWNJ that comes with it."""
    plan["gsub"]["namer_midword"] = []


def _plan_variation_settled(plan: Plan) -> None:
    """Settle the plan's first settlement rule to qsTea.half, the glyph `full`'s variation sequence selects."""
    plan["gsub"]["settle_rules"][0][OUTCOME] = "qsTea.half"


def _plan_cosmetic_widened(plan: Plan) -> None:
    """Add to the plan's ss06 cosmetic line a copy of the first named glyph the line leaves out, which the font does not hold."""
    ((feature, pairs),) = plan["gsub"]["cosmetic_lines"].items()
    extra = next(name for name in plan["gsub"]["named_glyphs"] if name not in pairs)
    plan["gsub"]["cosmetic_lines"][feature] = dict(sorted({**pairs, extra: f"{extra}.{feature}"}.items()))


# The corruptions of a base's plan, read back over the base's own font: the case, its base, the corruption, whose docstring is the case's description.
PLAN_CORRUPTIONS: tuple[tuple[str, str, Callable[[Plan], None]], ...] = (
    ("undispatched-plan-retargeted", "undispatched", _plan_retargeted),
    ("undispatched-plan-displaced", "undispatched", _plan_displaced),
    ("undispatched-plan-unlisted-height", "undispatched", _plan_unlisted_height),
    ("undispatched-plan-unknown-stage", "undispatched", _plan_unknown_stage),
    ("full-plan-kern-dropped", "full", _plan_kern_dropped),
    ("full-plan-midword-dropped", "full", _plan_midword_dropped),
    ("full-plan-variation-settled", "full", _plan_variation_settled),
    ("cosmetic-plan-widened", "cosmetic", _plan_cosmetic_widened),
)


class Case(NamedTuple):
    """A built case: its name, the base whose build holds its files (`build`), its description, the files of that build it reads back (`<font>.otf`, `<plan>.json`, its Bold `<bold>.otf` or none, its glyph-facts sidecar `<coverage>.json` or none), whether it gives the build's variation sequences and the build's intent, and the phrase read-back's refusal holds when it refuses the case."""

    name: str
    base: str
    description: str
    font: str = "font"
    plan: str = "plan"
    bold: str | None = None
    variation: bool = False
    coverage: str | None = None
    intent: bool = False
    refused: str | None = None


def _built_cases() -> tuple[Case, ...]:
    cases = [
        Case(
            "full",
            "full",
            "The mini fixture with two kern records and a variation sequence, compiled as the shipped Senior Regular is, with Bold beside it, read back with the glyph-facts sidecar's coverage check: it passes, and records the foreign lookups.",
            bold="bold",
            variation=True,
            coverage="facts",
        ),
        Case(
            "full-coverage-short",
            "full",
            "full, with a glyph-facts sidecar that lacks the first rune glyph and names one the font does not hold.",
            variation=True,
            coverage="facts-short",
        ),
        Case(
            "full-no-variation",
            "full",
            "full and its Bold, read back with a request that names no variation sequence.",
            bold="bold",
        ),
        Case(
            "full-bold-is-regular",
            "full",
            "full, with full-retargeted given as its Bold, so Bold's layout and outlines are not Regular's, past the fifty divergences the report lists.",
            bold="full-retargeted",
            variation=True,
        ),
        Case(
            "undispatched",
            "undispatched",
            "The mini fixture narrowed to ·Tea, ·Oy and their ligature, whose settlement lookup holds its rules itself: it passes, read whole.",
        ),
        Case(
            "full-intent",
            "full",
            "full, with Bold and the sidecar as `full` reads them, read back against the build's intent too: every glyph and its advance, every code point of the Latin, Shavian and rune glyphs, and GDEF's Latin marks and bases; it passes.",
            bold="bold",
            variation=True,
            coverage="facts",
            intent=True,
        ),
        Case(
            "cosmetic",
            "cosmetic",
            "The mini fixture with ss06 registered as a cosmetic set and a `cosmetic:` record on the stance of the first unjoined cell the default table reaches (`engine/test_cosmetic.py`'s `_redrawn_spec`), compiled as that file compiles it: it passes, and counts the cosmetic lookup.",
        ),
        Case(
            "undispatched-intent",
            "undispatched",
            "undispatched read back against the build's intent for a font of runes alone, which classes no glyph in GDEF and writes none: it passes.",
            intent=True,
        ),
    ]
    for name, base, corrupt, refused in FONT_CORRUPTIONS:
        cases.append(
            Case(
                name, base, f"{base}: {corrupt.__doc__}", font=name, variation=base == "full", refused=refused
            )
        )
    for name, base, corrupt, refused in INTENT_CORRUPTIONS:
        cases.append(
            Case(
                name,
                base,
                f"{base} against the build's intent: {corrupt.__doc__}",
                font=name,
                variation=base == "full",
                intent=True,
                refused=refused,
            )
        )
    for name, base, edit in BYTE_CORRUPTIONS:
        cases.append(
            Case(
                name,
                base,
                f"{base} against the build's intent: {edit.__doc__}",
                font=name,
                variation=True,
                intent=True,
            )
        )
    for name, base, corrupt in PLAN_CORRUPTIONS:
        cases.append(
            Case(name, base, f"{base} against a plan: {corrupt.__doc__}", plan=name, variation=base == "full")
        )
    for name, base, corrupt in BOLD_CORRUPTIONS:
        cases.append(Case(name, base, f"{base} with a Bold: {corrupt.__doc__}", bold=name, variation=True))
    for name, _extra, description, refused in FOREIGN_FEATURES:
        cases.append(Case(name, "full", description, font=name, variation=True, refused=refused))
    cases.append(
        Case(
            CONTEXTUAL_CASE,
            "full",
            f"{CONTEXTUAL_SOURCE} with its GPOS contextual lookup, which the feature compiler writes as chained-context (type 8) for a rule of no backtrack and no lookahead, rewritten as contextual positioning (type 7): it reads as the chained lookup does.",
            font=CONTEXTUAL_CASE,
            variation=True,
        )
    )
    return tuple(cases)


# Every built case, in the order `cases.json` lists them.
BUILT_CASES = _built_cases()
# The two bases, each with the name of its session build (`engine/test_program_runs_readback.py`), which `program_runs` gives the folders it builds them into.
BASES = {"full": "read-back-full", "undispatched": "read-back-undispatched", "cosmetic": "read-back-cosmetic"}


def build(base: str, directory: Path) -> None:
    """Build `base` and every file a built case of it reads into `directory`: the font as `font.otf`, its plan as the emission writes it as `plan.json`, the build's intent for the font as `intent.json`, each corruption of the base as `<case>.otf` or `<case>.json`, and `build.json`, the runes, the glyphs minted, the settlement rules the emission counts, the variation sequences in the request's form, and what the binary computes the intent from (`readback_exec.IntentSources.document`). `full` adds Bold as `bold.otf`, the font compiled again with each of `FOREIGN_FEATURES`' Latin features, and the glyph-facts sidecars `facts.json`, which names every rune glyph of the font, and `facts-short.json`, which lacks the first and names one the font does not hold."""
    from fontTools.ttLib import TTFont

    from engine.test_mini_fonts import compiled, kerned_spec, undispatched_spec

    files = _glyph_files(directory / "glyph_files") if base == "full" else []
    if base == "full":
        built = compiled(
            kerned_spec(variation=True), directory, "font.otf", whole=True, glyph_files=files, root=GLYPH_ROOT
        )
        built.bold.rename(directory / "bold.otf")
    elif base == "cosmetic":
        from engine.test_cosmetic import _redrawn_spec

        built = compiled(_redrawn_spec()[0], directory, "font.otf", root=GLYPH_ROOT)
    else:
        built = compiled(undispatched_spec(), directory, "font.otf", root=GLYPH_ROOT)
    emission = built.emission
    plan = emission.plan
    (directory / "plan.json").write_bytes(plan_bytes(plan))
    intent = _intent(built.font, plan, built.sources)
    (directory / "intent.json").write_text(json.dumps(intent) + "\n")
    sequences = emission.chain.variation_sequences
    record = {
        "runes": list(built.spec.runes),
        "minted": sorted(built.minted),
        "gsub_rule_count": emission.gsub_rule_count,
        "variation": [
            [selector, [[code, glyph] for code, glyph in mapping.items()]]
            for selector, mapping in sequences.items()
        ],
        "sources": built.sources.document(),
    }
    (directory / "build.json").write_text(json.dumps(record) + "\n")
    for name, of, corrupt, _refused in FONT_CORRUPTIONS + INTENT_CORRUPTIONS:
        if of != base:
            continue
        font = TTFont(str(built.font), recalcTimestamp=False)
        try:
            corrupt(font, plan)
            font.save(str(directory / f"{name}.otf"))
        finally:
            font.close()
    for name, of, corrupt in BOLD_CORRUPTIONS:
        if of != base:
            continue
        font = TTFont(str(directory / "bold.otf"), recalcTimestamp=False)
        try:
            corrupt(font, plan)
            font.save(str(directory / f"{name}.otf"))
        finally:
            font.close()
    for name, of, edit in BYTE_CORRUPTIONS:
        if of == base:
            (directory / f"{name}.otf").write_bytes(edit(built.font.read_bytes()))
    for name, of, corrupt in PLAN_CORRUPTIONS:
        if of == base:
            corrupted = copy.deepcopy(plan)
            corrupt(corrupted)
            (directory / f"{name}.json").write_bytes(plan_bytes(corrupted))
    if base != "full":
        return
    for name, extra, _description, _refused in FOREIGN_FEATURES:
        # The compile takes the Latin features ahead of the Quikscript feature code, so statements written ahead of the rune statements follow the Latin features where glyph_data/'s own would.
        compile_exec.build_font(
            emission.glyphs,
            [*extra, *emission.code()],
            directory / f"{name}.otf",
            glyph_files=files,
            variation_sequences=sequences,
            root=GLYPH_ROOT,
        )
    for name, replaced in FOREIGN_SEQUENCES.items():
        gsub_rules.write_sequences(directory / f"{name}.otf", replaced)
    _as_contextual_positioning(directory / f"{CONTEXTUAL_SOURCE}.otf", directory / f"{CONTEXTUAL_CASE}.otf")
    facts = sorted(name for name in TTFont(str(built.font)).getGlyphOrder() if name.startswith("qs"))
    sidecar = {"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": {name: {} for name in facts}}
    short = {**sidecar, "glyphs": {name: {} for name in facts[1:]} | {"qsGone": {}}}
    (directory / "facts.json").write_text(json.dumps(sidecar, indent=2) + "\n")
    (directory / "facts-short.json").write_text(json.dumps(short, indent=2) + "\n")


def laid_files(case: Case) -> dict[str, str]:
    """The files a read-back of `case` lays, each by the name it is laid under, with the file of its base's build that it is: its font as `font.otf`, its plan as `plan.json`, and its Bold, where it has one, as `bold.otf`."""
    laid = {"font.otf": f"{case.font}.otf", "plan.json": f"{case.plan}.json"}
    if case.bold is not None:
        laid["bold.otf"] = f"{case.bold}.otf"
    return laid


def request_at(case: Case, built: Path, place: str) -> dict[str, Any]:
    """The read-back request of `case` over `built`, the folder `build` wrote its base into, with its files (`laid_files`) laid in the folder `place`."""
    record = json.loads((built / "build.json").read_text())
    coverage = None
    if case.coverage is not None:
        coverage = {"facts": (built / f"{case.coverage}.json").read_text(), "runes": record["runes"]}
    return {
        "format": readback_exec.FORMAT,
        "font": f"{place}/font.otf",
        "bold": None if case.bold is None else f"{place}/bold.otf",
        "plan": f"{place}/plan.json",
        "variation_sequences": record["variation"] if case.variation else [],
        "coverage": coverage,
        "intent": json.loads((built / "intent.json").read_text()) if case.intent else None,
    }


def request(case: Case, built: Path, at: Path) -> dict[str, Any]:
    """The read-back request of `case` over `built`, the folder `build` wrote its base into, with its files laid in `at`, each a link to the build's file, so the report names the files as laid."""
    at.mkdir(parents=True, exist_ok=True)
    for name, file in laid_files(case).items():
        (at / name).symlink_to(built / file)
    return request_at(case, built, str(at))


def write_fixtures() -> None:
    """Write `cases.json`: an entry for each case, its name, refusal and description, with the `expect` it holds."""
    held = {case["name"]: case for case in json.loads(CASES.read_text())} if CASES.exists() else {}
    cases: list[dict[str, Any]] = []
    for case in BUILT_CASES:
        entry: dict[str, Any] = {"name": case.name, "refused": case.refused, "description": case.description}
        if "expect" in held.get(case.name, {}):
            entry["expect"] = held[case.name]["expect"]
        cases.append(entry)
    CASES.write_text(json.dumps(cases, indent=2) + "\n")


def program_runs(scratch: Path) -> list[ProgramRun]:
    """The read-back of every built case as a run of `ams-build readback` for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`): the bases built into `scratch` by this tree's programs (`build`), as the session builds of `BASES`, and each case's request, with its files made from them. Both sides read back the same fonts, so the runs compare the read-back alone; the compile's bytes are compared by the compile runs."""
    for base in BASES:
        (scratch / BASES[base]).mkdir(parents=True, exist_ok=True)
        build(base, scratch / BASES[base])
    runs = []
    for case in BUILT_CASES:
        built = scratch / BASES[case.base]
        asked = request_at(case, built, AT)
        made = {name: f"{BASES[case.base]}:{file}" for name, file in laid_files(case).items()}
        runs.append(
            ProgramRun(
                name=f"whole-read-backs/{case.name}",
                program="ams-build",
                arguments=("readback", f"{AT}/request.json"),
                input="",
                goes_on=False,
                files={"request.json": (json.dumps(asked) + "\n").encode()},
                made=made,
                expect={},
            )
        )
    return runs


if __name__ == "__main__":
    write_fixtures()
