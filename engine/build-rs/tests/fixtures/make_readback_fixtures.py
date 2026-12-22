"""Write read-back's command-line fixtures (`engine/build-rs/tests/readback.rs`): small compiled fonts, their plans and the cases over them.

Every font, plan and glyph-facts sidecar is kept once, gzipped, under `fixtures/readback/store/`, named by its sha256; `cases.json` names each case's files by their hashes. A case's `source` is one of two:

- This writer (`make_readback_fixtures.py`), which builds the case through the emit and compile path `engine/test_mini_fonts.py` takes (the Python emitters and the build crate's compile, `compile_exec.build_font`), over the pipeline's mini fixture under `default` and `ss03`: `full`, the mini fixture with two kern records and a variation sequence, compiled as `run_build` compiles the shipped font (with the glyph files, `compile_exec.font_data`: the Latin features, the namer dot's mid-word glyphs, the variation glyphs) with Bold beside it, whose settlement lookup is dispatched and which carries the foreign lookups; `undispatched`, the mini fixture narrowed to `UNDISPATCHED_ALPHABET`, whose settlement lookup holds its rules itself; corruptions of them, each a font (`FONT_CORRUPTIONS`) or a plan (`PLAN_CORRUPTIONS`), with the coverage check's sidecars; corruptions of them read back against the build's intent for them, which the crate's own read-back computes (`_intent`) and the store keeps as JSON, of the font's glyphs, advances, cmap and GDEF (`INTENT_CORRUPTIONS`, and `BYTE_CORRUPTIONS` for an edit fontTools would undo as it saves); and `full` compiled again with Latin features of lookup types the feature compiler writes and glyph_data/'s Latin features do not use, or that pad its GSUB to either side of read-back's subtable offset floor (`FOREIGN_FEATURES`), one of them with its contextual positioning rewritten as GPOS type 7 (`CONTEXTUAL_CASE`). The plans are the Python emitters' plans written as the crate's emission writes one (`readback_exec.plan_text`). Only the cases whose name holds `intent` carry an intent; the others read back without one. Since the crate computes that intent, those cases show that a font which departs from it is refused, and not that the intent is right, which `engine/build-rs/tests/intent.rs` and `intent_compile.rs` beside it check.
- `captured`: a font and a plan this writer keeps as they are and does not build.

Each case carries a `description`, what it is in plain words, and, unless the crate refuses it, an `expect`, what its report must hold: `pass`; `lines`, each a substring, or a list of substrings in order, of one divergence line; `named`, for a substring, the whole list of the divergence lines that hold it; `divergences`, the whole list; and `checked`, values of the report's `checked`. A case the crate refuses names in `refused` the phrase its refusal holds. The writer writes a built case's description and keeps every case's `expect`; a new case's `expect` is written by hand. The goldens under `golden/readback/` beside `fixtures/` are the crate's own: `<case>.json`, the summary text, and, for a case that asks for the coverage check, `<case>.coverage`, its message as JSON, or `null`; `tests/readback.rs`'s module docs say how they are written again.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_readback_fixtures.py` builds the built cases again (the fonts are the build crate's output, so they move with it, and the corruptions fontTools' edits of them), keeps the captured ones, and drops the files no case names; write the goldens again after it.
"""

from __future__ import annotations

import copy
import dataclasses
import gzip
import hashlib
import json
import struct
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import (  # noqa: E402
    compile_exec,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    geometry,
    glyph_chain_exec,
    glyph_facts,
    kern,
    kernel_exec,
    readback_exec,
    run_build,
    spec_load,
)
from engine.tools import gsub_rules  # noqa: E402

FIXTURES = HERE / "readback"
STORE = FIXTURES / "store"
CASES = FIXTURES / "cases.json"
SOURCE = "make_readback_fixtures.py"
CAPTURED = "captured"
CONFIGS = ("default", "ss03")
UNDISPATCHED_ALPHABET = ("qsTea", "qsOy", "qsTea_qsOy")


class Plan(NamedTuple):
    """A built case's plan as the Python emitters made it: the GSUB plan, the cursive registrations and the kern plan."""

    gsub: Any
    cursive: dict
    kern: Any

    def text(self) -> str:
        return readback_exec.plan_text(self.gsub, self.cursive, self.kern)


def store(data: bytes, kind: str) -> str:
    """Keep `data` in the store, gzipped with no timestamp, and return its hash."""
    digest = hashlib.sha256(data).hexdigest()[:16]
    STORE.mkdir(parents=True, exist_ok=True)
    path = STORE / f"{digest}.{kind}.gz"
    if not path.exists():
        path.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))
    return digest


def build_full(directory: Path) -> tuple[Plan, dict[str, Any]]:
    """`engine/test_mini_fonts.py`'s `full` fixture, written under `directory`: Regular, Bold and the plan, with the variation sequences, the runes and the build's intent; and Regular compiled again with each of `FOREIGN_FEATURES`' Latin features, as `<name>.otf`."""
    from engine.test_mini_fonts import _kerned_spec

    spec = _kerned_spec(variation=True)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, cell_glyphs)
    dots = glyph_chain_exec.namer_dot_glyphs()
    glyph_files = compile_exec.font_data()[0]
    eligible = {
        name: copy
        for name, copy in ss10_copies.items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    kern_plan = emit_gpos.kern_plan(kern.resolve(spec, tables, cell_glyphs, eligible), cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cell_glyphs, **bare, **variation.glyphs},
        ss10_copies=ss10_copies,
        namer_midword=fixtures.midword_glyphs(),
    )
    directory.mkdir(parents=True, exist_ok=True)
    fea = gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan)
    glyphs = {**curs_glyphs, **variation.glyphs, **dots}
    compile_exec.build_font(
        glyphs,
        fea,
        directory / "font.otf",
        glyph_files=glyph_files,
        variation_sequences=variation.sequences,
        bold_path=directory / "bold.otf",
    )
    for name, extra, _description, _refused in FOREIGN_FEATURES:
        # The compile writes the Latin features, a blank line and the Quikscript feature code, so a text written ahead of the rune features, a blank line apart, follows the Latin features where glyph_data/'s own would.
        compile_exec.build_font(
            {**curs_glyphs, **variation.glyphs, **dots},
            f"{extra}\n\n{fea}",
            directory / f"{name}.otf",
            glyph_files=glyph_files,
            variation_sequences=variation.sequences,
        )
    _as_contextual_positioning(directory / f"{CONTEXTUAL_SOURCE}.otf", directory / f"{CONTEXTUAL_CASE}.otf")
    plan = Plan(gsub_plan, emit_gpos.cursive_registrations(curs_glyphs, spec=spec), kern_plan)
    intent = _intent(
        directory / "font.otf",
        plan,
        readback_exec.intent_sources(
            glyphs.values(), {name: rune.codepoint for name, rune in spec.runes.items()}, whole=True
        ),
    )
    return plan, {"variation": variation.sequences, "runes": list(spec.runes), "intent": intent}


def _intent(font: Path, plan: Plan, sources: readback_exec.IntentSources) -> dict[str, Any]:
    """The build's intent for `font`, in the request's `intent` form, as the crate computes it from `sources` when it reads the font back against `plan`. The cases carry it as it is, so a corruption of the font is held to the intent of the font it corrupts."""
    intent = readback_exec.verify(font, plan.text().encode(), intent_sources=sources).intent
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


def build_undispatched(directory: Path) -> tuple[Plan, Any]:
    """`engine/test_mini_fonts.py`'s `undispatched` fixture, written under `directory`: the font, with its plan and the build's intent."""
    from engine.test_mini_fonts import _compiled

    directory.mkdir(parents=True, exist_ok=True)
    spec = spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)
    font, gsub_plan, cursive, _copies, sources, _minted = _compiled(spec, directory / "font.otf")
    plan = Plan(gsub_plan, cursive, None)
    return plan, _intent(font, plan, sources)


def _feature(font, table: str, tag: str):
    return next(record for record in font[table].table.FeatureList.FeatureRecord if record.FeatureTag == tag)


def _inner(subtable):
    return getattr(subtable, "ExtSubTable", subtable)


def _stage(font, plan: Plan, stage: str) -> int:
    return _feature(font, "GSUB", "calt").Feature.LookupListIndex[plan.gsub.calt_stages.index(stage)]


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
    del calt.LookupListIndex[plan.gsub.calt_stages.index("qs_settle")]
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
    for rule in plan.gsub.settle_rules:
        rules_of.setdefault(rule.input_glyph, []).append(rule)
    glyph, index = next(
        (glyph, index)
        for glyph in sorted(rules_of)
        for index, (rule, after) in enumerate(zip(rules_of[glyph], rules_of[glyph][1:]))
        if rule.outcome != after.outcome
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
    copy = sorted(plan.gsub.ss10_input.values())[0]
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
    stages = plan.gsub.calt_stages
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
    row = next(row for row in plan.gsub.formation_guarded_rows if row.ligature is not None)
    guarded = _inner(lookups[_stage(font, plan, "qs_formation_guarded")].SubTable[0])
    assert guarded.Format == 1
    rules = guarded.ChainSubRuleSet[guarded.Coverage.glyphs.index(row.sequence[0])].ChainSubRule
    nested = next(rule.SubstLookupRecord[0].LookupListIndex for rule in rules if rule.SubstLookupRecord)
    held = _inner(lookups[nested].SubTable[0]).ligatures[row.sequence[0]]
    longer = ot.Ligature()
    longer.Component = [*row.sequence[1:], "qsTea"]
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
    """A font corruption: the case, the base it corrupts, the corruption, whose docstring is the case's description, and the phrase the crate's refusal holds when it refuses the font."""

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

# The rules of each padding lookup of `_offset_padding`, fewer than the dispatch's subtable minimum (`pack_gsub::MIN_SUBTABLES`), so the compile leaves the lookups as they are.
PADDING_RULES = 60
# The padding lookups at which `full`'s GSUB, written repacked, first leaves less subtable offset headroom than read-back's floor.
SUBTABLE_FLOOR_PADDING = 100
# The Latin glyphs the padding's contexts are drawn from.
PADDING_CONTEXT = [chr(code) for code in range(ord("a"), ord("z") + 1)] + [
    chr(code) for code in range(ord("A"), ord("Z") + 1)
]


def _offset_padding(lookups: int) -> str:
    """Latin feature text that fills the GSUB's offset budget: `lookups` Extension lookups registered in ccmp, each of `PADDING_RULES` chained rules apart by `subtable;` breaks, every rule a context no other rule has around `a`, `b` or `c` that calls one nested substitution of those three, so every rule is a subtable of its own and each lookup a block of Extension subtables, which the repacked GSUB lays together after the lookups. The lookups touch Latin glyphs alone, as a foreign lookup may."""
    lines = [
        "lookup readback_fixture_padding {",
        "    sub a by d;",
        "    sub b by e;",
        "    sub c by f;",
        "} readback_fixture_padding;",
    ]
    width = len(PADDING_CONTEXT)
    for lookup in range(lookups):
        lines.append(f"lookup readback_fixture_padding_{lookup} useExtension {{")
        for rule in range(PADDING_RULES):
            index = lookup * PADDING_RULES + rule
            before = PADDING_CONTEXT[index % width]
            after = PADDING_CONTEXT[(index // width) % width]
            glyph = "abc"[(index // width**2) % 3]
            if rule:
                lines.append("    subtable;")
            lines.append(f"    sub {before} {glyph}' lookup readback_fixture_padding {after};")
        lines.append(f"}} readback_fixture_padding_{lookup};")
    lines.append("feature ccmp {")
    lines.extend(f"    lookup readback_fixture_padding_{lookup};" for lookup in range(lookups))
    lines.append("} ccmp;")
    return "\n".join(lines)


# The Latin features `build_full` compiles `full` again with: each case, its feature text, its description, and the phrase the crate's refusal holds when it refuses the font. The first two hold a GSUB multiple substitution and contextual lookup and a GPOS contextual lookup, each over a context of no backtrack and no lookahead, the first over Latin glyphs alone and the second over rune glyphs; the next hold ligature lookups of several subtables that cover one first glyph, which a shaper tries in subtable order; the last two pad the GSUB to either side of read-back's subtable offset floor (`_offset_padding`).
FOREIGN_FEATURES: tuple[tuple[str, str, str, str | None], ...] = (
    (
        "full-foreign-contextual",
        """feature ccmp {
    sub idieresis by dotlessi uni0308;
} ccmp;
lookup readback_fixture_b {
    sub a by b;
} readback_fixture_b;
feature ccmp {
    sub a' lookup readback_fixture_b b';
} ccmp;
lookup readback_fixture_kern {
    pos a -10;
} readback_fixture_kern;
feature kern {
    pos a' lookup readback_fixture_kern b';
} kern;""",
        "full with Latin features of a GSUB multiple substitution (`sub idieresis by dotlessi uni0308`), a GSUB contextual lookup and a GPOS contextual lookup over Latin glyphs, which read back as foreign lookups that leave the runes alone.",
        None,
    ),
    (
        "full-foreign-contextual-runes",
        """feature ccmp {
    sub qsPea by qsPea qsTea;
} ccmp;
lookup readback_fixture_tea {
    sub qsTea by qsPea;
} readback_fixture_tea;
feature ccmp {
    sub qsTea' lookup readback_fixture_tea qsPea';
} ccmp;
lookup readback_fixture_kern {
    pos qsPea -10;
} readback_fixture_kern;
feature kern {
    pos qsPea' lookup readback_fixture_kern qsTea';
} kern;""",
        "full with Latin features of a GSUB multiple substitution, a GSUB contextual lookup and a GPOS contextual lookup over rune glyphs, each a foreign lookup touching what only the plan's lookups may.",
        None,
    ),
    (
        "full-foreign-ligature-subtable-break",
        """feature ccmp {
    sub f i by a;
    subtable;
    sub f l by b;
} ccmp;""",
        "full with a Latin ligature lookup that a `subtable;` break splits into two subtables covering one first glyph, `f`: a shaper falls through from the first to the second, and it reads.",
        None,
    ),
    (
        "full-foreign-ligature-extension-split",
        """lookup readback_fixture_split useExtension {
    sub a b c by d;
    subtable;
    sub a b by c;
    subtable;
    sub a c by e;
} readback_fixture_split;
feature ccmp {
    lookup readback_fixture_split;
} ccmp;""",
        "full with a Latin ligature lookup of three Extension subtables, each covering the first glyph `a`, the longest ligature first, as a feature compiler writes a set split for size: it reads.",
        None,
    ),
    (
        "full-foreign-ligature-prefix-across-subtables",
        """feature ccmp {
    sub f i by a;
    subtable;
    sub f i l by b;
} ccmp;""",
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


def _plan_retargeted(plan: Plan) -> Plan:
    """Retarget the plan's first settlement rule to another outcome."""
    rules = list(plan.gsub.settle_rules)
    other = next(rule.outcome for rule in rules if rule.outcome != rules[0].outcome)
    rules[0] = dataclasses.replace(rules[0], outcome=other)
    return plan._replace(gsub=dataclasses.replace(plan.gsub, settle_rules=tuple(rules)))


def _plan_displaced(plan: Plan) -> Plan:
    """Displace every cursive registration of the plan to (-1, -1)."""
    displaced = {
        y: {glyph: ((-1, -1), (-1, -1)) for glyph in registrations}
        for y, registrations in plan.cursive.items()
    }
    return plan._replace(cursive=displaced)


def _plan_unlisted_height(plan: Plan) -> Plan:
    """Register an exit of the first cursive glyph at y 7, a height the emitters write no `curs` lookup for, so the font lacks a registration the plan has."""
    glyph = min(name for registrations in plan.cursive.values() for name in registrations)
    return plan._replace(cursive={**plan.cursive, 7: {glyph: (None, (150, 350))}})


def _plan_unknown_stage(plan: Plan) -> Plan:
    """Name the settlement stage `qs_settled` among the plan's calt stages, a stage read-back has no check for, which leaves the plan's settlement rules under no stage."""
    stages = tuple("qs_settled" if name == "qs_settle" else name for name in plan.gsub.calt_stages)
    return plan._replace(gsub=dataclasses.replace(plan.gsub, calt_stages=stages))


PLAN_CORRUPTIONS = (
    ("undispatched-plan-retargeted", _plan_retargeted),
    ("undispatched-plan-displaced", _plan_displaced),
    ("undispatched-plan-unlisted-height", _plan_unlisted_height),
    ("undispatched-plan-unknown-stage", _plan_unknown_stage),
)


def built_cases(directory: Path) -> list[dict[str, Any]]:
    """Build both fonts and every corruption under `directory`, keep them in the store, and return their cases."""
    from fontTools.ttLib import TTFont

    full_dir, undispatched_dir = directory / "full", directory / "undispatched"
    full_plan, full = build_full(full_dir)
    undispatched_plan, undispatched_intent = build_undispatched(undispatched_dir)
    plans = {"full": full_plan, "undispatched": undispatched_plan}
    intents = {"full": full["intent"], "undispatched": undispatched_intent}
    fonts: dict[str, str] = {}
    for base, held in (("full", full_dir), ("undispatched", undispatched_dir)):
        fonts[f"{base}/font"] = store((held / "font.otf").read_bytes(), "otf")
        fonts[f"{base}/plan"] = store(plans[base].text().encode(), "json")
        fonts[f"{base}/intent"] = store((json.dumps(intents[base]) + "\n").encode(), "json")
    fonts["full/bold"] = store((full_dir / "bold.otf").read_bytes(), "otf")
    for name, base, corrupt, _refused in FONT_CORRUPTIONS + INTENT_CORRUPTIONS:
        held = directory / base
        font = TTFont(str(held / "font.otf"), recalcTimestamp=False)
        try:
            corrupt(font, plans[base])
            out = held / f"{name}.otf"
            font.save(str(out))
        finally:
            font.close()
        fonts[name] = store(out.read_bytes(), "otf")
    for name, base, edit in BYTE_CORRUPTIONS:
        fonts[name] = store(edit((directory / base / "font.otf").read_bytes()), "otf")
    for name, corrupt in PLAN_CORRUPTIONS:
        fonts[name] = store(corrupt(plans["undispatched"]).text().encode(), "json")
    for name, _extra, _description, _refused in FOREIGN_FEATURES:
        fonts[name] = store((full_dir / f"{name}.otf").read_bytes(), "otf")
    fonts[CONTEXTUAL_CASE] = store((full_dir / f"{CONTEXTUAL_CASE}.otf").read_bytes(), "otf")
    facts = sorted(
        name for name in TTFont(str(full_dir / "font.otf")).getGlyphOrder() if name.startswith("qs")
    )
    sidecar = {"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": {name: {} for name in facts}}
    short = {**sidecar, "glyphs": {name: {} for name in facts[1:]} | {"qsGone": {}}}
    whole = store((json.dumps(sidecar, indent=2) + "\n").encode(), "json")
    shortened = store((json.dumps(short, indent=2) + "\n").encode(), "json")
    variation = [
        [selector, [[base, glyph] for base, glyph in mapping.items()]]
        for selector, mapping in full["variation"].items()
    ]

    def case(
        name,
        description,
        font,
        plan,
        bold=None,
        variation_sequences=(),
        coverage=None,
        refused=None,
        intent=None,
    ):
        return {
            "name": name,
            "font": font,
            "bold": bold,
            "plan": plan,
            "variation_sequences": list(variation_sequences),
            "coverage": None if coverage is None else {"facts": coverage, "runes": full["runes"]},
            "intent": intent,
            "refused": refused,
            "source": SOURCE,
            "description": description,
        }

    cases = [
        case(
            "full",
            "The mini fixture with two kern records and a variation sequence, compiled as the shipped Senior Regular is, with Bold beside it, read back with the glyph-facts sidecar's coverage check: it passes, and records the foreign lookups.",
            fonts["full/font"],
            fonts["full/plan"],
            bold=fonts["full/bold"],
            variation_sequences=variation,
            coverage=whole,
        ),
        case(
            "full-coverage-short",
            "full, with a glyph-facts sidecar that lacks the first rune glyph and names one the font does not hold.",
            fonts["full/font"],
            fonts["full/plan"],
            variation_sequences=variation,
            coverage=shortened,
        ),
        case(
            "full-no-variation",
            "full and its Bold, read back with a request that names no variation sequence.",
            fonts["full/font"],
            fonts["full/plan"],
            bold=fonts["full/bold"],
        ),
        case(
            "full-bold-is-regular",
            "full, with full-retargeted given as its Bold, so Bold's layout and outlines are not Regular's, past the fifty divergences the report lists.",
            fonts["full/font"],
            fonts["full/plan"],
            bold=fonts["full-retargeted"],
            variation_sequences=variation,
        ),
        case(
            "undispatched",
            "The mini fixture narrowed to ·Tea, ·Oy and their ligature, whose settlement lookup holds its rules itself: it passes, read whole.",
            fonts["undispatched/font"],
            fonts["undispatched/plan"],
        ),
        case(
            "full-intent",
            "full, with Bold and the sidecar as `full` reads them, read back against the build's intent too: every glyph and its advance, every code point of the Latin, Shavian and rune glyphs, and GDEF's Latin marks and bases; it passes.",
            fonts["full/font"],
            fonts["full/plan"],
            bold=fonts["full/bold"],
            variation_sequences=variation,
            coverage=whole,
            intent=fonts["full/intent"],
        ),
        case(
            "undispatched-intent",
            "undispatched read back against the build's intent for a font of runes alone, which classes no glyph in GDEF and writes none: it passes.",
            fonts["undispatched/font"],
            fonts["undispatched/plan"],
            intent=fonts["undispatched/intent"],
        ),
    ]
    for name, base, corrupt, refused in FONT_CORRUPTIONS:
        extra = {"variation_sequences": variation} if base == "full" else {}
        description = f"{base}: {corrupt.__doc__}"
        cases.append(case(name, description, fonts[name], fonts[f"{base}/plan"], refused=refused, **extra))
    for name, base, corrupt, refused in INTENT_CORRUPTIONS:
        extra = {"variation_sequences": variation} if base == "full" else {}
        cases.append(
            case(
                name,
                f"{base} against the build's intent: {corrupt.__doc__}",
                fonts[name],
                fonts[f"{base}/plan"],
                refused=refused,
                intent=fonts[f"{base}/intent"],
                **extra,
            )
        )
    for name, base, edit in BYTE_CORRUPTIONS:
        cases.append(
            case(
                name,
                f"{base} against the build's intent: {edit.__doc__}",
                fonts[name],
                fonts[f"{base}/plan"],
                variation_sequences=variation,
                intent=fonts[f"{base}/intent"],
            )
        )
    for name, corrupt in PLAN_CORRUPTIONS:
        cases.append(
            case(
                name,
                f"undispatched against a plan: {corrupt.__doc__}",
                fonts["undispatched/font"],
                fonts[name],
            )
        )
    for name, _extra, description, refused in FOREIGN_FEATURES:
        cases.append(
            case(
                name,
                description,
                fonts[name],
                fonts["full/plan"],
                variation_sequences=variation,
                refused=refused,
            )
        )
    cases.append(
        case(
            CONTEXTUAL_CASE,
            f"{CONTEXTUAL_SOURCE} with its GPOS contextual lookup, which the feature compiler writes as chained-context (type 8) for a rule of no backtrack and no lookahead, rewritten as contextual positioning (type 7): it reads as the chained lookup does.",
            fonts[CONTEXTUAL_CASE],
            fonts["full/plan"],
            variation_sequences=variation,
        )
    )
    return cases


def _named_files(cases: list[dict[str, Any]]) -> set[str]:
    named = set()
    for case in cases:
        for key, kind in (("font", "otf"), ("bold", "otf"), ("plan", "json")):
            if case[key] is not None:
                named.add(f"{case[key]}.{kind}.gz")
        if case["coverage"] is not None:
            named.add(f"{case['coverage']['facts']}.json.gz")
        if case.get("intent") is not None:
            named.add(f"{case['intent']}.json.gz")
    return named


def write_fixtures() -> None:
    """Build the built cases again, keep the captured ones and each case's `expect`, write `cases.json`, and drop the files no case names from the store."""
    kept = json.loads(CASES.read_text()) if CASES.exists() else []
    held = {case["name"]: case for case in kept}
    with tempfile.TemporaryDirectory() as scratch:
        built = built_cases(Path(scratch) / "built")
    for case in built:
        if "expect" in held.get(case["name"], {}):
            case["expect"] = held[case["name"]]["expect"]
    cases = built + [case for case in kept if case["source"] == CAPTURED]
    CASES.write_text(json.dumps(cases, indent=2) + "\n")
    named = _named_files(cases)
    for path in STORE.iterdir():
        if path.name not in named:
            path.unlink()


if __name__ == "__main__":
    write_fixtures()
