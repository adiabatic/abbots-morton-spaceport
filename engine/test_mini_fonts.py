"""Tests over the pipeline's mini fixture compiled as the build compiles it, from what the font builder emits (`chain_runs.built_emission`) through its compile (`compile_runs.build_font`), the path the tests that compile a font of their own take: what the compiled fonts hold and how HarfBuzz shapes them (the conformance sweep's cases over a mini build are engine/test_program_runs_units.py's), and that each reads back clean through its read-back (`readback_runs.verify`) against the plan the binary emitted for it. Read-back's own checks, the corruptions of these fonts among them, are the read-back cases (engine/test_program_runs_readback.py and engine/test_program_runs_readback_sources.py).

The fixtures are of the mini fixture whose letters all kern alone (`engine/test_glyph_chain_exec.py`'s `kernable_spec`), which the glyph chain takes: `built`, under `default` and `ss03`, its settlement lookup dispatched on the glyph after the input; `undispatched`, narrowed to an alphabet whose settlement lookup is too small to dispatch; `kerned`, with two kern records, compiled with and without its kern lookup; and `full`, the same records and a variation sequence compiled as run_build compiles the shipped font, Bold beside it. `undispatched` is a base of the read-back cases, which `engine/fixtures/make_readback_fixtures.py` builds through `compiled` once a run (a session fixture of `engine/test_program_runs_readback.py`), and the tests here read that build (`_base`). `full` is compiled from the glyph files of those cases' `full` base, whole.
"""

import dataclasses
import itertools
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from engine.fixtures import (
    chain_runs,
    compile_runs,
    drawn_glyphs,
    gsub_rules,
    kernel_runs,
    make_readback_fixtures,
    readback_runs,
    settlement,
    table_runs,
)
from engine.pipeline import fingerprint, fixtures, kern, labels, spec_load
from engine.pipeline.model import (
    Condition,
    KernBlock,
    KernFollower,
    KernRecord,
    PolicyRecord,
    Provenance,
    VariationSelector,
    When,
)
from engine.review import kern_routes
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_program_runs_readback import read_back_undispatched  # noqa: F401 (a fixture)
from engine.test_shaper import Shaper
from engine.tools import ams_program

# The configurations the boundary test shapes the font under.
CONFIGS = ("default", "ss03")

# An alphabet of the mini spec whose settlement lookup the feature compiler compiles into fewer subtables than the dispatch's minimum (`OT_MIN_SUBTABLES` in engine/build-blood/pack_gsub.blood), so the compile leaves it undispatched. It holds a ligature, as every build must (`test_every_rows_alphabet_narrows_the_store_and_holds_a_manual_pin_and_a_ligature` in `engine/test_fault_kit.py`).
UNDISPATCHED_ALPHABET = ("qsTea", "qsOy", "qsTea_qsOy")


def compiled(
    spec, directory, name="SeniorMini.otf", *, whole=False, glyph_files=None, root=compile_runs.REPO_ROOT
) -> SimpleNamespace:
    """Build `spec`'s table under `directory`, run the glyph chain and the emission over them (`chain_runs.built_emission`), and compile the font they make there, with the glyph-name map of the checkout `root`. With `whole` it is compiled as a build compiles the shipped font: with the non-Quikscript part of `root`'s glyph_data/ (`compile_runs.font_data`), the namer dot's mid-word glyphs, the variation glyphs, and Bold beside Regular; `glyph_files` stands in for the glyph files of `root`'s glyph_data/. Returns the spec, the emission, the fonts, what the binary computes the build's intent for the font from (`readback_runs.intent_sources`), and what `_base` reads of a build: the plan's text, the runes and their code points, the glyphs minted, the settlement rules the emission counts and the variation sequences."""
    midword = compile_runs.midword_glyphs(root) if whole else ()
    files = tuple(glyph_files or compile_runs.font_data(root)[0]) if whole else None
    emission = chain_runs.built_emission(spec, directory / "tables", midword=midword)
    bold = directory / "Senior-Bold.otf" if whole else None
    font = compile_runs.build_font(
        emission.glyphs,
        emission.code(),
        directory / name,
        glyph_files=files,
        variation_sequences=emission.chain.variation_sequences if whole else None,
        bold_path=bold,
        root=root,
    )
    return SimpleNamespace(
        spec=spec,
        emission=emission,
        font=font,
        bold=bold,
        sources=dataclasses.replace(
            readback_runs.intent_sources(emission.glyphs.values(), _codepoints(spec), whole=whole, root=root),
            glyph_files=files,
        ),
        minted={record.name for record in emission.glyphs.values()},
        plan_text=emission.texts["plan"],
        runes=list(spec.runes),
        codepoints=_codepoints(spec),
        gsub_rule_count=emission.gsub_rule_count,
        variation_sequences=emission.chain.variation_sequences,
    )


def _base(directory: Path) -> SimpleNamespace:
    """A read-back case's base that `make_readback_fixtures.build` wrote into `directory`, with the fields of `compiled`'s answer but the spec and the emission: the font, Bold or None, the plan's text, the runes and their code points, the glyphs minted, the settlement rules the emission counts, the variation sequences and what the binary computes the build's intent from."""
    record = json.loads((directory / "build.json").read_text())
    sources = record["sources"]
    bold = directory / "bold.otf"
    return SimpleNamespace(
        font=directory / "font.otf",
        bold=bold if bold.exists() else None,
        sources=readback_runs.IntentSources(
            glyphs=tuple(sources["glyphs"]),
            rune_codepoints=sources["rune_codepoints"],
            glyph_files=None if sources["glyph_files"] is None else tuple(map(Path, sources["glyph_files"])),
            glyph_names=Path(sources["glyph_names"]),
            root=Path(sources["root"]),
        ),
        minted=set(record["minted"]),
        plan_text=(directory / "plan.json").read_text(),
        runes=record["runes"],
        codepoints=sources["rune_codepoints"],
        gsub_rule_count=record["gsub_rule_count"],
        variation_sequences={
            selector: dict(map(tuple, mapping)) for selector, mapping in record["variation"]
        },
    )


def _codepoints(spec) -> dict:
    """Each modeled rune's code point, as `readback_runs.intent_sources` takes them."""
    return {name: rune.codepoint for name, rune in spec.runes.items()}


def undispatched_spec():
    """The mini fixture narrowed to `UNDISPATCHED_ALPHABET` as the alphabet switch narrows a spec (`spec_load.narrowed`)."""
    return spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return compiled(kernable_spec(), tmp_path_factory.mktemp("senior-mini"))


@pytest.fixture(scope="module")
def undispatched(read_back_undispatched):
    """`undispatched_spec`, compiled like `built`, as the read-back cases' build of it holds it (`_base`). Its settlement lookup holds its rules itself."""
    return _base(read_back_undispatched)


def _feature_record(font, table_tag, feature_tag):
    for record in font[table_tag].table.FeatureList.FeatureRecord:
        if record.FeatureTag == feature_tag:
            return record
    raise AssertionError(f"{table_tag} registers no {feature_tag} feature")


def _stage_index(font, emission, stage):
    calt = _feature_record(font, "GSUB", "calt")
    return calt.Feature.LookupListIndex[emission.plan["gsub"]["calt_stages"].index(stage)]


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


def _read_back(font_path, plan_text: str, **arguments) -> readback_runs.Answer:
    """The read-back of `font_path` against `plan_text`, the plan it emitted for the font."""
    return readback_runs.verify(font_path, plan_text.encode(), **arguments)


class TestTheCompiledMiniFonts:
    def test_the_plan_carries_every_stage_in_definition_order(self, built):
        plan = built.emission.plan["gsub"]
        assert plan["calt_stages"] == [
            "qs_formation_guarded",
            "qs_formation",
            "qs_zwnj",
            "qs_settle",
            "qs_namer_dot_word_start",
        ]
        assert len(built.emission.settle_rules()) == plan["rule_count"] > 0
        assert plan["ss10_input"] == built.emission.chain.ss10_copies
        assert sorted(plan["marker_lines"]) == ["ss02", "ss03", "ss04", "ss05"]
        assert plan["formation_plain"] == [[["qsTea", "qsOy"], "qsTea_qsOy"]]
        assert plan["namer_dot_stage"] is not None and plan["namer_dot_stage"][0] == "periodcentered"

    def test_settlement_resolves_through_lookups_between_the_zwnj_lock_and_settlement(self, built):
        """Every settlement rule, as the nested lookups of the dispatch hold it, takes its outcome from a single-substitution lookup that the emission defines after the ZWNJ lock and before the settlement's outer lookup. The lookups between those two stages are these, plus the one the feature compiler creates for the ZWNJ lock's inline `by`, directly after the ZWNJ lock. The k-th of them maps each input glyph to the k-th distinct outcome its planned rules name, so there are as many as the most outcomes any input glyph takes."""
        from fontTools.ttLib import TTFont

        font = TTFont(str(built.font))
        try:
            lookups = font["GSUB"].table.LookupList.Lookup
            zwnj_lock = _stage_index(font, built.emission, "qs_zwnj")
            settlement = _stage_index(font, built.emission, "qs_settle")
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
        for rule in built.emission.settle_rules():
            outcomes = first_seen.setdefault(rule.input_glyph, [])
            if rule.outcome not in outcomes:
                outcomes.append(rule.outcome)
        assert len(mappings) == max(len(outcomes) for outcomes in first_seen.values()) > 1
        for glyph, outcomes in first_seen.items():
            assert [mapping[glyph] for mapping in mappings if glyph in mapping] == outcomes
            assert all(glyph in mapping for mapping in mappings[: len(outcomes)])
        assert set().union(*mappings) == set(first_seen)

    def test_each_compiled_mini_font_reads_back_clean_through_the_binary(self, built, undispatched):
        """The dispatched and the undispatched mini fonts read back clean against the plans the binary emitted for them and the build's intent, each in the form its settlement lookup takes, and the report the binary answers counts every plan rule, every glyph and every code point. The binary computes the intent it counts, so the glyphs and code points are the ones the fixture minted and its spec types, which the font, read without the binary, holds too."""
        for build, dispatched in ((built, True), (undispatched, False)):
            glyphs = build.minted | BOUNDARIES
            typed = {code: name for name, code in build.codepoints.items() if code is not None}
            typed |= TYPED_BESIDE_THE_RUNES
            held = _held(build.font)
            assert (held.glyphs, held.cmap, held.classes) == (glyphs, typed, None)
            answer = _read_back(build.font, build.plan_text, intent_sources=build.sources)
            assert answer.report["pass"], answer.report["divergences"]
            assert answer.report["font"] == str(build.font)
            checked = answer.report["checked"]
            assert checked["settle_dispatched"] is dispatched
            assert checked["settle_rules"] == build.gsub_rule_count > 0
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


def _boundary_kinds_spec():
    """The mini fixture (`kernable_spec`) narrowed to six runes, with a prefer on three of them that tells one kind of boundary from another: ·Pea takes no exit before ·It with a namer dot after it, ·May takes none at the start of a word, and ·It takes no entry before a namer dot."""
    spec = spec_load.narrowed(kernable_spec(), ("qsPea", "qsTea", "qsOy", "qsTea_qsOy", "qsIt", "qsMay"))
    dot = Condition(is_token="namer-dot")
    added = {
        "qsPea": ("exit", When(right=Condition(family=("qsIt",), then=dot))),
        "qsMay": ("exit", When(word="initial")),
        "qsIt": ("entry", When(right=dot)),
    }
    runes = dict(spec.runes)
    for name, (side, when) in added.items():
        policy = runes[name].policy
        record = PolicyRecord(
            kind="prefer",
            id="tells-boundaries-apart",
            cell={side: "none"},
            mode="absolute",
            when=when,
            provenance=Provenance(f"glyph_data/runes/{name}.yaml", f"policy.prefer[{len(policy.prefer)}]"),
        )
        runes[name] = dataclasses.replace(
            runes[name], policy=dataclasses.replace(policy, prefer=(*policy.prefer, record))
        )
    return dataclasses.replace(spec, runes=runes)


def test_the_font_tells_apart_the_boundaries_a_record_tells_apart(tmp_path):
    """Every text of up to four symbols, the space, the ZWNJ and the namer dot among them, shapes in HarfBuzz as it settles in the kernel where records name one kind of boundary. A ZWNJ in front of a namer dot is the case a class without `uni200C` would get wrong, since HarfBuzz would skip it."""
    spec = _boundary_kinds_spec()
    build = compiled(spec, tmp_path, "Boundaries.otf")
    rules = build.emission.settle_rules()
    after_a_dot = [rule.backtrack for rule in rules if rule.backtrack and "periodcentered" in rule.backtrack]
    assert after_a_dot and all("uni200C" in backtrack for backtrack in after_a_dot)
    assert any({"space", "uni200C"} in rule.lookahead for rule in rules)
    assert _read_back(build.font, build.plan_text, intent_sources=build.sources).report["pass"]
    decision, _joins = table_runs.build_every_set(spec)
    names = {cell: record.name for cell, record in drawn_glyphs.mint_cell_glyphs(spec, decision).items()}
    boundaries = {
        "space": {"space"},
        "zwnj": {"space", "uni200C"},
        "namer-dot": {"periodcentered", "periodcentered.lowered"},
    }
    codes = [code for code in _codepoints(spec).values() if code is not None] + list(TYPED_BESIDE_THE_RUNES)
    texts = [text for length in range(1, 5) for text in itertools.product(codes, repeat=length)]
    guard = kernel_runs.guard_sweep(spec)
    formed = [
        settlement.form_ligatures(spec, settlement.tokens_from_codepoints(spec, text), guard)
        for text in texts
    ]
    shaper = Shaper(build.font)
    for config in CONFIGS:
        features = labels.features_for_config(config)
        settled = kernel_runs.settle_sequences(spec, [(tokens, features) for tokens in formed])
        for text, tokens, traces in zip(texts, formed, settled, strict=True):
            shaped = [slot["name"] for slot in shaper.shape("".join(map(chr, text)), features)]
            wanted = [
                {names[trace.settled.cell]} if token.kind == "letter" else boundaries[token.kind]
                for token, trace in zip(tokens, traces, strict=True)
            ]
            assert len(shaped) == len(wanted), (config, tokens, shaped)
            assert all(got in want for got, want in zip(shaped, wanted)), (config, tokens, shaped, wanted)


def kerned_spec(variation: bool, records=KERN_RECORDS):
    """The mini fixture (`kernable_spec`) with `records`, and with `variation` a variation sequence that selects ·Tea's half stance."""
    base = kernable_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=records[name], inherits=rune.kern.inherits))
            if name in records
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
    """The mini fixture with two kern records, compiled twice from one set of tables: with the kern lookup and without it. Every letter's ss10 copy takes part in the pairs its isolated cell does."""
    directory = tmp_path_factory.mktemp("senior-kern")
    build = compiled(kerned_spec(variation=False), directory, "SeniorKerned.otf")
    plain = compile_runs.build_font(
        build.emission.glyphs, build.emission.code(kern=False), directory / "SeniorPlain.otf"
    )
    return SimpleNamespace(emission=build.emission, kerned=build.font, plain=plain)


class TestTheKernLookup:
    def test_a_kerned_build_reads_back_clean_through_the_binary(self, kerned):
        """The kerned font reads back clean against the kern plan, the kern lookup's rules in both shapes counted, and the plain font against a plan with no kern rule."""
        answer = _read_back(kerned.kerned, kerned.emission.texts["plan"])
        assert answer.report["pass"], answer.report["divergences"]
        checked = answer.report["checked"]["kern"]
        rules = kerned.emission.plan["kern"]
        pairs = {
            pair for _lead, lead, _follow, follow, _by in rules for pair in itertools.product(lead, follow)
        }
        assert checked["pairs"] == len(pairs) > 0
        assert checked["adjacent_rules"] == checked["one_zwnj_rules"] == len(rules)
        unkerned = json.dumps({**kerned.emission.plan, "kern": []}, separators=(",", ":")) + "\n"
        plain = readback_runs.verify(kerned.plain, unkerned.encode())
        assert plain.report["pass"], plain.report["divergences"]
        wrong = _read_back(kerned.plain, kerned.emission.texts["plan"])
        assert not wrong.report["pass"]

    def test_harfbuzz_kerns_a_break_once_adjacent_across_one_zwnj_and_under_ss10(self, kerned):
        shaper = Shaper(kerned.kerned)
        none = frozenset()
        plain = shaper.shape(IT + PEA, none, kern=False)[0]["x_advance"]
        assert shaper.shape(IT + PEA, none)[0]["x_advance"] == plain - 50
        assert shaper.shape(IT + ZWNJ + PEA, none)[0]["x_advance"] == plain - 50
        assert shaper.shape(IT + ZWNJ + " " + PEA, none)[0]["x_advance"] == plain - 50, "before the space"
        assert shaper.shape(IT + ZWNJ, none)[0]["x_advance"] == plain
        ss10 = frozenset({"ss10"})
        copy = shaper.shape(IT + PEA, ss10, kern=False)[0]["x_advance"]
        assert shaper.shape(IT + PEA, ss10)[0]["x_advance"] == copy - 50
        assert shaper.shape(IT + ZWNJ + PEA, ss10)[0]["x_advance"] == copy - 50

    def test_the_kern_preview_holds_the_kerning_a_build_of_the_edited_values_gives(self, kerned, tmp_path):
        """`kern_routes.with_live_kern` over the built font and the resolution of edited records, resolved as the review server resolves them (over the built tables, with the records `engine/pipeline/minting.py` mints), gives the font a build of the edited records compiles: the same GPOS byte for byte, and every other table but `head` as the built font has it. The built font's own kerning is another."""
        from fontTools.ttLib import TTFont

        edited = {**KERN_RECORDS, "qsIt": (dataclasses.replace(KERN_RECORDS["qsIt"][0], by=-3),)}
        spec = kerned_spec(variation=False, records=edited)
        built = table_runs.build_every_set(kerned_spec(variation=False))
        glyphs = drawn_glyphs.mint_cell_glyphs(spec, built[0])
        _bare, _copies, ss10_copies = drawn_glyphs.mint_raw_glyphs(spec)
        resolution = kern.resolve(spec, built, glyphs, ss10_copies)
        preview = tmp_path / "Preview.otf"
        ams_program.ensure_built()
        preview.write_bytes(kern_routes.with_live_kern(kerned.kerned.read_bytes(), resolution, glyphs))
        rebuilt = compiled(spec, tmp_path, "Rebuilt.otf").font
        with TTFont(kerned.kerned) as source, TTFont(preview) as live, TTFont(rebuilt) as wanted:
            assert live.getTableData("GPOS") == wanted.getTableData("GPOS") != source.getTableData("GPOS")
            assert live.keys() == source.keys()
            for tag in source.keys():
                if tag not in ("GlyphOrder", "GPOS", "head"):
                    assert live.getTableData(tag) == source.getTableData(tag), tag
        none = frozenset()
        advance = {
            path: Shaper(path).shape(IT + PEA, none)[0]["x_advance"] for path in (kerned.kerned, preview)
        }
        assert advance[preview] == advance[kerned.kerned] - 100

    def test_the_kern_lookup_moves_the_font_content_digest(self, kerned):
        plain, with_kern = kerned.plain, kerned.kerned
        assert fingerprint.font_content_digest(plain) != fingerprint.font_content_digest(with_kern)


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """The mini fixture with two kern records and a variation sequence, compiled as a build compiles the shipped font (`compiled`) from the copies of the glyph files that the read-back cases' `full` base is compiled from (`make_readback_fixtures.GLYPH_ROOT`), but from all that they hold: Regular and Bold kern Latin letters by rules of their own here and alike there."""
    return compiled(
        kerned_spec(variation=True),
        tmp_path_factory.mktemp("senior-full"),
        "Senior-Regular.otf",
        whole=True,
        root=make_readback_fixtures.GLYPH_ROOT,
    )


def _glyph_file_records(root: Path) -> dict[str, dict]:
    """The records of every glyph file but the registry under the checkout `root`'s glyph_data/, read here and not from the compile's list of them, each under the name its glyph takes in a proportional font, and one for each letter and mark of `letters_with_marks` that no composite draws, or is typed with, and that the letter has an anchor for."""
    directory = root / "glyph_data"
    documents = [
        yaml.safe_load(path.read_text())
        for path in sorted(directory.glob("*.yaml"))
        if path.name != spec_load.DEFAULT_REGISTRY_PATH.name
    ]
    records = {
        key.replace(".prop", ""): record or {}
        for document in documents
        for key, record in (document.get("glyphs") or {}).items()
    }
    (lists,) = [document["letters_with_marks"] for document in documents if "letters_with_marks" in document]
    # An accent is drawn as a mark where its bitmap is an alias of the mark's.
    drawn = {
        (record["base"], side, id(records[record[side]]["bitmap"]))
        for record in records.values()
        for side in ("top", "bottom")
        if side in record and "kerns_as" not in records[record["base"].replace(".prop", "")]
    }
    for letter, mark in itertools.product(lists["letters"], lists["marks"]):
        side = "bottom" if records[mark]["y_offset"] < 0 else "top"
        name = f"{letter}_{mark}"
        if f"{side}_mark_y" not in records[letter] or name in lists["except"]:
            continue
        if name not in records and (letter, side, id(records[mark]["bitmap"])) not in drawn:
            records[name] = {"base": letter, side: mark}
    return records


def _gpos(path):
    """The GPOS of the font at `path`, as fontTools holds one."""
    from fontTools.ttLib import TTFont

    return TTFont(str(path), lazy=False)["GPOS"]


def _with_gpos(source, target, change) -> None:
    """Write the font at `source` to `target` with the GPOS that `change` makes of its own."""
    from fontTools.ttLib import TTFont

    font = TTFont(str(source), recalcTimestamp=False)
    font["GPOS"] = change(font["GPOS"])
    font.save(str(target))


class TestTheFullFont:
    """The mini fixture compiled as the shipped font: the Latin features the plan does not own, the namer dot's mid-word row and the lowering row after a ZWNJ that comes with it, a variation sequence, and Bold."""

    def test_the_full_font_reads_back_clean_through_the_binary_with_bold_and_the_sidecar(self, full):
        """The full font, Bold beside it, reads back clean against the plan the binary emitted for it with its variation sequence and against the build's intent, every glyph of the font among it and the Latin marks and bases classed, all of them the ones minted and the ones the glyph files hold, and the binary's coverage check holds a sidecar to its glyph order: one that names every rune glyph passes, and one that misses a rune glyph and names a glyph the font lacks is answered with both."""
        from fontTools.ttLib import TTFont

        order = TTFont(str(full.font)).getGlyphOrder()
        # `full` is compiled from the copies of the glyph files under `make_readback_fixtures.GLYPH_ROOT`, so the glyphs and classes it holds are those of the copies.
        records = _glyph_file_records(make_readback_fixtures.GLYPH_ROOT)
        # An accented letter with no anchor of its own holds a mark by its base's, but for a letter and its mark, which no other mark follows.
        classes = {
            name: 3 if record.get("is_mark") else 1
            for name, record in records.items()
            if {"is_mark", "top_mark_y", "bottom_mark_y"}
            & (record.keys() | records.get(record.get("base", "").replace(".prop", ""), {}).keys())
            and not any(
                "is_mark" in records.get(record.get(part, ""), {}) for part in ("top", "bottom", "typed_with")
            )
        }
        held = _held(full.font)
        assert held.glyphs == full.minted | records.keys() | BOUNDARIES
        assert held.classes == classes
        runes = full.runes
        glyphs = [name for name in order if name.split(".", 1)[0] in runes]
        covering = json.dumps({"format": "ams-glyph-facts/1", "glyphs": {name: {} for name in glyphs}})
        answer = _read_back(
            full.font,
            full.plan_text,
            bold=full.bold,
            variation_sequences=full.variation_sequences,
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
        # Regular and Bold kern Latin letters by rules of their own.
        assert 0 < checked["latin"]["kern_pairs"] < checked["bold"]["kern_pairs"]
        assert answer.coverage is None
        short = json.dumps({"glyphs": {name: {} for name in glyphs[1:]} | {"qsGone": {}}})
        answer = _read_back(full.font, full.plan_text, coverage=(short, runes))
        assert answer.coverage == (
            f"the glyph-facts sidecar does not cover the font: no facts for 1 rune glyph(s) of the font, {[glyphs[0]]}; facts for 1 glyph(s) the font lacks, ['qsGone']"
        )

    def test_a_weight_with_the_other_ones_kerning_is_told(self, full, tmp_path):
        """Each weight's GPOS is held to the glyph files' rules for that weight and to where its joins leave a letter, so neither passes with the other's."""
        swapped = tmp_path / "swapped.otf"
        # Regular's own checks refuse the joins and the room of the namer dot that Bold's GPOS has.
        for given, taken, stage, others in (
            (full.bold, full.font, "bold: Latin kern: ", ("bold: cursive y",)),
            (full.font, full.bold, "Latin kern: ", ("cursive y", "foreign lookups: ")),
        ):
            _with_gpos(given, swapped, lambda _own, other=taken: _gpos(other))
            fonts = (full.font, swapped) if given == full.bold else (swapped, full.bold)
            report = _read_back(
                fonts[0],
                full.plan_text,
                bold=fonts[1],
                variation_sequences=full.variation_sequences,
                intent_sources=full.sources,
            ).report
            lines = report["divergences"]
            of_rules = [line for line in lines if line.startswith(stage)]
            beside = [line for line in lines if line not in of_rules]
            assert of_rules and len(lines) == report["divergence_count"], lines
            assert all(any(line.startswith(start) for line in beside) for start in others), lines
            assert all(line.startswith(others) for line in beside), lines
            assert report["checked"]["intent_divergences"] == len(of_rules)

    @pytest.mark.parametrize(
        ("kind", "place", "stage", "intended"),
        [
            (1, -1, "bold: kern (", False),
            (1, 0, "bold: Latin kern: ", True),
            (4, 0, "bold: mark: ", True),
        ],
    )
    def test_a_bold_whose_own_gpos_parts_from_the_build_is_told(
        self, full, tmp_path, kind, place, stage, intended
    ):
        """Bold's GPOS is not Regular's, so read-back holds it to the plan and the glyph files itself: a Bold with one Quikscript kern value moved, one of those that space two Latin letters before an accent, or one accent's place on a letter, does not pass. The Latin lookups come before the Quikscript ones."""

        def move(gpos):
            subtable = [
                getattr(subtable, "ExtSubTable", subtable)
                for lookup in gpos.table.LookupList.Lookup
                for subtable in lookup.SubTable
                if getattr(subtable, "ExtSubTable", subtable).LookupType == kind
            ][place]
            if kind == 1:
                value = subtable.Value if subtable.Format == 1 else subtable.Value[0]
                value.XAdvance += 50
            else:
                subtable.BaseArray.BaseRecord[0].BaseAnchor[0].XCoordinate += 50
            return gpos

        moved = tmp_path / "Senior-Bold.otf"
        _with_gpos(full.bold, moved, move)
        report = _read_back(
            full.font,
            full.plan_text,
            bold=moved,
            variation_sequences=full.variation_sequences,
            intent_sources=full.sources,
        ).report
        lines = report["divergences"]
        assert lines and all(line.startswith(stage) for line in lines), lines
        assert report["checked"]["intent_divergences"] == (len(lines) if intended else 0)

    def test_an_accent_that_sits_elsewhere_on_another_is_told(self, full, tmp_path):
        """Read-back holds each place of one accent on another to what the glyph files give, and tells a font that has one elsewhere or none at all."""
        from fontTools.ttLib import TTFont

        def told(change) -> list[str]:
            font = TTFont(str(full.font))
            change(font["GPOS"].table)
            font.save(tmp_path / "changed.otf")
            answer = _read_back(tmp_path / "changed.otf", full.plan_text, intent_sources=full.sources)
            return [line for line in answer.report["divergences"] if line.startswith("mkmk: ")]

        def raise_one(gpos):
            firsts = [lookup.SubTable[0] for lookup in gpos.LookupList.Lookup]
            firsts = [getattr(subtable, "ExtSubTable", subtable) for subtable in firsts]
            (stacked,) = [subtable for subtable in firsts if subtable.LookupType == 6]
            place = stacked.Mark2Coverage.glyphs.index("uni0307")
            stacked.Mark2Array.Mark2Record[place].Mark2Anchor[0].YCoordinate += 50

        def drop(gpos):
            for record in gpos.FeatureList.FeatureRecord:
                if record.FeatureTag == "mkmk":
                    record.Feature.LookupListIndex, record.Feature.LookupCount = [], 0

        assert not told(lambda gpos: None)
        (line,) = told(raise_one)
        assert (
            "attaches to 1 mark(s), such as uni0307 with its anchor" in line
            and "where the glyph files put" in line
        )
        lines = told(drop)
        assert len(lines) == 10 and all("does not attach to 10 mark(s)" in line for line in lines)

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
