"""Tests for `engine/pipeline/compile_exec.py`, the boundary to the build binary's font compile (`engine/build-blood/compile.blood`), and for the fonts it compiles, through the binary: the request and the answer, a refusal raised as `FontCompileError`; the mini font, six glyphs of four mini-spec letters and a hand-written settlement lookup, shaped and classified; and the full font, the checked-in runes' raw glyphs and variation glyphs with the namer dot pair and the glyph files, held to Junior, which `build_family` compiles from the same glyph files, and Bold held to Regular through read-back. What the compile writes table by table is the build package's own tests' (`engine/build-blood/kept_answers_tests.blood`, `engine/build-blood/compile_tests.blood` and the tests of its compile modules)."""

import json
from types import SimpleNamespace
from typing import Any

import pytest

from engine.pipeline import (
    build_exec,
    build_family,
    compile_exec,
    fixtures,
    geometry,
    glyph_chain_exec,
    minting,
    readback_exec,
)
from engine.pipeline.fixtures import mini_spec
from engine.pipeline.model import CellId, CellPlan, GlyphRecord
from engine.pipeline.spec_load import load_default_spec

NAME_IDS = (0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14, 19)
LAYOUT_TABLES = ("GDEF", "GSUB", "GPOS")
# Rune feature code that substitutes nothing, so both builds carry a GSUB the Latin features are compiled ahead of.
NOOP_CODE = [
    {
        "lookup": "t_noop",
        "statements": [{"chain": "sub", "before": [], "at": [["qsPea"]], "after": ["qsTea"], "by": "qsPea"}],
    },
    {"feature": "calt", "statements": [{"use": "t_noop"}]},
]


def _cursive(glyph: str, entry: list[int] | None, exit: list[int] | None) -> dict[str, Any]:
    return {"cursive": glyph, "entry": entry, "exit": exit}


@pytest.fixture(scope="module")
def inputs():
    spec = mini_spec()
    cells = [
        CellId("qsIt", "sole", None, None, ()),
        CellId("qsIt", "sole", None, "baseline", ()),
        CellId("qsMay", "loop", None, "x-height", ()),
        CellId("qsMay", "loop", "baseline", "x-height", ()),
        CellId("qsPea", "full", "y6", None, ()),
    ]
    glyphs = {cell: geometry.realize(spec, CellPlan(cell=cell)) for cell in cells}
    tea_half = CellId("qsTea", "half", None, "x-height", ())
    glyphs[tea_half] = geometry.realize(spec, CellPlan(cell=tea_half, entry_curs_only=(0, 8)))
    names = {cell: record.name for cell, record in glyphs.items()}
    settle = [
        {"chain": "sub", "before": [], "at": [["qsIt"]], "after": ["qsMay"], "by": names[cells[1]]},
        {"chain": "sub", "before": [names[cells[1]]], "at": [["qsMay"]], "after": [], "by": names[cells[3]]},
    ]
    cursive = {
        "t_y0": [_cursive(names[cells[1]], None, [100, 0]), _cursive(names[cells[3]], [50, 0], None)],
        "t_y5": [
            _cursive("qsMay", None, [300, 250]),
            _cursive(names[cells[3]], None, [300, 250]),
            _cursive(names[tea_half], None, [100, 250]),
        ],
        "t_y6": [_cursive(names[cells[4]], [50, 300], None)],
        "t_y8": [_cursive(names[tea_half], [50, 400], None)],
    }
    code = [
        {"lookup": "t_settle", "statements": settle},
        {"feature": "calt", "statements": [{"use": "t_settle"}]},
        {
            "feature": "curs",
            "statements": [{"lookup": name, "statements": rules} for name, rules in cursive.items()],
        },
    ]
    return glyphs, code, names


@pytest.fixture(scope="module")
def built(inputs, tmp_path_factory):
    glyphs, code, names = inputs
    out_path = tmp_path_factory.mktemp("senior-font") / "SeniorTest.otf"
    compile_exec.build_font(glyphs, code, out_path)
    return out_path, names


class TestBuildMiniFont:
    def test_the_font_exists_alone(self, built):
        out_path, _names = built
        assert out_path.exists()
        assert [path.name for path in out_path.parent.iterdir()] == [out_path.name]

    def test_shaping_matches_the_settlement_rules(self, built):
        out_path, names = built
        from engine.test_shaper import Shaper

        shaper = Shaper(out_path)
        shaped = shaper.shape(chr(0xE670) + chr(0xE665), frozenset())
        got = [glyph["name"] for glyph in shaped]
        assert got == [
            names[CellId("qsIt", "sole", None, "baseline", ())],
            names[CellId("qsMay", "loop", "baseline", "x-height", ())],
        ]

    def test_curs_anchors_close_the_junction(self, built):
        """·It·May joins at the baseline: of the cursive lookups the `curs` feature names, exactly one holds both ·It's exit anchor and ·May's entry anchor, and both are at y 0."""
        out_path, _names = built
        from fontTools.ttLib import TTFont

        from engine.test_shaper import Shaper

        left, right = [
            glyph["name"] for glyph in Shaper(out_path).shape(chr(0xE670) + chr(0xE665), frozenset())
        ]
        gpos = TTFont(str(out_path))["GPOS"].table
        indices = {
            index
            for record in gpos.FeatureList.FeatureRecord
            if record.FeatureTag == "curs"
            for index in record.Feature.LookupListIndex
        }
        joined = []
        for index in sorted(indices):
            exits, entries = {}, {}
            for subtable in gpos.LookupList.Lookup[index].SubTable:
                subtable = getattr(subtable, "ExtSubTable", subtable)
                for glyph, record in zip(subtable.Coverage.glyphs, subtable.EntryExitRecord):
                    if record.ExitAnchor is not None:
                        exits[glyph] = record.ExitAnchor.YCoordinate
                    if record.EntryAnchor is not None:
                        entries[glyph] = record.EntryAnchor.YCoordinate
            if left in exits and right in entries:
                joined.append((exits[left], entries[right]))
        assert joined == [(0, 0)]


class TestTheBoundary:
    def test_a_request_names_its_fields_as_compile_rs_specifies(self, tmp_path):
        records = [GlyphRecord(name="qsPea", bitmap=("#",), y_offset=2, advance_width=None)]
        request = compile_exec.request_document(
            "senior",
            compile_exec.glyph_entries(records),
            variation_sequences={0xFE00: {0xE652: "qsTea.half", 0xE650: "qsPea"}},
            glyph_files=None,
            glyph_names=tmp_path / "names.yaml",
            layout=compile_exec.compiled_layout(tmp_path / "q.json"),
            regular=tmp_path / "R.otf",
            bold=None,
        )
        assert request == {
            "format": compile_exec.REQUEST_FORMAT,
            "variant": "senior",
            "glyphs": [{"name": "qsPea", "bitmap": ["#"], "y_offset": 2, "advance_width": None}],
            "variation_sequences": [[0xFE00, [[0xE650, "qsPea"], [0xE652, "qsTea.half"]]]],
            "glyph_files": None,
            "glyph_names": str(tmp_path / "names.yaml"),
            "layout": {"compile": {"features": str(tmp_path / "q.json")}},
            "outputs": {"regular": str(tmp_path / "R.otf"), "bold": None},
        }
        assert compile_exec.departure_layout(tmp_path) == {
            "departure": str(tmp_path / "reference" / "DepartureMono-Regular.otf")
        }
        assert compile_exec.kern_request([tmp_path / "s.otf"], [tmp_path / "o.otf"], None) == {
            "format": compile_exec.KERN_REQUEST_FORMAT,
            "fonts": {
                "regular": {"source": str(tmp_path / "s.otf"), "output": str(tmp_path / "o.otf")},
                "bold": None,
            },
            "kern": None,
        }
        given = [compile_exec.kern_request([], [], kern)["kern"] for kern in (tmp_path / "k.json", {"a": 1})]
        assert given == [str(tmp_path / "k.json"), {"a": 1}]
        parts = {"junior": {"letters": []}}
        assert compile_exec.compiled_layout(parts) == {"compile": {"features": parts}}
        assert compile_exec.compiled_layout(None) == {"compile": {"features": None}}

    def test_a_refused_request_raises_with_the_binary_s_message_and_writes_nothing(self, tmp_path):
        records = {0: GlyphRecord(name="qsPea", bitmap=("#####",) * 6)}
        out = tmp_path / "Senior-Regular.otf"
        with pytest.raises(compile_exec.FontCompileError) as refused:
            code = [{"feature": "calt", "statements": [{"sub": ["qsMissing"], "by": "qsPea"}]}]
            compile_exec.build_font(records, code, out)
        assert "qsMissing" in str(refused.value) and not str(refused.value).startswith("ams-build")
        assert not out.exists()

    def test_an_answer_outside_the_specification_is_refused(self):
        with pytest.raises(build_exec.RunError, match="not what compile.blood specifies"):
            compile_exec.decode_answer(b'{"format": "ams-compile/1", "fonts": []}\n{}\n')
        with pytest.raises(build_exec.RunError, match="not what compile.blood specifies"):
            compile_exec.decode_answer(b'{"format": "ams-compile/2", "fonts": []}\n')
        assert compile_exec.decode_answer(
            b'{"format": "ams-compile/1", "fonts": []}\n'
        ) == compile_exec.Compiled(())

    def test_glyph_files_the_compile_refuses_raise_with_the_file_named(self, tmp_path):
        records = {0: GlyphRecord(name="qsPea", bitmap=("#####",) * 6)}
        metadata = (compile_exec.REPO_ROOT / "glyph_data" / "metadata.yaml").read_text()
        cases = [
            ("glyph_families:\n  qsPea: {mono: {bitmap: []}}\n", "glyph_families"),
            (
                "kerning:\n  he-before-a:\n    left_family: [qsHe]\n    right: [a]\n    value: -1\n",
                "he-before-a",
            ),
            (
                "glyphs:\n  a.prop: {bitmap: ['#']}\n  notaname.prop: {bitmap: ['#']}\n  notaname.alt: {bitmap: ['#']}\n",
                "the glyph names notaname.prop, notaname.alt reach no code point",
            ),
        ]
        for index, (text, phrase) in enumerate(cases):
            directory = tmp_path / str(index)
            directory.mkdir()
            (directory / "metadata.yaml").write_text(metadata)
            (directory / "extra.yaml").write_text(text)
            with pytest.raises(compile_exec.FontCompileError, match=phrase):
                compile_exec.build_font(
                    records,
                    None,
                    directory / "Senior-Regular.otf",
                    glyph_files=[directory / "extra.yaml", directory / "metadata.yaml"],
                )

    def test_glyph_names_that_reach_a_code_point_compile(self, tmp_path):
        names = [
            "a.prop",
            "aacute.prop",
            "uni00E9.prop",
            "u1F310.prop",
            "periodcentered.lowered.prop",
            "U.prop.narrow",
        ]
        (tmp_path / "metadata.yaml").write_text(
            (compile_exec.REPO_ROOT / "glyph_data" / "metadata.yaml").read_text()
        )
        (tmp_path / "extra.yaml").write_text(
            "glyphs:\n" + "".join(f"  {name}: {{bitmap: ['#']}}\n" for name in names)
        )
        font = compile_exec.build_font(
            {0: GlyphRecord(name="qsPea", bitmap=("#####",) * 6)},
            None,
            tmp_path / "Senior-Regular.otf",
            glyph_files=[tmp_path / "extra.yaml", tmp_path / "metadata.yaml"],
        )
        order = _open(font).getGlyphOrder()
        assert {"a", "aacute", "uni00E9", "u1F310", "periodcentered.lowered", "U.narrow"} <= set(order)

    def test_the_registry_beside_the_glyph_files_is_not_one_of_them(self, tmp_path):
        """The registry sits in glyph_data/ beside the glyph files and carries none of a glyph file's top-level keys, so the font compile's file list (`font_sources.font_data_paths`) leaves it out by name."""
        from engine.pipeline import fingerprint, spec_load

        glyph_data = tmp_path / "glyph_data"
        glyph_data.mkdir()
        (glyph_data / "script.yaml").write_text(spec_load.DEFAULT_REGISTRY_PATH.read_text(encoding="utf-8"))
        (glyph_data / "latin_letters.yaml").write_text("glyphs:\n  a: {bitmap: ['#']}\n")
        assert fingerprint.registry_path(tmp_path) == glyph_data / spec_load.DEFAULT_REGISTRY_PATH.name
        assert compile_exec.font_data(tmp_path)[0] == [glyph_data / "latin_letters.yaml"]


def _open(path) -> Any:
    from fontTools.ttLib import TTFont

    return TTFont(str(path))


def _rune_owned(name: str) -> bool:
    """A glyph whose drawing or advance Senior's compile owns: the rune glyphs, and every glyph whose name carries the `qs` or `uniE6` prefix, whose advance the Senior tightening trims, the angle parentheses among them."""
    return name.startswith(("qs", "uniE6"))


def _drawing(font, name):
    from fontTools.pens.recordingPen import DecomposingRecordingPen

    glyph_set = font.getGlyphSet()
    pen = DecomposingRecordingPen(glyph_set)
    glyph_set[name].draw(pen)
    return tuple(pen.value), font["hmtx"][name]


# A plan that plans nothing, for holding a Bold to its Regular through the build binary's read-back, whose Bold check needs no plan.
EMPTY_PLAN = (
    json.dumps(
        {
            "format": readback_exec.PLAN_FORMAT,
            "classes": [],
            "gsub": {
                "rule_count": 0,
                "marker_glyphs": {},
                "locked_glyphs": {},
                "named_glyphs": [],
                "ss10_input": {},
                "formation_guarded_rows": [],
                "formation_plain": [],
                "marker_lines": {},
                "settle_rules": [],
                "namer_dot_stage": None,
                "namer_midword": [],
                "calt_stages": [],
                "cosmetic_lines": {},
            },
            "cursive": [],
            "kern": [],
            "labels": {},
        },
        separators=(",", ":"),
    )
    + "\n"
)


def _bold_check(regular, bold) -> tuple[list[str], dict]:
    """The build binary's check of `bold` against `regular` (`verify_bold` in engine/build-blood/readback_bold.blood): its divergences and the report's `bold` counts. The plan plans nothing, so the report's other lines are about the plan, and none of them is Bold's."""
    report = readback_exec.verify(regular, EMPTY_PLAN.encode(), bold=bold).report
    assert not any(
        line.startswith("\u2026 and ") for line in report["divergences"]
    ), "the report lists every divergence"
    return [line for line in report["divergences"] if line.startswith("bold: ")], report["checked"]["bold"]


def _cmap14_sequences(font) -> dict[int, dict[int, str]]:
    """The non-default variation sequences of the font's cmap format-14 subtables, by selector."""
    sequences: dict[int, dict[int, str]] = {}
    for subtable in font["cmap"].tables:
        if subtable.format == 14:
            for selector, entries in subtable.uvsDict.items():
                for base, glyph in entries:
                    if glyph is not None:
                        sequences.setdefault(selector, {})[base] = glyph
    return sequences


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """The checked-in runes' raw glyphs, the glyphs their variation sequences select, and the namer dot pair, compiled twice over rune feature code that substitutes nothing: once with the glyph files and Bold beside it, and once without, as the tests' mini fonts are. Junior Regular, which `build_family` builds from the same glyph files, is built beside them."""
    spec = load_default_spec()
    bare, _copies, _ss10 = minting.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, {})
    glyphs = {**bare, **variation.glyphs, **glyph_chain_exec.namer_dot_glyphs()}
    directory = tmp_path_factory.mktemp("full-font")
    regular = compile_exec.build_font(
        glyphs,
        NOOP_CODE,
        directory / "Senior-Regular.otf",
        glyph_files=compile_exec.font_data()[0],
        variation_sequences=variation.sequences,
        bold_path=directory / "Senior-Bold.otf",
    )
    mini = compile_exec.build_font(glyphs, NOOP_CODE, directory / "Mini.otf")
    junior = build_family.build_mono_and_junior(directory, ("junior",))[0]
    return SimpleNamespace(
        spec=spec,
        glyphs=glyphs,
        variation=variation,
        regular=regular,
        bold=directory / "Senior-Bold.otf",
        mini=mini,
        junior=junior,
    )


class TestTheFullFont:
    def test_the_cmap_is_juniors(self, full):
        """Every code point Junior maps, and no other: each letter's and each glyph file's."""
        assert set(_open(full.regular).getBestCmap()) == set(_open(full.junior).getBestCmap())

    def test_every_glyph_the_runes_do_not_draw_is_juniors(self, full):
        """The Latin, numeral, punctuation, symbol and Shavian glyphs, `space`, `uni200C` and the namer dot pair draw with the outline, advance and side bearing Junior gives them, and the angle parentheses with Junior's outline less the pixel the Senior tightening trims from their advance."""
        junior, built = _open(full.junior), _open(full.regular)
        names = {name for name in built.getGlyphOrder() if not _rune_owned(name)}
        assert names == {name for name in junior.getGlyphOrder() if not _rune_owned(name)}
        assert [name for name in sorted(names) if _drawing(built, name) != _drawing(junior, name)] == []
        assert built["hmtx"]["space"][0] == 4 * fixtures.PIXEL
        for name in ("qsAngleParenLeft", "qsAngleParenRight"):
            (outline, (advance, side)), (junior_outline, (junior_advance, junior_side)) = (
                _drawing(built, name),
                _drawing(junior, name),
            )
            assert (outline, advance, side) == (junior_outline, junior_advance - fixtures.PIXEL, junior_side)

    def test_the_name_table_is_juniors_under_seniors_name(self, full):
        junior, built = _open(full.junior), _open(full.regular)
        assert {i: built["name"].getDebugName(i) for i in NAME_IDS} == {
            i: (junior["name"].getDebugName(i) or "").replace("Junior", "Senior") for i in NAME_IDS
        }

    def test_the_latin_features_come_ahead_of_the_rune_features(self, full):
        """`ccmp`, `kern`, `mark` and `mkmk` come from glyph_data/, compiled ahead of the rune feature code, so their lookups take the first places in each lookup list."""
        font = _open(full.regular)
        features = {
            tag: {
                record.FeatureTag: list(record.Feature.LookupListIndex)
                for record in font[tag].table.FeatureList.FeatureRecord
            }
            for tag in ("GSUB", "GPOS")
        }
        assert set(features["GSUB"]) == {"calt", "ccmp"}
        assert set(features["GPOS"]) == {"kern", "mark", "mkmk"}
        assert max(features["GSUB"]["ccmp"]) < min(features["GSUB"]["calt"])

    def test_the_senior_tightening_is_the_mini_fonts(self, full):
        """Each rune glyph advances as it does in a font without the non-Quikscript part, so the one pixel the Senior build trims from a `qs` glyph's advance comes off the same way in both."""
        built, mini = _open(full.regular), _open(full.mini)
        runes = [name for name in mini.getGlyphOrder() if name.startswith("qs")]
        assert runes
        assert [name for name in runes if built["hmtx"][name] != mini["hmtx"][name]] == []

    def test_the_midword_glyphs_are_the_latin_letters_and_digits(self):
        midword = set(fixtures.midword_glyphs())
        assert {"a", "Z", "zero", "nine", "aacute", "oslash"} <= midword
        assert not midword & {"qsPea", "periodcentered", "space", "uni200C", "hyphen", "u10450"}

    def test_bold_shares_regulars_layout_but_its_kerning_and_overstrikes_its_outlines(self, full):
        """Bold's GPOS is its own, since Latin kern rules of the glyph files name a weight, and read-back tells that where it knows no glyph files (engine/test_mini_fonts.py holds it to them). Every other table of the layout is Regular's."""
        divergences, checked = _bold_check(full.regular, full.bold)
        assert divergences == ["bold: Bold's GPOS is not byte for byte Regular's"]
        regular, bold = _open(full.regular), _open(full.bold)
        inked = [name for name in regular.getGlyphOrder() if _drawing(regular, name)[0]]
        assert checked["overstruck"] == len(inked) > 400
        assert [tag for tag in LAYOUT_TABLES if regular.reader[tag] != bold.reader[tag]] == ["GPOS"]
        assert regular["OS/2"].usMaxContext == bold["OS/2"].usMaxContext
        assert (regular["OS/2"].fsSelection, bold["OS/2"].fsSelection) == (0x1C0, 0x1A0)
        assert bold["name"].getDebugName(6) == "AbbotsMortonSpaceportSansSenior-Bold"

    def test_bold_s_check_finds_an_outline_that_is_not_overstruck(self, full, tmp_path):
        """A Bold whose ·Pea is drawn as Regular's fails read-back's Bold check (`verify_bold` in engine/build-blood/readback_bold.blood), as does one whose GSUB differs from Regular's by a byte."""
        regular = _open(full.regular)
        bold = _open(full.bold)
        source = regular["CFF "].cff.topDictIndex[0].CharStrings["qsPea"]
        source.decompile()
        target = bold["CFF "].cff.topDictIndex[0].CharStrings["qsPea"]
        target.program = list(source.program)
        target.bytecode = None
        bold["GSUB"].table.LookupList.Lookup[0].LookupFlag = 8
        corrupted = tmp_path / "Senior-Bold.otf"
        bold.save(str(corrupted))
        divergences, _checked = _bold_check(full.regular, corrupted)
        assert "bold: Bold's GSUB is not byte for byte Regular's" in divergences
        assert "bold: Bold's qsPea is not Regular's outline widened 25 units to the right" in divergences

    def test_the_variation_sequences_reach_both_cmaps(self, full):
        for path in (full.regular, full.bold):
            assert _cmap14_sequences(_open(path)) == full.variation.sequences


class TestTheVariationGlyphs:
    """`fixtures.mint_variation_glyphs` over the checked-in registry and runes."""

    def test_each_sequence_selects_its_stance_unjoined_and_anchorless(self, full):
        drawn = {(row["rune"], row["stance"]): row["drawn"] for row in full.variation.report}
        assert drawn[("qsNo", "flipped")] == "unjoined cell"
        assert drawn[("qsTea", "half")] == "unjoined cell"
        # ·Utter's alternate requires an exit, so it has no unjoined cell, and the sequence takes its base drawing.
        assert drawn[("qsUtter", "alternate")] == "base drawing"
        for cell, record in full.variation.glyphs.items():
            assert (cell.entry, cell.exit, cell.adjustments) == (None, None, ())
            assert (record.entry, record.exit, record.entry_curs_only) == (None, None, None)
        names = {name for mapping in full.variation.sequences.values() for name in mapping.values()}
        assert names == {record.name for record in full.variation.glyphs.values()}
        assert full.variation.sequences[0xFE00][0xE67A] == "qsUtter.alternate"

    def test_a_sequence_whose_cell_settlement_reaches_names_the_settled_glyph(self, full):
        cell = CellId("qsNo", "flipped", None, None, ())
        settled = GlyphRecord(name="qsNo.flipped", bitmap=())
        variation = fixtures.mint_variation_glyphs(full.spec, {cell: settled})
        assert cell not in variation.glyphs
        assert variation.sequences[0xFE00][0xE666] == "qsNo.flipped"
        assert {row["drawn"] for row in variation.report if row["rune"] == "qsNo"} == {"settled cell"}

    def test_only_the_named_font_carries_a_selector(self, full):
        junior = fixtures.mint_variation_glyphs(full.spec, {}, font="junior")
        assert set(junior.sequences) == {0xFE00}


class TestSweepBinaryShapes:
    """`ams-sweep` links the HarfBuzz the uharfbuzz wheel bundles and shapes as `Shaper.shape` does, over the mini font: every text of up to three symbols, with `kern` on and off."""

    def test_the_binary_links_the_harfbuzz_uharfbuzz_bundles(self):
        import uharfbuzz

        from engine.tools import sweep_exec

        bundled = uharfbuzz.version_string()  # pyright: ignore[reportAttributeAccessIssue]
        assert sweep_exec.harfbuzz_version() == bundled

    @pytest.mark.parametrize("kern", [True, False])
    def test_every_short_text_shapes_as_the_python_shaper_shapes_it(self, built, kern):
        import itertools

        from engine.test_shaper import Shaper
        from engine.tools import sweep_exec

        out_path, _names = built
        alphabet = [chr(0xE670), chr(0xE665), chr(0xE650), chr(0xE652), " ", "\u200c"]
        texts = [
            "".join(combo) for length in (1, 2, 3) for combo in itertools.product(alphabet, repeat=length)
        ]
        shaper = Shaper(out_path)
        want = [
            [
                (glyph["gid"], glyph["cluster"], glyph["x_advance"], glyph["x_offset"], glyph["y_offset"])
                for glyph in shaper.shape(text, frozenset(), kern)
            ]
            for text in texts
        ]
        got = [[tuple(slot) for slot in slots] for slots in sweep_exec.shape(out_path, texts, kern=kern)]
        assert got == want

    def test_a_feature_reaches_the_shaper(self, built):
        """A feature the font does not define changes nothing, and one HarfBuzz cannot read as a tag is the binary's error, not a silent no-op."""
        from engine.tools import sweep_binary, sweep_exec

        out_path, _names = built
        text = chr(0xE670) + chr(0xE665)
        assert sweep_exec.shape(out_path, [text], features={"ss03"}) == sweep_exec.shape(out_path, [text])
        with pytest.raises(sweep_binary.SweepRunError, match="cannot read the feature tag"):
            sweep_exec.shape(out_path, [text], features={"="})
