"""Integration tests for `compile_font.build_font`. The mini font: six glyphs of four mini-spec letters and a hand-written settlement lookup compiled through `font_assembly.build_font`'s `quikscript_fea=` path, then shaped and classified. The full font: the checked-in runes' raw glyphs and variation glyphs compiled with the non-Quikscript part (`compile_font.load_font_sources`), then compared glyph for glyph with the Junior `build_family` builds from the same glyph files, and its Bold with its Regular."""

import json
import re
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from engine.pipeline import (
    build_family,
    compile_font,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    geometry,
    kernel_exec,
    pack_gsub,
    readback_exec,
    run_build,
)
from engine.pipeline.fixtures import mini_spec
from engine.pipeline.model import CellId, CellPlan, GlyphRecord
from engine.pipeline.spec_load import load_default_spec
from engine.tools import console

NAME_IDS = (0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14, 19)
# A rune FEA that substitutes nothing, so both builds carry a GSUB the Latin features are written ahead of.
NOOP_FEA = "lookup t_noop {\n    sub qsPea' qsTea by qsPea;\n} t_noop;\nfeature calt {\n    lookup t_noop;\n} calt;\n"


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
    fea = (
        "lookup t_settle {\n"
        f"    sub qsIt' qsMay by {names[cells[1]]};\n"
        f"    sub {names[cells[1]]} qsMay' by {names[cells[3]]};\n"
        "} t_settle;\n"
        "feature calt {\n    lookup t_settle;\n} calt;\n" + emit_gpos.emit_gpos(glyphs, spec=spec)
    )
    return glyphs, fea, names


@pytest.fixture(scope="module")
def built(inputs, tmp_path_factory):
    glyphs, fea, names = inputs
    out_path = tmp_path_factory.mktemp("senior-font") / "SeniorTest.otf"
    compile_font.build_font(glyphs, fea, out_path)
    return out_path, names


def _oversize_group(font):
    """A format-2 chained-context subtable whose rule tables pass `compile_font.GROUP_RULE_BYTES_LIMIT`: `GROUP_RULE_BYTES_LIMIT // 8` copies of one rule of fourteen bytes (four counts, one lookahead class and one SubstLookupRecord)."""
    group = pack_gsub._Group()
    group.add(
        pack_gsub.LogicalRule(
            backtrack=(),
            input=frozenset({"qsIt"}),
            lookahead=(frozenset({"qsMay"}),),
            records=((0, 0),),
        )
    )
    group.rules *= compile_font.GROUP_RULE_BYTES_LIMIT // 8
    order = {glyph: index for index, glyph in enumerate(font.getGlyphOrder())}
    return pack_gsub._format2_subtable(group, order)


class TestBuildMiniFont:
    def test_font_and_sidecars_exist(self, built):
        out_path, _names = built
        assert out_path.exists()
        assert out_path.with_suffix(".fea").exists()

    def test_shaping_matches_the_settlement_rules(self, built):
        out_path, names = built
        from engine.pipeline.shapers import Shaper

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

        from engine.pipeline.shapers import Shaper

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

    def test_a_group_over_the_limit_raises_before_the_save(self, inputs, tmp_path, monkeypatch):
        """A format-2 chained-context subtable whose rule tables pass `GROUP_RULE_BYTES_LIMIT` stops the build between the pack and `font.save`, where hb.repack would raise `RepackerError` and fontTools' fallback serializer would recompile GSUB for many minutes. The pack here is followed by a group over the limit (`_oversize_group`) in the font's first chained-context lookup."""
        from fontTools.ttLib import TTFont

        glyphs, fea, _names = inputs
        pack_font = pack_gsub.pack_font

        def pack_and_add_a_group(font, *args, **kwargs):
            packed = pack_font(font, *args, **kwargs)
            lookup = next(lookup for lookup in font["GSUB"].table.LookupList.Lookup if lookup.LookupType == 6)
            lookup.SubTable.append(_oversize_group(font))
            lookup.SubTableCount = len(lookup.SubTable)
            return packed

        def save(*_args, **_kwargs):
            raise AssertionError("the build reached font.save")

        monkeypatch.setattr(pack_gsub, "pack_font", pack_and_add_a_group)
        monkeypatch.setattr(TTFont, "save", save)
        out_path = tmp_path / "SeniorOversize.otf"
        with pytest.raises(compile_font.GroupTooLargeError, match="over the 64,000 bytes"):
            compile_font.build_font(glyphs, fea, out_path)
        assert not out_path.exists()

    def test_a_group_over_the_limit_in_a_nested_lookup_raises_before_the_save(self, tmp_path, monkeypatch):
        """The limit holds in the lookups the dispatch adds as in any other, since the build measures the LookupList once `pack_font` has appended the nested lookups to it. The font here is the mini spec's own build, whose settlement lookup is dispatched, and the pack is followed by an Extension-wrapped group over the limit (`_oversize_group`) in the last nested lookup, which the error names."""
        from fontTools.ttLib import TTFont

        spec = mini_spec()
        tables: dict[str, tuple] = {
            config: kernel_exec.build_tables(spec, conform.features_for_config(config))
            for config in ("default", "ss03")
        }
        cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
        bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
        curs_glyphs = {**cell_glyphs, **bare, **copies}
        plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
        fea = plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec)
        pack_font = pack_gsub.pack_font
        grown: dict[str, int] = {}

        def pack_and_add_a_group(font, *args, **kwargs):
            packed = pack_font(font, *args, **kwargs)
            (dispatched,) = packed["dispatched_lookups"]
            index = dispatched["nested_lookups"][-1]
            lookup = font["GSUB"].table.LookupList.Lookup[index]
            assert lookup.LookupType == 7
            lookup.SubTable.append(pack_gsub._extension(_oversize_group(font)))
            lookup.SubTableCount = len(lookup.SubTable)
            grown.update(lookup=index, subtable=len(lookup.SubTable) - 1)
            return packed

        def save(*_args, **_kwargs):
            raise AssertionError("the build reached font.save")

        monkeypatch.setattr(pack_gsub, "pack_font", pack_and_add_a_group)
        monkeypatch.setattr(TTFont, "save", save)
        out_path = tmp_path / "SeniorOversizeNested.otf"
        with pytest.raises(compile_font.GroupTooLargeError, match="over the 64,000 bytes") as raised:
            compile_font.build_font({**curs_glyphs, **run_build.namer_dot_glyphs()}, fea, out_path)
        assert str(raised.value).startswith(
            f"GSUB lookup {grown['lookup']} subtable {grown['subtable']} holds "
        )
        assert not out_path.exists()

    def test_another_threads_lines_reach_stdout_while_the_font_compiles(
        self, inputs, tmp_path, monkeypatch, capsys
    ):
        """run_build's table-only branch writes its `[t]` and `[phase]` lines from its own thread while the glyph chain compiles the font, and `console` resolves `sys.stdout` when each line is written, so such a line reaches stdout only while the compile leaves the process's stdout in place. The probe thread writes its line from inside the `font_assembly.build_font` call, which adds nothing of its own."""
        from engine.pipeline import font_assembly

        real_build_font = font_assembly.build_font

        def build_beside_a_thread(*args, **kwargs):
            thread = threading.Thread(target=console.timing, args=("probe", 0.0))
            thread.start()
            thread.join()
            return real_build_font(*args, **kwargs)

        monkeypatch.setattr(font_assembly, "build_font", build_beside_a_thread)
        glyphs, fea, _names = inputs
        compile_font.build_font(glyphs, fea, tmp_path / "SeniorProbe.otf")
        assert capsys.readouterr().out == "[t] probe 0.0s\n"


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


# A plan that plans nothing, for holding a Bold to its Regular through the build crate's read-back, whose Bold check needs no plan.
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
        },
        separators=(",", ":"),
    )
    + "\n"
)


def _bold_check(regular, bold) -> tuple[list[str], dict]:
    """The build crate's check of `bold` against `regular` (`verify_bold` in engine/build-rs/src/readback_bold.rs): its divergences and the report's `bold` counts. The plan plans nothing, so the report's other lines are about the plan, and none of them is Bold's."""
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
    """The checked-in runes' raw glyphs, the glyphs their variation sequences select, and the namer dot pair, compiled twice over a rune FEA that substitutes nothing: once with the non-Quikscript part and Bold beside it, and once without, as the tests' mini fonts are. Junior Regular, which `build_family` builds from the same glyph files, is built beside them."""
    spec = load_default_spec()
    bare, _copies, _ss10 = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, {})
    glyphs = {**bare, **variation.glyphs, **run_build.namer_dot_glyphs()}
    sources = compile_font.load_font_sources()
    directory = tmp_path_factory.mktemp("full-font")
    regular = compile_font.build_font(
        glyphs,
        NOOP_FEA,
        directory / "Senior-Regular.otf",
        sources=sources,
        variation_sequences=variation.sequences,
        bold_path=directory / "Senior-Bold.otf",
    )
    mini = compile_font.build_font(glyphs, NOOP_FEA, directory / "Mini.otf")
    junior = build_family.build_mono_and_junior(directory, ("junior",))[0]
    return SimpleNamespace(
        spec=spec,
        glyphs=glyphs,
        sources=sources,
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
        assert built["hmtx"]["space"][0] == 7 * emit_gpos.PIXEL
        for name in ("qsAngleParenLeft", "qsAngleParenRight"):
            (outline, (advance, side)), (junior_outline, (junior_advance, junior_side)) = (
                _drawing(built, name),
                _drawing(junior, name),
            )
            assert (outline, advance, side) == (junior_outline, junior_advance - emit_gpos.PIXEL, junior_side)

    def test_the_name_table_is_juniors_under_seniors_name(self, full):
        junior, built = _open(full.junior), _open(full.regular)
        assert {i: built["name"].getDebugName(i) for i in NAME_IDS} == {
            i: (junior["name"].getDebugName(i) or "").replace("Junior", "Senior") for i in NAME_IDS
        }

    def test_the_latin_features_come_ahead_of_the_rune_features(self, full):
        """`ccmp`, `kern` and `mark` come from glyph_data/, written ahead of the rune FEA, so their lookups take the first places in each lookup list."""
        font = _open(full.regular)
        features = {
            tag: {
                record.FeatureTag: list(record.Feature.LookupListIndex)
                for record in font[tag].table.FeatureList.FeatureRecord
            }
            for tag in ("GSUB", "GPOS")
        }
        assert set(features["GSUB"]) == {"calt", "ccmp"}
        assert set(features["GPOS"]) == {"kern", "mark"}
        assert max(features["GSUB"]["ccmp"]) < min(features["GSUB"]["calt"])
        assert "leave-space-for-j" in full.sources.kerning

    def test_a_kern_rule_that_names_a_rune_glyph_is_recognized(self):
        assert compile_font._names_a_rune({"left_family": ["qsHe"], "right_group": "noentry", "value": -3})
        assert compile_font._names_a_rune({"left": ["f"], "right": ["a", "qsPea"], "value": -1})
        assert not compile_font._names_a_rune({"right": ["j"], "value": -1})
        assert not compile_font._names_a_rune(
            {"left": ["f"], "right": ["a"], "except_left": ["qsPea"], "value": -1}
        )

    def test_the_senior_tightening_is_the_mini_fonts(self, full):
        """Each rune glyph advances as it does in a font without the non-Quikscript part, so the one pixel the Senior build trims from a `qs` glyph's advance comes off the same way in both."""
        built, mini = _open(full.regular), _open(full.mini)
        runes = [name for name in mini.getGlyphOrder() if name.startswith("qs")]
        assert runes
        assert [name for name in runes if built["hmtx"][name] != mini["hmtx"][name]] == []

    def test_the_midword_glyphs_are_the_latin_letters_and_digits(self, full):
        midword = set(full.sources.midword_glyphs())
        assert {"a", "Z", "zero", "nine", "aacute", "oslash"} <= midword
        assert not midword & {"qsPea", "periodcentered", "space", "uni200C", "hyphen", "u10450"}

    def test_bold_shares_regulars_layout_and_overstrikes_its_outlines(self, full):
        divergences, checked = _bold_check(full.regular, full.bold)
        assert divergences == []
        regular, bold = _open(full.regular), _open(full.bold)
        inked = [name for name in regular.getGlyphOrder() if _drawing(regular, name)[0]]
        assert checked["overstruck"] == len(inked) > 400
        assert {tag: regular.reader[tag] for tag in compile_font.LAYOUT_TABLES if tag in regular.reader} == {
            tag: bold.reader[tag] for tag in compile_font.LAYOUT_TABLES if tag in bold.reader
        }
        assert regular["OS/2"].usMaxContext == bold["OS/2"].usMaxContext
        assert (regular["OS/2"].fsSelection, bold["OS/2"].fsSelection) == (0x40, 0x20)
        assert bold["name"].getDebugName(6) == "AbbotsMortonSpaceportSansSenior-Bold"

    def test_bold_s_check_finds_an_outline_that_is_not_overstruck(self, full, tmp_path):
        """A Bold whose ·Pea is drawn as Regular's fails read-back's Bold check (`verify_bold` in engine/build-rs/src/readback_bold.rs), as does one whose GSUB differs from Regular's by a byte."""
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

    def test_a_font_source_with_a_key_no_build_reads_is_refused(self, tmp_path):
        (tmp_path / "glyph_data").mkdir()
        (tmp_path / "glyph_data" / "extra.yaml").write_text(
            "glyph_families:\n  qsPea: {mono: {bitmap: []}}\n"
        )
        with pytest.raises(compile_font.FontSourceError, match="glyph_families"):
            compile_font.load_font_sources(tmp_path)

    def test_a_latin_kern_rule_that_names_a_rune_glyph_is_refused(self, tmp_path):
        (tmp_path / "glyph_data").mkdir()
        (tmp_path / "glyph_data" / "kern.yaml").write_text(
            "kerning:\n  he-before-a:\n    left_family: [qsHe]\n    right: [a]\n    value: -1\n"
        )
        with pytest.raises(compile_font.FontSourceError, match="he-before-a"):
            compile_font.load_font_sources(tmp_path)

    def test_glyph_names_that_reach_a_code_point_load(self, tmp_path):
        names = [
            "a.prop",
            "aacute.prop",
            "uni00E9.prop",
            "u1F310.prop",
            "periodcentered.lowered.prop",
            "U.prop.narrow",
        ]
        (tmp_path / "glyph_data").mkdir()
        (tmp_path / "glyph_data" / "extra.yaml").write_text(
            "glyphs:\n" + "".join(f"  {name}: {{bitmap: ['#']}}\n" for name in names)
        )
        assert list(compile_font.load_font_sources(tmp_path).glyphs) == names

    def test_a_glyph_whose_name_reaches_no_code_point_is_refused(self, tmp_path):
        (tmp_path / "glyph_data").mkdir()
        (tmp_path / "glyph_data" / "extra.yaml").write_text(
            "glyphs:\n  a.prop: {bitmap: ['#']}\n  notaname.prop: {bitmap: ['#']}\n  notaname.alt: {bitmap: ['#']}\n"
        )
        with pytest.raises(
            compile_font.FontSourceError,
            match=r"glyph_data/extra\.yaml: the glyph names notaname\.prop, notaname\.alt reach no code point: .* postscript_glyph_names\.yaml",
        ):
            compile_font.load_font_sources(tmp_path)

    def test_the_registry_beside_the_glyph_files_is_not_read_as_one(self, tmp_path):
        """The registry sits in glyph_data/ beside the glyph files and carries none of a glyph file's top-level keys, which `font_assembly.load_glyph_data` refuses, so the font compile's file list (`fingerprint.font_data_paths`) and a directory load (`font_assembly.NON_GLYPH_FILE_NAMES`) both leave it out by name."""
        from engine.pipeline import fingerprint, font_assembly, spec_load

        glyph_data = tmp_path / "glyph_data"
        glyph_data.mkdir()
        (glyph_data / "script.yaml").write_text(spec_load.DEFAULT_REGISTRY_PATH.read_text(encoding="utf-8"))
        (glyph_data / "latin_letters.yaml").write_text("glyphs:\n  a: {bitmap: ['#']}\n")
        assert fingerprint.registry_path(tmp_path) == glyph_data / spec_load.DEFAULT_REGISTRY_PATH.name
        assert spec_load.DEFAULT_REGISTRY_PATH.name in font_assembly.NON_GLYPH_FILE_NAMES
        assert compile_font.load_font_sources(tmp_path).glyphs == {"a": {"bitmap": ["#"]}}
        assert font_assembly.load_glyph_data(glyph_data)["glyphs"] == {"a": {"bitmap": ["#"]}}
        with pytest.raises(ValueError, match="heights"):
            font_assembly.load_glyph_data(glyph_data / "script.yaml")


CURS_FEA = (
    "feature curs {\n    lookup t_curs {\n"
    "        pos cursive qsPea <anchor NULL> <anchor 250 0>;\n"
    "        pos cursive qsTea <anchor 50 0> <anchor NULL>;\n"
    "    } t_curs;\n} curs;\n"
)
OTHER_FEA = NOOP_FEA.replace("qsTea by qsPea", "qsBay by qsPea")


def _kern_fea(value: int) -> str:
    """A kern lookup of the shape `emit_gpos.emit_kern` writes: a value lookup, and a contextual lookup under `kern` that invokes it."""
    return (
        f"lookup t_kern_value {{\n    pos [qsPea] <0 0 {value} 0>;\n}} t_kern_value;\n"
        "feature kern {\n    lookup t_kern {\n"
        "        pos [qsPea]' lookup t_kern_value [qsTea];\n"
        "    } t_kern;\n} kern;\n"
    )


class TestTheLayoutBase:
    """A kern edit changes GPOS alone, so a compile may take GDEF and GSUB from a font an earlier compile wrote (`compile_font.build_senior`'s `reuse_layout`), and the font it writes is the one a compile of everything writes, byte for byte."""

    def _build(self, full, directory, fea, **kwargs):
        directory.mkdir()
        return compile_font.build_senior(
            full.glyphs,
            fea,
            directory / "Senior-Regular.otf",
            sources=full.sources,
            variation_sequences=full.variation.sequences,
            bold_path=directory / "Senior-Bold.otf",
            **kwargs,
        )

    def _files(self, directory):
        return {path.name: path.read_bytes() for path in sorted(directory.iterdir())}

    def test_the_rune_fea_s_parts_join_as_the_emitters_text_does(self):
        fea = compile_font.RuneFea("substitution\n", "curs\n", "kern\n")
        assert fea.text == "substitution\n" + "\n" + emit_gpos.join_gpos("curs\n", "kern\n")
        assert fea.base == "substitution\n\ncurs\n"
        assert fea.positioning == "curs\n\nkern\n"
        assert compile_font.RuneFea("substitution\n", "curs\n").positioning == "curs\n"

    @pytest.mark.parametrize(
        "first_kern", ["", _kern_fea(-50)], ids=["no-kern-before", "another-value-before"]
    )
    def test_a_kern_edit_reuses_the_base_and_writes_the_font_a_compile_of_everything_writes(
        self, full, tmp_path, first_kern
    ):
        first = self._build(full, tmp_path / "first", compile_font.RuneFea(NOOP_FEA, CURS_FEA, first_kern))
        assert not first.layout_reused
        edited = compile_font.RuneFea(NOOP_FEA, CURS_FEA, _kern_fea(-100))
        whole = self._build(full, tmp_path / "whole", edited)
        reused = self._build(full, tmp_path / "reused", edited, reuse_layout=first.path)
        assert not whole.layout_reused and reused.layout_reused
        assert self._files(tmp_path / "reused") == self._files(tmp_path / "whole")
        assert compile_font.layout_base_path(reused.path).name == "Senior-Regular.layout-base.json"
        assert (
            compile_font.layout_base_path(reused.path).read_bytes()
            == compile_font.layout_base_path(first.path).read_bytes()
        )
        divergences, checked = _bold_check(reused.path, tmp_path / "reused" / "Senior-Bold.otf")
        assert divergences == [] and checked["glyphs"] > 0
        with _open(reused.path) as font:
            assert {"GDEF", "GSUB", "GPOS"} <= set(font.keys())
            assert font["OS/2"].usMaxContext == _open(whole.path)["OS/2"].usMaxContext

    def test_a_base_compiled_from_another_text_is_not_reused(self, full, tmp_path):
        first = self._build(full, tmp_path / "first", compile_font.RuneFea(NOOP_FEA, CURS_FEA))
        other = compile_font.RuneFea(OTHER_FEA, CURS_FEA, _kern_fea(-100))
        whole = self._build(full, tmp_path / "whole", other)
        again = self._build(full, tmp_path / "again", other, reuse_layout=first.path)
        assert not again.layout_reused
        assert self._files(tmp_path / "again") == self._files(tmp_path / "whole")

    def test_another_glyph_order_is_another_base(self, full):
        order = _open(full.regular).getGlyphOrder()
        assert compile_font.layout_base_digest(order, "text") == compile_font.layout_base_digest(
            list(order), "text"
        )
        assert compile_font.layout_base_digest(order, "text") != compile_font.layout_base_digest(
            order[1:], "text"
        )
        assert compile_font.layout_base_digest(order, "text") != compile_font.layout_base_digest(
            order, "another text"
        )

    @pytest.mark.parametrize("damage", ["no-record", "another-format", "another-font", "not-a-font"])
    def test_a_font_its_record_does_not_describe_is_not_reused(self, full, tmp_path, damage):
        """The record is written after its font, so a font replaced without its record is told apart by its tables' sha256."""
        fea = compile_font.RuneFea(NOOP_FEA, CURS_FEA)
        first = self._build(full, tmp_path / "first", fea)
        record = compile_font.layout_base_path(first.path)
        digest = json.loads(record.read_text())["digest"]
        assert compile_font.reusable_layout(first.path, digest) is not None
        assert compile_font.reusable_layout(first.path, "0" * 64) is None
        assert compile_font.reusable_layout(None, digest) is None
        if damage == "no-record":
            record.unlink()
        elif damage == "another-format":
            record.write_text(json.dumps({**json.loads(record.read_text()), "format": "ams-layout-base/0"}))
        elif damage == "another-font":
            other = self._build(full, tmp_path / "other", compile_font.RuneFea(OTHER_FEA, CURS_FEA))
            first.path.write_bytes(other.path.read_bytes())
        else:
            first.path.write_bytes(b"not a font")
        assert compile_font.reusable_layout(first.path, digest) is None
        again = self._build(full, tmp_path / "again", fea, reuse_layout=first.path)
        assert not again.layout_reused

    def test_a_gpos_lookup_with_a_mark_filtering_set_is_refused_when_gdef_comes_from_another_text(
        self, inputs, tmp_path
    ):
        """A lookup names its mark filtering set by the set's index in GDEF, and GDEF is compiled from the base text, which could number the sets otherwise. One hand-written text compiles every table from itself, so there the flag stands."""
        glyphs, fea, names = inputs
        filtered = (
            "feature kern {\n    lookup t_filtered {\n"
            f"        lookupflag UseMarkFilteringSet [{names[CellId('qsPea', 'full', 'y6', None, ())]}];\n"
            "        pos qsIt <0 0 -50 0>;\n"
            "    } t_filtered;\n} kern;\n"
        )
        with pytest.raises(compile_font.FontSourceError, match="mark filtering set"):
            compile_font.build_font(glyphs, compile_font.RuneFea(fea, "", filtered), tmp_path / "Split.otf")
        assert not (tmp_path / "Split.otf").exists()
        compile_font.build_font(glyphs, fea + filtered, tmp_path / "Whole.otf")
        with _open(tmp_path / "Whole.otf") as font:
            assert font["GDEF"].table.MarkGlyphSetsDef is not None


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

        from engine.pipeline.shapers import Shaper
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


class TestTheNameTableReadsTheMetadata:
    """The version string and the copyright notice come from glyph_data/metadata.yaml alone: the version to three decimals, the form `bump_version` writes, and the copyright year from `copyright_year`, never the clock."""

    METADATA = {
        "font_name": "T",
        "units_per_em": 550,
        "pixel_size": 50,
        "ascender": 550,
        "descender": -150,
        "cap_height": 400,
        "x_height": 300,
    }

    def _names(self, **metadata: Any) -> dict[int, str]:
        from engine.pipeline import font_assembly

        glyph_data: Any = {
            "metadata": {**self.METADATA, **metadata},
            "glyphs": {"space": {"advance_width": 7, "bitmap": []}},
            "kerning": {},
        }
        font = font_assembly.build_font(glyph_data, variant="junior")
        try:
            return {record.nameID: record.toUnicode() for record in font["name"].names}
        finally:
            font.close()

    @pytest.mark.parametrize(
        "written", ["17.009", "17.010", "17.100", "18.000", "1.000"], ids=lambda text: text
    )
    def test_the_version_string_is_the_version_as_bump_version_writes_it(self, written):
        import yaml

        assert self._names(version=yaml.safe_load(f"v: {written}")["v"])[5] == f"Version {written}"

    def test_the_copyright_year_is_the_metadata_s(self):
        notice = "© A, with glyphs © 2022 B"
        names = self._names(version=1.0, copyright=notice, copyright_year=1999)
        assert names[0] == "© 1999 A, with glyphs © 2022 B"
        assert 0 not in self._names(version=1.0)
        assert self._names(version=1.0, copyright="A")[0] == "A"

    @pytest.mark.parametrize(
        "metadata, message",
        [
            ({"copyright": "© A"}, "has no `copyright_year`"),
            ({"copyright": "A", "copyright_year": 2026}, "names a year for no `© `"),
            ({"copyright_year": 2026}, "names a year for no `© `"),
            ({"copyright": "© A", "copyright_year": "2026"}, "'2026', not an integer"),
            ({"copyright": "© A", "copyright_year": True}, "True, not an integer"),
        ],
    )
    def test_a_notice_and_a_year_that_do_not_agree_are_refused(self, metadata, message):
        with pytest.raises(ValueError, match=re.escape(message)):
            self._names(version=1.0, **metadata)
