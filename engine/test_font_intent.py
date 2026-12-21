"""Tests for `engine/pipeline/font_intent.py`, the build's intent for Senior Regular's glyphs, advances, cmap and GDEF glyph classes: its rules on hand-made records with literal expectations, its refusals, and, over small glyph stores that between them reach every branch of its glyph-set, advance, cmap and GDEF rules, its agreement with the font the build crate's compile writes from each store (`compile_exec.build_font`), read back through the build crate with the intent. A store the two disagree on fails with a message that names `font_intent.py`, the other statement of the rule a compile change moved. engine/test_mini_fonts.py and the read-back cases of `engine/build-rs/tests/fixtures/readback/` hold the intent to the mini fonts and the whole Senior's."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest

from engine.pipeline import compile_exec, font_intent, readback, readback_exec
from engine.pipeline.font_intent import FontSourceError, FontSources
from engine.pipeline.model import GlyphRecord
from engine.test_readback_exec import EMPTY_PLAN

ENGINE = Path(__file__).resolve().parent
PIXEL = 50
METADATA = (ENGINE / "build-rs/tests/fixtures/compile/glyph_data/metadata.yaml").read_text()
SIX = ["#####"] * 6


def _sources(glyphs: dict) -> FontSources:
    return FontSources(
        glyphs=glyphs,
        postscript_names={"periodcentered": 0xB7, "qsPea": 0xE650, "space": 0x20},
        metadata={"pixel_size": PIXEL},
    )


def test_advances_follow_the_records_the_tightening_and_the_composites():
    """A Quikscript glyph with no advance of its own is its drawing's width plus two pixels less one; any other glyph is its drawing's width plus two, or its own advance; a composite is its composed canvas, and one whose canvas has no row is drawn as nothing; `.notdef` is 7 pixels and a record that draws nothing and gives no advance is too; a rune record replaces the glyph file's record of its name, and `space` and `uni200C` come at 7 and 0 pixels."""
    runes = [
        GlyphRecord(name="qsPea", bitmap=("#####",)),
        GlyphRecord(name="qsPea.half", bitmap=("##",)),
        GlyphRecord(name="periodcentered", bitmap=("#",)),
    ]
    sources = _sources(
        {
            "a.prop": {"bitmap": ["###"], "top_mark_y": 1},
            "a": {"bitmap": ["#####"]},
            "acute": {"bitmap": ["#"], "is_mark": True, "advance_width": 0},
            "aacute.prop": {"base": "a", "top": "acute"},
            "abase": {"base": "space"},
            "anull": {"base": "aacute"},
            "uniE6F0": {"bitmap": ["####"]},
            "blank": {"advance_width": 3},
            "nothing": {},
            "periodcentered.prop": {"bitmap": ["####"]},
        }
    )
    intent = font_intent.senior(runes, sources, {"qsPea": 0xE650})
    assert dict(intent.advances) == {
        ".notdef": 350,
        "a": 250,
        "acute": 0,
        "aacute": 250,
        "abase": 350,
        "anull": 350,
        "uniE6F0": 250,
        "blank": 150,
        "nothing": 350,
        "qsPea": 300,
        "qsPea.half": 150,
        "periodcentered": 150,
        "space": 350,
        "uni200C": 0,
    }


def test_the_cmap_takes_a_rune_s_code_point_from_its_rune_file():
    """A rune's bare glyph maps at the code point its rune file gives, not the one the glyph-name map gives, and a rune of no code point maps nowhere; other names map by `uniXXXX`, `uXXXXX` past the BMP, one character or the glyph-name map."""
    runes = [
        GlyphRecord(name="qsPea", bitmap=("#",)),
        GlyphRecord(name="qsPea_qsTea", bitmap=("#",)),
        GlyphRecord(name="periodcentered", bitmap=("#",)),
    ]
    sources = _sources(
        {
            "A": {"bitmap": ["#"]},
            "uni00C0": {"bitmap": ["#"]},
            "u10450": {"bitmap": ["#"]},
            "u0041": {"bitmap": ["#"]},
        }
    )
    intent = font_intent.senior(runes, sources, {"qsPea": 0xE651, "qsPea_qsTea": None})
    assert dict(intent.cmap) == {
        0x20: "space",
        0x41: "A",
        0xC0: "uni00C0",
        0x10450: "u10450",
        0xE651: "qsPea",
        0xB7: "periodcentered",
        0x200C: "uni200C",
    }
    assert intent.document()["cmap"][0] == [0x20, "space"]


def test_gdef_classes_marks_and_the_bases_of_a_side_some_mark_sits_on():
    """Each mark is class 3 and each drawn glyph with a mark anchor of a side some mark sits on is class 1; a glyph anchored only on a side no mark sits on, and a composite that draws nothing of its own, are not classed; with no mark nothing is."""
    glyphs = {
        "acute": {"bitmap": ["#"], "is_mark": True, "y_offset": 7},
        "a": {"bitmap": ["#"], "top_mark_y": 6},
        "c": {"bitmap": ["#"], "bottom_mark_y": 0},
        "aacute": {"base": "a", "top": "acute", "top_mark_y": 8},
    }
    intent = font_intent.senior([], _sources(glyphs), {})
    assert dict(intent.glyph_classes) == {"a": 1, "acute": 3}
    with_cedilla = {**glyphs, "cedilla": {"bitmap": ["#"], "is_mark": True, "y_offset": -1}}
    assert dict(font_intent.senior([], _sources(with_cedilla), {}).glyph_classes) == {
        "a": 1,
        "c": 1,
        "acute": 3,
        "cedilla": 3,
    }
    unmarked = {name: record for name, record in glyphs.items() if name != "acute"}
    assert dict(font_intent.senior([], _sources(unmarked), {}).glyph_classes) == {}


def test_a_font_of_runes_alone_reads_the_glyph_name_map_and_classes_nothing():
    intent = font_intent.senior([GlyphRecord(name="periodcentered", bitmap=("#",))], None, {})
    assert intent.cmap[0xB7] == "periodcentered" and intent.glyph_classes == {}
    assert dict(intent.advances) == {".notdef": 350, "periodcentered": 150, "space": 350, "uni200C": 0}


def _store(root: Path, glyphs: str) -> FontSources:
    """A checkout of one glyph file, `glyphs` its YAML, with the compile fixtures' metadata and the glyph-name map, loaded as a build's intent loads its font data (`font_intent.load_sources`)."""
    (root / "glyph_data").mkdir(parents=True)
    (root / "glyph_data" / "metadata.yaml").write_text(METADATA)
    (root / "glyph_data" / "store.yaml").write_text(textwrap.dedent(glyphs))
    (root / "postscript_glyph_names.yaml").write_bytes(
        (ENGINE.parent / "postscript_glyph_names.yaml").read_bytes()
    )
    return font_intent.load_sources(root)


@pytest.mark.parametrize(
    ("record", "phrase"),
    [
        (
            "  b: {bitmap: ['#'], advance_width: 6.0}",
            "glyph_data/store.yaml: glyph b's advance_width is 6.0, where an advance is a whole number of pixels",
        ),
        (
            "  b: {advance_width: 2.5}",
            "glyph_data/store.yaml: glyph b's advance_width is 2.5, where an advance is a whole number of pixels",
        ),
        (
            "  b.prop: {bitmap: ['#'], advance_width: 6.0}",
            "glyph_data/store.yaml: glyph b.prop's advance_width is 6.0, where an advance is a whole number of pixels",
        ),
        ("  b: [bitmap, '#']", "glyph_data/store.yaml: glyph b is a list, where a glyph record is a mapping"),
        ("  b: 7", "glyph_data/store.yaml: glyph b is an int, where a glyph record is a mapping"),
        (
            "  b.alt.prop: {bitmap: ['#']}\n  b.prop.alt: {bitmap: ['##']}",
            "glyph_data/store.yaml: glyph b.alt.prop and glyph_data/store.yaml: glyph b.prop.alt both name b.alt in the proportional fonts, of which the compile keeps only the later; rename one",
        ),
    ],
)
def test_what_the_intent_cannot_state_is_refused_naming_the_glyph_and_its_file(tmp_path, record, phrase):
    """An advance that is no whole number of pixels, a record that is no mapping, and two proportional keys the compile would merge into one glyph are refused with one line naming the glyph and its glyph file."""
    sources = _store(tmp_path, f"glyphs:\n  a: {{bitmap: ['#']}}\n{record}\n")
    with pytest.raises(FontSourceError) as refused:
        font_intent.senior([], sources, {}, root=tmp_path)
    assert str(refused.value) == phrase


def test_the_red_line_names_font_intent_when_an_intent_line_diverges():
    """`readback.divergence_message` keeps the line every red run prints, and adds the note that names `font_intent.py` only when the report counts an intent divergence."""
    report = {"divergence_count": 2, "checked": {"intent_divergences": 1}}
    first = "2 read-back divergence(s) between the compiled font and the plan; see out/readback_summary.json"
    assert readback.divergence_message(report, "the compiled font", "out/readback_summary.json") == (
        f"{first}\n{readback.INTENT_NOTE}"
    )
    assert "engine/pipeline/font_intent.py" in readback.INTENT_NOTE
    plain = {"divergence_count": 2, "checked": {"intent_divergences": 0}}
    assert readback.divergence_message(plain, "the compiled font", "out/readback_summary.json") == first
    assert readback.divergence_message({"divergence_count": 1, "checked": {}}, "the scratch font", "s") == (
        "1 read-back divergence(s) between the scratch font and the plan; see s"
    )


# Glyph stores that between them reach every branch of the intent's rules, each a glyph file's text, the rune records as (name, rows, y_offset, advance), and the runes' code points. Every glyph name reaches a code point, as a build requires (the compile refuses a glyph file that names one that does not, `read_sources` in engine/build-rs/src/font_data.rs).
STORES: dict[str, tuple[str, list[tuple[str, list[str], int, int | None]], dict[str, int | None]]] = {
    "drawn, explicit and empty advances": (
        """
        glyphs:
          a: {bitmap: ["###", "# #"]}
          b: {bitmap: ["##"], advance_width: 4}
          c: {bitmap: [], advance_width: 3}
          d: {}
          e: {bitmap: [""]}
          f: {advance_width: 0}
        """,
        [],
        {},
    ),
    "Quikscript tightening of glyph-file and rune records": (
        """
        glyphs:
          uniE6F0: {bitmap: ["####", "#  #", "#  #", "#  #", "#  #", "####"]}
          uniE6F1: {bitmap: ["##", "##", "##", "##", "##", "##"], advance_width: 5}
          qsAngleParenLeft: {bitmap: ["  #", " # ", " # ", " # ", "#  ", "#  ", "#  ", "#  ", " # ", " # ", " # ", "  #"]}
        """,
        [
            ("qsPea", SIX, 0, None),
            ("qsPea.half", ["##"] * 6, 0, 3),
            ("qsTea", [], 0, None),
            ("qsTea.blank", [], 0, 2),
            ("qsTea_qsOy", SIX, 0, None),
            ("qsTea.low", ["#"] * 9, -3, None),
        ],
        {"qsPea": 0xE650, "qsTea": 0xE652, "qsTea_qsOy": None},
    ),
    "composites drawn, of nothing and of a composite": (
        """
        glyphs:
          a: {bitmap: ["###", "###"], top_mark_y: 3, bottom_mark_y: 0}
          c: {advance_width: 3, top_mark_y: 2}
          acute: {bitmap: ["#"]}
          cedilla: {bitmap: ["#", "#"]}
          aacute: {base: a, top: acute, top_mark_y: 4}
          uni00E0: {base: a, top: cedilla, bottom: cedilla}
          uniA720: {base: space}
          uniA721: {base: c}
          uniA722: {base: aacute, top: acute}
          uniA723: {base: c, advance_width: 6}
          uniA724: {base: uni200C}
        """,
        [],
        {},
    ),
    "composites whose empty parts sit apart or together": (
        """
        glyphs:
          c: {advance_width: 3, top_mark_y: 2}
          uni00A0: {advance_width: 2, top_mark_y: 0, bottom_mark_y: 0}
          grave: {bitmap: &EMPTY []}
          dieresis: {bitmap: []}
          uni0300: {bitmap: *EMPTY, is_mark: true, advance_width: 0, y_offset: 6, base_y_adjust: {uni00A0: 1}}
          uniA730: {base: c, top: grave}
          uniA731: {base: uni00A0, top: dieresis}
          uniA732: {base: c, top: dieresis}
          uniA733: {base: uni00A0, top: grave}
          uniA734: {base: uni00A0, top: dieresis, bottom: dieresis}
        """,
        [],
        {},
    ),
    "accents moved by their mark's adjustment": (
        """
        glyphs:
          o: {bitmap: ["###", "# #", "###"], top_mark_y: 3, bottom_mark_y: 0}
          u: {bitmap: ["# #", "# #", "###"], top_mark_y: 3, bottom_mark_y: 0}
          acute: {bitmap: &ACUTE [" #", "# "]}
          uni0301: {bitmap: *ACUTE, is_mark: true, advance_width: 0, y_offset: 4, base_y_adjust: {o: 2}, base_x_adjust: {u: 1}}
          cedilla: {bitmap: &CEDILLA ["##", " #"]}
          uni0327: {bitmap: *CEDILLA, is_mark: true, advance_width: 0, y_offset: -2, base_y_adjust: {u: -1}}
          oacute: {base: o, top: acute}
          uacute: {base: u, top: acute}
          uni00F8: {base: o, top: acute, bottom: cedilla}
          uni0173: {base: u, bottom: cedilla}
        """,
        [],
        {},
    ),
    "a composite's base named by its proportional key": (
        """
        glyphs:
          a: {bitmap: ["#####"]}
          a.prop: {bitmap: ["##"], top_mark_y: 2}
          acute: {bitmap: ["#"]}
          aacute.prop: {base: a.prop, top: acute}
          agrave: {base: a, top: acute}
        """,
        [],
        {},
    ),
    "a composite's parts named with `.prop` after them": (
        """
        glyphs:
          a.prop.prop: {bitmap: ["#####"], top_mark_y: 1}
          a.prop: {bitmap: ["#"], top_mark_y: 1}
          a: {bitmap: ["###"]}
          acute: {bitmap: ["#"]}
          acute.prop.prop: {bitmap: ["###"]}
          aacute: {base: a, top: acute}
          agrave: {base: a.prop, top: acute.prop}
        """,
        [],
        {},
    ),
    "proportional names and rune records over glyph-file ones": (
        """
        glyphs:
          b: {bitmap: ["#"]}
          b.prop: {bitmap: ["###"]}
          d: {bitmap: ["##"]}
          f.prop.alt: {bitmap: ["####"]}
          f: {bitmap: ["#"]}
          f.alt: {bitmap: ["#"]}
          periodcentered.prop: {bitmap: ["####"]}
          space: {advance_width: 3}
          uni200C.prop: {bitmap: ["#"]}
          qsPea: {bitmap: ["#", "#", "#", "#", "#", "#"]}
        """,
        [
            ("periodcentered", ["##"], 2, None),
            ("periodcentered.lowered", ["#"], 0, None),
            ("qsPea", SIX, 0, None),
        ],
        {"qsPea": 0xE650},
    ),
    "code points by rule, by the map and twice": (
        """
        glyphs:
          A: {bitmap: ["#"]}
          uni0041: {bitmap: ["##"]}
          uni00C5.prop: {bitmap: ["###"]}
          Aring: {bitmap: ["#"]}
          u1F600: {bitmap: ["#"]}
          exclam: {bitmap: ["#"]}
          exclam.alt: {bitmap: ["#"]}
          dotlessi: {bitmap: ["#"]}
        """,
        [("qsPea", SIX, 0, None), ("qsDay_qsUtter", SIX, 0, None)],
        {"qsPea": 0xE650, "qsDay_qsUtter": None},
    ),
    "marks on top alone, adjusted and plain, and anchored composites": (
        """
        glyphs:
          a: {bitmap: ["###"], top_mark_y: 3, bottom_mark_y: 0}
          c: {bitmap: ["#"], bottom_mark_y: 0}
          e: {advance_width: 3, top_mark_y: 2}
          uni0301: {bitmap: ["#"], is_mark: true, advance_width: 0, y_offset: 5}
          uni0300: {bitmap: ["#"], is_mark: true, advance_width: 0, y_offset: 5, base_x_adjust: {a: 1}}
          aacute: {base: a, top: uni0301, top_mark_y: 6}
          agrave: {base: a, top: uni0300, top_mark_y: 6, advance_width: 4}
        """,
        [],
        {},
    ),
    "marks below alone, one adjusted": (
        """
        glyphs:
          a: {bitmap: ["#"], top_mark_y: 3, bottom_mark_y: 0}
          c: {bitmap: ["#"], bottom_mark_y: 0}
          uni0327: {bitmap: ["#"], is_mark: true, advance_width: 0, y_offset: -1}
          uni0328: {bitmap: ["#"], is_mark: true, y_offset: -1, mark_base_y_adjust: {c: 1}}
        """,
        [],
        {},
    ),
    "marks on both sides": (
        """
        glyphs:
          a: {bitmap: ["#"], top_mark_y: 3}
          c: {bitmap: ["#"], bottom_mark_y: 0}
          o: {bitmap: [], top_mark_y: 3}
          uni0301: {bitmap: ["#"], is_mark: true, advance_width: 0, y_offset: 5}
          uni0327: {bitmap: ["#"], is_mark: true, advance_width: 0, y_offset: -1}
        """,
        [],
        {},
    ),
    "marks with no anchored glyph": (
        """
        glyphs:
          a: {bitmap: ["#"]}
          uni0301: {bitmap: ["#"], is_mark: true, advance_width: 0, y_offset: 5}
        """,
        [],
        {},
    ),
    "anchored glyphs with no mark": (
        """
        glyphs:
          a: {bitmap: ["#"], top_mark_y: 3, bottom_mark_y: 0}
          acute: {bitmap: ["#"]}
          aacute: {base: a, top: acute}
        """,
        [],
        {},
    ),
    "runes alone": (
        "glyphs: {}\n",
        [("qsPea", SIX, 0, None), ("periodcentered", ["#"], 2, 3)],
        {"qsPea": 0xE650},
    ),
}


@pytest.mark.parametrize("label", list(STORES))
def test_the_intent_holds_the_font_the_compile_writes(tmp_path, label):
    """Each store compiled as a build compiles the whole Senior (`compile_exec.build_font` with the store's glyph files) reads back through the build crate against its intent with no advance, glyph-set, cmap or GDEF divergence, and the intent states every glyph the font holds."""
    text, runes, codepoints = STORES[label]
    sources = _store(tmp_path, text)
    records = {
        index: GlyphRecord(name=name, bitmap=tuple(rows), y_offset=y_offset, advance_width=advance)
        for index, (name, rows, y_offset, advance) in enumerate(runes)
    }
    intent = font_intent.senior(records.values(), sources, codepoints, root=tmp_path)
    font = tmp_path / "Senior-Regular.otf"
    compile_exec.build_font(
        records, "# no rune features\n", font, glyph_files=compile_exec.font_data(tmp_path)[0], root=tmp_path
    )
    answer = readback_exec.verify(font, EMPTY_PLAN.encode(), intent=intent)
    lines = [
        line
        for line in answer.report["divergences"]
        if line.startswith(("advance:", "glyphs:", "cmap:", "GDEF:"))
    ]
    assert answer.report["checked"]["intent_divergences"] == len(lines) == 0, (
        f"engine/pipeline/font_intent.py and the compile disagree on the store {label!r}: {json.dumps(lines)}. "
        "A compile rule changed on purpose changes in font_intent.py too, its other statement."
    )
    assert answer.report["checked"]["advances"] == len(intent.advances)
