"""The build crate's font compile (`ams-build compile`) held to the fontTools build of the same inputs through the parity harness (`engine/tools/compile_parity.py`): the pipeline's mini fixture compiled as the Python compile compiles it, runes alone and as the shipped font is with the non-Quikscript part of glyph_data/, a variation sequence and Bold, and the crate's fonts, both with the Python build's layout tables copied in and complete, their layout compiled by the crate from the same feature text. The harness's own comparison is held to catch what it compares, the layout tables' parsed content among it, and Mono's glyph by glyph; and its Junior parts and kern requests are held to what the crate reads, the kern request over the compile goldens to the whole compile's fonts. The compiler's cutover deletes this test with the harness."""

import dataclasses
import json
from typing import Any, cast
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    compile_font,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    geometry,
    kern,
    kernel_exec,
    run_build,
)
from engine.pipeline.model import KernBlock, KernFollower, KernRecord, VariationSelector
from engine.tools import compile_parity

CONFIGS = ("default", "ss03")
# The differences a font of runes alone shows: no code point past U+FFFF, so no format-12 record, and no sample text, so no record Mac Roman cannot encode.
RUNES_ALONE_INTENDED = {"OS/2 version 4", "OS/2 fsSelection bit 7", "head checkSumAdjustment"}
KERN_RECORDS = {
    "qsPea": (KernRecord(rune="qsPea", right=KernFollower(family=("qsIt", "qsLow", "qsDay")), by=-1),),
    "qsIt": (KernRecord(rune="qsIt", right=KernFollower(family=("qsPea",)), by=-1),),
}


def _labels(comparison: compile_parity.Comparison) -> set[str]:
    return {line.split(":", 1)[0] for line in comparison.intended}


def _crate(glyphs, layout, regular, *, bold=None, sources=None, sequences=None):
    """The crate's compile of `glyphs` (the mapping the Python compile was handed) with the layout of the font at `layout`."""
    glyph_files, names = compile_parity.font_data(compile_font.REPO_ROOT)
    request = compile_parity.request_document(
        "senior",
        compile_parity.glyph_entries(glyphs.values()),
        variation_sequences=sequences,
        glyph_files=glyph_files if sources else None,
        glyph_names=names,
        layout=layout,
        regular=regular,
        bold=bold,
    )
    ran = compile_parity.run_compile(request)
    assert ran.answer is not None, ran.child.stderr.decode()
    return request, ran


@pytest.fixture(scope="module")
def runes_alone(tmp_path_factory):
    """The mini fixture compiled by the Python compile without the non-Quikscript data, and by the crate with that font's layout."""
    spec = fixtures.mini_spec()
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    curs_glyphs = {**cell_glyphs, **bare, **copies}
    glyphs = {**curs_glyphs, **run_build.namer_dot_glyphs()}
    gsub_plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    directory = tmp_path_factory.mktemp("compile-runes")
    text = gsub_plan.fea_text + "\n" + emit_gpos.emit_gpos(curs_glyphs, spec=spec)
    reference = compile_font.build_font(glyphs, text, directory / "Python.otf")
    request, ran = _crate(glyphs, reference, directory / "Crate.otf")
    (directory / "rune.fea").write_text(text)
    _crate(
        glyphs,
        compile_parity.compiled_layout(directory / "rune.fea", directory / "Complete.fea"),
        directory / "Complete.otf",
    )
    return SimpleNamespace(
        directory=directory, reference=reference, crate=directory / "Crate.otf", request=request, ran=ran
    )


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """The mini fixture with two kern records and a variation sequence, compiled as run_build compiles the shipped font, Bold beside Regular, by the Python compile and by the crate."""
    base = fixtures.mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    registry = dataclasses.replace(
        base.registry,
        variation_sequences={0xFE01: VariationSelector(fonts=("senior",), runes={"qsTea": "half"})},
    )
    spec = dataclasses.replace(base, runes=runes, registry=registry)
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS
    }
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    variation = fixtures.mint_variation_glyphs(spec, cell_glyphs)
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
    glyphs = {**curs_glyphs, **variation.glyphs, **run_build.namer_dot_glyphs()}
    directory = tmp_path_factory.mktemp("compile-full")
    texts = {
        "substitution": gsub_plan.fea_text,
        "cursive": emit_gpos.emit_curs(curs_glyphs, spec=spec),
        "kern": emit_gpos.emit_kern(kern_plan),
    }
    reference = compile_font.build_font(
        glyphs,
        compile_font.RuneFea(**texts),
        directory / "Python-Regular.otf",
        sources=sources,
        variation_sequences=variation.sequences,
        bold_path=directory / "Python-Bold.otf",
    )
    request, ran = _crate(
        glyphs,
        reference,
        directory / "Crate-Regular.otf",
        bold=directory / "Crate-Bold.otf",
        sources=sources,
        sequences=variation.sequences,
    )
    complete_request, complete_ran = _crate(
        glyphs,
        compile_parity.compiled_layout(
            compile_parity.rune_feature_files(directory, texts), directory / "Complete.fea"
        ),
        directory / "Complete-Regular.otf",
        bold=directory / "Complete-Bold.otf",
        sources=sources,
        sequences=variation.sequences,
    )
    return SimpleNamespace(
        directory=directory,
        request=request,
        ran=ran,
        complete_request=complete_request,
        complete_ran=complete_ran,
    )


class TestTheCrateCompilesAsFontToolsDoes:
    def test_runes_alone_differ_only_where_the_compiler_intends(self, runes_alone):
        comparison = compile_parity.compare(runes_alone.reference, runes_alone.crate)
        assert comparison.differences == []
        assert _labels(comparison) == RUNES_ALONE_INTENDED
        assert compile_parity.rendering_differences(runes_alone.reference, runes_alone.crate) == []

    def test_the_full_font_and_bold_differ_only_where_the_compiler_intends(self, full):
        """With glyph_data/, the font maps Shavian past U+FFFF and names a sample text Mac Roman cannot encode, so the cmap's (0, 4) record, the missing (0, 4) name record and `ltag` show too; the copyright year shows when the clock's year is not glyph_data/metadata.yaml's."""
        for style in ("Regular", "Bold"):
            reference, crate = full.directory / f"Python-{style}.otf", full.directory / f"Crate-{style}.otf"
            comparison = compile_parity.compare(reference, crate)
            assert comparison.differences == [], style
            labels = _labels(comparison)
            assert labels - {"copyright year"} == RUNES_ALONE_INTENDED | {
                "cmap (0, 4) record",
                "name (0, 4) record of name ID 19",
                "ltag table",
            }, style
            assert compile_parity.rendering_differences(reference, crate) == [], style

    def test_the_complete_fonts_hold_the_python_builds_layout(self, runes_alone, full):
        """The crate's fonts with the layout it compiles differ from the Python build only where the compiler intends: GDEF, GSUB and GPOS parse to the same content, and `usMaxContext` is the one feaLib computes. The feature file the crate writes is the Python build's sidecar byte for byte, from one text and from the emission's three."""
        comparison = compile_parity.compare(runes_alone.reference, runes_alone.directory / "Complete.otf")
        assert comparison.differences == []
        assert _labels(comparison) == RUNES_ALONE_INTENDED
        assert (runes_alone.directory / "Complete.fea").read_bytes() == (
            runes_alone.directory / "Python.fea"
        ).read_bytes()
        for style in ("Regular", "Bold"):
            reference = full.directory / f"Python-{style}.otf"
            complete = full.directory / f"Complete-{style}.otf"
            comparison = compile_parity.compare(reference, complete)
            assert comparison.differences == [], style
            assert _labels(comparison) == RUNES_ALONE_INTENDED | {
                "cmap (0, 4) record",
                "name (0, 4) record of name ID 19",
                "ltag table",
            }, style
            assert compile_parity.rendering_differences(reference, complete) == [], style
        assert (full.directory / "Complete.fea").read_bytes() == (
            full.directory / "Python-Regular.fea"
        ).read_bytes()
        regular, bold = (
            compile_parity.layout_tables(full.directory / f"Complete-{style}.otf")
            for style in ("Regular", "Bold")
        )
        assert regular == bold and set(regular) == {"GDEF", "GSUB", "GPOS"}

    def test_the_answer_names_each_font_and_its_tables(self, full):
        fonts = full.ran.answer["fonts"]
        assert [font["style"] for font in fonts] == ["Regular", "Bold"]
        assert [font["path"] for font in fonts] == [
            full.request["outputs"]["regular"],
            full.request["outputs"]["bold"],
        ]
        for font in fonts:
            tags = [tag for tag, _length in font["tables"]]
            assert tags[:7] == ["head", "hhea", "maxp", "OS/2", "name", "cmap", "post"]
            assert set(tags) == {
                "head",
                "hhea",
                "maxp",
                "OS/2",
                "name",
                "cmap",
                "post",
                "CFF ",
                "GDEF",
                "GPOS",
                "GSUB",
                "gasp",
                "hmtx",
            }

    def test_the_same_request_writes_the_same_bytes(self, full, tmp_path):
        request = dict(
            full.request, outputs={"regular": str(tmp_path / "R.otf"), "bold": str(tmp_path / "B.otf")}
        )
        ran = compile_parity.run_compile(request)
        assert ran.answer is not None
        for style, again in (("Regular", "R.otf"), ("Bold", "B.otf")):
            assert (full.directory / f"Crate-{style}.otf").read_bytes() == (tmp_path / again).read_bytes()


class TestTheComparisonCatchesWhatItCompares:
    """Each edit to the crate's font through fontTools is a difference the comparison reports, and none passes as intended."""

    @pytest.mark.parametrize(
        "edit, expected",
        [
            (lambda font: font["hmtx"].metrics.__setitem__("qsPea", (1000, 0)), "hmtx qsPea"),
            (lambda font: setattr(font["OS/2"], "usWeightClass", 700), "OS/2 usWeightClass"),
            (lambda font: setattr(font["OS/2"], "version", 2), "OS/2 version"),
            (lambda font: setattr(font["head"], "macStyle", 1), "head macStyle"),
            (lambda font: setattr(font["hhea"], "lineGap", 10), "hhea lineGap"),
            (lambda font: setattr(font["post"], "underlineThickness", 50), "post underlineThickness"),
            (lambda font: font["name"].setName("Other", 1, 3, 1, 0x409), "name (3, 1, 1033, 1)"),
            (
                lambda font: font["cmap"].getcmap(3, 1).cmap.__setitem__(0xE650, "qsTea"),
                "cmap (3, 1) format 4",
            ),
            (
                lambda font: setattr(font["CFF "].cff.topDictIndex[0], "UnderlinePosition", -50),
                "CFF top DICT UnderlinePosition",
            ),
            (
                lambda font: setattr(font["CFF "].cff.topDictIndex[0].Private, "BlueValues", [0, 10]),
                "CFF Private DICT BlueValues",
            ),
        ],
    )
    def test_an_edit_is_a_difference(self, runes_alone, tmp_path, edit, expected):
        from fontTools.ttLib import TTFont

        font = TTFont(str(runes_alone.crate))
        edit(font)
        edited = tmp_path / "Edited.otf"
        font.save(str(edited))
        comparison = compile_parity.compare(runes_alone.reference, edited)
        assert any(line.startswith(expected) for line in comparison.differences), comparison.differences

    def test_a_redrawn_glyph_is_a_difference_and_renders_otherwise(self, runes_alone, tmp_path):
        from fontTools.pens.t2CharStringPen import T2CharStringPen
        from fontTools.ttLib import TTFont

        font = TTFont(str(runes_alone.crate))
        top = font["CFF "].cff.topDictIndex[0]
        pen = T2CharStringPen(width=font["hmtx"]["qsPea"][0], glyphSet=None)
        pen.moveTo((0, 0))
        pen.lineTo((50, 0))
        pen.lineTo((50, 50))
        pen.closePath()
        charstring = pen.getCharString(private=top.Private, globalSubrs=top.GlobalSubrs)
        top.CharStrings["qsPea"] = charstring
        edited = tmp_path / "Edited.otf"
        font.save(str(edited))
        comparison = compile_parity.compare(runes_alone.reference, edited)
        assert any(line.startswith("CFF qsPea: path") for line in comparison.differences)
        assert compile_parity.rendering_differences(runes_alone.reference, edited) != []


def _lookup(font, tag, kind):
    """The first lookup of a type in a font's GSUB or GPOS, with its index."""
    lookups = font[tag].table.LookupList.Lookup
    index = next(index for index, lookup in enumerate(lookups) if lookup.LookupType == kind)
    return index, lookups[index]


def _retarget_a_chained_rule(font):
    """Point the first record of the first chained-context lookup's first rule at another lookup."""

    def records(value):
        if hasattr(value, "SubstLookupRecord") and value.SubstLookupRecord:
            yield value.SubstLookupRecord[0]
        for held in vars(value).values() if hasattr(value, "__dict__") else ():
            for item in held if isinstance(held, list) else [held]:
                if hasattr(item, "__dict__"):
                    yield from records(item)

    record = next(records(_lookup(font, "GSUB", 6)[1].SubTable[0]))
    record.LookupListIndex = 0 if record.LookupListIndex else 1


def _move_cursive_anchor(font):
    record = _lookup(font, "GPOS", 3)[1].SubTable[0].EntryExitRecord[0]
    anchor = record.EntryAnchor or record.ExitAnchor
    anchor.XCoordinate += 50


def _move_feature_lookups(font):
    record = next(
        record
        for record in font["GSUB"].table.FeatureList.FeatureRecord
        if len(record.Feature.LookupListIndex) > 1
    )
    record.Feature.LookupListIndex.reverse()


def _require_a_feature(font):
    font["GSUB"].table.ScriptList.ScriptRecord[0].Script.DefaultLangSys.ReqFeatureIndex = 0


class TestTheLayoutComparisonCatchesWhatItCompares:
    """Each edit through fontTools to the layout the crate compiled is a difference the comparison names by table and place, and none passes."""

    @pytest.mark.parametrize(
        "edit, expected",
        [
            (
                lambda font: font["GDEF"].table.GlyphClassDef.classDefs.__setitem__("qsPea", 3),
                "GDEF<GDEF>.GlyphClassDef<ClassDef>.classDefs.qsPea: only in the candidate",
            ),
            (_move_feature_lookups, "GSUB features["),
            (_require_a_feature, "GSUB scripts[0]"),
            (lambda font: setattr(_lookup(font, "GSUB", 1)[1], "LookupFlag", 8), "GSUB lookup "),
            (
                lambda font: _lookup(font, "GSUB", 1)[1].SubTable[0].mapping.clear(),
                "GSUB lookup ",
            ),
            (_retarget_a_chained_rule, "GSUB lookup "),
            (_move_cursive_anchor, "GPOS lookup "),
            (lambda font: font["GPOS"].table.LookupList.Lookup.pop(), "GPOS lookups: "),
            (lambda font: setattr(font["OS/2"], "usMaxContext", 1), "OS/2 usMaxContext"),
        ],
        ids=[
            "a glyph class",
            "a feature's lookups reordered",
            "a required feature",
            "a lookup flag",
            "a substitution dropped",
            "a chained rule's lookup",
            "an anchor moved",
            "a lookup dropped",
            "another usMaxContext",
        ],
    )
    def test_an_edit_to_the_layout_is_a_difference(self, full, tmp_path, edit, expected):
        from fontTools.ttLib import TTFont

        font = TTFont(str(full.directory / "Complete-Regular.otf"))
        edit(font)
        edited = tmp_path / "Edited.otf"
        font.save(str(edited))
        comparison = compile_parity.compare(full.directory / "Python-Regular.otf", edited)
        assert any(line.startswith(expected) for line in comparison.differences), comparison.differences

    def test_a_dispatch_written_in_other_class_def_formats_is_a_difference(self, tmp_path):
        """The dispatch's outer lookup holds its context ClassDefs as arrays (format 1), which fontTools reads as the same classes and writes back in the smaller format. So the checked-in dispatched font, saved again through fontTools, parses to the same content and is still a difference: the comparison reads the formats from the bytes."""
        from fontTools.ttLib import TTFont

        golden = compile_font.REPO_ROOT / "engine" / "build-rs" / "tests" / "golden" / "compile"
        crate = golden / "dispatch-Regular.otf"
        resaved = tmp_path / "Resaved.otf"
        font = TTFont(str(crate))
        font["GSUB"].ensureDecompiled()
        font.save(str(resaved))
        assert compile_parity.compare(crate, crate).differences == []
        differences = compile_parity.compare(crate, resaved).differences
        layout = [line for line in differences if not line.startswith("head ")]
        assert layout and all(
            "the chained-context subtable's format and its Coverage and ClassDef formats are (2, (" in line
            for line in layout
        ), differences


def _set_notice(font, text):
    for record in font["name"].names:
        if record.nameID == 0:
            record.string = text


def _drop_cmap(font, key):
    font["cmap"].tables = [
        table for table in font["cmap"].tables if (table.platformID, table.platEncID) != key
    ]


def _narrow_cmap_0_4(font):
    import copy

    tables = font["cmap"].tables
    at = next(index for index, table in enumerate(tables) if (table.platformID, table.platEncID) == (0, 4))
    narrowed = copy.deepcopy(tables[at])
    narrowed.cmap.pop(max(narrowed.cmap))
    tables[at] = narrowed


def _add_table(font, tag):
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    if tag == "ltag":
        table: Any = newTable("ltag")
        table.version, table.flags, table.tags = 1, 0, ["en"]
    else:
        table = DefaultTable(tag)
        table.data = b"\0\0\0\0"
    font[tag] = table


class TestEachIntendedDifferenceIsExact:
    """A crate font wrong in the very field an intended difference covers is reported as a difference, and the field is filed as intended only where the candidate holds the decided value; so is a table the comparison neither compares nor waives, and any copyright notice other than the reference's."""

    @pytest.mark.parametrize(
        "edit, expected",
        [
            (lambda font: setattr(font["OS/2"], "version", 3), "OS/2 version: the candidate's is 3, not 4"),
            (lambda font: setattr(font["OS/2"], "version", 2), "OS/2 version: 3 vs 2"),
            (
                lambda font: setattr(font["OS/2"], "fsSelection", font["OS/2"].fsSelection & ~0x80),
                "OS/2 fsSelection: the candidate's leaves bit 7",
            ),
            (
                lambda font: setattr(font["OS/2"], "fsSelection", font["OS/2"].fsSelection | 0x100),
                "OS/2 fsSelection: 64 vs 448",
            ),
            (lambda font: _drop_cmap(font, (0, 4)), "cmap (0, 4): the candidate has no format-12 record"),
            (_narrow_cmap_0_4, "cmap (0, 4): only in the candidate"),
            (
                lambda font: font["name"].setName(font["name"].getDebugName(19), 19, 0, 4, 0),
                "name (0, 4, 0, 19): the candidate holds a (0, 4) record",
            ),
            (
                lambda font: font["name"].setName("Other", 19, 3, 1, 0x409),
                "name (0, 4, 0, 19): only in the reference",
            ),
            (
                lambda font: _add_table(font, "ltag"),
                "tables: ltag, in both fonts, is a table this comparison neither",
            ),
            (
                lambda font: _add_table(font, "TEST"),
                "tables: TEST, in the candidate, is a table this comparison neither",
            ),
            (
                lambda font: _set_notice(font, font["name"].getDebugName(0).replace("© 2026 ", "© ", 1)),
                "name (1, 0, 0, 0)",
            ),
            (
                lambda font: _set_notice(
                    font,
                    font["name"]
                    .getDebugName(0)
                    .replace("© 2026 ", "© ", 1)
                    .replace("© 2022", "© 2026 2022", 1),
                ),
                "name (3, 1, 1033, 0)",
            ),
            (
                lambda font: _set_notice(font, font["name"].getDebugName(0).replace("2026", "1999", 1)),
                "name (3, 1, 1033, 0)",
            ),
        ],
        ids=[
            "OS/2 version 3",
            "OS/2 version 2",
            "fsSelection bit 7 clear",
            "fsSelection bit 8 set",
            "no (0, 4) cmap record",
            "a (0, 4) cmap record unlike (3, 10)",
            "a (0, 4) name record",
            "another sample text",
            "an ltag table",
            "an unknown table",
            "the copyright year dropped",
            "the copyright year after the second mark",
            "another copyright year",
        ],
    )
    def test_a_font_wrong_in_an_intended_field_is_a_difference(self, full, tmp_path, edit, expected):
        from fontTools.ttLib import TTFont

        reference = full.directory / "Python-Regular.otf"
        font = TTFont(str(full.directory / "Crate-Regular.otf"))
        edit(font)
        edited = tmp_path / "Edited.otf"
        font.save(str(edited))
        comparison = compile_parity.compare(reference, edited)
        assert any(line.startswith(expected) for line in comparison.differences), comparison.differences

    def test_a_wrong_checksum_adjustment_is_a_difference(self, full, tmp_path):
        from fontTools.ttLib import TTFont

        crate = full.directory / "Crate-Regular.otf"
        offset = cast(Any, TTFont(str(crate)).reader).tables["head"].offset
        data = bytearray(crate.read_bytes())
        data[offset + 11] ^= 1
        edited = tmp_path / "Edited.otf"
        edited.write_bytes(bytes(data))
        comparison = compile_parity.compare(full.directory / "Python-Regular.otf", edited)
        assert any(
            line.startswith("head checkSumAdjustment: the candidate holds") for line in comparison.differences
        )

    def test_a_table_in_the_reference_alone_is_a_difference(self, full, tmp_path):
        from fontTools.ttLib import TTFont

        font = TTFont(str(full.directory / "Python-Regular.otf"))
        _add_table(font, "TEST")
        reference = tmp_path / "Reference.otf"
        font.save(str(reference))
        comparison = compile_parity.compare(reference, full.directory / "Crate-Regular.otf")
        assert (
            "tables: TEST, in the reference, is a table this comparison neither compares nor waives"
            in comparison.differences
        )


def test_the_watchdog_kills_a_child_past_its_limit():
    child = compile_parity.watched(["sleep", "5"], limit_seconds=0.2)
    assert child.killed == "killed after 0 s" and child.returncode != 0
    assert child.failure() == "killed after 0 s"
    fine = compile_parity.watched(["true"])
    assert (fine.killed, fine.returncode) == (None, 0)


def test_a_failed_child_names_its_exit_and_the_build_binary_is_spawned_under_its_relink_lock(monkeypatch):
    """A child's failure names its exit status, a signal by name, beside its stderr, so a child killed from outside (a Gatekeeper termination during another process's `cargo build`, an exit of -9 with empty stderr) is not a blank message; and the build binary is spawned holding its relink lock shared, as `build_exec.spawn` spawns it, which keeps a `cargo build` elsewhere from replacing it mid-spawn."""
    import fcntl
    from pathlib import Path

    from engine.pipeline import build_exec

    assert (
        compile_parity.watched(["sh", "-c", "kill -9 $$"]).failure()
        == "killed by SIGKILL, with nothing on stderr"
    )
    assert compile_parity.watched(["sh", "-c", "echo broken >&2; exit 3"]).failure() == "exit 3: broken"
    held: list[int] = []

    class Counted:
        def __init__(self, mode: int) -> None:
            held.append(mode)

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

    monkeypatch.setattr(build_exec, "_RelinkLock", Counted)
    monkeypatch.setattr(build_exec, "BINARY", Path("/usr/bin/true"))
    assert compile_parity.watched(["/usr/bin/true"]).returncode == 0
    assert held == [fcntl.LOCK_SH]
    assert compile_parity.watched(["true"]).returncode == 0
    assert held == [fcntl.LOCK_SH]


def test_the_request_names_its_fields_as_compile_rs_specifies(tmp_path):
    request = compile_parity.request_document(
        "senior",
        [{"name": "qsPea", "bitmap": ["#"], "y_offset": 0, "advance_width": None}],
        variation_sequences={0xFE00: {0xE650: "qsPea"}},
        glyph_files=None,
        glyph_names=tmp_path / "names.yaml",
        layout=None,
        regular=tmp_path / "R.otf",
        bold=None,
    )
    assert list(request) == [
        "format",
        "variant",
        "glyphs",
        "variation_sequences",
        "glyph_files",
        "glyph_names",
        "layout",
        "outputs",
    ]
    assert request["variation_sequences"] == [[0xFE00, [[0xE650, "qsPea"]]]]
    assert json.loads(json.dumps(request)) == request
    assert request["layout"] is None
    copied = compile_parity.request_document(
        "senior",
        [],
        variation_sequences=None,
        glyph_files=None,
        glyph_names=tmp_path / "names.yaml",
        layout=tmp_path / "Other.otf",
        regular=tmp_path / "R.otf",
        bold=None,
    )
    assert copied["layout"] == {"copy": str(tmp_path / "Other.otf")}
    files = compile_parity.rune_feature_files(tmp_path, {"substitution": "s", "cursive": "c", "kern": ""})
    assert compile_parity.compiled_layout(files, tmp_path / "F.fea") == {
        "compile": {
            "features": {
                "substitution": str(tmp_path / "substitution.fea"),
                "cursive": str(tmp_path / "cursive.fea"),
                "kern": None,
            },
            "fea": str(tmp_path / "F.fea"),
        }
    }
    assert compile_parity.compiled_layout(tmp_path / "junior.fea", None) == {
        "compile": {"features": str(tmp_path / "junior.fea"), "fea": None}
    }
    assert compile_parity.compiled_layout(None, None) == {"compile": {"features": None, "fea": None}}


def test_the_compile_goldens_are_what_the_fixture_writer_writes(capsys):
    """`engine/build-rs/tests/fixtures/make_compile_fixtures.py --check` writes the command-line cases, the layout font and the goldens again, holding the crate's fonts to the fontTools build as it does, and finds every checked-in file as it writes it."""
    import importlib.util
    import sys

    path = compile_font.REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_compile_fixtures.py"
    spec = importlib.util.spec_from_file_location("make_compile_fixtures", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_compile_fixtures", module)
    spec.loader.exec_module(module)
    assert module.check() == 0, capsys.readouterr().out


def test_the_build_crate_s_closure_names_every_file_the_compile_reads():
    """The contracts lane's record of what the build binary reads (`closure_record.CRATES`) names every glyph file and the glyph-name map `fingerprint.font_data_paths` lists, which a compile request names for the binary to read, and Departure Mono, which a Mono request names."""
    from engine.pipeline import fingerprint
    from engine.tools import closure_record

    crate = next(crate for crate in closure_record.CRATES if crate.binary == "ams-build")
    root = compile_font.REPO_ROOT
    for path in fingerprint.font_data_paths(root):
        assert crate.inputs(path.relative_to(root).as_posix()), path
    assert crate.inputs(compile_parity.DEPARTURE.relative_to(root).as_posix())


def _fixture_writer():
    import importlib.util
    import sys

    path = compile_font.REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_compile_fixtures.py"
    spec = importlib.util.spec_from_file_location("make_compile_fixtures", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_compile_fixtures", module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mono(tmp_path_factory):
    """The fontTools build of the compile fixture's `mono` case beside the crate's golden of it."""
    directory = tmp_path_factory.mktemp("mono")
    reference = _fixture_writer().fonttools_build("mono", directory)["Regular"]
    golden = (
        compile_font.REPO_ROOT / "engine" / "build-rs" / "tests" / "golden" / "compile" / "mono-Regular.otf"
    )
    return SimpleNamespace(reference=reference, crate=golden, directory=directory)


def _mark_anchor_moved(font):
    lookup = next(lookup for lookup in font["GPOS"].table.LookupList.Lookup if lookup.LookupType == 4)
    lookup.SubTable[0].MarkArray.MarkRecord[0].MarkAnchor.YCoordinate += 50


def _substitute_changed(font):
    lookup = next(lookup for lookup in font["GSUB"].table.LookupList.Lookup if lookup.LookupType == 1)
    mapping = lookup.SubTable[0].mapping
    first = sorted(mapping)[0]
    mapping[first] = first


def _mark_set_narrowed(font):
    font["GDEF"].table.MarkGlyphSetsDef.Coverage[0].glyphs.pop()


class TestMonosLayoutIsComparedGlyphByGlyph:
    """Mono's layout tables are Departure Mono's in both compilers, which keep its Coverages in different orders: fontTools in Departure Mono's, the crate in Mono's glyph order. The comparison by glyph holds the two equal and still names any edit of the mapping."""

    def test_the_crate_s_mono_differs_only_where_the_compiler_intends(self, mono):
        comparison = compile_parity.compare(mono.reference, mono.crate, by_name=True)
        assert comparison.differences == []
        assert "OS/2 usMaxContext of Mono" in _labels(comparison)
        assert any(
            line.startswith(("GSUB lookup", "GPOS lookup", "GDEF"))
            for line in compile_parity.compare(mono.reference, mono.crate).differences
        )

    @pytest.mark.parametrize(
        "edit, expected",
        [
            (_mark_anchor_moved, "GPOS lookup "),
            (_substitute_changed, "GSUB lookup "),
            (_mark_set_narrowed, "GDEF"),
            (lambda font: font["GDEF"].table.GlyphClassDef.classDefs.__setitem__("a", 3), "GDEF"),
            (
                lambda font: setattr(font["OS/2"], "usMaxContext", 0),
                "OS/2 usMaxContext: the candidate's is 0, where its layout tables call for 3",
            ),
            (lambda font: setattr(font["OS/2"], "usMaxContext", 2), "OS/2 usMaxContext"),
        ],
        ids=[
            "a mark anchor",
            "a substitute",
            "a mark glyph set",
            "a glyph class",
            "the build's 0",
            "another usMaxContext",
        ],
    )
    def test_an_edit_to_mono_s_layout_is_a_difference(self, mono, tmp_path, edit, expected):
        from fontTools.ttLib import TTFont

        font = TTFont(str(mono.crate))
        edit(font)
        edited = tmp_path / "Edited.otf"
        font.save(str(edited))
        differences = compile_parity.compare(mono.reference, edited, by_name=True).differences
        assert any(line.startswith(expected) for line in differences), differences


def test_junior_s_feature_parts_are_what_junior_fea_writes_from():
    """The request's Junior parts: the family's letters and cosmetic copies in its order, the registry's cosmetic and isolated sets sorted, and the `shorts` class sorted."""
    from engine.pipeline import build_family

    spec = SimpleNamespace(
        registry=SimpleNamespace(
            features={
                "ss10": SimpleNamespace(overlay="isolated"),
                "ss09": SimpleNamespace(overlay="cosmetic"),
                "ss03": SimpleNamespace(overlay=None),
                "ss06": SimpleNamespace(overlay="cosmetic"),
            },
            predicate_classes={"shorts": frozenset({"qsTea", "qsIt"})},
        )
    )
    family = build_family.FamilyGlyphs(
        {}, {"qsTea": "qsTea", "qsTea.ss06": "qsTea"}, {"ss06": {"qsTea": "qsTea.ss06"}}, {}
    )
    assert compile_parity.junior_features(spec, family) == {
        "junior": {
            "letters": [["qsTea", "qsTea"], ["qsTea.ss06", "qsTea"]],
            "cosmetic": [["ss06", [["qsTea", "qsTea.ss06"]]]],
            "cosmetic_sets": ["ss06", "ss09"],
            "isolated_sets": ["ss10"],
            "shorts": ["qsIt", "qsTea"],
        }
    }
    assert compile_parity.compiled_layout(compile_parity.junior_features(spec, family), None)["compile"][
        "features"
    ] == compile_parity.junior_features(spec, family)


def test_the_kern_request_names_its_fonts_and_its_text(tmp_path):
    """`kern_request` writes the request `kern_compile.rs` specifies, and `edited_kern` moves every value half a pixel and drops the last rule pair."""
    request = compile_parity.kern_request(
        [tmp_path / "R.otf", tmp_path / "B.otf"], [tmp_path / "r.otf", tmp_path / "b.otf"], tmp_path / "k.fea"
    )
    assert request == {
        "format": "ams-compile-kern-request/1",
        "fonts": {
            "regular": {"source": str(tmp_path / "R.otf"), "output": str(tmp_path / "r.otf")},
            "bold": {"source": str(tmp_path / "B.otf"), "output": str(tmp_path / "b.otf")},
        },
        "kern": str(tmp_path / "k.fea"),
    }
    assert (
        compile_parity.kern_request([tmp_path / "R.otf"], [tmp_path / "r.otf"], None)["fonts"]["bold"] is None
    )
    text = "lookup v {\n    pos [a] <0 0 -50 0>;\n} v;\n        pos @l1' lookup v @r1;\n        pos @l1' lookup v uni200C @r1;\n        pos @l2' lookup v @r2;\n        pos @l2' lookup v uni200C @r2;\n"
    assert compile_parity.edited_kern(text) == (
        "lookup v {\n    pos [a] <0 0 -75 0>;\n} v;\n        pos @l1' lookup v @r1;\n        pos @l1' lookup v uni200C @r1;\n"
    )


def test_a_kern_request_over_the_golden_senior_writes_the_whole_compile_s_fonts(tmp_path):
    """The kern recompile through the harness's request: `senior`'s golden fonts with `senior-kern`'s kern text are `senior-kern`'s golden fonts, byte for byte."""
    crate = compile_font.REPO_ROOT / "engine" / "build-rs"
    golden = crate / "tests" / "golden" / "compile"
    outputs = [tmp_path / "Regular.otf", tmp_path / "Bold.otf"]
    request = compile_parity.kern_request(
        [golden / "senior-Regular.otf", golden / "senior-Bold.otf"],
        outputs,
        crate / "tests" / "fixtures" / "compile" / "features" / "kern-edited.fea",
    )
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request))
    from engine.pipeline import build_exec

    build_exec.ensure_built()
    child = compile_parity.watched([str(build_exec.BINARY), "compile", str(path)])
    assert child.returncode == 0 and child.killed is None, child.stderr
    for style, output in zip(("Regular", "Bold"), outputs):
        assert output.read_bytes() == (golden / f"senior-kern-{style}.otf").read_bytes(), style


@pytest.mark.parametrize("written", ["17.009", "17.010", "17.100", "18.000"])
def test_both_compilers_write_the_version_as_bump_version_writes_it(written, tmp_path):
    """The same glyph files give the same version string in both compilers, three decimals as written, `17.010` among them, which a float's shortest form would write as `17.01`."""
    import yaml
    from fontTools.ttLib import TTFont

    from engine.pipeline import font_assembly
    from engine.pipeline.glyph_records import CompiledGlyphSet, compile_glyph_records

    metadata_text = f"metadata:\n  font_name: T\n  version: {written}\n  units_per_em: 550\n  pixel_size: 50\n  ascender: 550\n  descender: -150\n  cap_height: 400\n  x_height: 300\n"
    glyphs_text = "glyphs:\n  space.prop:\n    advance_width: 7\n"
    (tmp_path / "metadata.yaml").write_text(metadata_text)
    (tmp_path / "glyphs.yaml").write_text(glyphs_text)
    glyph_data: Any = {
        "metadata": yaml.safe_load(metadata_text)["metadata"],
        "glyphs": yaml.safe_load(glyphs_text)["glyphs"],
        "kerning": {},
    }
    python = font_assembly.build_font(
        glyph_data, variant="junior", compiled=CompiledGlyphSet(compile_glyph_records(glyph_data, "junior"))
    )
    try:
        python_version = python["name"].getDebugName(5)
    finally:
        python.close()
    _glyph_files, names = compile_parity.font_data(compile_font.REPO_ROOT)
    request = compile_parity.request_document(
        "junior",
        [],
        variation_sequences=None,
        glyph_files=[tmp_path / "metadata.yaml", tmp_path / "glyphs.yaml"],
        glyph_names=names,
        layout=None,
        regular=tmp_path / "R.otf",
        bold=None,
    )
    ran = compile_parity.run_compile(request)
    assert ran.answer is not None, ran.child.stderr.decode()
    with TTFont(str(tmp_path / "R.otf")) as crate:
        assert crate["name"].getDebugName(5) == python_version == f"Version {written}"
