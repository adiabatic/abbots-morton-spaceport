"""Write the font compile's command-line cases and their goldens (`engine/build-rs/tests/compile.rs`): each case's request, the crate's fonts and feature file as golden bytes, and what the fontTools build of the same inputs holds as fontTools reads it, which the command-line test holds the crate's fonts to through read-fonts.

The inputs, under `fixtures/compile/`: `glyph_data/`, a small glyph-file store (metadata with a copyright year and a sample text Mac Roman cannot encode; a letter with a mark anchor, a spacing accent whose bitmap a combining mark aliases with an adjustment for that letter, their composite, a letter past U+FFFF, `space`, a Latin kern rule and a `kern_groups` block), and `postscript_glyph_names.yaml`, its glyph-name map; `RUNES`, the rune records below, a ligature, a stance, a Deep letter, the namer dot's two glyphs and a variation glyph among them; and `features/`, the Quikscript feature code of the cases that compile a layout, which this writer writes from `FEATURES` and `dispatch_fea`. The cases (`CASES`), each Regular and Bold:

- `runes`: Senior of the rune records alone, named by `compile_font.METADATA`, with no layout tables.
- `full`: Senior of the rune records and the glyph files, with a variation sequence and no layout tables.
- `junior`: Junior of the glyph files and Junior's records of the same drawings (`<name>.prop` and the plain Mono drawing), with the layout tables of the fontTools build's Junior Regular, which is kept as `fixtures/compile/junior-layout.otf`.
- `senior`: `full` with its layout compiled: the Latin `kern` and `mark` features the glyph files give, then the rune feature text in the emission's three files (a formation, a small settlement lookup, a stylistic set, a cursive lookup and a kern lookup).
- `dispatch`: Senior of the rune records alone with its layout compiled from one file whose settlement lookup is large enough to be dispatched (`dispatch_fea`), so the fonts hold the outer and nested lookups `pack_gsub` writes, a rule kept whole in format 3 among them.
- `junior-features`: `junior` with its layout compiled from the Latin features and one file of Junior's kind of feature code, a stylistic set and a `calt` lookup of the namer dot's shape.
- `junior-parts`: `junior` with a cosmetic copy and the namer dot's two glyphs, its layout compiled from the Latin features and Junior's feature code, which the crate writes from the parts `build_family.junior_fea` writes it from (`JUNIOR_PARTS`, a cosmetic set, an isolated overlay and a `shorts` rune).
- `senior-kern`: `senior` with another kern text (`kern-edited.fea`: a value moved, a pair added, no rule across a ZWNJ), whose fonts a kern recompile of `senior`'s writes too.
- `mono`: Mono of the glyph files, the Mono drawings of the same records and a variation glyph, and Departure Mono (`reference/DepartureMono-Regular.otf`), whose glyphs it bundles and whose layout tables it takes.

The fontTools build of each case is the Python compile's: `font_assembly.build_font` over the same records for the cases without a compiled layout and for Mono and Junior, keyed as `compile_font._glyph_data` and `build_family._glyph_data` key them, Junior's feature code for `junior-parts` from `build_family.junior_fea`, and `compile_font.build_senior` for `senior`, `senior-kern` and `dispatch`, which compiles the feature file through feaLib and dispatches through `pack_gsub`; each with the fixture's glyph-name map in place of the checkout's. It is held to the crate's fonts through the parity harness's `compare` (`engine/tools/compile_parity.py`, Mono's layout tables glyph by glyph), which must find only the differences the compiler intends, and its feature file must be the crate's byte for byte. The goldens, under `golden/compile/`: `<case>-<Style>.otf`, the crate's fonts; `<case>.fea`, the feature file of a case that compiles a layout; and `<case>.json`, each style's glyph order, each glyph's advance, left side bearing and contours (for Mono, those of the glyphs that are not Departure Mono's and of the Departure Mono glyphs `MONO_SAMPLE` names, with `sampled` set, and the `usMaxContext` fontTools' `maxCtxFont` computes over its layout tables, which the crate writes where the fontTools build leaves 0), the cmap and its variation sequences, the name records, the fields of `head`, `hhea`, `OS/2` and `post` and the CFF's names and DICT values, and the layout's registrations (each table's features with their lookups, each lookup's type and subtable count, and GDEF's glyph classes) the command-line test reads back, as fontTools reads the fontTools build.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_compile_fixtures.py` writes the cases, the feature files, the layout font and the goldens, building the crate first; `--check` writes them to a scratch directory and exits 1 when any differs from the checked-in files. `engine/test_compile_parity.py` runs the check; the compiler's cutover deletes this writer with that test and the parity harness, and keeps the goldens as the crate's own.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast
from unittest import mock

HERE = Path(__file__).resolve().parent
CRATE = HERE.parents[1]
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import compile_font, font_assembly  # noqa: E402
from engine.pipeline.glyph_records import CompiledGlyphSet, compile_glyph_records  # noqa: E402
from engine.pipeline.model import GlyphRecord  # noqa: E402
from engine.tools import compile_parity  # noqa: E402

INPUTS = HERE / "compile"
GOLDEN = CRATE / "tests" / "golden" / "compile"
LAYOUT_FONT = INPUTS / "junior-layout.otf"
SIX = ("#  ", "#  ", "#  ", "###", "  #", "  #")
NINE = ("###", "# #", "# #", "###", "  #", "  #", "  #", "  #", "  #")
# The rune records: the drawings the glyph chain would mint, with a ligature, a stance, a Deep letter set three pixels down, an advance-only glyph and the namer dot's two glyphs.
RUNES = (
    ("qsPea", SIX, 0, None),
    ("qsTea", ("###", " # ", " # ", " # ", " # ", " # "), 0, None),
    ("qsTea.half", ("## ", " # ", " # ", " # ", " # ", " # "), 0, None),
    ("qsTea_qsOy", ("####", " # #", " # #", " # #", " ###", " #  "), 0, None),
    ("qsOy", NINE, -3, None),
    ("qsPea.wide", (), 0, 4),
    ("periodcentered", ("#",), 3, None),
    ("periodcentered.lowered", ("#",), 2, None),
)
SEQUENCES = {0xFE01: {0xE652: "qsTea.half"}}
CASES = (
    "runes",
    "full",
    "junior",
    "senior",
    "dispatch",
    "junior-features",
    "junior-parts",
    "senior-kern",
    "mono",
)
# The cases of the rune records alone, with no glyph file and no variation sequence.
RUNES_ALONE = ("runes", "dispatch")
# The cases whose layout the crate compiles.
COMPILED = ("senior", "dispatch", "junior-features", "junior-parts", "senior-kern")
DEPARTURE = ROOT / "reference" / "DepartureMono-Regular.otf"
# The Departure Mono glyphs whose drawings the `mono` case's reading records beside its own: a letter, a descender, a dotted letter and its dotless form, a precomposed letter, a digit, a figure dash, and combining marks.
MONO_SAMPLE = (
    "A",
    "a",
    "g",
    "i",
    "dotlessi",
    "eacute",
    "zero",
    "figuredash",
    "gravecomb",
    "uni0308",
    "uni0327",
)
# Junior's feature code's parts for `junior-parts`: a letter's cosmetic copy under a cosmetic set beside one with no copy, the isolated overlay, and the namer dot before ·Pea.
JUNIOR_PARTS = {
    "letters": {
        "qsPea": "qsPea",
        "qsTea": "qsTea",
        "qsTea.half": "qsTea",
        "qsOy": "qsOy",
        "qsTea.ss06": "qsTea",
    },
    "cosmetic": {"ss06": {"qsTea": "qsTea.ss06"}},
    "features": {"ss03": None, "ss06": "cosmetic", "ss09": "cosmetic", "ss10": "isolated"},
    "shorts": frozenset({"qsPea"}),
}
STYLES = (("Regular", False), ("Bold", True))
FEATURE_INPUTS = INPUTS / "features"
# The hand-written Quikscript feature code of the cases that compile a layout, by file name under `features/`; `dispatch.fea` is `dispatch_fea`'s.
FEATURES = {
    "substitution.fea": """lookup qs_form {
    sub qsTea qsOy by qsTea_qsOy;
} qs_form;
lookup qs_half {
    sub qsTea by qsTea.half;
} qs_half;
lookup qs_settle {
    sub qsTea' lookup qs_half [qsPea qsOy];
    sub [qsPea qsOy] qsTea' lookup qs_half uni200C;
} qs_settle;
lookup qs_namer_dot {
    sub periodcentered' [qsPea qsTea] by periodcentered.lowered;
} qs_namer_dot;
feature calt {
    lookup qs_form;
    lookup qs_settle;
    lookup qs_namer_dot;
} calt;
feature ss01 {
    sub qsPea by qsPea.wide;
} ss01;
""",
    "cursive.fea": """feature curs {
    lookup qs_curs_0 {
        pos cursive qsPea <anchor NULL> <anchor 150 0>;
        pos cursive qsTea <anchor 0 0> <anchor NULL>;
        pos cursive qsTea.half <anchor 0 0> <anchor 100 0>;
    } qs_curs_0;
} curs;
""",
    "kern.fea": """lookup qs_kern_value_m50 {
    pos qsPea -50;
} qs_kern_value_m50;
lookup qs_kern {
    pos qsPea' lookup qs_kern_value_m50 qsOy;
    pos qsPea' lookup qs_kern_value_m50 uni200C qsOy;
} qs_kern;
feature kern {
    lookup qs_kern;
} kern;
""",
    "kern-edited.fea": """lookup qs_kern_value_m100 {
    pos qsPea -100;
} qs_kern_value_m100;
lookup qs_kern_value_m50 {
    pos qsTea -50;
} qs_kern_value_m50;
lookup qs_kern {
    pos qsPea' lookup qs_kern_value_m100 qsOy;
    pos qsTea' lookup qs_kern_value_m50 qsOy;
} qs_kern;
feature kern {
    lookup qs_kern;
} kern;
""",
    "junior.fea": """feature ss10 {
    sub qsTea.half by qsTea;
} ss10;
lookup accent_before_rune {
    ignore sub A acute' [qsPea qsTea qsOy];
    sub acute' [qsPea qsTea qsOy] by Aacute;
} accent_before_rune;
feature calt {
    lookup accent_before_rune;
} calt;
""",
}
# The glyphs `dispatch_fea`'s rules read around their input, in the order the Senior of the rune records alone holds them, and the inputs it settles with their outcome lookups.
DISPATCH_CONTEXT = (
    "space",
    "periodcentered",
    "periodcentered.lowered",
    "uni200C",
    "qsPea",
    "qsPea.wide",
    "qsTea",
    "qsTea.half",
    "qsTea_qsOy",
    "qsOy",
)
DISPATCH_INPUTS = (
    ("qsPea", "qs_wide"),
    ("qsTea", "qs_half"),
    ("qsOy", "qs_tall"),
    ("qsTea.half", "qs_whole"),
)


def dispatch_fea() -> str:
    """The `dispatch` case's feature code: a settlement lookup of more subtables than `pack_gsub.MIN_SUBTABLES`, a `subtable;` between its rule groups as the emitter breaks families, so both compilers write at least one subtable a group. Each group but the last is two or three rules on one input: one whose first lookahead slot is a class that overlaps its neighbors' without being equal, with a second slot in every other group; one behind a backtrack class, with no lookahead in every fifth group; and, in every seventh group, one whose first slot holds `uni200C` beside a glyph its second slot holds too, which no group can refine and the packer keeps whole. The last group is one rule on the ligature before any of eight glyphs that follow one another in the glyph order, one bucket, whose class the outer lookup writes as an array where fontTools would write a range."""
    lines = [
        "lookup qs_wide {\n    sub qsPea by qsPea.wide;\n} qs_wide;",
        "lookup qs_half {\n    sub qsTea by qsTea.half;\n} qs_half;",
        "lookup qs_tall {\n    sub qsOy by qsTea_qsOy;\n} qs_tall;",
        "lookup qs_whole {\n    sub qsTea.half by qsTea;\n} qs_whole;",
        "lookup qs_part {\n    sub qsTea_qsOy by qsOy;\n} qs_part;",
        "lookup qs_settle useExtension {",
    ]
    count = len(DISPATCH_CONTEXT)

    def window(start: int, width: int) -> str:
        return "[" + " ".join(DISPATCH_CONTEXT[(start + step) % count] for step in range(width)) + "]"

    for group in range(72):
        glyph, outcome = DISPATCH_INPUTS[group % len(DISPATCH_INPUTS)]
        if group:
            lines.append("    subtable;")
        second = f" {window(group * 3 + 1, 3)}" if group % 2 else ""
        lines.append(f"    sub {glyph}' lookup {outcome} {window(group, 2 + group % 3)}{second};")
        if group % 5 == 4:
            lines.append(f"    sub {window(group + 2, 2)} {glyph}' lookup {outcome};")
        else:
            lines.append(f"    sub {window(group + 2, 2)} {glyph}' lookup {outcome} {window(group + 5, 4)};")
        if group % 7 == 3:
            lines.append(f"    sub {glyph}' lookup {outcome} [uni200C qsPea] [qsPea qsOy];")
    lines += ["    subtable;", f"    sub qsTea_qsOy' lookup qs_part {window(0, 8)};"]
    lines += ["} qs_settle;", "feature calt {\n    lookup qs_settle;\n} calt;", ""]
    return "\n".join(lines)


def _records() -> dict[int, GlyphRecord]:
    return {
        index: GlyphRecord(name=name, bitmap=tuple(rows), y_offset=y_offset, advance_width=advance)
        for index, (name, rows, y_offset, advance) in enumerate(RUNES)
    }


def _junior_records() -> dict[str, dict[str, Any]]:
    """Junior's records of the rune drawings, keyed as `build_family.family_glyphs` keys them: each letter's Mono drawing under its name and its Junior drawing as `<name>.prop`."""
    records: dict[str, dict[str, Any]] = {}
    for name, rows, y_offset, advance in RUNES:
        if not rows or not name.startswith("qs") or "_" in name:
            continue
        record: dict[str, Any] = {"bitmap": list(rows)}
        if y_offset:
            record["y_offset"] = y_offset
        if advance is not None:
            record["advance_width"] = advance
        records[f"{name}.prop"] = record
        if "." not in name and len(rows[0]) == 3:
            records[name] = {
                "bitmap": [row + "  " for row in rows],
                **({"y_offset": y_offset} if y_offset else {}),
            }
    return records


def _junior_parts_records() -> dict[str, dict[str, Any]]:
    """`junior-parts`'s records: Junior's, a cosmetic copy of ·Tea's, the namer dot's two glyphs, and the ZWNJ the namer dot's lookup names."""
    dots = {
        name: (rows, y_offset)
        for name, rows, y_offset, _advance in RUNES
        if name.startswith("periodcentered")
    }
    return {
        **_junior_records(),
        "qsTea.ss06.prop": {"bitmap": ["## ", "## ", " # ", " # ", " # ", " # "]},
        **{
            f"{name}.prop": {"bitmap": list(rows), "y_offset": y_offset}
            for name, (rows, y_offset) in dots.items()
        },
        "uni200C.prop": {"bitmap": [], "advance_width": 0},
    }


def _mono_records() -> dict[str, dict[str, Any]]:
    """`mono`'s records: Junior's, with the Mono drawing of the variation glyph."""
    return {
        **_junior_records(),
        "qsTea.half": {"bitmap": ["##   ", " #   ", " #   ", " #   ", " #   ", " #   "]},
    }


def _junior_parts_family() -> tuple[Any, Any]:
    """A spec and a family that hold `JUNIOR_PARTS` as `build_family.junior_fea` and `compile_parity.junior_features` read them."""
    from types import SimpleNamespace

    from engine.pipeline import build_family

    spec = SimpleNamespace(
        registry=SimpleNamespace(
            features={
                tag: SimpleNamespace(overlay=overlay) for tag, overlay in JUNIOR_PARTS["features"].items()
            },
            predicate_classes={build_family.SHORTS_CLASS: JUNIOR_PARTS["shorts"]},
        )
    )
    family = build_family.FamilyGlyphs(
        _junior_parts_records(), JUNIOR_PARTS["letters"], JUNIOR_PARTS["cosmetic"], {}
    )
    return spec, family


@contextmanager
def _fixture_names():
    """The fixture's glyph-name map in place of the checkout's."""
    names = font_assembly.yaml.safe_load((INPUTS / "postscript_glyph_names.yaml").read_text())
    with mock.patch.object(font_assembly, "load_postscript_glyph_names", lambda: dict(names)):
        yield


def _sources() -> compile_font.FontSources:
    with _fixture_names():
        return compile_font.load_font_sources(INPUTS)


def _relative(path: Path) -> str:
    return str(path.relative_to(CRATE))


def _layout(case: str, out: Path) -> Any:
    """A case's `layout`: none, the kept Junior layout font, or the layout the crate compiles from the case's feature files, its feature file written under `out`."""
    if case == "junior":
        return LAYOUT_FONT
    if case == "mono":
        return {"departure": str(DEPARTURE)}
    if case not in COMPILED:
        return None
    features: Any = {
        "senior": {
            "substitution": FEATURE_INPUTS / "substitution.fea",
            "cursive": FEATURE_INPUTS / "cursive.fea",
            "kern": FEATURE_INPUTS / "kern.fea",
        },
        "senior-kern": {
            "substitution": FEATURE_INPUTS / "substitution.fea",
            "cursive": FEATURE_INPUTS / "cursive.fea",
            "kern": FEATURE_INPUTS / "kern-edited.fea",
        },
        "dispatch": FEATURE_INPUTS / "dispatch.fea",
        "junior-features": FEATURE_INPUTS / "junior.fea",
        "junior-parts": (
            compile_parity.junior_features(*_junior_parts_family()) if case == "junior-parts" else None
        ),
    }[case]
    return compile_parity.compiled_layout(features, out / f"{case}.fea")


def _relative_layout(layout: Any) -> Any:
    """A request's `layout` with its paths relative to the crate's directory."""
    if layout is None:
        return None
    if "copy" in layout:
        return {"copy": _relative(Path(layout["copy"]))}
    if "departure" in layout:
        return {"departure": os.path.relpath(layout["departure"], CRATE)}
    compiled = layout["compile"]
    features = compiled["features"]
    if isinstance(features, dict) and "junior" in features:
        pass
    elif isinstance(features, dict):
        features = {key: None if path is None else _relative(Path(path)) for key, path in features.items()}
    elif features is not None:
        features = _relative(Path(features))
    return {"compile": {"features": features, "fea": _relative(Path(compiled["fea"]))}}


def requests(out: Path) -> dict[str, dict[str, Any]]:
    """Each case's request, its paths relative to the crate's directory, with its fonts written under `out`."""
    glyph_files, names = compile_parity.font_data(INPUTS)
    found = {}
    for case in CASES:
        if case.startswith("junior") or case == "mono":
            records = {"mono": _mono_records, "junior-parts": _junior_parts_records}.get(
                case, _junior_records
            )()
            glyphs = [
                {
                    "name": key,
                    "bitmap": record["bitmap"],
                    "y_offset": record.get("y_offset", 0),
                    "advance_width": record.get("advance_width"),
                }
                for key, record in records.items()
            ]
        else:
            glyphs = compile_parity.glyph_entries(_records().values())
        alone = case in RUNES_ALONE
        request = compile_parity.request_document(
            "mono" if case == "mono" else "junior" if case.startswith("junior") else "senior",
            glyphs,
            variation_sequences=None if alone else SEQUENCES,
            glyph_files=None if alone else glyph_files,
            glyph_names=names,
            layout=_layout(case, out),
            regular=out / f"{case}-Regular.otf",
            bold=out / f"{case}-Bold.otf",
        )
        request["glyph_files"] = None if alone else [_relative(Path(path)) for path in request["glyph_files"]]
        request["glyph_names"] = _relative(Path(request["glyph_names"]))
        request["layout"] = _relative_layout(request["layout"])
        request["outputs"] = {style: _relative(Path(path)) for style, path in request["outputs"].items()}
        found[case] = request
    return found


def _feature_text(name: str) -> str:
    return dispatch_fea() if name == "dispatch.fea" else FEATURES[name]


def fonttools_build(case: str, out: Path) -> dict[str, Path]:
    """The fontTools build of a case's Regular and Bold under `out`, with its feature file beside Regular as `<font>.fea` for a case that compiles a layout."""
    sources = None if case in RUNES_ALONE else _sources()
    paths = {style: out / f"fonttools-{case}-{style}.otf" for style, _bold in STYLES}
    with _fixture_names():
        if case in ("senior", "senior-kern", "dispatch"):
            fea: Any = (
                compile_font.RuneFea(
                    _feature_text("substitution.fea"),
                    _feature_text("cursive.fea"),
                    _feature_text("kern.fea" if case == "senior" else "kern-edited.fea"),
                )
                if case != "dispatch"
                else _feature_text("dispatch.fea")
            )
            compile_font.build_senior(
                _records(),
                fea,
                paths["Regular"],
                sources=sources,
                variation_sequences=None if sources is None else SEQUENCES,
                bold_path=paths["Bold"],
            )
            return paths
        if case.startswith("junior") or case == "mono":
            assert sources is not None
            variant = "mono" if case == "mono" else "junior"
            records = {"mono": _mono_records, "junior-parts": _junior_parts_records}.get(
                case, _junior_records
            )()
            glyph_data: Any = {
                "metadata": dict(sources.metadata),
                "glyphs": {**sources.glyphs, **records},
                "kerning": dict(sources.kerning),
            }
            compiled = CompiledGlyphSet(compile_glyph_records(glyph_data, variant))
            build: dict[str, Any] = {"variant": variant, "compiled": compiled}
            if case == "junior-features":
                build["quikscript_fea"] = _feature_text("junior.fea")
            if case == "junior-parts":
                from engine.pipeline import build_family

                build["quikscript_fea"] = build_family.junior_fea(
                    *_junior_parts_family(), sources.midword_glyphs()
                )
        else:
            glyph_data = compile_font._glyph_data(_records(), sources)
            compiled = CompiledGlyphSet(compile_glyph_records(glyph_data, "senior"))
            build = {
                "variant": "senior",
                "compiled": compiled,
                "senior_otl": font_assembly.CompiledSeniorOTL({}, 0),
            }
        for style, bold in STYLES:
            font = font_assembly.build_font(glyph_data, bold=bold, **build)
            try:
                compile_font.add_variation_sequences(font, None if case in RUNES_ALONE else SEQUENCES)
                with font_assembly._quiet_dm_coverage_sort_warning():
                    paths[style].write_bytes(compile_font._saved(font))
                if case in COMPILED and not bold:
                    paths[style].with_suffix(".fea").write_text(cast(Any, font)._fea_code + "\n")
            finally:
                font.close()
    return paths


def _layout_content(font: Any) -> dict[str, Any]:
    """The layout's registrations as the command-line test reads them back: each of GSUB's and GPOS's features with its lookup indices, in the feature list's order, each lookup's type and subtable count, and GDEF's glyph classes by glyph name."""
    found: dict[str, Any] = {}
    for tag in ("GSUB", "GPOS"):
        if tag not in font:
            found[tag] = None
            continue
        table = font[tag].table
        found[tag] = {
            "features": [
                [record.FeatureTag, list(record.Feature.LookupListIndex)]
                for record in table.FeatureList.FeatureRecord
            ],
            "lookups": [[lookup.LookupType, len(lookup.SubTable)] for lookup in table.LookupList.Lookup],
        }
    classes = font["GDEF"].table.GlyphClassDef.classDefs if "GDEF" in font else None
    found["GDEF"] = None if classes is None else dict(sorted(classes.items()))
    return found


def content(path: Path, sampled: bool = False) -> dict[str, Any]:
    """What the command-line test reads back of a font, as fontTools reads it; with `sampled`, Mono's, the drawings of its glyphs that are not Departure Mono's and of the Departure Mono glyphs `MONO_SAMPLE` names alone."""
    from fontTools.otlLib.maxContextCalc import maxCtxFont
    from fontTools.pens.recordingPen import RecordingPen
    from fontTools.ttLib import TTFont

    departure = set()
    if sampled:
        with TTFont(str(DEPARTURE)) as held:
            departure = set(held.getGlyphOrder()) - set(MONO_SAMPLE) - {".notdef"}
    with TTFont(str(path)) as font:
        glyph_set = font.getGlyphSet()
        glyphs = {}
        for name in font.getGlyphOrder():
            if name in departure:
                continue
            pen = RecordingPen()
            glyph_set[name].draw(pen)
            contours: list[list[list[int]]] = []
            for operator, points in pen.value:
                if operator == "moveTo":
                    contours.append([list(points[0])])
                elif operator == "lineTo":
                    contours[-1].append(list(points[0]))
                elif operator != "closePath":
                    raise ValueError(f"{path}: {name} draws {operator}")
            advance, lsb = font["hmtx"][name]
            glyphs[name] = {"advance": advance, "lsb": lsb, "contours": contours}
        cmap = {f"{code:X}": name for code, name in sorted((font.getBestCmap() or {}).items())}
        uvs = [
            [selector, base, name]
            for table in font["cmap"].tables
            if table.format == 14
            for selector, pairs in sorted(table.uvsDict.items())
            for base, name in sorted(pairs)
        ]
        names = sorted(
            [record.platformID, record.platEncID, record.langID, record.nameID, record.toUnicode()]
            for record in font["name"].names
        )
        head, hhea, os2, post = (cast(Any, font[tag]) for tag in ("head", "hhea", "OS/2", "post"))
        top = font["CFF "].cff.topDictIndex[0]
        return {
            "glyph_order": font.getGlyphOrder(),
            **({"sampled": True, "layout_max_context": maxCtxFont(font)} if sampled else {}),
            "glyphs": glyphs,
            "cmap": cmap,
            "uvs": uvs,
            "names": names,
            "head": {
                key: getattr(head, key)
                for key in (
                    "unitsPerEm",
                    "xMin",
                    "yMin",
                    "xMax",
                    "yMax",
                    "macStyle",
                    "flags",
                    "lowestRecPPEM",
                )
            }
            | {"fontRevision": round(head.fontRevision * 65536)},
            "hhea": {
                key: getattr(hhea, key)
                for key in (
                    "ascent",
                    "descent",
                    "lineGap",
                    "advanceWidthMax",
                    "minLeftSideBearing",
                    "minRightSideBearing",
                    "xMaxExtent",
                    "numberOfHMetrics",
                )
            },
            "os2": {
                key: getattr(os2, key)
                for key in (
                    "version",
                    "xAvgCharWidth",
                    "usWeightClass",
                    "fsType",
                    "fsSelection",
                    "ulUnicodeRange1",
                    "ulUnicodeRange2",
                    "ulUnicodeRange3",
                    "ulUnicodeRange4",
                    "usFirstCharIndex",
                    "usLastCharIndex",
                    "sTypoAscender",
                    "sTypoDescender",
                    "sTypoLineGap",
                    "usWinAscent",
                    "usWinDescent",
                    "sxHeight",
                    "sCapHeight",
                    "usDefaultChar",
                    "usBreakChar",
                    "usMaxContext",
                )
            },
            "post": {
                key: getattr(post, key) for key in ("isFixedPitch", "underlinePosition", "underlineThickness")
            },
            "cff": {
                "font_name": font["CFF "].cff.fontNames[0],
                "full_name": top.FullName,
                "family_name": top.FamilyName,
                "font_bbox": list(top.FontBBox),
            },
            "layout": _layout_content(font),
        }


def write(out: Path) -> list[str]:
    """Write the cases, the feature files, the layout font and the goldens under `out` (the crate's directory when writing them in place); return the differences the comparison finds beyond the intended ones."""
    inputs, golden = out / INPUTS.relative_to(CRATE), out / GOLDEN.relative_to(CRATE)
    features = out / FEATURE_INPUTS.relative_to(CRATE)
    features.mkdir(parents=True, exist_ok=True)
    golden.mkdir(parents=True, exist_ok=True)
    for name in (*FEATURES, "dispatch.fea"):
        (features / name).write_text(_feature_text(name))
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        references = {case: fonttools_build(case, scratch) for case in CASES}
        shutil.copyfile(references["junior"]["Regular"], inputs / LAYOUT_FONT.name)
        cases = requests(GOLDEN)
        (inputs / "cases.json").write_text(json.dumps(cases, indent=1) + "\n")
        for case, request in cases.items():
            absolute = json.loads(json.dumps(request))
            absolute["glyph_files"] = (
                None
                if request["glyph_files"] is None
                else [str(CRATE / path) for path in request["glyph_files"]]
            )
            absolute["glyph_names"] = str(CRATE / request["glyph_names"])
            layout = absolute["layout"]
            if layout is not None and "copy" in layout:
                layout["copy"] = str(inputs / LAYOUT_FONT.name)
            elif layout is not None and "departure" in layout:
                layout["departure"] = str(DEPARTURE)
            elif (
                layout is not None
                and isinstance(layout["compile"]["features"], dict)
                and "junior" in layout["compile"]["features"]
            ):
                layout["compile"]["fea"] = str(golden / f"{case}.fea")
            elif layout is not None:
                named = layout["compile"]["features"]
                layout["compile"]["features"] = (
                    {key: None if path is None else str(out / path) for key, path in named.items()}
                    if isinstance(named, dict)
                    else str(out / named)
                )
                layout["compile"]["fea"] = str(golden / f"{case}.fea")
            absolute["outputs"] = {
                style.lower(): str(golden / f"{case}-{style}.otf") for style, _bold in STYLES
            }
            ran = compile_parity.run_compile(absolute)
            if ran.answer is None:
                problems.append(
                    f"{case}: the compile failed: {ran.child.killed or ran.child.stderr.decode()}"
                )
                continue
            expected = {}
            for style, _bold in STYLES:
                comparison = compile_parity.compare(
                    references[case][style], golden / f"{case}-{style}.otf", by_name=case == "mono"
                )
                problems.extend(f"{case} {style}: {line}" for line in comparison.differences)
                expected[style] = content(references[case][style], sampled=case == "mono")
            if case in COMPILED:
                reference_text = references[case]["Regular"].with_suffix(".fea").read_bytes()
                if (golden / f"{case}.fea").read_bytes() != reference_text:
                    problems.append(f"{case}: the feature file is not the fontTools build's")
            (golden / f"{case}.json").write_text(json.dumps(expected, indent=1, ensure_ascii=False) + "\n")
        problems.extend(_dispatch_problems(references["dispatch"]["Regular"]))
    return problems


def _dispatch_problems(path: Path) -> list[str]:
    """What the `dispatch` case's fontTools build lacks of what the case is for: a settlement lookup written as a dispatch, with a rule kept whole in format 3 in a nested lookup."""
    from fontTools.ttLib import TTFont

    from engine.pipeline import pack_gsub

    with TTFont(str(path)) as font:
        lookups = font["GSUB"].table.LookupList.Lookup
        settle = font["GSUB"].table.FeatureList.FeatureRecord[0].Feature.LookupListIndex[0]
        try:
            buckets = pack_gsub.per_glyph_buckets(lookups, settle)
        except pack_gsub.PackError as error:
            return [f"dispatch: the fontTools build's settlement lookup is no dispatch: {error}"]
        nested = {index for glyph_buckets in buckets.values() for _followers, index, _rules in glyph_buckets}
        formats = {subtable.ExtSubTable.Format for index in nested for subtable in lookups[index].SubTable}
    return (
        []
        if formats == {2, 3}
        else [f"dispatch: the nested lookups hold formats {sorted(formats)}, not 2 and 3"]
    )


def main(argv: list[str] | None = None) -> int:
    # fontTools warns of the `created` and `modified` times of 0 the compile writes as it reads each font.
    logging.getLogger("fontTools.ttLib.tables._h_e_a_d").setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if not args.check:
        problems = write(CRATE)
        for line in problems:
            print(f"DIFFERENT: {line}")
        return 1 if problems else 0
    return check()


def check() -> int:
    """Write everything to a scratch directory and compare it with the checked-in files."""
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        problems = write(scratch)
        written = [
            *(scratch / INPUTS.relative_to(CRATE)).glob("cases.json"),
            scratch / INPUTS.relative_to(CRATE) / LAYOUT_FONT.name,
            *sorted((scratch / FEATURE_INPUTS.relative_to(CRATE)).iterdir()),
            *sorted((scratch / GOLDEN.relative_to(CRATE)).iterdir()),
        ]
        for path in written:
            relative = path.relative_to(scratch)
            held = CRATE / relative
            if not held.is_file() or held.read_bytes() != path.read_bytes():
                problems.append(f"{relative} differs from what the writer writes")
    for line in problems:
        print(f"DIFFERENT: {line}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
