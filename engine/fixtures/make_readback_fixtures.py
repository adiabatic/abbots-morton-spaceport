"""The read-back cases of whole fonts, in `engine/build-blood/fixtures/whole-read-backs/`: the built cases, whose fonts and plans `build` makes when the tests run, and the captured ones, whose fonts and plans are kept there. `engine/test_program_runs_readback.py` reads the built cases back, and `engine/build-blood/whole_read_backs_tests.blood` the captured ones.

`cases.json` there lists every case. A case's `source` is one of two:

- This writer (`make_readback_fixtures.py`): a built case (`BUILT_CASES`), whose entry holds its name, refusal, source, description and `expect`, and whose files `build` makes into a folder for its base, through the emit and compile path `engine/test_mini_fonts.py` takes (`compiled`: the build binary's emission and its compile), over the pipeline's mini fixture under `default` and `ss03`: `full`, the mini fixture with two kern records and a variation sequence, compiled as `run_build` compiles the shipped font (with the glyph files, `compile_exec.font_data`: the Latin features, the namer dot's mid-word glyphs, the variation glyphs) with Bold beside it, whose settlement lookup is dispatched and which carries the foreign lookups; `undispatched`, the mini fixture narrowed to `UNDISPATCHED_ALPHABET`, whose settlement lookup holds its rules itself; corruptions of them, each a font (`FONT_CORRUPTIONS`) or a plan (`PLAN_CORRUPTIONS`), with the coverage check's sidecars; corruptions of them read back against the build's intent for them, which the binary's own read-back computes (`_intent`) and `build` writes as JSON, of the font's glyphs, advances, cmap and GDEF (`INTENT_CORRUPTIONS`, and `BYTE_CORRUPTIONS` for an edit fontTools would undo as it saves); and `full` compiled again with Latin features of lookup types glyph_data/'s Latin features do not use, or that pad its GSUB to either side of read-back's subtable offset floor (`FOREIGN_FEATURES`), two of them with a single substitution rewritten as a multiple one (`FOREIGN_SEQUENCES`) and one of those also with its contextual positioning rewritten as GPOS type 7 (`CONTEXTUAL_CASE`). The plans are the ones the emission writes, and a plan's corruption edits one. Only the cases whose name holds `intent` carry an intent; the others read back without one. Since the binary computes that intent, those cases show that a font which departs from it is refused, and not that the intent is right, which `engine/build-blood/intent_goldens_tests.blood` checks. `request` lays a case's files from its base's folder and gives its read-back request.
- `captured`: a font, a plan and the rest of its request that this writer keeps as they are and does not build. Each file is kept once, gzipped, under `store/` there, named by its sha256, and the entry names it by that hash.

Each case carries a `description`, what it is in plain words, and, unless read-back refuses it, an `expect`, what its report must hold: `pass`; `lines`, each a substring, or a list of substrings in order, of one divergence line; `named`, for a substring, the whole list of the divergence lines that hold it; `divergences`, the whole list; and `checked`, values of the report's `checked`. A case it refuses names in `refused` the phrase its refusal holds. The writer writes a built case's entry from `BUILT_CASES` and keeps every case's `expect`; a new case's `expect` is written by hand. The goldens under `golden/` there are not this writer's: `<case>.json`, the summary text, and, for a case that asks for the coverage check, `<case>.coverage`, its message as JSON, or `null`. Nor is `wrong-fonts.json.gz`.

Run it from the repository root: `uv run python -m engine.fixtures.make_readback_fixtures` writes the built cases' entries again, keeps the captured ones, and drops the files of the store that no captured case names. A change to the build binary, to the corruptions or to glyph_data/'s Latin part can move a built case's report and its golden: write the goldens next with `uv run python -m engine.tools.goldens whole-read-backs`, and read every changed line against the change.

`engine/test_fixture_writers.py` holds `cases.json` and the store to what this writes. `program_runs` gives the built cases' read-backs to `make blood-compare ARGS=--runs`.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from engine.fixtures.program_runs import AT, ProgramRun
from engine.pipeline import compile_exec, glyph_facts, readback_exec
from engine.tools import gsub_rules

FIXTURES = Path(__file__).resolve().parents[1] / "build-blood" / "fixtures" / "whole-read-backs"
STORE = FIXTURES / "store"
CASES = FIXTURES / "cases.json"
SOURCE = "make_readback_fixtures.py"
CAPTURED = "captured"

# Where a settlement row of a plan holds its outcome.
OUTCOME = 3
# A built case's plan as the build binary emitted it, parsed (`engine/build-blood/emit.blood` specifies it).
Plan = dict[str, Any]


def plan_bytes(plan: Plan) -> bytes:
    """The plan written as the build binary writes one."""
    return (json.dumps(plan, separators=(",", ":")) + "\n").encode()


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


def _ss10_dropped(font, _plan: Plan) -> None:
    """Drop the ss10 feature."""
    records = font["GSUB"].table.FeatureList.FeatureRecord
    at = next(index for index, record in enumerate(records) if record.FeatureTag == "ss10")
    del records[at]
    font["GSUB"].table.FeatureList.FeatureCount = len(records)
    for record in font["GSUB"].table.ScriptList.ScriptRecord:
        lang = record.Script.DefaultLangSys
        lang.FeatureIndex = [index - (index > at) for index in lang.FeatureIndex if index != at]
        lang.FeatureCount = len(lang.FeatureIndex)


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
    Corruption("undispatched-cursive-moved", "undispatched", _cursive_moved),
    Corruption("undispatched-cmap-copy", "undispatched", _cmap_copy),
    Corruption("undispatched-glyph-swap", "undispatched", _glyph_swap),
    Corruption("undispatched-settle-on-a-ligature", "undispatched", _settle_on_a_ligature),
    Corruption(
        "undispatched-os2-version-1", "undispatched", _os2_version_1, "its OS/2 table is of version 1"
    ),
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
SUBTABLE_FLOOR_PADDING = 100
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
                    "chain": "pos",
                    "before": [],
                    "at": [[kerned[0], "readback_fixture_kern"], [kerned[1]]],
                    "after": [],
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


PLAN_CORRUPTIONS = (
    ("undispatched-plan-retargeted", _plan_retargeted),
    ("undispatched-plan-displaced", _plan_displaced),
    ("undispatched-plan-unlisted-height", _plan_unlisted_height),
    ("undispatched-plan-unknown-stage", _plan_unknown_stage),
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
    for name, corrupt in PLAN_CORRUPTIONS:
        cases.append(Case(name, "undispatched", f"undispatched against a plan: {corrupt.__doc__}", plan=name))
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
BASES = {"full": "read-back-full", "undispatched": "read-back-undispatched"}


def build(base: str, directory: Path) -> None:
    """Build `base` and every file a built case of it reads into `directory`: the font as `font.otf`, its plan as the emission writes it as `plan.json`, the build's intent for the font as `intent.json`, each corruption of the base as `<case>.otf` or `<case>.json`, and `build.json`, the runes, the glyphs minted, the settlement rules the emission counts, the variation sequences in the request's form, and what the binary computes the intent from (`readback_exec.IntentSources.document`). `full` adds Bold as `bold.otf`, the font compiled again with each of `FOREIGN_FEATURES`' Latin features, and the glyph-facts sidecars `facts.json`, which names every rune glyph of the font, and `facts-short.json`, which lacks the first and names one the font does not hold."""
    from fontTools.ttLib import TTFont

    from engine.test_mini_fonts import compiled, kerned_spec, undispatched_spec

    if base == "full":
        built = compiled(kerned_spec(variation=True), directory, "font.otf", whole=True)
        built.bold.rename(directory / "bold.otf")
    else:
        built = compiled(undispatched_spec(), directory, "font.otf")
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
    for name, of, edit in BYTE_CORRUPTIONS:
        if of == base:
            (directory / f"{name}.otf").write_bytes(edit(built.font.read_bytes()))
    if base == "undispatched":
        for name, corrupt in PLAN_CORRUPTIONS:
            corrupted = copy.deepcopy(plan)
            corrupt(corrupted)
            (directory / f"{name}.json").write_bytes(plan_bytes(corrupted))
        return
    for name, extra, _description, _refused in FOREIGN_FEATURES:
        # The compile takes the Latin features ahead of the Quikscript feature code, so statements written ahead of the rune statements follow the Latin features where glyph_data/'s own would.
        compile_exec.build_font(
            emission.glyphs,
            [*extra, *emission.code()],
            directory / f"{name}.otf",
            glyph_files=compile_exec.font_data()[0],
            variation_sequences=sequences,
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


def _named_files(cases: list[dict[str, Any]]) -> set[str]:
    """The files of the store that the captured cases name."""
    named = set()
    for case in cases:
        if case["source"] != CAPTURED:
            continue
        for key, kind in (("font", "otf"), ("bold", "otf"), ("plan", "json")):
            if case[key] is not None:
                named.add(f"{case[key]}.{kind}.gz")
        if case["coverage"] is not None:
            named.add(f"{case['coverage']['facts']}.json.gz")
        if case.get("intent") is not None:
            named.add(f"{case['intent']}.json.gz")
    return named


def write_fixtures() -> None:
    """Write `cases.json`: an entry for each built case, its name, refusal, source and description, with the `expect` it holds, and the captured cases as they are; and drop the files no captured case names from the store."""
    kept = json.loads(CASES.read_text()) if CASES.exists() else []
    held = {case["name"]: case for case in kept}
    cases: list[dict[str, Any]] = []
    for case in BUILT_CASES:
        entry: dict[str, Any] = {
            "name": case.name,
            "refused": case.refused,
            "source": SOURCE,
            "description": case.description,
        }
        if "expect" in held.get(case.name, {}):
            entry["expect"] = held[case.name]["expect"]
        cases.append(entry)
    cases += [case for case in kept if case["source"] == CAPTURED]
    CASES.write_text(json.dumps(cases, indent=2) + "\n")
    named = _named_files(cases)
    for path in STORE.iterdir():
        if path.name not in named:
            path.unlink()


def program_runs(scratch: Path) -> list[ProgramRun]:
    """The read-back of every built case as a run of `ams-build readback` for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`): both bases built into `scratch` by this tree's programs (`build`), as the session builds `read-back-full` and `read-back-undispatched`, and each case's request, with its files made from them. Both sides read back the same fonts, so the runs compare the read-back alone; the compile's bytes are compared by the compile runs."""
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
