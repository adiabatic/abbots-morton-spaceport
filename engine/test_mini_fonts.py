"""Tests over the pipeline's mini fixture compiled as the build compiles it, through the Python emitters (`emit_gsub`, `emit_gpos`) and the build crate's compile (`compile_exec.build_font`), the path `engine/tools/scratch_build.py` and the tests that compile a font of their own take: what the compiled fonts hold and how HarfBuzz shapes them (the conformance sweep's cases over a mini build are the sweep crate's tests, engine/sweep-rs/tests/sweep_font.rs), and that each reads back clean through the build crate's read-back (`readback_exec.verify`) against the Python emitters' plan written as the crate's emission writes one (`readback_exec.plan_text`), as a scratch build reads back. Read-back's own checks, the corruptions of these fonts among them, are the crate's tests (engine/build-rs/tests/readback.rs and its cases).

The fixtures: `built`, the mini fixture under `default` and `ss03`, its settlement lookup dispatched on the glyph after the input; `undispatched`, the mini fixture narrowed to an alphabet whose settlement lookup is too small to dispatch; `kerned`, the mini fixture with two kern records, compiled with and without its kern lookup; and `full`, the same records and a variation sequence compiled as run_build compiles the shipped font, Bold beside it. `engine/build-rs/tests/fixtures/make_readback_fixtures.py` builds its `full` and `undispatched` cases as these fixtures are built.
"""

import dataclasses
import json
from types import SimpleNamespace

import pytest
import yaml

from engine.pipeline import (
    compile_exec,
    conform,
    emit_gpos,
    emit_gsub,
    fingerprint,
    fixtures,
    geometry,
    glyph_chain_exec,
    kern,
    kernel_exec,
    readback_exec,
    run_build,
    spec_load,
)
from engine.pipeline.model import KernBlock, KernFollower, KernRecord, VariationSelector
from engine.test_shaper import Shaper
from engine.tools import gsub_rules

CONFIGS = ("default", "ss03")

# An alphabet of the mini spec whose settlement lookup the feature compiler compiles into fewer subtables than the dispatch's minimum (`MIN_SUBTABLES` in engine/build-rs/src/pack_gsub.rs), so the compile leaves it undispatched. It holds a ligature, as every build must (`test_every_rows_alphabet_narrows_the_store_and_holds_a_manual_pin_and_a_ligature` in `engine/test_fault_kit.py`).
UNDISPATCHED_ALPHABET = ("qsTea", "qsOy", "qsTea_qsOy")


def _compiled(spec, font_path):
    """Run the emit and compile path over `spec` and return the font at `font_path`, the GSUB plan, the cursive registrations, the ss10 copies, what the crate computes the build's intent for the font from (`readback_exec.intent_sources`), as a scratch build hands it, and the names of the glyphs minted for it."""
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = glyph_chain_exec.namer_dot_glyphs()
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    gpos_fea = emit_gpos.emit_gpos(curs_glyphs, spec=spec)
    glyphs = {**curs_glyphs, **dots}
    compile_exec.build_font(glyphs, gsub_plan.fea_text + "\n" + gpos_fea, font_path)
    cursive = emit_gpos.cursive_registrations(curs_glyphs, spec=spec)
    sources = readback_exec.intent_sources(glyphs.values(), _codepoints(spec), whole=False)
    return font_path, gsub_plan, cursive, ss10_copies, sources, {record.name for record in glyphs.values()}


def _codepoints(spec) -> dict:
    """Each modeled rune's code point, as `readback_exec.intent_sources` takes them."""
    return {name: rune.codepoint for name, rune in spec.runes.items()}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _compiled(fixtures.mini_spec(), tmp_path_factory.mktemp("senior-mini") / "SeniorMini.otf")


@pytest.fixture(scope="module")
def undispatched(tmp_path_factory):
    """The mini fixture narrowed to `UNDISPATCHED_ALPHABET` as the alphabet switch narrows a spec (`spec_load.narrowed`), compiled like `built`. Its settlement lookup holds its rules itself."""
    spec = spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)
    return _compiled(spec, tmp_path_factory.mktemp("senior-undispatched") / "SeniorUndispatched.otf")


def _feature_record(font, table_tag, feature_tag):
    for record in font[table_tag].table.FeatureList.FeatureRecord:
        if record.FeatureTag == feature_tag:
            return record
    raise AssertionError(f"{table_tag} registers no {feature_tag} feature")


def _stage_index(font, plan, stage):
    calt = _feature_record(font, "GSUB", "calt")
    return calt.Feature.LookupListIndex[plan.calt_stages.index(stage)]


def _single_mapping(lookup) -> dict[str, str] | None:
    """The lookup's single-substitution mapping, its Extension subtables unwrapped, or None when it is not a single-substitution lookup."""
    mapping: dict[str, str] = {}
    subtables = [getattr(subtable, "ExtSubTable", subtable) for subtable in lookup.SubTable or []]
    if not subtables:
        return None
    for subtable in subtables:
        if type(subtable).__name__ != "SingleSubst":
            return None
        mapping.update(subtable.mapping)
    return mapping


# The glyphs the compile gives a font of runes alone beside the minted ones, and the code points it types that no rune does: the two boundaries and the namer dot.
BOUNDARIES = {".notdef", "space", "uni200C"}
TYPED_BESIDE_THE_RUNES = {0x20: "space", 0xB7: "periodcentered", 0x200C: "uni200C"}


def _held(font_path) -> SimpleNamespace:
    """What the font at `font_path` holds of what a build intends, as fontTools reads it: its glyph names, its cmap, and its GDEF glyph classes, or None for a font with no GDEF."""
    from fontTools.ttLib import TTFont

    font = TTFont(str(font_path))
    try:
        return SimpleNamespace(
            glyphs=set(font.getGlyphOrder()),
            cmap=font.getBestCmap(),
            classes=font["GDEF"].table.GlyphClassDef.classDefs if "GDEF" in font else None,
        )
    finally:
        font.close()


def _read_back(font_path, plan, cursive, kern_plan=None, **arguments) -> readback_exec.Answer:
    """The build crate's read-back of `font_path` against the Python emitters' plan."""
    text = readback_exec.plan_text(plan, cursive, kern_plan)
    return readback_exec.verify(font_path, text.encode(), **arguments)


class TestTheCompiledMiniFonts:
    def test_the_plan_carries_every_stage_in_definition_order(self, built):
        _font_path, plan, _cursive, copies, _sources, _minted = built
        assert plan.calt_stages == (
            "qs_formation_guarded",
            "qs_formation",
            "qs_zwnj",
            "qs_settle",
            "qs_namer_dot_word_start",
        )
        assert len(plan.settle_rules) == plan.rule_count > 0
        assert plan.ss10_input == dict(copies)
        assert sorted(plan.marker_lines) == ["ss02", "ss03", "ss04", "ss05"]
        assert plan.formation_plain == ((("qsTea", "qsOy"), "qsTea_qsOy"),)
        assert plan.namer_dot_stage is not None and plan.namer_dot_stage[0] == "periodcentered"

    def test_settlement_resolves_through_lookups_between_the_zwnj_lock_and_settlement(self, built):
        """Every settlement rule, as the nested lookups of the dispatch hold it, takes its outcome from a single-substitution lookup that the emitter defines after the ZWNJ lock and before the settlement's outer lookup. The lookups between those two stages are these, plus the one the feature compiler creates for the ZWNJ lock's inline `by`, directly after the ZWNJ lock. The k-th of them maps each input glyph to the k-th distinct outcome its planned rules name, so there are as many as the most outcomes any input glyph takes."""
        from fontTools.ttLib import TTFont

        font_path, plan, _cursive, _copies, _sources, _minted = built
        font = TTFont(str(font_path))
        try:
            lookups = font["GSUB"].table.LookupList.Lookup
            zwnj_lock = _stage_index(font, plan, "qs_zwnj")
            settlement = _stage_index(font, plan, "qs_settle")
            buckets = gsub_rules.per_glyph_buckets(list(lookups), settlement)
            assert zwnj_lock + 1 < settlement
            assert buckets
            reached: set[int] = set()
            for glyph_buckets in buckets.values():
                for _followers, _nested, rules in glyph_buckets:
                    for rule in rules:
                        assert len(rule.records) == 1 and rule.records[0][0] == 0
                        reached.add(rule.records[0][1])
            outcome_lookups = range(zwnj_lock + 2, settlement)
            assert reached == set(outcome_lookups)
            assert _single_mapping(lookups[zwnj_lock + 1]) is not None
            for index in outcome_lookups:
                assert lookups[index].LookupType == 1 and lookups[index].SubTableCount == 1
            mappings = [_single_mapping(lookups[index]) or {} for index in outcome_lookups]
        finally:
            font.close()
        first_seen: dict[str, list[str]] = {}
        for rule in plan.settle_rules:
            outcomes = first_seen.setdefault(rule.input_glyph, [])
            if rule.outcome not in outcomes:
                outcomes.append(rule.outcome)
        assert len(mappings) == max(len(outcomes) for outcomes in first_seen.values()) > 1
        for glyph, outcomes in first_seen.items():
            assert [mapping[glyph] for mapping in mappings if glyph in mapping] == outcomes
            assert all(glyph in mapping for mapping in mappings[: len(outcomes)])
        assert set().union(*mappings) == set(first_seen)

    def test_each_compiled_mini_font_reads_back_clean_through_the_crate(self, built, undispatched):
        """The dispatched and the undispatched mini fonts read back clean against the Python emitters' plans and the build's intent, each in the form its settlement lookup takes, and the report the crate answers counts every plan rule, every glyph and every code point. The crate computes the intent it counts, so the glyphs and code points are the ones the fixture minted and its spec types, which the font, read without the crate, holds too."""
        for (font_path, plan, cursive, _copies, sources, minted), spec, dispatched in (
            (built, fixtures.mini_spec(), True),
            (undispatched, spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET), False),
        ):
            glyphs = minted | BOUNDARIES
            typed = {code: name for name, code in _codepoints(spec).items() if code is not None}
            typed |= TYPED_BESIDE_THE_RUNES
            held = _held(font_path)
            assert (held.glyphs, held.cmap, held.classes) == (glyphs, typed, None)
            answer = _read_back(font_path, plan, cursive, intent_sources=sources)
            assert answer.report["pass"], answer.report["divergences"]
            assert answer.report["font"] == str(font_path)
            checked = answer.report["checked"]
            assert checked["settle_dispatched"] is dispatched
            assert checked["settle_rules"] == plan.rule_count > 0
            assert (checked["advances"], checked["cmap"], checked["glyph_classes"]) == (
                len(glyphs),
                len(typed),
                0,
            )
            assert answer.summary == json.dumps(answer.report, indent=2) + "\n"
            assert answer.coverage is None


KERN_RECORDS = {
    "qsPea": (KernRecord(rune="qsPea", right=KernFollower(family=("qsIt", "qsLow", "qsDay")), by=-1),),
    "qsIt": (KernRecord(rune="qsIt", right=KernFollower(family=("qsPea",)), by=-1),),
}
IT, PEA, ZWNJ = chr(0xE670), chr(0xE650), "\u200c"


def _kerned_spec(variation: bool):
    """The mini fixture with `KERN_RECORDS`, and with `variation` a variation sequence that selects ·Tea's half stance."""
    base = fixtures.mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    spec = dataclasses.replace(base, runes=runes)
    if variation:
        registry = dataclasses.replace(
            base.registry,
            variation_sequences={0xFE01: VariationSelector(fonts=("senior",), runes={"qsTea": "half"})},
        )
        spec = dataclasses.replace(spec, registry=registry)
    return spec


@pytest.fixture(scope="module")
def kerned(tmp_path_factory):
    """The mini fixture with two kern records, compiled twice from one set of tables: with the kern lookup and without it. The mini ·May's isolated cell keeps an exit, which the kern stage refuses for an ss10 copy, so only the letters whose isolated cells have no live side take part in the overlay's pairs here."""
    spec = _kerned_spec(variation=False)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    dots = glyph_chain_exec.namer_dot_glyphs()
    sources = {
        name: copy
        for name, copy in ss10_copies.items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    resolution = kern.resolve(spec, tables, cell_glyphs, sources)
    plan = emit_gpos.kern_plan(resolution, cell_glyphs)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    directory = tmp_path_factory.mktemp("senior-kern")
    fonts = {}
    for name, kern_plan in (("kerned", plan), ("plain", None)):
        fonts[name] = compile_exec.build_font(
            {**curs_glyphs, **dots},
            gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan),
            directory / f"Senior{name.title()}.otf",
        )
    kern.write_classes(resolution, cell_glyphs, directory)
    return SimpleNamespace(
        spec=spec,
        plan=plan,
        gsub_plan=gsub_plan,
        cursive=emit_gpos.cursive_registrations(curs_glyphs, spec=spec),
        fonts=fonts,
        cell_glyphs=cell_glyphs,
    )


class TestTheKernLookup:
    def test_a_kerned_build_reads_back_clean_through_the_crate(self, kerned):
        """The kerned font reads back clean against the kern plan, the kern lookup's rules in both shapes counted, and the plain font against a plan with no kern rule."""
        answer = _read_back(kerned.fonts["kerned"], kerned.gsub_plan, kerned.cursive, kerned.plan)
        assert answer.report["pass"], answer.report["divergences"]
        checked = answer.report["checked"]["kern"]
        assert checked["pairs"] == len(kerned.plan.relation()) > 0
        assert checked["adjacent_rules"] == checked["one_zwnj_rules"] == len(kerned.plan.rules)
        plain = _read_back(kerned.fonts["plain"], kerned.gsub_plan, kerned.cursive, emit_gpos.KernPlan())
        assert plain.report["pass"], plain.report["divergences"]

    def test_harfbuzz_kerns_a_break_once_adjacent_across_one_zwnj_and_under_ss10(self, kerned):
        shaper = Shaper(kerned.fonts["kerned"])
        none = frozenset()
        plain = shaper.shape(IT + PEA, none, kern=False)[0]["x_advance"]
        assert shaper.shape(IT + PEA, none)[0]["x_advance"] == plain - 50
        assert shaper.shape(IT + ZWNJ + PEA, none)[0]["x_advance"] == plain - 50
        assert shaper.shape(IT + ZWNJ + " " + PEA, none)[0]["x_advance"] == plain
        assert shaper.shape(IT + ZWNJ, none)[0]["x_advance"] == plain
        ss10 = frozenset({"ss10"})
        copy = shaper.shape(IT + PEA, ss10, kern=False)[0]["x_advance"]
        assert shaper.shape(IT + PEA, ss10)[0]["x_advance"] == copy - 50
        assert shaper.shape(IT + ZWNJ + PEA, ss10)[0]["x_advance"] == copy - 50

    def test_the_kern_lookup_moves_the_font_content_digest(self, kerned):
        plain, kerned_font = kerned.fonts["plain"], kerned.fonts["kerned"]
        assert fingerprint.font_content_digest(plain) != fingerprint.font_content_digest(kerned_font)


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """The mini fixture with two kern records and a variation sequence, compiled as run_build compiles the shipped font: with the non-Quikscript part of glyph_data/ (`compile_exec.font_data`), the namer dot's mid-word glyphs, the variation glyphs, and Bold beside Regular."""
    spec = _kerned_spec(variation=True)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, cell_glyphs)
    dots = glyph_chain_exec.namer_dot_glyphs()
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
    directory = tmp_path_factory.mktemp("senior-full")
    glyphs = {**curs_glyphs, **variation.glyphs, **dots}
    font_path = compile_exec.build_font(
        glyphs,
        gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec, kern=kern_plan),
        directory / "Senior-Regular.otf",
        glyph_files=compile_exec.font_data()[0],
        variation_sequences=variation.sequences,
        bold_path=directory / "Senior-Bold.otf",
    )
    return SimpleNamespace(
        spec=spec,
        font=font_path,
        bold=directory / "Senior-Bold.otf",
        plan=gsub_plan,
        kern=kern_plan,
        cursive=emit_gpos.cursive_registrations(curs_glyphs, spec=spec),
        variation=variation,
        sources=readback_exec.intent_sources(glyphs.values(), _codepoints(spec), whole=True),
        minted={record.name for record in glyphs.values()},
    )


def _glyph_file_records() -> dict[str, dict]:
    """The records of every glyph file but the registry, read here and not from the compile's list of them, each under the name its glyph takes in a proportional font."""
    directory = compile_exec.REPO_ROOT / "glyph_data"
    return {
        key.replace(".prop", ""): record or {}
        for path in sorted(directory.glob("*.yaml"))
        if path.name != spec_load.DEFAULT_REGISTRY_PATH.name
        for key, record in (yaml.safe_load(path.read_text()).get("glyphs") or {}).items()
    }


class TestTheFullFont:
    """The mini fixture compiled as the shipped font: the Latin features the plan does not own, the namer dot's mid-word row and the lowering row after a ZWNJ that comes with it, a variation sequence, and Bold."""

    def test_the_full_font_reads_back_clean_through_the_crate_with_bold_and_the_sidecar(self, full):
        """The full font, Bold beside it, reads back clean against the Python emitters' plan with its variation sequence and against the build's intent, every glyph of the font among it and the Latin marks and bases classed, all of them the ones minted and the ones the glyph files hold, and the crate's coverage check holds a sidecar to its glyph order: one that names every rune glyph passes, and one that misses a rune glyph and names a glyph the font lacks is answered with both."""
        from fontTools.ttLib import TTFont

        order = TTFont(str(full.font)).getGlyphOrder()
        records = _glyph_file_records()
        classes = {
            name: 3 if record.get("is_mark") else 1
            for name, record in records.items()
            if {"is_mark", "top_mark_y", "bottom_mark_y"} & record.keys()
        }
        held = _held(full.font)
        assert held.glyphs == full.minted | records.keys() | BOUNDARIES
        assert held.classes == classes
        runes = list(full.spec.runes)
        glyphs = [name for name in order if name.split(".", 1)[0] in runes]
        covering = json.dumps({"format": "ams-glyph-facts/1", "glyphs": {name: {} for name in glyphs}})
        answer = _read_back(
            full.font,
            full.plan,
            full.cursive,
            full.kern,
            bold=full.bold,
            variation_sequences=full.variation.sequences,
            coverage=(covering, runes),
            intent_sources=full.sources,
        )
        assert answer.report["pass"], answer.report["divergences"]
        checked = answer.report["checked"]
        assert (checked["advances"], checked["cmap"], checked["glyph_classes"]) == (
            len(held.glyphs),
            len(held.cmap),
            len(classes),
        )
        assert checked["foreign_lookups"]["ccmp"] > 0 and checked["namer_rows"] == 4
        assert checked["variation_sequences"] == {"sequences": 1, "glyphs": 1}
        assert checked["bold"]["overstruck"] > 0
        assert answer.coverage is None
        short = json.dumps({"glyphs": {name: {} for name in glyphs[1:]} | {"qsGone": {}}})
        answer = _read_back(full.font, full.plan, full.cursive, full.kern, coverage=(short, runes))
        assert answer.coverage == (
            f"the glyph-facts sidecar does not cover the font: no facts for 1 rune glyph(s) of the font, {[glyphs[0]]}; facts for 1 glyph(s) the font lacks, ['qsGone']"
        )

    def test_the_namer_dot_keeps_its_height_after_a_latin_letter_or_digit(self, full):
        """At a word start a `·` before a Short letter is lowered; after a Latin letter or digit it is a mid-word middot and keeps its height, as in the shipped font. A ZWNJ after the dot still keeps it from lowering."""
        shaper = Shaper(full.font)
        none = frozenset()
        it = chr(0xE670)

        def dot(text):
            return [
                glyph["name"]
                for glyph in shaper.shape(text, none)
                if glyph["name"].startswith("periodcentered")
            ]

        assert dot("\u00b7" + it) == ["periodcentered.lowered"]
        assert dot(" \u00b7" + it) == ["periodcentered.lowered"]
        assert dot("a\u00b7" + it) == ["periodcentered"]
        assert dot("3\u00b7" + it) == ["periodcentered"]
        assert dot("\u00e9\u00b7" + it) == ["periodcentered"]
        assert dot("\u00b7\u200c" + it) == ["periodcentered"]

    def test_the_namer_dot_lowers_after_a_zwnj_that_follows_a_latin_letter(self, full):
        """A ZWNJ ends the word, so a `\u00b7` after one is at a word start and lowers before a Short letter even when a Latin letter comes before the ZWNJ, as it does after a space. HarfBuzz skips default-ignorables in a backtrack unless the rule names them, so the mid-word row alone would read the `l` through the ZWNJ. The ZWNJ still counts when another default-ignorable HarfBuzz skips comes between it and the dot, a joiner alone ends no word, and a ZWNJ after the dot still keeps it from lowering."""
        shaper = Shaper(full.font)
        none = frozenset()
        it = chr(0xE670)

        def dot(text):
            return [
                glyph["name"]
                for glyph in shaper.shape(text, none)
                if glyph["name"].startswith("periodcentered")
            ]

        assert dot("l\u200c\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l \u00b7" + it) == ["periodcentered.lowered"]
        assert dot("3\u200c\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l\u200c\u200c\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l\u200c\u2060\u00b7" + it) == ["periodcentered.lowered"]
        assert dot("l\u200d\u00b7" + it) == ["periodcentered"]
        assert dot("l\u2060\u00b7" + it) == ["periodcentered"]
        assert dot("l\u200c\u00b7\u200c" + it) == ["periodcentered"]
        assert dot("l\u200c\u00b7l") == ["periodcentered"]
