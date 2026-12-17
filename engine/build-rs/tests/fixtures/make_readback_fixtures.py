"""Write read-back's command-line fixtures (`engine/build-rs/tests/readback.rs`): small compiled fonts, their plans and the cases over them.

Every font, plan and glyph-facts sidecar is kept once, gzipped, under `fixtures/readback/store/`, named by its sha256; `cases.json` names each case's files by their hashes. A case's `source` is one of two:

- This writer (`make_readback_fixtures.py`), which builds the case through the emit and compile path `engine/test_mini_fonts.py` takes, over the pipeline's mini fixture under `default` and `ss03`: `full`, the mini fixture with two kern records and a variation sequence, compiled as `run_build` compiles the shipped font (`compile_font.load_font_sources`: the Latin features, the namer dot's mid-word glyphs, the variation glyphs) with Bold beside it, whose settlement lookup is dispatched and which carries the foreign lookups; `undispatched`, the mini fixture narrowed to `UNDISPATCHED_ALPHABET`, whose settlement lookup holds its rules itself; corruptions of them, each a font (`FONT_CORRUPTIONS`) or a plan (`PLAN_CORRUPTIONS`), with the coverage check's sidecars; and `full` compiled again with Latin features of lookup types feaLib writes and glyph_data/'s Latin features do not use (`FOREIGN_FEATURES`). The plans are the Python emitters' plans written as the crate's emission writes one (`readback_exec.plan_text`).
- `captured`: a font and a plan this writer keeps as they are and does not build.

Each case carries a `description`, what it is in plain words, and, unless the crate refuses it, an `expect`, what its report must hold: `pass`; `lines`, each a substring, or a list of substrings in order, of one divergence line; `named`, for a substring, the whole list of the divergence lines that hold it; `divergences`, the whole list; and `checked`, values of the report's `checked`. A case the crate refuses names in `refused` the phrase its refusal holds. The writer writes a built case's description and keeps every case's `expect`; a new case's `expect` is written by hand. The goldens under `golden/readback/` beside `fixtures/` are the crate's own: `<case>.json`, the summary text, and, for a case that asks for the coverage check, `<case>.coverage`, its message as JSON, or `null`; `tests/readback.rs`'s module docs say how they are written again.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_readback_fixtures.py` builds the built cases again (the fonts are fontTools' output, so they move with it), keeps the captured ones, and drops the files no case names; write the goldens again after it.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import gzip
import hashlib
import json
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import (  # noqa: E402
    compile_font,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    font_assembly,
    geometry,
    glyph_facts,
    kern,
    kernel_exec,
    pack_gsub,
    readback_exec,
    run_build,
    spec_load,
)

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


@contextlib.contextmanager
def _latin_features(extra: str) -> Iterator[None]:
    """Compile `extra` after glyph_data/'s Latin features and ahead of the rune features, where the compile puts the Latin features (`font_assembly.assemble_fea`), with feaLib writing a contextual positioning lookup of no backtrack and no lookahead as GPOS type 7, which it writes as type 8 unless told otherwise."""
    assemble_fea, compile_features = font_assembly.assemble_fea, compile_font._compile_features

    def assemble(latin: str, quikscript: str | None) -> str | None:
        return assemble_fea(f"{latin}\n\n{extra}", quikscript)

    def compile_with_gpos7(font, code, tables):
        font.cfg["fontTools.otlLib.builder:WRITE_GPOS7"] = True
        return compile_features(font, code, tables)

    font_assembly.assemble_fea, compile_font._compile_features = assemble, compile_with_gpos7
    try:
        yield
    finally:
        font_assembly.assemble_fea, compile_font._compile_features = assemble_fea, compile_features


def build_full(directory: Path) -> tuple[Plan, dict[str, Any]]:
    """`engine/test_mini_fonts.py`'s `full` fixture, written under `directory`: Regular, Bold and the plan, with the variation sequences and the runes; and Regular compiled again with each of `FOREIGN_FEATURES`' Latin features, as `<name>.otf`."""
    from engine.test_mini_fonts import _kerned_spec

    spec = _kerned_spec(variation=True)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, cell_glyphs)
    dots = run_build.namer_dot_glyphs()
    sources = compile_font.load_font_sources()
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
        namer_midword=sources.midword_glyphs(),
    )
    directory.mkdir(parents=True, exist_ok=True)
    fea = gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan)
    compile_font.build_font(
        {**curs_glyphs, **variation.glyphs, **dots},
        fea,
        directory / "font.otf",
        sources=sources,
        variation_sequences=variation.sequences,
        bold_path=directory / "bold.otf",
    )
    for name, extra, _description, _refused in FOREIGN_FEATURES:
        with _latin_features(extra):
            compile_font.build_font(
                {**curs_glyphs, **variation.glyphs, **dots},
                fea,
                directory / f"{name}.otf",
                sources=sources,
                variation_sequences=variation.sequences,
            )
    plan = Plan(gsub_plan, emit_gpos.cursive_registrations(curs_glyphs, spec=spec), kern_plan)
    return plan, {"variation": variation.sequences, "runes": list(spec.runes)}


def build_undispatched(directory: Path) -> Plan:
    """`engine/test_mini_fonts.py`'s `undispatched` fixture, written under `directory`: the font, with its plan."""
    from engine.test_mini_fonts import _compiled

    directory.mkdir(parents=True, exist_ok=True)
    spec = spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)
    _font, gsub_plan, cursive, _copies = _compiled(spec, directory / "font.otf")
    return Plan(gsub_plan, cursive, None)


def _feature(font, table: str, tag: str):
    return next(record for record in font[table].table.FeatureList.FeatureRecord if record.FeatureTag == tag)


def _inner(subtable):
    return getattr(subtable, "ExtSubTable", subtable)


def _stage(font, plan: Plan, stage: str) -> int:
    return _feature(font, "GSUB", "calt").Feature.LookupListIndex[plan.gsub.calt_stages.index(stage)]


def _write_format3(font, lookup, sequences) -> None:
    """Replace the chained-context lookup's subtables with one format-3 subtable per rule of `sequences`, input glyph by input glyph in sorted order, each over the rule's own input set and Extension-wrapped when the lookup is an Extension lookup."""
    ot = pack_gsub._ot()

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
        for name, rules in pack_gsub.per_glyph_sequences(lookup).items()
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
    buckets = pack_gsub.per_glyph_buckets(list(lookups), _stage(font, plan, "qs_settle"))
    glyph = sorted(buckets)[0]
    _followers, _nested, rules = buckets[glyph][0]
    inner = _inner(lookups[rules[0].records[0][1]].SubTable[0])
    inner.mapping[glyph] = "qsPea" if inner.mapping[glyph] != "qsPea" else "qsTea"


def _wrapped(lookup, subtable, kind: int):
    """`subtable`, of lookup type `kind`, as `lookup` holds one: Extension-wrapped in an Extension lookup."""
    if lookup.LookupType != 7:
        return subtable
    wrapper = pack_gsub._ot().ExtensionSubst()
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
    shadow = pack_gsub._ot().SingleSubst()
    shadow.mapping = {glyph: glyph}
    lookup.SubTable.insert(0, _wrapped(lookup, shadow, 1))
    lookup.SubTableCount = len(lookup.SubTable)


def _two_ligature_subtables(font, plan: Plan) -> None:
    """Put after the plain formation lookup's subtable a second that forms the first glyph's first ligature as another glyph, which a shaper never reaches."""
    ot = pack_gsub._ot()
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
    ot = pack_gsub._ot()
    lookup = font["GSUB"].table.LookupList.Lookup[_stage(font, plan, "qs_formation")]
    sets = _inner(lookup.SubTable[0]).ligatures
    first = min(sets, key=font.getGlyphID)
    held = sets[first][0]
    longer = ot.Ligature()
    longer.Component = [*held.Component, first]
    longer.CompCount = len(longer.Component) + 1
    longer.LigGlyph = held.LigGlyph
    sets[first].append(longer)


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


def _os2_version_1(font, _plan: Plan) -> None:
    """Write OS/2 as version 1, which holds no `usMaxContext`."""
    font["OS/2"].version = 1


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
)

# The Latin features `build_full` compiles `full` again with: each case, its feature text, its description, and the phrase the crate's refusal holds when it refuses the font. The first two hold a GSUB multiple substitution and contextual lookup and a GPOS contextual lookup, which feaLib writes for a context of no backtrack and no lookahead (`_latin_features`), the first over Latin glyphs alone and the second over rune glyphs; the rest hold ligature lookups of several subtables that cover one first glyph, which a shaper tries in subtable order.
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
        "full with a Latin ligature lookup of three Extension subtables, each covering the first glyph `a`, the longest ligature first, as feaLib writes a set split for size: it reads.",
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


PLAN_CORRUPTIONS = (
    ("undispatched-plan-retargeted", _plan_retargeted),
    ("undispatched-plan-displaced", _plan_displaced),
)


def built_cases(directory: Path) -> list[dict[str, Any]]:
    """Build both fonts and every corruption under `directory`, keep them in the store, and return their cases."""
    from fontTools.ttLib import TTFont

    full_dir, undispatched_dir = directory / "full", directory / "undispatched"
    full_plan, full = build_full(full_dir)
    plans = {"full": full_plan, "undispatched": build_undispatched(undispatched_dir)}
    fonts: dict[str, str] = {}
    for base, held in (("full", full_dir), ("undispatched", undispatched_dir)):
        fonts[f"{base}/font"] = store((held / "font.otf").read_bytes(), "otf")
        fonts[f"{base}/plan"] = store(plans[base].text().encode(), "json")
    fonts["full/bold"] = store((full_dir / "bold.otf").read_bytes(), "otf")
    for name, base, corrupt, _refused in FONT_CORRUPTIONS:
        held = directory / base
        font = TTFont(str(held / "font.otf"), recalcTimestamp=False)
        try:
            corrupt(font, plans[base])
            out = held / f"{name}.otf"
            font.save(str(out))
        finally:
            font.close()
        fonts[name] = store(out.read_bytes(), "otf")
    for name, corrupt in PLAN_CORRUPTIONS:
        fonts[name] = store(corrupt(plans["undispatched"]).text().encode(), "json")
    for name, _extra, _description, _refused in FOREIGN_FEATURES:
        fonts[name] = store((full_dir / f"{name}.otf").read_bytes(), "otf")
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

    def case(name, description, font, plan, bold=None, variation_sequences=(), coverage=None, refused=None):
        return {
            "name": name,
            "font": font,
            "bold": bold,
            "plan": plan,
            "variation_sequences": list(variation_sequences),
            "coverage": None if coverage is None else {"facts": coverage, "runes": full["runes"]},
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
    ]
    for name, base, corrupt, refused in FONT_CORRUPTIONS:
        extra = {"variation_sequences": variation} if base == "full" else {}
        description = f"{base}: {corrupt.__doc__}"
        cases.append(case(name, description, fonts[name], fonts[f"{base}/plan"], refused=refused, **extra))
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
    return cases


def _named_files(cases: list[dict[str, Any]]) -> set[str]:
    named = set()
    for case in cases:
        for key, kind in (("font", "otf"), ("bold", "otf"), ("plan", "json")):
            if case[key] is not None:
                named.add(f"{case[key]}.{kind}.gz")
        if case["coverage"] is not None:
            named.add(f"{case['coverage']['facts']}.json.gz")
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
